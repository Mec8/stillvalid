"""Live SSL certificate + domain registration expiry checks (stdlib only)."""
from __future__ import annotations

import base64
import ipaddress
import os
import urllib.parse
import json
import re
import socket
import ssl
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HOST_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+$"
)


def normalize_domain(raw: str) -> str:
    """Accept 'https://www.Example.com/path' or 'example.com:443' -> hostname."""
    value = (raw or "").strip().lower()
    value = re.sub(r"^[a-z][a-z0-9+.-]*://", "", value)
    value = value.split("/")[0].split("?")[0].split("#")[0]
    value = value.split("@")[-1]
    if ":" in value:
        value = value.split(":")[0]
    value = value.strip().strip(".")
    try:
        value = value.encode("idna").decode("ascii")
    except (UnicodeError, UnicodeDecodeError):
        raise ValueError("That does not look like a valid domain name.")
    if not HOST_RE.match(value):
        raise ValueError("Enter a domain like example.com (no spaces, no path).")
    if value == "localhost" or value.endswith(".localhost") or value.endswith(".local"):
        raise ValueError("Only public websites can be checked.")
    try:
        ipaddress.ip_address(value)
        raise ValueError("Enter a domain name, not an IP address.")
    except ValueError as exc:
        if "IP address" in str(exc):
            raise
    return value


def _proxy_url() -> str | None:
    return os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")


def _open_tcp(hostname: str, timeout: float) -> socket.socket:
    """TCP to hostname:443, via HTTP CONNECT proxy when HTTPS_PROXY is set."""
    proxy = _proxy_url()
    if not proxy:
        ips = _public_ips(hostname)
        last_err = None
        for ip in ips[:3]:
            try:
                return socket.create_connection((ip, 443), timeout=timeout)
            except OSError as exc:
                last_err = exc
        raise OSError(f"connect failed: {last_err}")
    parsed = urllib.parse.urlparse(proxy)
    sock = socket.create_connection(
        (parsed.hostname, parsed.port or 3128), timeout=timeout
    )
    lines = [
        f"CONNECT {hostname}:443 HTTP/1.1",
        f"Host: {hostname}:443",
        "Proxy-Connection: Keep-Alive",
    ]
    if parsed.username:
        creds = f"{urllib.parse.unquote(parsed.username)}:{urllib.parse.unquote(parsed.password or '')}"
        lines.append("Proxy-Authorization: Basic " + base64.b64encode(creds.encode()).decode())
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
    response = b""
    while b"\r\n\r\n" not in response and len(response) < 16384:
        chunk = sock.recv(4096)
        if not chunk:
            break
        response += chunk
    status_line = response.split(b"\r\n", 1)[0].decode("latin-1", "replace")
    if " 200 " not in f" {status_line} ":
        sock.close()
        raise OSError(f"proxy CONNECT failed: {status_line}")
    return sock


def _public_ips(hostname: str) -> list[str]:
    """Resolve and refuse non-public addresses (SSRF guard)."""
    try:
        infos = socket.getaddrinfo(hostname, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError(f"Could not resolve {hostname}. Check the spelling.")
    ips: list[str] = []
    for info in infos:
        ip = info[4][0]
        addr = ipaddress.ip_address(ip)
        # Some sandboxes/proxies use fake-IP DNS (198.18.0.0/15). Only allow
        # that range when explicitly opted in for local testing; production
        # must keep the strict public-only rule.
        fake_ip_ok = (
            os.environ.get("ALLOW_FAKE_IP_DNS") == "1"
            and addr in ipaddress.ip_network("198.18.0.0/15")
        )
        if not addr.is_global and not fake_ip_ok:
            raise ValueError("Only public websites can be checked.")
        if ip not in ips:
            ips.append(ip)
    if not ips:
        raise ValueError(f"Could not resolve {hostname}.")
    return ips


def _flatten_name(rdns) -> dict:
    out = {}
    for rdn in rdns or ():
        for key, val in rdn:
            out[key] = val
    return out


def _parse_cert_time(value: str) -> datetime:
    # e.g. 'Jan 20 12:00:00 2027 GMT'
    return datetime.strptime(value, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)


def _decode_der(der: bytes) -> dict:
    pem = (
        "-----BEGIN CERTIFICATE-----\n"
        + "\n".join(
            base64.encodebytes(der).decode().splitlines()[i : i + 1][0]
            for i in range(len(base64.encodebytes(der).decode().splitlines()))
        )
        + "\n-----END CERTIFICATE-----\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as fh:
        fh.write(pem)
        path = fh.name
    try:
        return ssl._ssl._test_decode_cert(path)  # stdlib helper, stable for years
    finally:
        Path(path).unlink(missing_ok=True)


def check_ssl(hostname: str, timeout: float = 8.0) -> dict:
    """Connect like a browser (SNI), read the served cert, also verify trust."""
    last_err: Exception | None = None
    der = None
    tls_version = cipher = None
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # read even expired/self-signed certs
        with _open_tcp(hostname, timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as tls:
                der = tls.getpeercert(binary_form=True)
                tls_version = tls.version()
                cipher = tls.cipher()[0] if tls.cipher() else None
    except (OSError, ssl.SSLError) as exc:
        last_err = exc
    if not der:
        raise ValueError(
            f"Could not open an HTTPS connection to {hostname}:443 "
            f"({last_err}). The site may be HTTP-only or blocking checks."
        )

    cert = _decode_der(der)
    not_before = _parse_cert_time(cert["notBefore"])
    not_after = _parse_cert_time(cert["notAfter"])
    now = datetime.now(timezone.utc)
    days_remaining = (not_after - now).days

    # Second, fully verified handshake: is the chain actually trusted?
    trusted, trust_error = False, None
    try:
        vctx = ssl.create_default_context()
        with _open_tcp(hostname, timeout) as sock:
            with vctx.wrap_socket(sock, server_hostname=hostname):
                trusted = True
    except (OSError, ssl.SSLError) as exc:
        trust_error = str(exc)

    issuer = _flatten_name(cert.get("issuer"))
    subject = _flatten_name(cert.get("subject"))
    sans = [v for k, v in cert.get("subjectAltName", ()) if k == "DNS"]
    hostname_covered = _hostname_covered(hostname, sans, subject.get("commonName"))

    if days_remaining < 0:
        status = "expired"
    elif not trusted or not hostname_covered:
        status = "invalid"
    elif days_remaining <= 14:
        status = "critical"
    elif days_remaining <= 30:
        status = "warning"
    else:
        status = "ok"

    return {
        "hostname": hostname,
        "status": status,
        "valid": bool(trusted and hostname_covered and days_remaining >= 0),
        "trusted": trusted,
        "trust_error": trust_error,
        "hostname_covered": hostname_covered,
        "issuer": issuer.get("organizationName") or issuer.get("commonName") or "Unknown",
        "issuer_common_name": issuer.get("commonName"),
        "subject_common_name": subject.get("commonName"),
        "subject_alt_names": sans[:20],
        "valid_from": not_before.isoformat(),
        "expires_at": not_after.isoformat(),
        "days_remaining": days_remaining,
        "serial_number": cert.get("serialNumber"),
        "tls_version": tls_version,
        "cipher": cipher,
    }


def _hostname_covered(hostname: str, sans: list[str], common_name) -> bool:
    names = sans or ([common_name] if common_name else [])
    for name in names:
        name = name.lower()
        if name == hostname:
            return True
        if name.startswith("*.") and hostname.count(".") == name.count("."):
            if hostname.split(".", 1)[1] == name[2:]:
                return True
    return False


def check_domain_registration(hostname: str, timeout: float = 8.0) -> dict | None:
    """RDAP lookup; walks up labels so www.example.com finds example.com."""
    labels = hostname.split(".")
    candidates = [".".join(labels[i:]) for i in range(len(labels) - 1)]
    for candidate in candidates:
        data = _rdap(candidate, timeout)
        if data:
            expires = None
            for event in data.get("events", []):
                if event.get("eventAction") == "expiration":
                    expires = event.get("eventDate")
                    break
            registrar = None
            for entity in data.get("entities", []):
                if "registrar" in (entity.get("roles") or []):
                    for item in (entity.get("vcardArray") or [None, []])[1]:
                        if item and item[0] == "fn":
                            registrar = item[3]
            days = None
            if expires:
                try:
                    exp_dt = datetime.fromisoformat(expires.replace("Z", "+00:00"))
                    days = (exp_dt - datetime.now(timezone.utc)).days
                except ValueError:
                    pass
            return {
                "domain": candidate,
                "registrar": registrar,
                "expires_at": expires,
                "days_remaining": days,
                "statuses": data.get("status") or [],
            }
    return None


def _rdap(domain: str, timeout: float) -> dict | None:
    req = urllib.request.Request(
        f"https://rdap.org/domain/{domain}",
        headers={"Accept": "application/rdap+json", "User-Agent": "StillValid/0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def check_all(raw_domain: str) -> dict:
    hostname = normalize_domain(raw_domain)
    ssl_result = check_ssl(hostname)
    try:
        domain_result = check_domain_registration(hostname)
    except Exception:
        domain_result = None
    return {
        "hostname": hostname,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "ssl": ssl_result,
        "domain": domain_result,
    }
