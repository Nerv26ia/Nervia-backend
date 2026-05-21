"""OAuth LinkedIn redirect URI helpers."""

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


def test_linkedin_callback_debug_shows_url(monkeypatch):
    monkeypatch.setattr(settings, "LINKEDIN_OAUTH_REDIRECT_URI", "https://app.example.com/api/oauth/linkedin/callback")
    with TestClient(app) as client:
        response = client.get("/api/oauth/linkedin/callback/debug")
    assert response.status_code == 200
    assert response.json()["callback_url"] == "https://app.example.com/api/oauth/linkedin/callback"


def test_linkedin_callback_debug_derives_from_app_public_url(monkeypatch):
    monkeypatch.setattr(settings, "LINKEDIN_OAUTH_REDIRECT_URI", "")
    monkeypatch.setattr(settings, "APP_PUBLIC_API_URL", "https://app.example.com")
    with TestClient(app) as client:
        response = client.get("/api/oauth/linkedin/callback/debug")
    assert response.status_code == 200
    assert response.json()["callback_url"] == "https://app.example.com/api/oauth/linkedin/callback"


def test_linkedin_authorization_url_requires_auth():
    with TestClient(app) as client:
        response = client.post(
            "/api/oauth/linkedin/authorization-url",
            json={"client_id": "00000000-0000-0000-0000-000000000001"},
        )
    assert response.status_code == 403
