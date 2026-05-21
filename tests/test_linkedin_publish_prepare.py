"""LinkedIn UGC preparation: caption text and image resolution metadata."""

from types import SimpleNamespace

from app.modules.posts.media_constants import (
    MEDIA_MODE_AI_IMAGE,
    MEDIA_MODE_TEXT_ONLY,
    MEDIA_MODE_UPLOAD_IMAGE,
)
from app.modules.social.linkedin_publish_prepare import (
    linkedin_resolve_image_bytes_for_ugc,
    linkedin_ugc_audit_context,
    linkedin_ugc_share_commentary,
    linkedin_unresolved_image_publish_message,
)


def test_share_commentary_strips_content():
    p = SimpleNamespace(content="  hello  ")
    assert linkedin_ugc_share_commentary(p) == "hello"


def test_text_only_no_image_bytes():
    p = SimpleNamespace(
        content="x",
        extra_data={"media_mode": MEDIA_MODE_TEXT_ONLY},
        media_mode=None,
        image_url=None,
        media_storage_token=None,
        selected_post_image_candidate_id=None,
        selected_image_candidate=None,
    )
    assert linkedin_resolve_image_bytes_for_ugc(p) is None
    audit = linkedin_ugc_audit_context(p, image_pair=None)
    assert audit["linkedin_media_mode"] == MEDIA_MODE_TEXT_ONLY
    assert audit["linkedin_ugc_share_category"] == "NONE"


def test_upload_mode_uses_resolve(monkeypatch):
    sel = SimpleNamespace(
        id="u1",
        media_storage_token="a" * 32,
        image_url="https://example.com/x.png",
        source="uploaded",
    )
    p = SimpleNamespace(
        content="cap",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE, "media_storage_token": "a" * 32},
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://example.com/x.png",
        media_storage_token="a" * 32,
        selected_post_image_candidate_id="u1",
        selected_image_candidate=sel,
    )
    fake = (b"\xff\xd8\xff", "image/jpeg")

    def _fake_resolve(extra):
        assert extra.get("media_mode") == MEDIA_MODE_UPLOAD_IMAGE
        return fake

    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        _fake_resolve,
    )
    assert linkedin_resolve_image_bytes_for_ugc(p) == fake
    audit = linkedin_ugc_audit_context(p, image_pair=fake)
    assert audit["linkedin_ugc_share_category"] == "IMAGE"
    assert audit["linkedin_image_resolved"] is True
    assert audit["linkedin_image_source"] == "local_token"


def test_upload_mode_missing_image_audit():
    p = SimpleNamespace(
        content="cap",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE},
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url=None,
        media_storage_token=None,
        selected_post_image_candidate_id=None,
        selected_image_candidate=None,
    )
    audit = linkedin_ugc_audit_context(p, image_pair=None)
    assert audit["linkedin_image_resolved"] is False
    assert audit.get("linkedin_publish_image_blocked") is True
    assert "upload_image" in (audit.get("linkedin_publish_blocked_reason") or "")


def test_ai_image_mode_uses_resolve(monkeypatch):
    sel = SimpleNamespace(
        id="a1",
        media_storage_token="c" * 32,
        image_url="https://example.com/ai.png",
        source="ai_generated",
    )
    p = SimpleNamespace(
        content="caption body",
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE, "media_storage_token": "c" * 32},
        media_mode=MEDIA_MODE_AI_IMAGE,
        image_url="https://example.com/ai.png",
        media_storage_token="c" * 32,
        selected_post_image_candidate_id="a1",
        selected_image_candidate=sel,
    )
    fake = (b"\x89PNG\r\n\x1a\n", "image/png")

    def _fake_resolve(extra):
        assert extra.get("media_mode") == MEDIA_MODE_AI_IMAGE
        return fake

    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        _fake_resolve,
    )
    assert linkedin_resolve_image_bytes_for_ugc(p) == fake
    audit = linkedin_ugc_audit_context(p, image_pair=fake)
    assert audit["linkedin_media_mode"] == MEDIA_MODE_AI_IMAGE
    assert audit["linkedin_ugc_share_category"] == "IMAGE"
    assert audit["linkedin_image_resolved"] is True


def test_ai_image_unresolved_message():
    p = SimpleNamespace(
        content="x",
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
        media_mode=MEDIA_MODE_AI_IMAGE,
        image_url=None,
        media_storage_token=None,
        selected_post_image_candidate_id=None,
        selected_image_candidate=None,
    )
    msg = linkedin_unresolved_image_publish_message(p)
    assert msg and "ai_image" in msg


def test_linkedin_uses_selected_candidate_not_stale_flat_fields(monkeypatch):
    """
    Final publish bytes must come from the selected post candidate (winner), not stale top-level fields.
    """
    sel = SimpleNamespace(
        id="chosen",
        media_storage_token="f" * 32,
        image_url="https://example.com/final.png",
        source="ai_generated",
    )
    p = SimpleNamespace(
        content="cap",
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
        media_mode=MEDIA_MODE_AI_IMAGE,
        # Intentionally stale flat fields that should be ignored by final resolution:
        image_url="https://example.com/old.png",
        media_storage_token="0" * 32,
        selected_post_image_candidate_id="chosen",
        selected_image_candidate=sel,
        image_candidates=[sel],
    )

    observed_extra = {}

    def _fake_resolve(extra):
        observed_extra.update(extra)
        return (b"\x89PNG\r\n\x1a\n", "image/png")

    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        _fake_resolve,
    )
    out = linkedin_resolve_image_bytes_for_ugc(p)
    assert out is not None
    assert observed_extra.get("media_storage_token") == "f" * 32
    assert observed_extra.get("image_url") == "https://example.com/final.png"
