"""
Scheduled / worker publishing: fresh post media from DB + preflight for upload_image / ai_image.

Publication tasks only store ``post_id``; image bytes and ``image_url`` always come from the
``Post`` row at publish time. This module refreshes that row and validates image prerequisites
before outbound API calls (so scheduling stays integrated without manual publish-time steps).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy.orm import Session

from app.modules.posts.media_constants import normalize_media_mode
from app.modules.posts.post_media_state import (
    post_needs_image_for_post,
)
from app.modules.posts.publish_media_resolution import resolve_publish_media

if TYPE_CHECKING:
    from app.modules.campaigns.models import Post

logger = logging.getLogger(__name__)


def refresh_post_row_for_worker_publish(db: Session, post: "Post") -> None:
    """Reload post columns from DB so scheduled publishes see the latest upload / media_mode."""
    try:
        db.refresh(post)
    except Exception as exc:  # pragma: no cover — defensive
        logger.warning("Could not refresh post before publish post_id=%s: %s", post.id, exc)


def worker_claim_media_extra(post: "Post") -> Dict[str, Any]:
    """Small snapshot for PublishingStatusHistory when the worker claims a task."""
    r = resolve_publish_media(post)
    eff = r.effective_media_extra
    mm = normalize_media_mode(eff)
    iu = eff.get("image_url")
    tok = eff.get("media_storage_token")
    return {
        "media_mode": mm,
        "needs_image": r.needs_image,
        "has_image_url": isinstance(iu, str) and bool(iu.strip()),
        "has_media_storage_token": isinstance(tok, str) and bool(str(tok).strip()),
        "selected_post_image_candidate_id": r.selected_candidate_id,
        "selected_candidate_source": r.selected_candidate_source,
        "has_hashtags": isinstance(getattr(post, "hashtags", None), str)
        and bool(str(getattr(post, "hashtags", "")).strip()),
        "has_link": isinstance(getattr(post, "link", None), str)
        and bool(str(getattr(post, "link", "")).strip()),
    }


def worker_compose_publish_caption(post: "Post") -> str:
    """
    Compose final publish caption for scheduler execution (per post).

    Uses post content plus optional hashtags/link when present, without duplicating
    values already embedded in content.
    """
    base = str(getattr(post, "content", "") or "").strip()
    hashtags = str(getattr(post, "hashtags", "") or "").strip()
    link = str(getattr(post, "link", "") or "").strip()
    out: list[str] = []
    if base:
        out.append(base)
    if hashtags and hashtags not in base:
        out.append(hashtags)
    if link and link not in base:
        out.append(link)
    return "\n\n".join([p for p in out if p.strip()]).strip()


def scheduled_publish_validate_media_for_platform(post: "Post", platform_lower: str) -> Optional[str]:
    """
    If the post is in an image media mode, verify publish prerequisites for the target platform.

    Returns an error message for preflight failure, or None if OK / not image mode.
    """
    if not post_needs_image_for_post(post):
        return None
    plat = (platform_lower or "").strip().lower()
    if plat not in ("linkedin", "instagram"):
        return None

    r = resolve_publish_media(post)
    if plat == "linkedin":
        return r.linkedin_blocked_reason
    return r.instagram_blocked_reason
