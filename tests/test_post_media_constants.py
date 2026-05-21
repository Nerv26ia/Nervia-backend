from app.modules.posts.media_constants import (
    MEDIA_MODE_TEXT_ONLY,
    MEDIA_MODE_UPLOAD_IMAGE,
    normalize_media_mode,
    post_needs_image_for_mode,
)


def test_normalize_media_mode_default():
    assert normalize_media_mode(None) == MEDIA_MODE_TEXT_ONLY
    assert normalize_media_mode({}) == MEDIA_MODE_TEXT_ONLY
    assert normalize_media_mode({"media_mode": None}) == MEDIA_MODE_TEXT_ONLY


def test_normalize_media_mode_explicit():
    assert normalize_media_mode({"media_mode": "upload_image"}) == MEDIA_MODE_UPLOAD_IMAGE


def test_post_needs_image_for_mode():
    assert post_needs_image_for_mode({"media_mode": "text_only"}) is False
    assert post_needs_image_for_mode({"media_mode": "upload_image"}) is True
    assert post_needs_image_for_mode({"media_mode": "ai_image"}) is True
