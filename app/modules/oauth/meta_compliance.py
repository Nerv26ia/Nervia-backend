"""
Meta / Facebook Login compliance: signed_request parsing for deauthorize & data deletion.

See: https://developers.facebook.com/docs/facebook-login/security#signed-request
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def parse_signed_request(signed_request: str, app_secret: str) -> dict[str, Any]:
    """
    Validate and decode Meta's signed_request (HMAC-SHA256 over the payload segment).
    """
    if not signed_request or not app_secret:
        raise ValueError("missing signed_request or app_secret")
    try:
        encoded_sig, payload = signed_request.split(".", 1)
    except ValueError as e:
        raise ValueError("invalid signed_request format") from e

    def b64pad(s: str) -> bytes:
        pad = "=" * (-len(s) % 4)
        return base64.urlsafe_b64decode(s + pad)

    sig = b64pad(encoded_sig)
    expected = hmac.new(
        app_secret.encode("utf-8"),
        msg=payload.encode("ascii"),
        digestmod=hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("invalid signed_request signature")

    data = json.loads(b64pad(payload))
    return data
