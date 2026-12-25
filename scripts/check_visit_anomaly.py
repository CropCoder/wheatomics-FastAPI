#!/usr/bin/env python3
"""Daily check for WheatOmics visit-counter anomalies.

The public /api/track/stats 'today' bucket is a UTC day, so it rolls over at
08:00 Asia/Shanghai.  Run this shortly before then (e.g. 07:50) to inspect
almost a complete day.

Baseline: the 61 days in wheatomics_daily_visits_*.csv (2026-08-19..10-18):
PV median 639 / max 1,701, PV/UV median 2.21 / max 3.64.

Alert when either
  * today.PV > 2 x baseline daily max, or
  * today.PV/today.UV > 2 x baseline daily ratio max.

Exit codes: 0 = OK, 1 = anomaly, 2 = fetch/parse error.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from statistics import median
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
STATS_URL = "https://wheatomics.sdau.edu.cn/api/track/stats"

# Fallbacks if the baseline CSV is moved (same numbers as the 61-day file).
FALLBACK_BASELINE = {
    "days": 61,
    "pv_median": 639,
    "pv_max": 1701,
    "ratio_median": 2.21,
    "ratio_max": 3.64,
    "source": "fallback",
}


def load_baseline() -> dict:
    candidates = sorted(ROOT.glob("wheatomics_daily_visits_*.csv"))
    if not candidates:
        return dict(FALLBACK_BASELINE)

    path = candidates[-1]
    pv, ratio = [], []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            try:
                p = int(row["pageviews_pv"])
                u = int(row["unique_visitors_uv"])
            except (KeyError, TypeError, ValueError):
                continue
            pv.append(p)
            if u:
                ratio.append(p / u)
    if not pv or not ratio:
        return dict(FALLBACK_BASELINE)

    return {
        "days": len(pv),
        "pv_median": median(pv),
        "pv_max": max(pv),
        "ratio_median": median(ratio),
        "ratio_max": max(ratio),
        "source": path.name,
    }


def fetch_today(url: str, timeout: float = 20) -> dict:
    req = Request(url, headers={"User-Agent": "WheatOmicsVisitDailyCheck/1.0"})
    with urlopen(req, timeout=timeout) as resp:
        payload = json.load(resp)
    if not payload.get("success") or not isinstance(payload.get("data"), dict):
        raise RuntimeError(f"unexpected stats response: {str(payload)[:300]}")
    return payload["data"]


def evaluate(data: dict, baseline: dict) -> dict:
    today = data.get("today") or {}
    pv = int(today.get("pv") or 0)
    uv = int(today.get("uv") or 0)
    ratio = (pv / uv) if uv else None
    pv_limit = 2 * baseline["pv_max"]
    ratio_limit = 2 * baseline["ratio_max"]
    reasons = []
    if pv > pv_limit:
        reasons.append(f"PV {pv:,} > 2 x baseline max ({pv_limit:,.0f})")
    if ratio is None:
        if pv:
            reasons.append(f"PV {pv:,} with UV 0")
    elif ratio > ratio_limit:
        reasons.append(f"PV/UV {ratio:,.1f} > 2 x baseline max ({ratio_limit:,.2f})")

    return {
        "status": "ANOMALY" if reasons else "OK",
        "date": today.get("date"),
        "pv": pv,
        "uv": uv,
        "online": int(data.get("online") or 0),
        "pv_per_uv": round(ratio, 2) if ratio is not None else None,
        "pv_limit": pv_limit,
        "ratio_limit": round(ratio_limit, 2),
        "reasons": reasons,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", default=STATS_URL, help="stats endpoint")
    ap.add_argument("--json", action="store_true", help="emit JSON only")
    args = ap.parse_args()

    try:
        data = fetch_today(args.url)
    except Exception as exc:
        print(f"[visit-check] ERROR fetching {args.url}: {exc}", file=sys.stderr)
        return 2

    baseline = load_baseline()
    result = evaluate(data, baseline)

    if args.json:
        print(json.dumps({"baseline": baseline, **result}, ensure_ascii=False))
    else:
        print(f"[visit-check] date={result['date']} status={result['status']}")
        print(f"  today: PV={result['pv']:,}  UV={result['uv']:,}  "
              f"PV/UV={result['pv_per_uv']}  online={result['online']}")
        print(f"  baseline ({baseline['days']} days, {baseline['source']}): "
              f"PV median={baseline['pv_median']:,.0f} max={baseline['pv_max']:,} | "
              f"PV/UV median={baseline['ratio_median']:.2f} max={baseline['ratio_max']:.2f}")
        print(f"  limits: PV>{result['pv_limit']:,.0f} or PV/UV>{result['ratio_limit']}")
        for reason in result["reasons"]:
            print(f"  ALERT: {reason}")
        if result["status"] == "ANOMALY":
            print("  -> investigate top IPs in /var/log/apache2/access.log "
                  "(POST /api/track/visit)")

    return 1 if result["status"] == "ANOMALY" else 0


if __name__ == "__main__":
    sys.exit(main())
