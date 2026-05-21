"""
LinkedIn UGC publishing: caption text + optional image bytes for worker and manual publish.

Keeps shareCommentary aligned with historical text-only posts and centralizes image resolution
(media_mode + post_media_effective_dict + local token vs public image_url).

``upload_image`` and ``ai_image`` both require resolvable image bytes before publish; ``text_only``
uses caption-only UGC (shareMediaCategory NONE). AI-generated assets use the same storage/token
path as uploads once ``apply_post_ai_image`` has run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from app.modules.posts.media_constants import normalize_media_mode
from app.modules.posts.post_media_state import post_needs_image_for_post
from app.modules.posts.publish_media_resolution import resolve_publish_media

if TYPE_CHECKING:
    from app.modules.campaigns.models import Post


def linkedin_ugc_share_commentary(post: "Post") -> str:
    """
    Body for ugcPosts shareCommentary.text.

    Matches the historical text-only path: ``post.content`` only (hashtags/link remain separate
    DB fields; unchanged from prior LinkedIn behavior).
    """
    return (post.content or "").strip()


def linkedin_resolve_image_bytes_for_ugc(post: "Post") -> Optional[Tuple[bytes, str]]:
    """
    When the post is in upload_image or ai_image mode, return (bytes, mime) for registerUpload.

    Prefer on-disk token via ``resolve_image_bytes_for_publish``; otherwise fetch ``image_url``.
    """
    return resolve_publish_media(post).linkedin_image_pair


def linkedin_unresolved_image_publish_message(post: "Post") -> Optional[str]:
    """
    If the post requires an image for LinkedIn UGC but bytes cannot be resolved, return a stable
    operator-facing message; otherwise None (including text-only posts).
    """
    return resolve_publish_media(post).linkedin_blocked_reason


def linkedin_ugc_audit_context(
    post: "Post", *, image_pair: Optional[Tuple[bytes, str]]
) -> Dict[str, Any]:
    """Structured fields merged into publication_execution_logs.audit_context for observability."""
    r = resolve_publish_media(post)
    eff = r.effective_media_extra
    mm = normalize_media_mode(eff)
    ctx: Dict[str, Any] = {
        "linkedin_media_mode": mm,
        "linkedin_ugc_share_category": "NONE",
    }
    if not post_needs_image_for_post(post):
        return ctx
    if not image_pair:
        ctx["linkedin_ugc_share_category"] = "IMAGE"
        ctx["linkedin_image_resolved"] = False
        ctx["linkedin_publish_image_blocked"] = True
        ctx["linkedin_publish_blocked_reason"] = r.linkedin_blocked_reason
        ctx["selected_post_image_candidate_id"] = r.selected_candidate_id
        ctx["selected_candidate_source"] = r.selected_candidate_source
        return ctx
    b, _mime = image_pair
    ctx["linkedin_ugc_share_category"] = "IMAGE"
    ctx["linkedin_image_resolved"] = True
    ctx["linkedin_image_bytes"] = len(b)
    tok = eff.get("media_storage_token")
    ctx["linkedin_image_source"] = (
        "local_token" if isinstance(tok, str) and tok.strip() else "http_url"
    )
    ctx["selected_post_image_candidate_id"] = r.selected_candidate_id
    ctx["selected_candidate_source"] = r.selected_candidate_source
    return ctx
