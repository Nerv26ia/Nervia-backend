"""Central publish-time media resolution (text_only / upload_image / ai_image)."""

from types import SimpleNamespace

import pytest

from app.modules.posts.media_constants import (
    MEDIA_MODE_AI_IMAGE,
    MEDIA_MODE_TEXT_ONLY,
    MEDIA_MODE_UPLOAD_IMAGE,
)
from app.modules.posts.publish_media_resolution import (
    publish_graph_image_url_unusable_hint,
    resolve_publish_media,
)


def _post(**kwargs):
    base = dict(
        content="  cap  ",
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


def test_text_only_no_image_requirements():
    p = _post(media_mode=MEDIA_MODE_TEXT_ONLY, extra_data={"media_mode": MEDIA_MODE_TEXT_ONLY})
    r = resolve_publish_media(p)
    assert r.media_mode == MEDIA_MODE_TEXT_ONLY
    assert r.caption == "cap"
    assert r.needs_image is False
    assert r.linkedin_image_pair is None
    assert r.linkedin_blocked_reason is None
    assert r.instagram_blocked_reason is None


def test_upload_image_resolves_linkedin_bytes(monkeypatch):
    sel = SimpleNamespace(
        id="c1",
        media_storage_token="a" * 32,
        image_url="https://cdn.example/x.jpg",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://cdn.example/x.jpg",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE, "image_url": "https://cdn.example/x.jpg"},
        selected_post_image_candidate_id="c1",
        selected_image_candidate=sel,
    )
    fake = (b"\xff\xd8\xff", "image/jpeg")

    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        lambda _e: fake,
    )
    r = resolve_publish_media(p)
    assert r.needs_image is True
    assert r.linkedin_image_pair == fake
    assert r.linkedin_blocked_reason is None
    assert r.instagram_blocked_reason is None


def test_ai_image_missing_bytes_and_url():
    p = _post(
        media_mode=MEDIA_MODE_AI_IMAGE,
        extra_data={"media_mode": MEDIA_MODE_AI_IMAGE},
        selected_post_image_candidate_id=None,
    )
    r = resolve_publish_media(p)
    assert r.needs_image is True
    assert r.linkedin_image_pair is None
    assert r.linkedin_blocked_reason and "ai_image" in r.linkedin_blocked_reason
    assert r.instagram_blocked_reason and "ai_image" in r.instagram_blocked_reason


def test_graph_hint_rejects_http():
    assert publish_graph_image_url_unusable_hint("http://example.com/a.jpg")


def test_instagram_blocked_for_localhost_https_url(monkeypatch):
    sel = SimpleNamespace(
        id="c2",
        media_storage_token="b" * 32,
        image_url="https://localhost/x.jpg",
        source="uploaded",
    )
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://localhost/x.jpg",
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE, "image_url": "https://localhost/x.jpg"},
        selected_post_image_candidate_id="c2",
        selected_image_candidate=sel,
    )
    monkeypatch.setattr(
        "app.modules.posts.publish_media_resolution.resolve_image_bytes_for_publish",
        lambda _e: (b"x", "image/jpeg"),
    )
    r = resolve_publish_media(p)
    assert r.instagram_blocked_reason and "localhost" in r.instagram_blocked_reason.lower()


def test_image_mode_requires_selected_candidate_even_with_flat_url():
    p = _post(
        media_mode=MEDIA_MODE_UPLOAD_IMAGE,
        image_url="https://cdn.example/x.jpg",
        media_storage_token="a" * 32,
        extra_data={"media_mode": MEDIA_MODE_UPLOAD_IMAGE, "image_url": "https://cdn.example/x.jpg"},
        selected_post_image_candidate_id=None,
    )
    r = resolve_publish_media(p)
    assert r.needs_image is True
    assert r.linkedin_blocked_reason and "no final selected image candidate" in r.linkedin_blocked_reason
    assert r.instagram_blocked_reason and "no final selected image candidate" in r.instagram_blocked_reason
