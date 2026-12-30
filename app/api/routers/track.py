"""Lightweight visit counter and visitor statistics.

Aggregates per-day PV/UV and tracks currently-online visitors
(15-minute sliding window). Data lives in `wheatomics_db.visit_stats`,
`wheatomics_db.visit_log` and the per-IP daily guard table
`wheatomics_db.visit_ip_daily`. No external tracking dependency.

Schema lives in `visit_stats` tables on `wheatomics_db` and must exist before
this router is mounted. `wheatomics_user` only has DML privileges, not DDL —
apply the schemas in ``scripts/sql/`` with a privileged account during
deployment.

The write endpoint is intentionally public (the site has no user accounts),
but it only accepts same-origin browser requests and bounds each trusted
client IP with a shared per-minute limit plus daily PV/new-visitor quotas.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.abuse_guard import client_ip
from app.core.config import settings
from app.core.response import ok
from app.db.mysql import mysql_cursor


router = APIRouter(prefix="/track", tags=["Track"])


# ---- schema check ---------------------------------------------------------

REQUIRED_TABLES = ("visit_stats", "visit_log", "visit_ip_daily")


def _check_schema() -> None:
    """Verify required tables exist. Caller surfaces the error to clients."""
    with mysql_cursor(settings.DB_LITERATURE) as cursor:
        placeholders = ",".join(["%s"] * len(REQUIRED_TABLES))
        cursor.execute(
            f"SELECT TABLE_NAME FROM information_schema.TABLES "
            f"WHERE TABLE_SCHEMA = %s AND TABLE_NAME IN ({placeholders})",
            (settings.DB_LITERATURE, *REQUIRED_TABLES),
        )
        found = {row["TABLE_NAME"] for row in cursor.fetchall()}
    missing = [t for t in REQUIRED_TABLES if t not in found]
    if missing:
        raise RuntimeError(
            f"visit-counter tables missing: {missing}. "
            f"Apply the visit-counter schemas under scripts/sql/ with a privileged user."
        )


# ---- helpers --------------------------------------------------------------

def _hash_visitor(ip: str, user_agent: str) -> str:
    """Stable per-day visitor hash. Salted so logs aren't trivially invertible."""
    raw = f"{ip}|{user_agent}|{settings.APP_NAME}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _hash_ip(ip: str) -> str:
    """Privacy-preserving per-IP key for the daily guard table."""
    raw = f"visit-ip|{ip}|{settings.APP_NAME}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _host_matches(value: str, expected_host: str) -> bool:
    """True when an Origin/Referer URL is http(s) on the request's host."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").rstrip(".").lower()
    return bool(hostname) and hostname == expected_host


def _require_same_origin(request: Request) -> None:
    """Reject write attempts that are not from a page on this same host.

    Browsers attach Origin to same-origin POST requests (Referer is the
    fallback). This blocks plain cross-origin forms and naive scripts; the
    shared IP limit and daily quotas remain the enforcement for clients that
    spoof those headers.
    """
    host_header = (request.headers.get("host") or "").strip()
    try:
        expected_host = (urlsplit("//" + host_header).hostname or "").rstrip(".").lower()
    except ValueError:
        expected_host = ""
    if not expected_host:
        raise HTTPException(status_code=403, detail="Visit recording requires a site request.")

    origin = request.headers.get("origin")
    if origin:
        allowed = _host_matches(origin, expected_host)
    else:
        referer = request.headers.get("referer") or ""
        allowed = bool(referer and _host_matches(referer, expected_host))
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail="Visit recording requires a same-origin site request.",
        )


def _daily_quota_error(now: datetime) -> HTTPException:
    next_day = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
    retry_after = max(1, int((next_day - now).total_seconds()) + 1)
    return HTTPException(
        status_code=429,
        detail="Daily visit-recording quota reached for this client.",
        headers={"Retry-After": str(retry_after)},
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- request/response models ----------------------------------------------


class TrackPayload(BaseModel):
    page: str = Field(default="unknown", max_length=512)


# ---- endpoints ------------------------------------------------------------


@router.post("/visit")
def record_visit(
    request: Request,
    payload: TrackPayload,
) -> dict:
    """Record one page view and bump today's UV if this is a new visitor.

    Only same-origin browser requests are accepted. The client IP is the
    Apache-appended (last) X-Forwarded-For entry, so a caller cannot rotate
    fake IPs to manufacture new visitors or evade limits. UV is de-duplicated
    within the day per (ip, user-agent) pair; PV counts up to the configured
    daily per-IP quota. ``last_seen`` is refreshed on every accepted call.
    """
    _require_same_origin(request)
    ip = client_ip(request)
    user_agent = request.headers.get("user-agent") or "unknown"
    visitor = _hash_visitor(ip, user_agent)
    ip_hash = _hash_ip(ip)
    now = _utc_now()
    today = now.date()
    pv_limit = int(settings.TRACK_MAX_PV_PER_IP_PER_DAY)
    new_uv_limit = int(settings.TRACK_MAX_NEW_VISITORS_PER_IP_PER_DAY)
    daily_guard_enabled = pv_limit > 0 or new_uv_limit > 0

    _check_schema()

    with mysql_cursor(settings.DB_LITERATURE) as cursor:
        quota = None
        if daily_guard_enabled:
            # Increment first while holding the row lock; if the daily cap is
            # exceeded the HTTPException rolls this transaction back, leaving
            # the persisted counter at the limit instead of growing without
            # bound under a sustained script.
            cursor.execute(
                """
                INSERT INTO visit_ip_daily (ip_hash, visit_date, pv, new_uv)
                VALUES (%s, %s, 1, 0)
                ON DUPLICATE KEY UPDATE pv = pv + 1
                """,
                (ip_hash, today),
            )
            cursor.execute(
                """
                SELECT pv, new_uv FROM visit_ip_daily
                WHERE ip_hash = %s AND visit_date = %s
                FOR UPDATE
                """,
                (ip_hash, today),
            )
            quota = cursor.fetchone()
            if pv_limit > 0 and int(quota["pv"]) > pv_limit:
                raise _daily_quota_error(now)

        # Insert visitor row for today; IGNORE duplicates keeps it idempotent.
        cursor.execute(
            """
            INSERT IGNORE INTO visit_log (visitor_hash, visit_date, last_seen)
            VALUES (%s, %s, %s)
            """,
            (visitor, today, now),
        )
        is_new_visitor = cursor.rowcount == 1
        if is_new_visitor:
            if (
                daily_guard_enabled
                and new_uv_limit > 0
                and int(quota["new_uv"]) >= new_uv_limit
            ):
                raise _daily_quota_error(now)
            if daily_guard_enabled:
                cursor.execute(
                    """
                    UPDATE visit_ip_daily SET new_uv = new_uv + 1
                    WHERE ip_hash = %s AND visit_date = %s
                    """,
                    (ip_hash, today),
                )

        # INSERT IGNORE leaves last_seen at the visitor's first hit of the day.
        # Refresh it on repeat hits so the 15-minute online window follows
        # the latest activity, not the first visit.
        if not is_new_visitor:
            cursor.execute(
                """
                UPDATE visit_log
                   SET last_seen = %s
                 WHERE visitor_hash = %s AND visit_date = %s
                """,
                (now, visitor, today),
            )

        # Always bump PV (every call is a pageview); bump UV only on first hit.
        cursor.execute(
            """
            INSERT INTO visit_stats (visit_date, pv, uv)
            VALUES (%s, 1, %s)
            ON DUPLICATE KEY UPDATE
                pv = pv + 1,
                uv = uv + VALUES(uv)
            """,
            (today, 1 if is_new_visitor else 0),
        )

    return ok({"recorded_at": now.isoformat(), "new_visitor": is_new_visitor})


@router.get("/stats")
def get_stats() -> dict:
    """Public stats: today's PV/UV, total PV/UV, and currently-online count."""
    _check_schema()
    now = _utc_now()
    today = now.date()
    cutoff = now - timedelta(minutes=15)

    with mysql_cursor(settings.DB_LITERATURE) as cursor:
        cursor.execute(
            """
            SELECT pv, uv FROM visit_stats
            WHERE visit_date = %s
            """,
            (today,),
        )
        row = cursor.fetchone()
        today_pv = int(row["pv"]) if row else 0
        today_uv = int(row["uv"]) if row else 0

        cursor.execute("SELECT COALESCE(SUM(pv),0) AS pv, COALESCE(SUM(uv),0) AS uv FROM visit_stats")
        agg = cursor.fetchone() or {"pv": 0, "uv": 0}

        cursor.execute(
            "SELECT COUNT(DISTINCT visitor_hash) AS online FROM visit_log WHERE last_seen >= %s",
            (cutoff,),
        )
        online_row = cursor.fetchone() or {"online": 0}

    return ok({
        "today": {"date": today.isoformat(), "pv": today_pv, "uv": today_uv},
        "total": {"pv": int(agg["pv"]), "uv": int(agg["uv"])},
        "online": int(online_row["online"]),
    })
