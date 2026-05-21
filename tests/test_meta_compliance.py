import base64
import hashlib
import hmac
import json

import pytest

from app.modules.oauth.meta_compliance import parse_signed_request


def _make_signed_request(app_secret: str, payload_obj: dict) -> str:
    payload_json = json.dumps(payload_obj, separators=(",", ":"))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(
        app_secret.encode("utf-8"),
        msg=payload_b64.encode("ascii"),
        digestmod=hashlib.sha256,
    ).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{sig_b64}.{payload_b64}"


def test_parse_signed_request_roundtrip():
    secret = "test_app_secret_32_chars_min__"
    payload = {"user_id": "17841400000000000", "algorithm": "HMAC-SHA256"}
    sr = _make_signed_request(secret, payload)
    out = parse_signed_request(sr, secret)
    assert out["user_id"] == "17841400000000000"


def test_parse_signed_request_bad_sig():
    secret = "test_app_secret_32_chars_min__"
    sr = _make_signed_request(secret, {"user_id": "1"})
    with pytest.raises(ValueError):
        parse_signed_request(sr, "wrong_secret")
