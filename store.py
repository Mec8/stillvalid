"""SQLite storage for users, monitored domains and sent alerts."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.environ.get("DATABASE_PATH", Path(__file__).parent / "stillvalid.db"))

PLAN_LIMITS = {"free": 1, "pro": 25}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                plan TEXT NOT NULL DEFAULT 'free',      -- 'free' | 'pro'
                license_key TEXT,                        -- Gumroad license, once activated
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                hostname TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_checked_at TEXT,
                last_ssl_expires_at TEXT,
                last_domain_expires_at TEXT,
                last_status TEXT,
                UNIQUE(user_id, hostname)
            );
            CREATE TABLE IF NOT EXISTS alerts_sent (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                monitor_id INTEGER NOT NULL REFERENCES monitors(id),
                kind TEXT NOT NULL,          -- 'ssl' | 'domain'
                threshold_days INTEGER NOT NULL,
                expires_at TEXT NOT NULL,    -- dedupe per expiry date (renewal resets)
                sent_at TEXT NOT NULL,
                UNIQUE(monitor_id, kind, threshold_days, expires_at)
            );
            """
        )


def get_or_create_user(email: str) -> sqlite3.Row:
    init_db()
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users(email, created_at) VALUES (?, ?)",
            (email, _now()),
        )
        return conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()


def add_monitor(email: str, hostname: str) -> dict:
    """Returns dict with 'ok' or 'error'/'upgrade_required'."""
    user = get_or_create_user(email)
    limit = PLAN_LIMITS.get(user["plan"], 1)
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM monitors WHERE user_id = ? AND hostname = ?",
            (user["id"], hostname),
        ).fetchone()
        if existing:
            return {"ok": True, "already_monitoring": True, "plan": user["plan"],
                    "hostname": hostname}
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM monitors WHERE user_id = ?", (user["id"],)
        ).fetchone()["c"]
        if count >= limit:
            return {
                "ok": False,
                "upgrade_required": True,
                "plan": user["plan"],
                "limit": limit,
                "error": (
                    f"Your {user['plan']} plan monitors {limit} domain"
                    f"{'s' if limit != 1 else ''}. Upgrade to Pro to watch up to 25."
                ),
            }
        conn.execute(
            "INSERT INTO monitors(user_id, hostname, created_at) VALUES (?, ?, ?)",
            (user["id"], hostname, _now()),
        )
    return {"ok": True, "already_monitoring": False, "plan": user["plan"],
            "hostname": hostname}


def set_plan(email: str, plan: str, license_key: str | None = None) -> None:
    user = get_or_create_user(email)
    with connect() as conn:
        conn.execute(
            "UPDATE users SET plan = ?, license_key = COALESCE(?, license_key) WHERE id = ?",
            (plan, license_key, user["id"]),
        )


def all_monitors() -> list[sqlite3.Row]:
    init_db()
    with connect() as conn:
        return conn.execute(
            """SELECT m.*, u.email, u.plan FROM monitors m
               JOIN users u ON u.id = m.user_id ORDER BY m.id"""
        ).fetchall()


def record_check(monitor_id: int, ssl_expires: str | None,
                 domain_expires: str | None, status: str) -> None:
    with connect() as conn:
        conn.execute(
            """UPDATE monitors SET last_checked_at = ?, last_ssl_expires_at = ?,
               last_domain_expires_at = ?, last_status = ? WHERE id = ?""",
            (_now(), ssl_expires, domain_expires, status, monitor_id),
        )


def alert_already_sent(monitor_id: int, kind: str, threshold: int, expires_at: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            """SELECT 1 FROM alerts_sent WHERE monitor_id = ? AND kind = ?
               AND threshold_days = ? AND expires_at = ?""",
            (monitor_id, kind, threshold, expires_at),
        ).fetchone()
        return row is not None


def record_alert(monitor_id: int, kind: str, threshold: int, expires_at: str) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO alerts_sent
               (monitor_id, kind, threshold_days, expires_at, sent_at)
               VALUES (?, ?, ?, ?, ?)""",
            (monitor_id, kind, threshold, expires_at, _now()),
        )
