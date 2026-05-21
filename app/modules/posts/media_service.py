"""Store post images on disk and serve a public HTTPS URL for Instagram / publishers."""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests

from app.config import public_api_base_origin, settings
from app.modules.posts.media_constants import MEDIA_MODE_TEXT_ONLY

logger = logging.getLogger(__name__)

_FETCH_TIMEOUT = (5.0, 45.0)

_TOKEN_RE = re.compile(r"^[a-f0-9]{32}$")


def post_media_storage_dir() -> Path:
    base = (getattr(settings, "POST_MEDIA_STORAGE_DIR", None) or "").strip()
    if base:
        return Path(base).expanduser().resolve()
    return (Path(__file__).resolve().parent.parent.parent / "data" / "post_media").resolve()


def post_media_max_bytes() -> int:
    v = int(getattr(settings, "POST_MEDIA_MAX_BYTES", 8_388_608) or 8_388_608)
    return max(512_000, min(v, 20_971_520))


def _extension_for_content_type(content_type: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in ("image/jpeg", "image/jpg"):
        return "jpg"
    if ct == "image/png":
        return "png"
    if ct in ("image/webp",):
        return "webp"
    return "bin"


def sniff_image_content_type(data: bytes) -> Optional[str]:
    """
    Detect JPEG / PNG / WebP from file signature (do not trust Content-Type alone).
    Returns normalized MIME (image/jpeg, image/png, image/webp) or None.
    """
    if not data or len(data) < 3:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image_upload(content_type: str, size: int) -> Tuple[str, str]:
    """
    Return (normalized_content_type, file_extension) or raise ValueError.
    """
    if size <= 0 or size > post_media_max_bytes():
        raise ValueError(f"Image must be between 1 and {post_media_max_bytes()} bytes")
    ct = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if ct not in ("image/jpeg", "image/jpg", "image/png", "image/webp"):
        raise ValueError("Only JPEG, PNG, or WebP images are allowed")
    ext = _extension_for_content_type(ct)
    if ext == "bin":
        raise ValueError("Unsupported image type")
    norm = "image/jpeg" if ext == "jpg" else f"image/{ext}"
    return norm, ext


def public_post_media_url(token: str) -> str:
    origin = public_api_base_origin()
    if not origin:
        raise ValueError(
            "APP_PUBLIC_API_URL is not configured; cannot build a public image URL for Instagram."
        )
    return f"{origin}/api/public/post-media/{token}"


def save_post_media_file(image_bytes: bytes, content_type: str) -> Tuple[str, str]:
    """
    Persist bytes to disk. Returns (opaque_token, public_https_url).
    Validates size, then magic bytes (signature); declared Content-Type is not sufficient.
    """
    sniffed = sniff_image_content_type(image_bytes)
    if not sniffed:
        raise ValueError("File is not a valid JPEG, PNG, or WebP image (signature check failed)")
    norm_ct, ext = validate_image_upload(sniffed, len(image_bytes))
    token = uuid.uuid4().hex
    d = post_media_storage_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{token}.{ext}"
    path.write_bytes(image_bytes)
    return token, public_post_media_url(token)


def delete_post_media_file(token: Optional[str]) -> None:
    if not token or not _TOKEN_RE.match(token):
        return
    d = post_media_storage_dir()
    for ext in ("jpg", "jpeg", "png", "webp"):
        p = d / f"{token}.{ext}"
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                logger.warning("Could not delete post media file %s", p)


def read_post_media_bytes(token: str) -> Optional[Tuple[bytes, str]]:
    """Load image from local storage by token. Returns (bytes, content_type) or None."""
    if not token or not _TOKEN_RE.match(token):
        return None
    d = post_media_storage_dir()
    for ext, mime in (
        ("jpg", "image/jpeg"),
        ("jpeg", "image/jpeg"),
        ("png", "image/png"),
        ("webp", "image/webp"),
    ):
        p = d / f"{token}.{ext}"
        if p.is_file():
            return p.read_bytes(), mime
    return None


def merge_extra_for_media_mode(
    existing: Optional[Dict[str, Any]],
    *,
    media_mode: str,
    image_url: Optional[str],
    media_storage_token: Optional[str],
) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    out["media_mode"] = media_mode
    if image_url:
        out["image_url"] = image_url
    else:
        out.pop("image_url", None)
    if media_storage_token:
        out["media_storage_token"] = media_storage_token
    else:
        out.pop("media_storage_token", None)
    return out


def clear_image_fields(extra: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(extra) if isinstance(extra, dict) else {}
    out["media_mode"] = MEDIA_MODE_TEXT_ONLY
    out.pop("image_url", None)
    out.pop("media_storage_token", None)
    out.pop("ai_image_prompt", None)
    out.pop("ai_image_variants", None)
    out.pop("ai_image_selected_index", None)
    return out


def resolve_image_bytes_for_publish(extra: Optional[Dict[str, Any]]) -> Optional[Tuple[bytes, str]]:
    """
    Bytes + MIME for LinkedIn upload. Prefer local token; else HTTP GET image_url.
    """
    if not extra or not isinstance(extra, dict):
        return None
    token = extra.get("media_storage_token")
    if isinstance(token, str) and token.strip():
        local = read_post_media_bytes(token.strip())
        if local:
            data, mime = local
            sniffed = sniff_image_content_type(data)
            if sniffed:
                return data, sniffed
            return data, mime

    url = extra.get("image_url")
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        r = requests.get(url.strip(), timeout=_FETCH_TIMEOUT)
        if r.status_code != 200 or not r.content:
            logger.warning("Failed to download post image_url HTTP %s", r.status_code)
            return None
        ct = r.headers.get("Content-Type") or "image/jpeg"
        mime = ct.split(";")[0].strip().lower() or "image/jpeg"
        sniffed = sniff_image_content_type(r.content)
        linkedin_ok = mime in ("image/jpeg", "image/jpg", "image/png", "image/webp")
        if sniffed and (not linkedin_ok or mime in ("application/octet-stream", "binary/octet-stream")):
            mime = sniffed
        return r.content, mime
    except requests.RequestException as e:
        logger.warning("image_url fetch failed: %s", e)
        return None
