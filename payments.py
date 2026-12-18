"""Gumroad license verification (integration point, not yet wired to a product).

Once the Gumroad product exists:
  1. Create a membership product with license keys enabled.
  2. Set GUMROAD_PRODUCT_ID (or product permalink for older products).
  3. The /api/activate endpoint calls verify_gumroad_license() and, on success,
     upgrades the user to the 'pro' plan in store.py.
Docs: https://gumroad.com/help/article/76-license-keys
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request


def verify_gumroad_license(license_key: str) -> dict:
    """Verify a license key against Gumroad. Returns {ok, ...}."""
    product_id = os.environ.get("GUMROAD_PRODUCT_ID")
    if not product_id:
        return {"ok": False, "error": "Payments are not live yet. Join the free plan for now."}
    payload = urllib.parse.urlencode(
        {
            "product_id": product_id,
            "license_key": license_key.strip(),
            "increment_uses_count": "false",
        }
    ).encode()
    req = urllib.request.Request(
        "https://api.gumroad.com/v2/licenses/verify",
        data=payload,
        headers={"User-Agent": "StillValid/0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:  # network / HTTP error from Gumroad
        return {"ok": False, "error": f"Could not verify with Gumroad: {exc}"}
    if not data.get("success"):
        return {"ok": False, "error": "That license key was not recognized."}
    purchase = data.get("purchase") or {}
    if purchase.get("refunded") or purchase.get("chargebacked"):
        return {"ok": False, "error": "That purchase was refunded or charged back."}
    # Membership cancelled/ended -> subscription_ended_at / cancelled_at present.
    if purchase.get("subscription_ended_at") or purchase.get("cancelled_at"):
        return {"ok": False, "error": "That subscription is no longer active."}
    return {"ok": True, "email": purchase.get("email")}
