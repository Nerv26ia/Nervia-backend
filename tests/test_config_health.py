"""App-level configuration exposure on /api/health (Milestone 4 checkpoint 1)."""

from app.config import public_app_configuration_snapshot, settings


def test_public_app_configuration_snapshot_shape():
    snap = public_app_configuration_snapshot()
    assert snap["environment"]
    assert isinstance(snap["debug"], bool)
    assert isinstance(snap["cors_wildcard"], bool)
    assert isinstance(snap["database_configured"], bool)
    assert isinstance(snap["publication_worker_poll_interval_seconds"], (int, float))
    assert isinstance(snap["publication_worker_batch_size"], int)
    assert isinstance(snap["scheduler_worker_poll_interval_seconds"], (int, float))
    assert "meta_webhook_verify_token_configured" in snap
    assert "linkedin_oauth_callback_url" in snap
    assert "instagram_oauth_callback_url" in snap
    assert "instagram_external_users_guidance" in snap
    assert "meta_webhook_endpoint_url" in snap
    assert "cors_includes_frontend_public_origin" in snap


def test_api_health_includes_configuration(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "healthy"
    assert data["service"] == "nervia-api"
    assert "meta_webhook_verify_token_configured" in data
    cfg = data["configuration"]
    assert isinstance(cfg, dict)
    assert cfg.keys() == public_app_configuration_snapshot().keys()
    assert data["meta_webhook_verify_token_configured"] == cfg["meta_webhook_verify_token_configured"]


def test_effective_oauth_callbacks_match_router_paths(monkeypatch):
    monkeypatch.setattr(settings, "APP_PUBLIC_API_URL", "https://example.com")
    monkeypatch.setattr(settings, "LINKEDIN_OAUTH_REDIRECT_URI", "")
    monkeypatch.setattr(settings, "INSTAGRAM_OAUTH_REDIRECT_URI", "")
    from app.config import effective_instagram_oauth_callback_url, effective_linkedin_oauth_callback_url

    assert effective_linkedin_oauth_callback_url() == "https://example.com/api/oauth/linkedin/callback"
    assert effective_instagram_oauth_callback_url() == "https://example.com/api/oauth/instagram/callback"


def test_production_warnings_when_frontend_url_empty(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "x")
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "x")
    monkeypatch.setattr(settings, "DEBUG", False)
    monkeypatch.setattr(settings, "FRONTEND_PUBLIC_URL", "")
    monkeypatch.setattr(settings, "INSTAGRAM_FALLBACK_IMAGE_URL", "https://cdn.example.com/fallback.png")
    monkeypatch.setattr(settings, "LINKEDIN_CLIENT_ID", "")
    monkeypatch.setattr(settings, "LINKEDIN_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "INSTAGRAM_CLIENT_ID", "")
    monkeypatch.setattr(settings, "INSTAGRAM_CLIENT_SECRET", "")
    from app.config import production_configuration_warnings

    msgs = production_configuration_warnings()
    assert any("FRONTEND_PUBLIC_URL is empty" in m for m in msgs)


def test_production_warnings_includes_cors_when_frontend_missing(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "x")
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "x")
    monkeypatch.setattr(settings, "DEBUG", False)
    monkeypatch.setattr(settings, "CORS_ORIGINS", "https://other.com")
    monkeypatch.setattr(settings, "FRONTEND_PUBLIC_URL", "https://app.example.com")
    monkeypatch.setattr(settings, "INSTAGRAM_FALLBACK_IMAGE_URL", "https://cdn.example.com/fallback.png")
    monkeypatch.setattr(settings, "LINKEDIN_CLIENT_ID", "")
    monkeypatch.setattr(settings, "LINKEDIN_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "INSTAGRAM_CLIENT_ID", "")
    monkeypatch.setattr(settings, "INSTAGRAM_CLIENT_SECRET", "")
    from app.config import production_configuration_warnings

    msgs = production_configuration_warnings()
    assert any("CORS" in m for m in msgs)


def test_api_health_meta_flag_follows_settings(monkeypatch, client):
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "set")
    r = client.get("/api/health")
    assert r.json()["meta_webhook_verify_token_configured"] is True
    monkeypatch.setattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "")
    r2 = client.get("/api/health")
    assert r2.json()["meta_webhook_verify_token_configured"] is False
