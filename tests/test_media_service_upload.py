"""Upload path: magic-byte sniffing and safe save (JPEG / PNG / WebP)."""

import pytest
import requests

from app.modules.posts.media_service import (
    resolve_image_bytes_for_publish,
    save_post_media_file,
    sniff_image_content_type,
)


def test_sniff_jpeg_png_webp():
    assert sniff_image_content_type(b"\xff\xd8\xff\x00") == "image/jpeg"
    png = bytes.fromhex("89504e470d0a1a0a")
    assert sniff_image_content_type(png + b"rest") == "image/png"
    webp = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP"
    assert sniff_image_content_type(webp) == "image/webp"


def test_sniff_rejects_non_images():
    assert sniff_image_content_type(b"") is None
    assert sniff_image_content_type(b"GIF87a") is None
    assert sniff_image_content_type(b"RIFF") is None
    assert sniff_image_content_type(b"<svg") is None


def test_save_post_media_rejects_bad_signature(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "app.modules.posts.media_service.post_media_storage_dir", lambda: tmp_path
    )
    monkeypatch.setattr(
        "app.modules.posts.media_service.public_post_media_url",
        lambda token: f"https://app.test/api/public/post-media/{token}",
    )
    with pytest.raises(ValueError, match="signature"):
        save_post_media_file(b"not a real jpeg", "image/jpeg")


def test_save_post_media_accepts_png_header(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "app.modules.posts.media_service.post_media_storage_dir", lambda: tmp_path
    )
    monkeypatch.setattr(
        "app.modules.posts.media_service.public_post_media_url",
        lambda token: f"https://app.test/api/public/post-media/{token}",
    )
    png = bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 20
    token, url = save_post_media_file(png, "image/png")
    assert len(token) == 32
    assert token in url
    files = list(tmp_path.glob(f"{token}.*"))
    assert len(files) == 1
    assert files[0].suffix == ".png"


def test_resolve_image_bytes_sniffs_png_when_server_returns_octet_stream(monkeypatch):
    png = bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 20

    class Resp:
        status_code = 200
        content = png
        headers = {"Content-Type": "application/octet-stream"}

    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    pair = resolve_image_bytes_for_publish(
        {"media_mode": "upload_image", "image_url": "https://cdn.example.com/x.png"}
    )
    assert pair is not None
    assert pair[1] == "image/png"
