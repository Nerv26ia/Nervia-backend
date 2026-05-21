import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.modules.meta.service import verify_x_hub_signature_256


def _sign_body(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_verify_x_hub_signature_256_ok():
    body = b'{"object":"test"}'
    secret = "myappsecret"
    header = _sign_body(body, secret)
    assert verify_x_hub_signature_256(body, header, secret) is True


def test_verify_x_hub_signature_256_bad_secret():
    body = b'{"object":"test"}'
    header = _sign_body(body, "good")
    assert verify_x_hub_signature_256(body, header, "wrong") is False


@pytest.fixture
def meta_client(monkeypatch):
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "verify-me")
    monkeypatch.setattr(settings, "META_WEBHOOK_APP_SECRET", "app-secret-test")
    monkeypatch.setattr(settings, "INSTAGRAM_CLIENT_SECRET", "")
    with TestClient(app) as client:
        yield client


def test_meta_webhook_get_no_query_params_returns_info_json(meta_client):
    """Browser/curl without hub.* params should not return 'Invalid hub.mode'."""
    r = meta_client.get("/api/meta/webhooks")
    assert r.status_code == 200
    data = r.json()
    assert data.get("ok") is True
    assert data.get("meta_webhook_verify_token_configured") is True


def test_meta_webhook_get_verify_success(meta_client):
    r = meta_client.get(
        "/api/meta/webhooks",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "999888",
        },
    )
    assert r.status_code == 200
    assert r.text == "999888"


def test_meta_webhook_subscribe_case_insensitive(meta_client):
    r = meta_client.get(
        "/api/meta/webhooks",
        params={
            "hub.mode": "Subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "1",
        },
    )
    assert r.status_code == 200
    assert r.text == "1"


def test_meta_webhook_accepts_underscore_query_aliases(meta_client):
    """Meta sometimes duplicates params as hub_mode / hub_verify_token / hub_challenge."""
    r = meta_client.get(
        "/api/meta/webhooks?hub_mode=subscribe&hub_verify_token=verify-me&hub_challenge=42"
    )
    assert r.status_code == 200
    assert r.text == "42"


def test_meta_webhook_get_verify_trailing_slash_ok(meta_client):
    r = meta_client.get(
        "/api/meta/webhooks/",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-me",
            "hub.challenge": "abc",
        },
    )
    assert r.status_code == 200
    assert r.text == "abc"


def test_meta_webhook_get_wrong_token(meta_client):
    r = meta_client.get(
        "/api/meta/webhooks",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "x",
        },
    )
    assert r.status_code == 403


def test_meta_webhook_post_ok(meta_client):
    payload = {"object": "instagram", "entry": []}
    body = json.dumps(payload).encode("utf-8")
    sig = _sign_body(body, "app-secret-test")
    r = meta_client.post(
        "/api/meta/webhooks",
        content=body,
        headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"},
    )
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_meta_webhook_post_bad_signature(meta_client):
    body = b'{"object":"instagram"}'
    r = meta_client.post(
        "/api/meta/webhooks",
        content=body,
        headers={
            "X-Hub-Signature-256": "sha256=deadbeef",
            "Content-Type": "application/json",
        },
    )
    assert r.status_code == 403
