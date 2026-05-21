"""OAuth Instagram redirect URI helpers."""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


def test_instagram_callback_debug_shows_url(monkeypatch):
    monkeypatch.setattr(settings, "INSTAGRAM_OAUTH_REDIRECT_URI", "https://app.example.com/api/oauth/instagram/callback")
    with TestClient(app) as client:
        r = client.get("/api/oauth/instagram/callback/debug")
    assert r.status_code == 200
    assert r.json()["callback_url"] == "https://app.example.com/api/oauth/instagram/callback"


def test_instagram_callback_debug_derives_from_app_public_url(monkeypatch):
    monkeypatch.setattr(settings, "INSTAGRAM_OAUTH_REDIRECT_URI", "")
    monkeypatch.setattr(settings, "APP_PUBLIC_API_URL", "https://app.example.com")
    with TestClient(app) as client:
        r = client.get("/api/oauth/instagram/callback/debug")
    assert r.status_code == 200
    assert r.json()["callback_url"] == "https://app.example.com/api/oauth/instagram/callback"


def test_authorization_url_requires_config(monkeypatch):
    monkeypatch.setattr(settings, "INSTAGRAM_CLIENT_ID", "")
    monkeypatch.setattr(settings, "INSTAGRAM_OAUTH_REDIRECT_URI", "https://app.example.com/api/oauth/instagram/callback")
    with TestClient(app) as client:
        r = client.post(
            "/api/oauth/instagram/authorization-url",
            json={"client_id": "00000000-0000-0000-0000-000000000001"},
        )
    assert r.status_code == 403  # no auth


def test_meta_deauthorize_get_info_json(monkeypatch):
    """Browser GET should not return 405 — Meta uses POST."""
    with TestClient(app) as client:
        r = client.get("/api/oauth/meta/deauthorize")
    assert r.status_code == 200
    assert r.json().get("service") == "nervia-api"
    assert "POST" in r.json().get("message", "")
