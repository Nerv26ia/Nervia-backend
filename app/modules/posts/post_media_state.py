"""
First-class post media columns + JSON `metadata` (extra_data) stay in sync.

Publishing and approval read `post_media_effective_dict(post)` so either store works
during rollout; columns override JSON when set (after migration + sync).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict

from app.modules.posts.media_constants import (
    ALLOWED_MEDIA_MODES,
    MEDIA_MODE_TEXT_ONLY,
    MEDIA_MODE_UPLOAD_IMAGE,
    normalize_media_mode,
)

if TYPE_CHECKING:
    from app.modules.campaigns.models import Post


def post_media_effective_dict(post: "Post") -> Dict[str, Any]:
    """
    Merge JSON extra_data with column-backed media fields.
    Column values win when non-null so publishing stays correct if JSON lags.
    """
    out: Dict[str, Any] = dict(post.extra_data) if isinstance(post.extra_data, dict) else {}
    mm = getattr(post, "media_mode", None)
    if isinstance(mm, str) and mm.strip():
        out["media_mode"] = mm.strip().lower()
    iu = getattr(post, "image_url", None)
    if isinstance(iu, str) and iu.strip():
        out["image_url"] = iu.strip()
    tok = getattr(post, "media_storage_token", None)
    if isinstance(tok, str) and tok.strip():
        out["media_storage_token"] = tok.strip()
    prompt = getattr(post, "ai_image_prompt", None)
    if isinstance(prompt, str) and prompt.strip():
        out["ai_image_prompt"] = prompt.strip()

    # Rows sometimes keep media_mode=text_only while image_url / media_storage_token are still set
    # (legacy clients, partial writes, or JSON/column drift). Publishing must not treat these as
    # caption-only or LinkedIn will omit the image.
    if normalize_media_mode(out) == MEDIA_MODE_TEXT_ONLY:
        tok = out.get("media_storage_token")
        url = str(out.get("image_url") or "").strip()
        has_token = isinstance(tok, str) and bool(tok.strip())
        url_lower = url.lower()
        has_fetchable_image_url = url_lower.startswith("https://") or url_lower.startswith("http://")
        if has_token or has_fetchable_image_url:
            out["media_mode"] = MEDIA_MODE_UPLOAD_IMAGE
    return out


def post_extra_data_for_publish(post: "Post") -> Dict[str, Any]:
    """
    Full metadata dict for Instagram helpers: preserve non-media keys from JSON,
    overlay effective media fields (columns win).
    """
    base: Dict[str, Any] = dict(post.extra_data) if isinstance(post.extra_data, dict) else {}
    eff = post_media_effective_dict(post)
    for k in ("media_mode", "image_url", "media_storage_token", "ai_image_prompt"):
        if k in eff:
            base[k] = eff[k]
    return base


def post_needs_image_for_post(post: "Post") -> bool:
    """True when this post requires a resolved image for publishing (uses columns + JSON)."""
    from app.modules.posts.media_constants import post_needs_image_for_mode

    return post_needs_image_for_mode(post_media_effective_dict(post))


def sync_post_media_columns_from_extra(post: "Post") -> None:
    """Persist canonical media keys from extra_data into nullable columns (idempotent)."""
    ex = post.extra_data if isinstance(post.extra_data, dict) else {}
    raw_mm = ex.get("media_mode")
    if isinstance(raw_mm, str) and raw_mm.strip().lower() in ALLOWED_MEDIA_MODES:
        post.media_mode = raw_mm.strip().lower()
    else:
        post.media_mode = None

    iu = ex.get("image_url")
    post.image_url = str(iu).strip() if isinstance(iu, str) and str(iu).strip() else None

    tok = ex.get("media_storage_token")
    post.media_storage_token = str(tok).strip() if isinstance(tok, str) and str(tok).strip() else None

    prompt = ex.get("ai_image_prompt")
    post.ai_image_prompt = str(prompt).strip() if isinstance(prompt, str) and str(prompt).strip() else None
