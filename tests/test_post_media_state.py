"""post_media_state: column + JSON merge for IMAGE + TEXT."""

from app.modules.posts.post_media_state import (
    post_media_effective_dict,
    post_needs_image_for_post,
    sync_post_media_columns_from_extra,
)


class _DummyPost:
    def __init__(self) -> None:
        self.extra_data: dict | None = {}
        self.media_mode = None
        self.image_url = None
        self.media_storage_token = None
        self.ai_image_prompt = None


def test_effective_dict_column_overrides_json():
    p = _DummyPost()
    p.extra_data = {"media_mode": "upload_image", "image_url": "https://old", "foo": 1}
    p.media_mode = "ai_image"
    p.image_url = "https://new"
    eff = post_media_effective_dict(p)
    assert eff["media_mode"] == "ai_image"
    assert eff["image_url"] == "https://new"
    assert eff["foo"] == 1


def test_effective_dict_json_only():
    p = _DummyPost()
    p.extra_data = {"media_mode": "upload_image", "image_url": "https://x"}
    eff = post_media_effective_dict(p)
    assert eff["media_mode"] == "upload_image"
    assert eff["image_url"] == "https://x"


def test_sync_columns_from_extra():
    p = _DummyPost()
    p.extra_data = {
        "media_mode": "text_only",
        "image_url": "https://x",
        "media_storage_token": "a" * 32,
        "ai_image_prompt": "hello",
    }
    sync_post_media_columns_from_extra(p)
    assert p.media_mode == "text_only"
    assert p.image_url == "https://x"
    assert p.media_storage_token == "a" * 32
    assert p.ai_image_prompt == "hello"


def test_post_needs_image_for_post():
    p = _DummyPost()
    p.extra_data = {"media_mode": "upload_image", "image_url": "https://x"}
    sync_post_media_columns_from_extra(p)
    assert post_needs_image_for_post(p) is True
    p.extra_data = {"media_mode": "text_only"}
    sync_post_media_columns_from_extra(p)
    assert post_needs_image_for_post(p) is False


def test_text_only_with_stored_image_url_infers_image_mode_for_publish():
    """Publishing reads post_media_effective_dict; stray text_only + image must still resolve bytes."""
    p = _DummyPost()
    p.extra_data = {"media_mode": "text_only", "image_url": "https://cdn.example.com/p.png"}
    p.media_mode = "text_only"
    p.image_url = "https://cdn.example.com/p.png"
    sync_post_media_columns_from_extra(p)
    assert post_media_effective_dict(p)["media_mode"] == "upload_image"
    assert post_needs_image_for_post(p) is True


def test_text_only_with_media_storage_token_infers_image_mode():
    p = _DummyPost()
    tok = "a" * 32
    p.extra_data = {"media_mode": "text_only", "media_storage_token": tok}
    p.media_mode = "text_only"
    p.media_storage_token = tok
    sync_post_media_columns_from_extra(p)
    assert post_media_effective_dict(p)["media_mode"] == "upload_image"
    assert post_needs_image_for_post(p) is True
