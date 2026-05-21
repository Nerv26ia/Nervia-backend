"""
Instagram Content Publishing (single feed photo): caption + public image_url.

Graph requires Meta to fetch ``image_url`` over HTTPS. ``upload_image`` and ``ai_image`` both
persist the same ``image_url`` shape (public ``/api/public/post-media/...`` when
``APP_PUBLIC_API_URL`` is set). Only **business static single-image feed** posts are supported;
Reels, Stories, carousels, and video are rejected via ``validate_instagram_auto_publish_supported``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional

from app.modules.posts.media_constants import normalize_media_mode
from app.modules.posts.publish_media_resolution import (
    publish_graph_image_url_unusable_hint,
    resolve_publish_media,
)

if TYPE_CHECKING:
    from app.modules.campaigns.models import Post

from app.modules.social.instagram import InstagramApiError


def instagram_feed_caption(post: "Post") -> str:
    """Caption for /media — matches prior behavior (``post.content`` only)."""
    return (post.content or "").strip()


def instagram_public_image_url(post: "Post") -> Optional[str]:
    """Effective URL from centralized publish-time media resolver."""
    return resolve_publish_media(post).instagram_public_image_url


def instagram_graph_image_publish_blocked_reason(post: "Post") -> Optional[str]:
    """
    If this post cannot be published as a single static photo to Instagram Graph, return a stable
    operator-facing reason; otherwise None (including text-only posts with no image requirement).

    ``ai_image`` and ``upload_image`` both require a non-empty, Meta-reachable **https** ``image_url``.
    """
    return resolve_publish_media(post).instagram_blocked_reason


def instagram_publish_audit_context(post: "Post") -> Dict[str, Any]:
    """Merged into publication_execution_logs.audit_context for Instagram attempts."""
    r = resolve_publish_media(post)
    mm = normalize_media_mode(r.effective_media_extra)
    url = r.instagram_public_image_url
    hint = publish_graph_image_url_unusable_hint(url) if url else None
    blocked = r.instagram_blocked_reason
    ctx: Dict[str, Any] = {
        "instagram_media_mode": mm,
        "instagram_needs_image": r.needs_image,
        "instagram_image_url_present": bool(url),
        "instagram_image_url_ok_for_meta": hint is None and bool(url),
        "instagram_image_url_hint": hint,
        "instagram_publish_surface": "feed_single_image",
        "instagram_publish_image_blocked": bool(blocked),
        "selected_post_image_candidate_id": r.selected_candidate_id,
        "selected_candidate_source": r.selected_candidate_source,
    }
    if blocked:
        ctx["instagram_publish_blocked_reason"] = blocked
    return ctx


def instagram_require_graph_image_url(post: "Post") -> Optional[str]:
    """
    Return ``image_url`` for Graph ``POST .../media``, or ``None`` for text-only posts.

    For ``upload_image`` / ``ai_image``, requires a non-empty, Meta-reachable-looking HTTPS URL
    or raises :class:`InstagramApiError` (fail fast; no silent placeholder in image mode).
    """
    r = resolve_publish_media(post)
    if not r.needs_image:
        return r.instagram_public_image_url
    if r.instagram_blocked_reason:
        raise InstagramApiError(r.instagram_blocked_reason, status_code=None)
    return r.instagram_public_image_url
