"""Alert emails via Resend HTTP API (preferred) or SMTP fallback.

Env: RESEND_API_KEY (or SMTP_PASS when SMTP_HOST is smtp.resend.com),
     SMTP_FROM, SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_TLS
Note: Render free tier blocks outbound SMTP ports, so the HTTP API path
is required there.
"""
from __future__ import annotations

import html as html_lib
import json
import os
import smtplib
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage

SITE = "https://stillvalid.tavv.top"


def _resend_key() -> str | None:
    key = os.environ.get("RESEND_API_KEY")
    if key:
        return key
    if os.environ.get("SMTP_HOST") == "smtp.resend.com":
        return os.environ.get("SMTP_PASS")
    return None


def send_email(to: str, subject: str, body: str, html: str | None = None) -> str:
    """Returns 'sent' or 'logged'."""
    sender = os.environ.get("SMTP_FROM", "StillValid <alerts@tavv.top>")
    key = _resend_key()
    if key:
        payload = {"from": sender, "to": [to], "subject": subject, "text": body}
        if html:
            payload["html"] = html
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(payload).encode(),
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
    if html:
        msg.add_alternative(html, subtype="html")

    port = int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=20) as smtp:
        if os.environ.get("SMTP_TLS", "1") == "1":
            smtp.starttls()
        user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
        if user and password:
            smtp.login(user, password)
        smtp.send_message(msg)
    return "sent"


def _fmt_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y")
    except ValueError:
        return value


def _days_left(value: str | None) -> int | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (dt - datetime.now(dt.tzinfo)).days
    except ValueError:
        return None


def _badge(days: int | None) -> tuple[str, str, str]:
    """(label, bg, fg) for a days-remaining pill."""
    if days is None:
        return "Unknown", "#f1f5f9", "#64748b"
    if days < 0:
        return "Expired", "#fee2e2", "#991b1b"
    if days <= 14:
        return f"{days} days left", "#fef3c7", "#92400e"
    return f"{days} days left", "#dcfce7", "#166534"


def _row(label: str, date: str | None) -> str:
    days = _days_left(date)
    text, bg, fg = _badge(days)
    return f"""
      <tr>
        <td style="padding:14px 16px;border-bottom:1px solid #e2e8f0;">
          <div style="font-size:13px;color:#64748b;">{html_lib.escape(label)}</div>
          <div style="font-size:16px;font-weight:600;color:#0f172a;margin-top:2px;white-space:nowrap;">{_fmt_date(date) or "—"}</div>
        </td>
        <td style="padding:14px 16px;border-bottom:1px solid #e2e8f0;text-align:right;vertical-align:middle;">
          <span style="display:inline-block;padding:4px 10px;border-radius:999px;background:{bg};color:{fg};font-size:12px;font-weight:600;white-space:nowrap;">{text}</span>
        </td>
      </tr>"""


def _layout(heading: str, intro: str, rows_html: str, note: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="format-detection" content="telephone=no,date=no,address=no,email=no"><meta name="x-apple-disable-message-reformatting"></head>
<body style="margin:0;padding:0;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f8fafc;padding:16px 8px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">
        <tr><td style="padding:20px 20px 0;">
          <div style="font-size:18px;font-weight:700;color:#0f172a;">&#9989; StillValid</div>
        </td></tr>
        <tr><td style="padding:14px 20px 0;">
          <h1 style="margin:0;font-size:20px;line-height:1.3;color:#0f172a;">{heading}</h1>
          <p style="margin:10px 0 0;font-size:15px;line-height:1.6;color:#475569;">{intro}</p>
        </td></tr>
        <tr><td style="padding:18px 20px 4px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e2e8f0;border-radius:12px;border-collapse:separate;overflow:hidden;">
            {rows_html}
          </table>
        </td></tr>
        <tr><td style="padding:14px 20px 0;">
          <p style="margin:0;font-size:14px;line-height:1.6;color:#475569;">{note}</p>
        </td></tr>
        <tr><td style="padding:18px 20px 24px;">
          <a href="{SITE}" style="display:inline-block;padding:11px 20px;border-radius:10px;background:#0f172a;color:#ffffff;font-size:14px;font-weight:600;text-decoration:none;">Check another domain</a>
        </td></tr>
        <tr><td style="padding:14px 20px;border-top:1px solid #e2e8f0;background:#f8fafc;">
          <p style="margin:0;font-size:12px;line-height:1.6;color:#94a3b8;">
            You get this email because you asked StillValid to monitor this domain.<br>
            <a href="{SITE}" style="color:#64748b;">stillvalid.tavv.top</a>
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""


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
        lines.append(f"SSL certificate expires: {_fmt_date(ssl_expires)}")
    if domain_expires:
        lines.append(f"Domain registration expires: {_fmt_date(domain_expires)}")
    lines += [
        "",
        "We'll email you 30, 14, 7 and 1 day before either one expires,",
        "so you can renew before visitors see security warnings.",
        "",
        "— StillValid",
        "You get this email because you asked us to monitor this domain.",
    ]
    rows = ""
    if ssl_expires:
        rows += _row("SSL certificate", ssl_expires)
    if domain_expires:
        rows += _row("Domain registration", domain_expires)
    html = _layout(
        f'Now monitoring <a href="https://{html_lib.escape(hostname)}" style="color:#0f172a;text-decoration:none;">{html_lib.escape(hostname)}</a>',
        "You're all set. Here's where things stand today — we'll warn you "
        "30, 14, 7 and 1 day before either expiry.",
        rows,
        "No action needed right now. Just keep an eye out for our alerts "
        "as the dates get closer.",
    )
    return send_email(email, subject, "\n".join(lines) + "\n", html=html)


def send_expiry_alert(email: str, hostname: str, kind: str,
                      days_remaining: int, expires_at: str) -> str:
    label = "SSL certificate" if kind == "ssl" else "domain registration"
    when = "has expired" if days_remaining < 0 else f"expires in {days_remaining} day(s)"
    subject = f"[StillValid] {hostname}: {label} {when}"
    advice = (
        "Renew it before visitors start seeing browser security warnings."
        if kind == "ssl"
        else "Renew it with your registrar before the domain, website and email go down."
    )
    body = (
        f"Hi,\n\n"
        f"The {label} for {hostname} {when} (expiry: {_fmt_date(expires_at)}).\n\n"
        + advice
        + "\n\n— StillValid\n"
        + "You get these alerts because you asked us to monitor this domain.\n"
    )
    urgent = days_remaining <= 7
    html = _layout(
        f"{'⚠️' if urgent else '⏰'} {html_lib.escape(hostname)} {when}",
        f"The {label} for <strong>{html_lib.escape(hostname)}</strong> {when}.",
        _row(label.capitalize(), expires_at),
        advice,
    )
    return send_email(email, subject, body, html=html)
