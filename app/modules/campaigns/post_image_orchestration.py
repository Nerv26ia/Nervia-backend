"""
Sync normalized per-post image orchestration metadata from the effective media state.

Keeps ``post_image_candidates`` rows and ``Post.selected_post_image_candidate_id`` /
``image_generation_status`` / ``final_media_source`` aligned with ``extra_data`` + columns
used by publish resolution. Safe to call after any media mutation.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from app.modules.campaigns.post_image_domain import (
    FINAL_MEDIA_SOURCE_AI,
    FINAL_MEDIA_SOURCE_NONE,
    FINAL_MEDIA_SOURCE_UPLOAD,
    IMAGE_GENERATION_STATUS_IDLE,
    IMAGE_GENERATION_STATUS_READY,
    POST_IMAGE_CANDIDATE_SOURCE_AI,
    POST_IMAGE_CANDIDATE_SOURCE_UPLOADED,
)

if TYPE_CHECKING:
    from app.modules.campaigns.models import Post


def mark_post_text_only_planning_defaults(post: "Post") -> None:
    """
    After text-only plan generation: explicit text-only media + orchestration columns.

    Does not touch hashtags/link keys in ``extra_data``; only sets ``media_mode`` when absent
    or normalizes planning defaults.
    """
    from app.modules.posts.media_constants import MEDIA_MODE_TEXT_ONLY

    ex = dict(post.extra_data) if isinstance(post.extra_data, dict) else {}
    ex["media_mode"] = MEDIA_MODE_TEXT_ONLY
    post.extra_data = ex
    post.image_generation_status = IMAGE_GENERATION_STATUS_IDLE
    post.final_media_source = FINAL_MEDIA_SOURCE_NONE
    post.selected_post_image_candidate_id = None


def refresh_post_image_candidates_from_media_state(db: Session, post: "Post") -> None:
    """
    Rebuild ``post_image_candidates`` from the current effective media state (JSON + columns).

    Deletes existing candidate rows for the post, then inserts rows matching:
    - text-only / no image: no rows, clears selection, idle + none
    - upload: one row (uploaded), selected = that row
    - ai_image: one row per JSON variant (or single flat token/url), selected by selected_index
    """
    from app.modules.campaigns.models import PostImageCandidate
    from app.modules.posts.ai_image_variants import (
        VARIANT_GENERATION_BATCH_ID,
        ensure_variants_for_flat_ai_media,
        get_ai_image_selected_index,
        list_ai_image_variants,
    )
    from app.modules.posts.media_constants import (
        MEDIA_MODE_AI_IMAGE,
        MEDIA_MODE_TEXT_ONLY,
        MEDIA_MODE_UPLOAD_IMAGE,
    )
    from app.modules.posts.post_media_state import post_media_effective_dict

    db.query(PostImageCandidate).filter(PostImageCandidate.post_id == post.id).delete(
        synchronize_session=False
    )
    post.selected_post_image_candidate_id = None

    eff = post_media_effective_dict(post)
    mm = str(eff.get("media_mode") or "").strip().lower() or MEDIA_MODE_TEXT_ONLY
    tok_eff = str(eff.get("media_storage_token") or "").strip()
    url_eff = str(eff.get("image_url") or "").strip()

    if mm == MEDIA_MODE_TEXT_ONLY or (not tok_eff and not url_eff):
        post.image_generation_status = IMAGE_GENERATION_STATUS_IDLE
        post.final_media_source = FINAL_MEDIA_SOURCE_NONE
        db.flush()
        return

    if mm == MEDIA_MODE_UPLOAD_IMAGE:
        if tok_eff and url_eff:
            cid = str(uuid.uuid4())
            db.add(
                PostImageCandidate(
                    id=cid,
                    post_id=post.id,
                    display_order=0,
                    media_storage_token=tok_eff,
                    image_url=url_eff,
                    source=POST_IMAGE_CANDIDATE_SOURCE_UPLOADED,
                )
            )
            post.selected_post_image_candidate_id = cid
        post.image_generation_status = IMAGE_GENERATION_STATUS_READY
        post.final_media_source = FINAL_MEDIA_SOURCE_UPLOAD
        db.flush()
        return

    if mm == MEDIA_MODE_AI_IMAGE:
        ex = dict(post.extra_data) if isinstance(post.extra_data, dict) else {}
        ex = ensure_variants_for_flat_ai_media(ex)
        variants = list_ai_image_variants(ex)
        if not variants and tok_eff and url_eff:
            variants = [{"media_storage_token": tok_eff, "image_url": url_eff}]
        idx = get_ai_image_selected_index(ex, len(variants)) if variants else 0
        selected_id: str | None = None
        for i, v in enumerate(variants):
            cid = str(uuid.uuid4())
            batch = str(v.get(VARIANT_GENERATION_BATCH_ID) or "").strip() or None
            db.add(
                PostImageCandidate(
                    id=cid,
                    post_id=post.id,
                    display_order=i,
                    media_storage_token=v["media_storage_token"],
                    image_url=v["image_url"],
                    source=POST_IMAGE_CANDIDATE_SOURCE_AI,
                    generation_batch_id=batch,
                )
            )
            if i == idx:
                selected_id = cid
        post.selected_post_image_candidate_id = selected_id
        post.image_generation_status = IMAGE_GENERATION_STATUS_READY
        post.final_media_source = FINAL_MEDIA_SOURCE_AI
        db.flush()
        return

    post.image_generation_status = IMAGE_GENERATION_STATUS_IDLE
    post.final_media_source = FINAL_MEDIA_SOURCE_NONE
    db.flush()
