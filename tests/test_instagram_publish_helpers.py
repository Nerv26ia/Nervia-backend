"""Instagram publishing helpers (Checkpoint 8)."""

import pytest

from app.modules.social.instagram import (
    InstagramApiError,
    account_uses_instagram_native_graph,
    validate_instagram_auto_publish_supported,
    _graph_root,
)


def test_account_uses_instagram_native_graph():
    assert account_uses_instagram_native_graph({"source": "instagram_native_oauth"}) is True
    assert account_uses_instagram_native_graph({"source": "instagram_business_oauth_facebook"}) is False
    assert account_uses_instagram_native_graph({}) is False


def test_graph_root_hosts():
    assert _graph_root(False).startswith("https://graph.facebook.com/")
    assert _graph_root(True).startswith("https://graph.instagram.com/")


def test_validate_rejects_video_type():
    with pytest.raises(InstagramApiError) as exc:
        validate_instagram_auto_publish_supported({"media_type": "VIDEO"})
    assert "VIDEO" in str(exc.value)


def test_validate_rejects_carousel_children():
    with pytest.raises(InstagramApiError):
        validate_instagram_auto_publish_supported({"children": [1, 2]})
