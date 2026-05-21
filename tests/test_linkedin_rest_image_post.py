"""LinkedIn image publish: REST /rest/images + /rest/posts path (mocked HTTP)."""

from unittest.mock import MagicMock

import pytest

import app.modules.social.linkedin as linkedin_mod
from app.modules.social.linkedin import LinkedInClient


def test_post_image_ugc_uses_rest_images_and_posts(monkeypatch):
    posts_urls: list[str] = []

    def fake_get(url, **kwargs):
        r = MagicMock()
        r.status_code = 200
        r.content = b'{"sub":"member-abc"}'
        r.json = lambda: {"sub": "member-abc"}
        return r

    def fake_post(url, **kwargs):
        posts_urls.append(str(url))
        if "/rest/images" in str(url):
            r = MagicMock()
            r.status_code = 200
            r.text = ""
            r.content = b"{}"

            def j():
                return {
                    "value": {
                        "uploadUrl": "https://linkedin.example/upload/1",
                        "image": "urn:li:image:C4E10AQTEST",
                    }
                }

            r.json = j
            return r
        if "/rest/posts" in str(url):
            r = MagicMock()
            r.status_code = 201
            r.text = ""
            r.content = b""
            r.headers = {"x-restli-id": "urn:li:share:987654321"}
            return r
        raise AssertionError(f"unexpected POST {url}")

    def fake_put(url, **kwargs):
        r = MagicMock()
        r.status_code = 201
        r.text = ""
        return r

    monkeypatch.setattr(linkedin_mod.requests, "get", fake_get)
    monkeypatch.setattr(linkedin_mod.requests, "post", fake_post)
    monkeypatch.setattr(linkedin_mod.requests, "put", fake_put)

    client = LinkedInClient("fake-token")
    out = client.post_image_ugc("Caption text", None, b"\xff\xd8\xff\x00", "image/jpeg")
    assert out["post_id"] == "urn:li:share:987654321"
    assert out["http_status"] == 201
    assert any("/rest/images" in u for u in posts_urls)
    assert any("/rest/posts" in u for u in posts_urls)


def test_post_image_ugc_falls_back_when_initialize_fails(monkeypatch):
    """403 on initializeUpload → legacy v2/assets path (mocked)."""

    def fake_get(url, **kwargs):
        r = MagicMock()
        r.status_code = 200
        r.json = lambda: {"sub": "member-abc"}
        return r

    phase = {"n": 0}

    def fake_post(url, **kwargs):
        u = str(url)
        if "/rest/images" in u:
            r = MagicMock()
            r.status_code = 403
            r.text = "forbidden"
            return r
        if "/v2/assets" in u and "registerUpload" in u:
            phase["n"] += 1
            r = MagicMock()
            r.status_code = 200
            r.text = ""

            def j():
                return {
                    "value": {
                        "uploadMechanism": {
                            "com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest": {
                                "uploadUrl": "https://legacy-upload.example/u",
                                "headers": [],
                            }
                        },
                        "asset": "urn:li:digitalmediaAsset:LEGACY1",
                    }
                }

            r.json = j
            return r
        if "/v2/ugcPosts" in u:
            r = MagicMock()
            r.status_code = 201
            r.json = lambda: {"id": "urn:li:ugcPost:legacy-post"}
            return r
        raise AssertionError(u)

    def fake_request(method, url, **kwargs):
        r = MagicMock()
        r.status_code = 204
        return r

    monkeypatch.setattr(linkedin_mod.requests, "get", fake_get)
    monkeypatch.setattr(linkedin_mod.requests, "post", fake_post)
    monkeypatch.setattr(linkedin_mod.requests, "request", fake_request)

    client = LinkedInClient("fake-token")
    out = client.post_image_ugc("Hi", None, b"\xff\xd8\xff\x00", "image/jpeg")
    assert out["post_id"] == "urn:li:ugcPost:legacy-post"
    assert phase["n"] == 1
