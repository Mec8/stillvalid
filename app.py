#!/usr/bin/env python3
"""StillValid — SSL & domain expiry monitoring. Stdlib-only web app.

Run:  python3 app.py            (http://127.0.0.1:8000)
Env:  PORT, HOST, DATABASE_PATH, GUMROAD_PRODUCT_ID, SMTP_* (see mailer.py)
"""
from __future__ import annotations

import hmac
import json
import os
import re
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import check_due
import checker
import mailer
import payments
import store

STATIC = Path(__file__).parent / "static"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Tiny per-IP rate limit for the public checker (20 checks / 10 min).
_hits: dict[str, list[float]] = defaultdict(list)
_hits_lock = threading.Lock()


def rate_limited(ip: str, limit: int = 20, window: int = 600,
                 bucket: str = "check") -> bool:
    key = f"{bucket}:{ip}"
    now = time.time()
    with _hits_lock:
        _hits[key] = [t for t in _hits[key] if now - t < window]
        if len(_hits[key]) >= limit:
            return True
        _hits[key].append(now)
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "StillValid/0.1"

    def log_message(self, fmt, *args):  # quieter logs
        print(f"{self.address_string()} {fmt % args}")

    # -- helpers ---------------------------------------------------------
    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 64_000:
            raise ValueError("Request too large.")
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode() or "{}")

    def _serve_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._json(404, {"error": "Not found"})
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        self.wfile.write(body)

    # -- routes ----------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html", "/pricing"):
            self._serve_file(STATIC / "index.html", "text/html; charset=utf-8")
        elif parsed.path in ("/ssl-checker", "/ssl-checker.html"):
            self._serve_file(STATIC / "ssl-checker.html", "text/html; charset=utf-8")
        elif parsed.path in ("/domain-expiry-checker", "/domain-expiry-checker.html"):
            self._serve_file(STATIC / "domain-expiry-checker.html", "text/html; charset=utf-8")
        elif parsed.path in ("/ssl-expiry-alert", "/ssl-expiry-alert.html"):
            self._serve_file(STATIC / "ssl-expiry-alert.html", "text/html; charset=utf-8")
        elif parsed.path in ("/privacy", "/privacy.html"):
            self._serve_file(STATIC / "privacy.html", "text/html; charset=utf-8")
        elif parsed.path in ("/terms", "/terms.html"):
            self._serve_file(STATIC / "terms.html", "text/html; charset=utf-8")
        elif parsed.path == "/robots.txt":
            self._serve_file(STATIC / "robots.txt", "text/plain")
        elif parsed.path == "/sitemap.xml":
            self._serve_file(STATIC / "sitemap.xml", "application/xml")
        elif parsed.path == "/health":
            self._json(200, {"ok": True})
        elif parsed.path == "/api/check":
            self._handle_check(parse_qs(parsed.query).get("domain", [""])[0])
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            data = self._body_json()
        except (ValueError, json.JSONDecodeError):
            self._json(400, {"error": "Invalid JSON body."})
            return
        if parsed.path == "/api/check":
            self._handle_check(str(data.get("domain", "")))
        elif parsed.path == "/api/monitor":
            self._handle_monitor(data)
        elif parsed.path == "/api/activate":
            self._handle_activate(data)
        elif parsed.path == "/api/cron/check":
            self._handle_cron()
        else:
            self._json(404, {"error": "Not found"})

    def _handle_check(self, domain: str):
        if rate_limited(self.client_address[0]):
            self._json(429, {"error": "Too many checks. Please wait a few minutes."})
            return
        try:
            self._json(200, checker.check_all(domain))
        except ValueError as exc:
            self._json(400, {"error": str(exc)})

    def _handle_monitor(self, data: dict):
        if rate_limited(self.client_address[0], limit=5, window=3600,
                        bucket="monitor"):
            self._json(429, {"error": "Too many signups from this connection. "
                                      "Please try again in an hour."})
            return
        email = str(data.get("email", "")).strip().lower()
        if not EMAIL_RE.match(email):
            self._json(400, {"error": "Enter a valid email address for alerts."})
            return
        try:
            hostname = checker.normalize_domain(str(data.get("domain", "")))
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        result = store.add_monitor(email, hostname)
        if not result["ok"]:
            self._json(402, result)
            return
        # First check right away so the user sees current status.
        first = None
        try:
            first = checker.check_all(hostname)
            store.record_check(
                _monitor_id(email, hostname),
                first["ssl"]["expires_at"],
                (first["domain"] or {}).get("expires_at"),
                first["ssl"]["status"],
            )
        except ValueError:
            pass
        email_status = "skipped"
        if not result.get("already_monitoring"):
            try:
                email_status = mailer.send_welcome(
                    email, hostname,
                    (first or {}).get("ssl", {}).get("expires_at"),
                    ((first or {}).get("domain") or {}).get("expires_at"),
                )
            except Exception as exc:  # never fail signup over email
                email_status = f"error: {exc}"
                print(f"[email:error] welcome to {email}: {exc}", flush=True)
        self._json(200, {**result, "check": first, "email_status": email_status,
                         "message": f"We'll email {email} 30, 14, 7 and 1 day before "
                                    f"{hostname} expires."})

    def _handle_cron(self):
        secret = os.environ.get("CRON_SECRET", "")
        given = self.headers.get("X-Cron-Secret", "")
        if not secret:
            self._json(503, {"error": "CRON_SECRET is not configured."})
            return
        if not hmac.compare_digest(given, secret):
            self._json(401, {"error": "Invalid cron secret."})
            return
        summary = check_due.run_summary()
        self._json(200, {"ok": True, **summary})

    def _handle_activate(self, data: dict):
        email = str(data.get("email", "")).strip().lower()
        key = str(data.get("license_key", "")).strip()
        if not EMAIL_RE.match(email) or not key:
            self._json(400, {"error": "Email and license key are required."})
            return
        verdict = payments.verify_gumroad_license(key)
        if not verdict["ok"]:
            self._json(400, verdict)
            return
        store.set_plan(email, "pro", license_key=key)
        self._json(200, {"ok": True, "plan": "pro",
                         "message": "Pro activated. You can now monitor up to 25 domains."})


def _monitor_id(email: str, hostname: str) -> int:
    user = store.get_or_create_user(email)
    with store.connect() as conn:
        row = conn.execute(
            "SELECT id FROM monitors WHERE user_id = ? AND hostname = ?",
            (user["id"], hostname),
        ).fetchone()
        return row["id"]


def main():
    store.init_db()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"StillValid running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
