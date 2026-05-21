"""Scheduled worker: media snapshot + preflight for upload_image posts."""

from types import SimpleNamespace

from app.modules.posts.media_constants import (
    MEDIA_MODE_AI_IMAGE,
    MEDIA_MODE_TEXT_ONLY,
    MEDIA_MODE_UPLOAD_IMAGE,
)
from app.modules.posts.scheduled_publish_media import (
    scheduled_publish_validate_media_for_platform,
    worker_compose_publish_caption,
    worker_claim_media_extra,
)


def _post(**kwargs):
    base = dict(
        content="c",
        extra_data={},
        media_mode=None,
        image_url=None,
        media_storage_token=None,
        ai_image_prompt=None,
        selected_post_image_candidate_id=None,
        selected_image_candidate=None,
        image_candidates=[],
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_worker_claim_extra_text_only():
    p = _post(media_mode=MEDIA_MODE_TEXT_ONLY, extra_data={"media_mode": MEDIA_MODE_TEXT_ONLY})
    x = worker_claim_media_extra(p)
    assert x["needs_image"] is False
    assert x["has_image_url"] is False


def test_worker_claim_extra_upload_with_url():
    sel = SimpleNamespace(
        id="u1",
        media_storage_token="a" * 32,
        image_url="https://cdn.example/a.jpg",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://cdn.example/a.jpg",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE, "image_url": "https://cdn.example/a.jpg"},
        selected_post_image_candidate_id="u1",
        selected_image_candidate=sel,
    )
    x = worker_claim_media_extra(p)
    assert x["needs_image"] is True
    assert x["has_image_url"] is True


def test_preflight_linkedin_upload_without_bytes(monkeypatch):
    sel = SimpleNamespace(
        id="u2",
        media_storage_token="b" * 32,
        image_url="https://cdn.example/u.jpg",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        media_storage_token="b" * 32,
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE},
        selected_post_image_candidate_id="u2",
        selected_image_candidate=sel,
    )
    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        lambda _extra: None,
    )
    msg = scheduled_publish_validate_media_for_platform(p, "linkedin")
    assert msg and "upload_image" in msg


def test_preflight_linkedin_ai_image_without_bytes(monkeypatch):
    sel = SimpleNamespace(
        id="a1",
        media_storage_token="d" * 32,
        image_url="https://cdn.example/a.jpg",
        source="ai_generated",
    )
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        media_storage_token="d" * 32,
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
        selected_post_image_candidate_id="a1",
        selected_image_candidate=sel,
    )
    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        lambda _extra: None,
    )
    msg = scheduled_publish_validate_media_for_platform(p, "linkedin")
    assert msg and "ai_image" in msg


def test_preflight_text_mode_skips():
    p = _post(media_mode=MEDIA_MODE_TEXT_ONLY, extra_data={"media_mode": MEDIA_MODE_TEXT_ONLY})
    assert scheduled_publish_validate_media_for_platform(p, "linkedin") is None
    assert scheduled_publish_validate_media_for_platform(p, "instagram") is None


def test_preflight_instagram_upload_without_url():
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url=None,
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE},
    )
    msg = scheduled_publish_validate_media_for_platform(p, "instagram")
    assert msg and "upload_image" in msg


def test_preflight_instagram_ai_image_without_url():
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        image_url=None,
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
    )
    msg = scheduled_publish_validate_media_for_platform(p, "instagram")
    assert msg and "ai_image" in msg


def test_worker_compose_publish_caption_includes_hashtags_and_link():
    p = _post(content="Main caption", hashtags="#a #b", link="https://example.com/x")
    out = worker_compose_publish_caption(p)
    assert "Main caption" in out
    assert "#a #b" in out
    assert "https://example.com/x" in out


def test_worker_compose_publish_caption_avoids_duplicate_additions():
    p = _post(
        content="Main caption #a #b\n\nhttps://example.com/x",
        hashtags="#a #b",
        link="https://example.com/x",
    )
    out = worker_compose_publish_caption(p)
    assert out.count("#a #b") == 1
    assert out.count("https://example.com/x") == 1
