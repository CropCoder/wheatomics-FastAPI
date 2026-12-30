"""Abuse guards for the MCP gateway, compute endpoints and visitor counter.

Two independent controls:

* MCP API-key gate: when ``settings.MCP_API_KEYS`` is non-empty, every
  ``/api/mcp`` request needs ``Authorization: Bearer <key>`` or
  ``X-API-Key: <key>``.  Empty keys keep local development open.
* Per-client-IP sliding-window limits (60 s) for the MCP gateway and for
  compute submissions (BLAST, PrimerServer2 jobs, CAPS design, enrichment).
* Per-client-IP rate limit for the public visit counter's write endpoint.

Rate-limit buckets live in the ``api_rate_buckets`` MySQL table (one row per
bucket + identity + minute) so all gunicorn workers share them.  If that
table/DB is unavailable, we fail over to an in-process limiter; the effective
ceiling is then at most N workers x the configured value.

The handler is called from a FastAPI HTTP middleware in ``main.py``.  It
returns a ready-to-send ``JSONResponse`` when the request must be rejected and
``None`` when it may proceed.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
from collections import deque
from contextvars import ContextVar

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.db.mysql import mysql_cursor

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 60.0
_CLEANUP_THRESHOLD = 2048

#: Exact POST paths that enqueue or run CPU/DB-heavy work.
COMPUTE_POST_PATHS = frozenset(
    {
        "/api/blast/search",
        "/api/PrimerServer2/jobs",
        "/api/PrimerServer2/jobs/check",
        "/api/PrimerServer2/jobs/cleanup",
        "/api/caps/design",
        "/api/caps/kasp-design",
        "/api/coexpression/enrich",
        "/api/go",
        "/api/kegg",
        "/api/go-kegg/go",
        "/api/go-kegg/kegg",
    }
)

_rate_lock = threading.Lock()
_rate_buckets: dict[tuple[str, str], deque[float]] = {}
_subject_var: ContextVar[str | None] = ContextVar("wheatomics_request_subject", default=None)


def _is_mcp_path(path: str) -> bool:
    return path == "/api/mcp" or path.startswith("/api/mcp/")


def client_ip(request: Request) -> str:
    """Return the real client IP when running behind the site's Apache proxy.

    Apache (the only reverse proxy in production) appends the peer address to
    X-Forwarded-For, so take the *last* entry.  Earlier entries are supplied
    by the client and must not be trusted for quotas.  Direct local calls (and
    Starlette's TestClient) fall back to their socket peer address.
    """
    host = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded and host in ("127.0.0.1", "::1", "localhost", "testclient"):
        last = forwarded.rsplit(",", 1)[-1].strip()
        if last:
            return last
    return host


def _configured_keys() -> tuple[str, ...]:
    return tuple(k.strip() for k in (settings.MCP_API_KEYS or "").split(",") if k.strip())


def _supplied_key(request: Request) -> str:
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.headers.get("x-api-key") or "").strip()


def _valid_supplied_key(request: Request) -> str | None:
    supplied = _supplied_key(request)
    if not supplied:
        return None
    for configured in _configured_keys():
        if secrets.compare_digest(supplied.encode("utf-8"), configured.encode("utf-8")):
            return supplied
    return None


def _key_id(raw_key: str) -> str:
    """Short stable identifier for quota buckets without keeping the raw key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]


def request_subject(request: Request) -> str:
    """The quota subject for this request: a valid key, else the client IP."""
    raw_key = _valid_supplied_key(request)
    if raw_key:
        return "key:" + _key_id(raw_key)
    return "ip:" + client_ip(request)


def bind_subject(request: Request):
    """Bind request_subject for downstream handlers (task ownership quotas)."""
    return _subject_var.set(request_subject(request))


def reset_subject(token) -> None:
    _subject_var.reset(token)


def current_subject() -> str | None:
    """Return the quota subject bound by the request middleware (if any)."""
    return _subject_var.get()


def _check_rate(bucket: str, identity: str, limit: int) -> int:
    """Record a hit and return Retry-After seconds (0 means allowed).

    Uses the shared MySQL table first (all workers see the same window), then
    an in-process fallback if the DB check fails.
    """
    if limit <= 0:
        return 0
    try:
        return _check_rate_db(bucket, identity, limit)
    except Exception:  # pragma: no cover - exercised only when DB is unavailable
        logger.exception("shared rate limiter unavailable; using per-worker fallback")
        return _check_rate_memory(bucket, identity, limit)


def _check_rate_db(bucket: str, identity: str, limit: int) -> int:
    """Atomic fixed-minute window shared by every worker (MySQL row lock)."""
    now = int(time.time())
    window_start = (now // 60) * 60
    with mysql_cursor(settings.DB_LITERATURE) as cur:
        cur.execute(
            """
            INSERT INTO api_rate_buckets (bucket, identity, window_start, hits)
            VALUES (%s, %s, %s, 1)
            ON DUPLICATE KEY UPDATE hits = hits + 1
            """,
            (bucket, identity, window_start),
        )
        cur.execute(
            "SELECT hits FROM api_rate_buckets "
            "WHERE bucket=%s AND identity=%s AND window_start=%s",
            (bucket, identity, window_start),
        )
        row = cur.fetchone()
        hits = int(row["hits"] if row else 0)
        # Opportunistic cleanup of stale minute windows (cheap indexed delete).
        cur.execute(
            "DELETE FROM api_rate_buckets WHERE window_start < %s",
            (window_start - 300,),
        )
    if hits > limit:
        return max(1, window_start + 60 - now + 1)
    return 0


def _check_rate_memory(bucket: str, identity: str, limit: int) -> int:
    """Per-worker sliding-window fallback (kept for when MySQL is unavailable)."""
    if limit <= 0:
        return 0
    now = time.monotonic()
    gap = WINDOW_SECONDS
    with _rate_lock:
        key = (bucket, identity)
        hits = _rate_buckets.get(key)
        if hits is None:
            hits = deque()
            _rate_buckets[key] = hits
        while hits and hits[0] <= now - gap:
            hits.popleft()
        if len(hits) >= limit:
            return max(1, int(gap - (now - hits[0])) + 1)
        hits.append(now)
        if len(_rate_buckets) > _CLEANUP_THRESHOLD:
            cutoff = now - gap
            stale = [k for k, v in _rate_buckets.items() if not v or v[-1] <= cutoff]
            for k in stale:
                if k != key:
                    _rate_buckets.pop(k, None)
    return 0


def _error(status_code: int, detail: str, headers: dict | None = None) -> JSONResponse:
    response_headers = {"Access-Control-Allow-Origin": "*"}
    if headers:
        response_headers.update(headers)
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=response_headers)


def guard_request(request: Request):
    """Return a rejection response for an abusive request, or None to allow it.

    Called from the HTTP middleware before routing.  OPTIONS preflights bypass
    both controls (so browser CORS can negotiate Authorization headers).
    """
    path = request.url.path
    if _is_mcp_path(path) and request.method != "OPTIONS":
        keys = _configured_keys()
        raw_key = _valid_supplied_key(request)
        if keys:
            if raw_key is None:
                return _error(
                    401,
                    "MCP gateway requires an API key. Send Authorization: Bearer <key> "
                    "or X-API-Key: <key>. Contact the maintainers for a key.",
                    {"WWW-Authenticate": "Bearer"},
                )
        identities = [("mcp:ip", client_ip(request))]
        if raw_key:
            identities.append(("mcp:key", _key_id(raw_key)))
        for bucket, identity in identities:
            retry = _check_rate(bucket, identity, int(settings.MCP_RATE_LIMIT_PER_MINUTE))
            if retry:
                return _error(
                    429,
                    f"Too many MCP requests ({settings.MCP_RATE_LIMIT_PER_MINUTE}/min "
                    f"per client IP and per API key).",
                    {"Retry-After": str(retry)},
                )
        return None

    normalized = path.rstrip("/") or "/"
    if normalized == "/api/track/visit" and request.method == "POST":
        retry = _check_rate(
            "track:ip", client_ip(request), int(settings.TRACK_RATE_LIMIT_PER_MINUTE)
        )
        if retry:
            return _error(
                429,
                f"Too many visit reports "
                f"({settings.TRACK_RATE_LIMIT_PER_MINUTE}/min per client IP).",
                {"Retry-After": str(retry)},
            )
        return None

    if request.method == "POST" and normalized in COMPUTE_POST_PATHS:
        raw_key = _valid_supplied_key(request)
        identities = [("compute:ip", client_ip(request))]
        if raw_key:
            identities.append(("compute:key", _key_id(raw_key)))
        for bucket, identity in identities:
            retry = _check_rate(
                bucket, identity, int(settings.COMPUTE_RATE_LIMIT_PER_MINUTE)
            )
            if retry:
                return _error(
                    429,
                    f"Too many compute submissions "
                    f"({settings.COMPUTE_RATE_LIMIT_PER_MINUTE}/min per client IP and "
                    f"per API key).",
                    {"Retry-After": str(retry)},
                )
    return None
