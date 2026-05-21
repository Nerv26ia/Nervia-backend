"""Campaign post media modes (Milestone 4 — image + caption)."""

from __future__ import annotations

from typing import Any, Dict, Optional

MEDIA_MODE_TEXT_ONLY = "text_only"
MEDIA_MODE_UPLOAD_IMAGE = "upload_image"
MEDIA_MODE_AI_IMAGE = "ai_image"

ALLOWED_MEDIA_MODES = frozenset(
    {MEDIA_MODE_TEXT_ONLY, MEDIA_MODE_UPLOAD_IMAGE, MEDIA_MODE_AI_IMAGE}
)


def normalize_media_mode(extra: Optional[Dict[str, Any]]) -> str:
    if not extra or not isinstance(extra, dict):
        return MEDIA_MODE_TEXT_ONLY
    raw = extra.get("media_mode")
    m = str(raw or MEDIA_MODE_TEXT_ONLY).strip().lower()
    return m if m in ALLOWED_MEDIA_MODES else MEDIA_MODE_TEXT_ONLY


def post_needs_image_for_mode(extra: Optional[Dict[str, Any]]) -> bool:
    return normalize_media_mode(extra) in (MEDIA_MODE_UPLOAD_IMAGE, MEDIA_MODE_AI_IMAGE)
