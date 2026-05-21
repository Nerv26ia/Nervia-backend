"""
Single source of truth for **publish-time** media: ``text_only``, ``upload_image``, ``ai_image``.

All publishers (LinkedIn bytes UGC, Instagram Graph URL) and the scheduler preflight should use
:class:`ResolvedPublishMedia` from :func:`resolve_publish_media` so selection rules and failure
copy stay aligned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from app.modules.posts.media_constants import (
    MEDIA_MODE_AI_IMAGE,
    MEDIA_MODE_UPLOAD_IMAGE,
    normalize_media_mode,
)
from app.modules.posts.media_service import resolve_image_bytes_for_publish
from app.modules.posts.post_media_state import (
    post_extra_data_for_publish,
    post_media_effective_dict,
    post_needs_image_for_post,
)

if TYPE_CHECKING:
    from app.modules.campaigns.models import Post


def publish_public_image_https_url(post: "Post") -> Optional[str]:
    """Effective public ``image_url`` from columns + ``extra_data`` (upload + AI use the same field)."""
    extra = post_extra_data_for_publish(post)
    u = extra.get("image_url")
    if isinstance(u, str) and u.strip():
        return u.strip()
    return None


def publish_graph_image_url_unusable_hint(url: str) -> Optional[str]:
    """If Meta cannot reasonably fetch this URL for Instagram Graph, return a hint; else None."""
    try:
        parsed = urlparse(url)
    except Exception:
        return "image_url is not a valid URL."
    scheme = (parsed.scheme or "").lower()
    if scheme != "https":
        return "Instagram Graph requires an https:// image_url so Meta can download the image."
    host = (parsed.hostname or "").lower()
    if not host:
        return "image_url is missing a hostname."
    if host in ("localhost", "127.0.0.1") or host.endswith(".local"):
        return (
            "Meta cannot reach localhost or .local hostnames. Set APP_PUBLIC_API_URL to your "
            "public API base (HTTPS) so uploaded media URLs are reachable from the internet."
        )
    return None


def _linkedin_image_missing_message(media_mode: str) -> str:
    if media_mode == MEDIA_MODE_AI_IMAGE:
        return (
            "LinkedIn publish blocked: post is in ai_image mode but the generated image could not be "
            "loaded from media_storage_token or image_url. Regenerate the AI image in planning, or "
            "verify POST_MEDIA_STORAGE_DIR and APP_PUBLIC_API_URL."
        )
    if media_mode == MEDIA_MODE_UPLOAD_IMAGE:
        return (
            "LinkedIn publish blocked: post is in upload_image mode but the image could not be "
            "loaded from media_storage_token or image_url."
        )
    return (
        "LinkedIn publish blocked: an image-based media mode is set but image bytes could not be resolved."
    )


def _instagram_missing_url_message(media_mode: str) -> str:
    if media_mode == MEDIA_MODE_AI_IMAGE:
        return (
            "Instagram publish blocked: post is in ai_image mode but has no public https image_url. "
            "Regenerate the AI image after configuring APP_PUBLIC_API_URL so Meta can fetch the asset."
        )
    if media_mode == MEDIA_MODE_UPLOAD_IMAGE:
        return (
            "Instagram publish blocked: post is in upload_image mode but has no public image_url. "
            "Re-upload the image after configuring APP_PUBLIC_API_URL."
        )
    return (
        "Instagram publish blocked: an image media mode is set but image_url is missing "
        "(Graph requires a public https URL for the photo)."
    )


@dataclass(frozen=True)
class ResolvedPublishMedia:
    """Resolved media for one publish attempt (read-only snapshot from the post row)."""

    media_mode: str
    """Normalized mode: ``text_only`` | ``upload_image`` | ``ai_image``."""

    caption: str
    """UGC / Graph caption body (``post.content`` stripped)."""

    needs_image: bool
    """True when ``upload_image`` or ``ai_image`` (image is mandatory for image-capable publishers)."""

    linkedin_image_pair: Optional[Tuple[bytes, str]]
    """Bytes + MIME for LinkedIn registerUpload when ``needs_image``; otherwise None."""

    linkedin_blocked_reason: Optional[str]
    """Non-None when ``needs_image`` but LinkedIn bytes could not be resolved."""

    instagram_public_image_url: Optional[str]
    """Public HTTPS URL when set (optional even in ``text_only`` for legacy rows)."""

    instagram_blocked_reason: Optional[str]
    """Non-None when ``needs_image`` but Instagram Graph URL is missing or unusable."""

    effective_media_extra: Dict[str, Any]
    """Final media snapshot used for publish-time resolution (after candidate selection rules)."""

    selected_candidate_id: Optional[str]
    """Post-level publish winner ID when present."""

    selected_candidate_source: Optional[str]
    """Winner source: ``uploaded`` / ``ai_generated`` when selected from candidates."""


def _selected_candidate_media(post: "Post") -> Optional[Dict[str, str]]:
    """
    Resolve the selected post image candidate to token+URL.

    Returns None when there is no selected candidate.
    """
    sel_id = str(getattr(post, "selected_post_image_candidate_id", "") or "").strip()
    if not sel_id:
        return None

    selected = getattr(post, "selected_image_candidate", None)
    if selected is not None and str(getattr(selected, "id", "") or "").strip() == sel_id:
        tok = str(getattr(selected, "media_storage_token", "") or "").strip()
        url = str(getattr(selected, "image_url", "") or "").strip()
        src = str(getattr(selected, "source", "") or "").strip()
        if tok and url:
            return {
                "id": sel_id,
                "media_storage_token": tok,
                "image_url": url,
                "source": src,
            }

    for c in getattr(post, "image_candidates", []) or []:
        cid = str(getattr(c, "id", "") or "").strip()
        if cid != sel_id:
            continue
        tok = str(getattr(c, "media_storage_token", "") or "").strip()
        url = str(getattr(c, "image_url", "") or "").strip()
        src = str(getattr(c, "source", "") or "").strip()
        if tok and url:
            return {
                "id": sel_id,
                "media_storage_token": tok,
                "image_url": url,
                "source": src,
            }
    return None


def resolve_publish_media(post: "Post") -> ResolvedPublishMedia:
    """
    Resolve final media for publishing from the current post row.

    Rules:
    - ``text_only``: no mandatory image; LinkedIn text-only UGC; Instagram caption-only path may
      still see ``instagram_public_image_url`` if present.
    - ``upload_image``: uploaded asset via token / ``image_url`` fetch for LinkedIn; public
      ``https`` ``image_url`` for Instagram.
    - ``ai_image``: same resolution path as upload (stored generated file + public URL).
    """
    eff = post_media_effective_dict(post)
    mm = normalize_media_mode(eff)
    caption = (post.content or "").strip()
    needs = post_needs_image_for_post(post)
    selected_id = str(getattr(post, "selected_post_image_candidate_id", "") or "").strip() or None
    selected_src: Optional[str] = None
    final_eff = dict(eff)

    if needs:
        c = _selected_candidate_media(post)
        if c is not None:
            final_eff["media_storage_token"] = c["media_storage_token"]
            final_eff["image_url"] = c["image_url"]
            selected_src = c.get("source") or None
        else:
            miss = (
                f"Publish blocked: post is in {mm} mode but has no final selected image candidate. "
                "Choose one image option for this post in planning before publishing."
            )
            return ResolvedPublishMedia(
                media_mode=mm,
                caption=caption,
                needs_image=True,
                linkedin_image_pair=None,
                linkedin_blocked_reason=miss,
                instagram_public_image_url=None,
                instagram_blocked_reason=miss,
                effective_media_extra=final_eff,
                selected_candidate_id=selected_id,
                selected_candidate_source=selected_src,
            )

    ig_url_raw = final_eff.get("image_url")
    ig_url = str(ig_url_raw).strip() if isinstance(ig_url_raw, str) and ig_url_raw.strip() else None

    if not needs:
        return ResolvedPublishMedia(
            media_mode=mm,
            caption=caption,
            needs_image=False,
            linkedin_image_pair=None,
            linkedin_blocked_reason=None,
            instagram_public_image_url=ig_url,
            instagram_blocked_reason=None,
            effective_media_extra=final_eff,
            selected_candidate_id=selected_id,
            selected_candidate_source=selected_src,
        )

    linkedin_pair = resolve_image_bytes_for_publish(final_eff)
    linkedin_err = None if linkedin_pair else _linkedin_image_missing_message(mm)

    ig_err: Optional[str] = None
    if not ig_url:
        ig_err = _instagram_missing_url_message(mm)
    else:
        hint = publish_graph_image_url_unusable_hint(ig_url)
        if hint:
            ig_err = f"Instagram publish blocked: {hint} (URL prefix: {ig_url[:96]!r}…)"

    return ResolvedPublishMedia(
        media_mode=mm,
        caption=caption,
        needs_image=True,
        linkedin_image_pair=linkedin_pair,
        linkedin_blocked_reason=linkedin_err,
        instagram_public_image_url=ig_url,
        instagram_blocked_reason=ig_err,
        effective_media_extra=final_eff,
        selected_candidate_id=selected_id,
        selected_candidate_source=selected_src,
    )
