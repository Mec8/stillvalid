"""Alert emails via Resend HTTP API (preferred) or SMTP fallback.

Env: RESEND_API_KEY (or SMTP_PASS when SMTP_HOST is smtp.resend.com),
     SMTP_FROM, SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_TLS
Note: Render free tier blocks outbound SMTP ports, so the HTTP API path
is required there.
"""
from __future__ import annotations

import json
import os
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage


def _resend_key() -> str | None:
    key = os.environ.get("RESEND_API_KEY")
    if key:
        return key
    if os.environ.get("SMTP_HOST") == "smtp.resend.com":
        return os.environ.get("SMTP_PASS")
    return None


def send_email(to: str, subject: str, body: str) -> str:
    """Returns 'sent' or 'logged'."""
    sender = os.environ.get("SMTP_FROM", "StillValid <alerts@tavv.top>")
    key = _resend_key()
    if key:
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(
                {"from": sender, "to": [to], "subject": subject, "text": body}
            ).encode(),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "User-Agent": "StillValid/1.0 (+https://stillvalid.tavv.top)",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                resp.read()
        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"Resend API {exc.code}: {exc.read().decode(errors='replace')[:300]}"
            ) from exc
        return "sent"

    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"[email:log-only] To: {to}\nSubject: {subject}\n{body}\n---")
        return "logged"

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

    port = int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=20) as smtp:
        if os.environ.get("SMTP_TLS", "1") == "1":
            smtp.starttls()
        user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
        if user and password:
            smtp.login(user, password)
        smtp.send_message(msg)
    return "sent"


def send_welcome(email: str, hostname: str, ssl_expires: str | None,
                 domain_expires: str | None) -> str:
    subject = f"[StillValid] Now monitoring {hostname}"
    lines = [
        "Hi,",
        "",
        f"You're all set — StillValid is now monitoring {hostname}.",
        "",
    ]
    if ssl_expires:
        lines.append(f"SSL certificate expires: {ssl_expires}")
    if domain_expires:
        lines.append(f"Domain registration expires: {domain_expires}")
    lines += [
        "",
        "We'll email you 30, 14, 7 and 1 day before either one expires,",
        "so you can renew before visitors see security warnings.",
        "",
        "— StillValid",
        "You get this email because you asked us to monitor this domain.",
    ]
    return send_email(email, subject, "\n".join(lines) + "\n")


def send_expiry_alert(email: str, hostname: str, kind: str,
                      days_remaining: int, expires_at: str) -> str:
    label = "SSL certificate" if kind == "ssl" else "domain registration"
    when = "has expired" if days_remaining < 0 else f"expires in {days_remaining} day(s)"
    subject = f"[StillValid] {hostname}: {label} {when}"
    body = (
        f"Hi,\n\n"
        f"The {label} for {hostname} {when} (expiry: {expires_at}).\n\n"
        + (
            "Renew it before visitors start seeing browser security warnings.\n"
            if kind == "ssl"
            else "Renew it with your registrar before the domain, website and email go down.\n"
        )
        + "\n— StillValid\n"
        + "You get these alerts because you asked us to monitor this domain.\n"
    )
    return send_email(email, subject, body)
