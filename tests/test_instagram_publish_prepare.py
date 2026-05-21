"""Instagram publish prep: public image_url, image-mode validation, audit context."""

from types import SimpleNamespace

import pytest

from app.modules.posts.media_constants import (
    MEDIA_MODE_AI_IMAGE,
    MEDIA_MODE_TEXT_ONLY,
    MEDIA_MODE_UPLOAD_IMAGE,
)
from app.modules.social.instagram import InstagramApiError
from app.modules.social.instagram_publish_prepare import (
    instagram_feed_caption,
    instagram_graph_image_publish_blocked_reason,
    instagram_publish_audit_context,
    instagram_public_image_url,
    instagram_require_graph_image_url,
)


def _post(**kwargs):
    base = dict(
        content="  body  ",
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


def test_caption_strips():
    assert instagram_feed_caption(_post(content=" x ")) == "x"


def test_public_url_from_column():
    sel = SimpleNamespace(
        id="u1",
        media_storage_token="a" * 32,
        image_url="https://cdn.example.com/a.jpg",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://cdn.example.com/a.jpg",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE},
        selected_post_image_candidate_id="u1",
        selected_image_candidate=sel,
    )
    assert instagram_public_image_url(p) == "https://cdn.example.com/a.jpg"


def test_text_mode_allows_missing_url():
    p = _post(content="t", media_mode=MEDIA_MODE_TEXT_ONLY, extra_data={"media_mode": MEDIA_MODE_TEXT_ONLY})
    assert instagram_require_graph_image_url(p) is None


def test_upload_mode_requires_url():
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url=None,
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE},
    )
    with pytest.raises(InstagramApiError, match="upload_image"):
        instagram_require_graph_image_url(p)


def test_ai_image_mode_requires_public_url():
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        image_url=None,
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
    )
    reason = instagram_graph_image_publish_blocked_reason(p)
    assert reason and "ai_image" in reason
    with pytest.raises(InstagramApiError, match="ai_image"):
        instagram_require_graph_image_url(p)


def test_ai_image_ok_with_https_url():
    sel = SimpleNamespace(
        id="a1",
        media_storage_token="a" * 32,
        image_url="https://api.example.com/api/public/post-media/abc.jpg",
        source="ai_generated",
    )
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        image_url="https://api.example.com/api/public/post-media/abc.jpg",
        extra_data={
            "media_mode": MEDIA_MODE_AI_IMAGE,
            "image_url": "https://api.example.com/api/public/post-media/abc.jpg",
        },
        selected_post_image_candidate_id="a1",
        selected_image_candidate=sel,
    )
    assert instagram_graph_image_publish_blocked_reason(p) is None
    assert instagram_require_graph_image_url(p) == "https://api.example.com/api/public/post-media/abc.jpg"


def test_upload_mode_rejects_http():
    sel = SimpleNamespace(
        id="u2",
        media_storage_token="b" * 32,
        image_url="http://example.com/a.jpg",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="http://example.com/a.jpg",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE, "image_url": "http://example.com/a.jpg"},
        selected_post_image_candidate_id="u2",
        selected_image_candidate=sel,
    )
    with pytest.raises(InstagramApiError, match="https"):
        instagram_require_graph_image_url(p)


def test_audit_context_flags():
    sel = SimpleNamespace(
        id="u3",
        media_storage_token="c" * 32,
        image_url="https://ok.example/img.png",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://ok.example/img.png",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE},
        selected_post_image_candidate_id="u3",
        selected_image_candidate=sel,
    )
    ctx = instagram_publish_audit_context(p)
    assert ctx["instagram_needs_image"] is True
    assert ctx["instagram_image_url_present"] is True
    assert ctx["instagram_image_url_ok_for_meta"] is True
    assert ctx["instagram_image_url_hint"] is None
    assert ctx.get("instagram_publish_image_blocked") is False
    assert ctx.get("instagram_publish_surface") == "feed_single_image"


def test_audit_context_blocked_when_missing_url():
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        image_url=None,
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
    )
    ctx = instagram_publish_audit_context(p)
    assert ctx["instagram_publish_image_blocked"] is True
    assert "ai_image" in (ctx.get("instagram_publish_blocked_reason") or "")


def test_instagram_uses_selected_candidate_not_stale_flat_fields():
    """
    Graph image_url must come from the selected post candidate winner, not stale top-level fields.
    """
    sel = SimpleNamespace(
        id="final1",
        media_storage_token="f" * 32,
        image_url="https://cdn.example.com/final-selected.jpg",
        source="ai_generated",
    )
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        # Intentionally stale flat URL that should be ignored:
        image_url="https://cdn.example.com/old-stale.jpg",
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
        selected_post_image_candidate_id="final1",
        selected_image_candidate=sel,
        image_candidates=[sel],
    )
    assert instagram_public_image_url(p) == "https://cdn.example.com/final-selected.jpg"
    assert instagram_require_graph_image_url(p) == "https://cdn.example.com/final-selected.jpg"
    ctx = instagram_publish_audit_context(p)
    assert ctx.get("selected_post_image_candidate_id") == "final1"
    assert ctx.get("selected_candidate_source") == "ai_generated"
    assert ctx.get("instagram_publish_image_blocked") is False
