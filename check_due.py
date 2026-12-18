#!/usr/bin/env python3
"""Daily monitor sweep: check every monitored domain, email expiry alerts.

Run once a day (cron / Render Cron Job / GitHub Actions schedule):
    python3 check_due.py
Alerts fire at 30 / 14 / 7 / 1 days before SSL or domain expiry, once per
threshold per expiry date (a renewal changes the date and resets alerts).
"""
from __future__ import annotations

import sys

import checker
import mailer
import store

THRESHOLDS = (30, 14, 7, 1)


def due_threshold(days_remaining: int | None) -> int | None:
    """Smallest threshold the countdown has crossed, or None."""
    if days_remaining is None:
        return None
    crossed = [t for t in THRESHOLDS if days_remaining <= t]
    return min(crossed) if crossed else None


def run_summary() -> dict:
    """Run the sweep and return counts (used by POST /api/cron/check)."""
    store.init_db()
    monitors = store.all_monitors()
    print(f"Checking {len(monitors)} monitored domain(s)...")
    failures = 0
    alerts_sent = 0
    for mon in monitors:
        hostname, email = mon["hostname"], mon["email"]
        try:
            result = checker.check_all(hostname)
        except ValueError as exc:
            failures += 1
            print(f"  ! {hostname}: {exc}")
            store.record_check(mon["id"], None, None, "check_failed")
            continue

        ssl_info, dom_info = result["ssl"], result["domain"] or {}
        store.record_check(
            mon["id"], ssl_info["expires_at"], dom_info.get("expires_at"), ssl_info["status"]
        )
        print(
            f"  {hostname}: SSL {ssl_info['days_remaining']}d left ({ssl_info['status']}), "
            f"domain {dom_info.get('days_remaining')}d left"
        )
        for kind, info in (("ssl", ssl_info), ("domain", dom_info)):
            threshold = due_threshold(info.get("days_remaining"))
            expires_at = info.get("expires_at")
            if threshold is None or not expires_at:
                continue
            if store.alert_already_sent(mon["id"], kind, threshold, expires_at):
                continue
            how = mailer.send_expiry_alert(
                email, hostname, kind, info["days_remaining"], expires_at
            )
            store.record_alert(mon["id"], kind, threshold, expires_at)
            alerts_sent += 1
            print(f"    -> {kind} alert ({threshold}d threshold) {how} to {email}")
    print("Done.")
    return {"checked": len(monitors), "failures": failures,
            "alerts_sent": alerts_sent}


def run() -> int:
    summary = run_summary()
    if summary["checked"] and summary["failures"] == summary["checked"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
