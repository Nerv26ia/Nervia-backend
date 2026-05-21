"""Per-post AI image options: multiple stored files, one selected for publish."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from app.modules.posts.media_service import delete_post_media_file

EXTRA_AI_IMAGE_VARIANTS = "ai_image_variants"
EXTRA_AI_IMAGE_SELECTED_INDEX = "ai_image_selected_index"
# Optional per-variant: shared by all options from one generate run (mirrors DB column).
VARIANT_GENERATION_BATCH_ID = "generation_batch_id"


def _normalize_variant_item(item: Any) -> Optional[Dict[str, str]]:
    if not isinstance(item, dict):
        return None
    tok = str(item.get("media_storage_token") or "").strip()
    url = str(item.get("image_url") or "").strip()
    if tok and url:
        out: Dict[str, str] = {"media_storage_token": tok, "image_url": url}
        bid = item.get(VARIANT_GENERATION_BATCH_ID)
        if isinstance(bid, str) and bid.strip():
            out[VARIANT_GENERATION_BATCH_ID] = bid.strip()
        return out
    return None


def list_ai_image_variants(extra: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    if not extra or not isinstance(extra, dict):
        return []
    raw = extra.get(EXTRA_AI_IMAGE_VARIANTS)
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, str]] = []
    for item in raw:
        n = _normalize_variant_item(item)
        if n:
            out.append(n)
    return out


def get_ai_image_selected_index(extra: Optional[Dict[str, Any]], n_variants: int) -> int:
    if n_variants <= 0:
        return 0
    if not extra or not isinstance(extra, dict):
        return 0
    idx = extra.get(EXTRA_AI_IMAGE_SELECTED_INDEX)
    if isinstance(idx, int) and 0 <= idx < n_variants:
        return idx
    return 0


def _collect_tokens_from_extra(extra: Optional[Dict[str, Any]]) -> Set[str]:
    tokens: Set[str] = set()
    if not extra or not isinstance(extra, dict):
        return tokens
    for v in list_ai_image_variants(extra):
        tokens.add(v["media_storage_token"])
    t = str(extra.get("media_storage_token") or "").strip()
    if t:
        tokens.add(t)
    return tokens


def delete_all_post_media_tokens_from_extra(extra: Optional[Dict[str, Any]]) -> None:
    for tok in _collect_tokens_from_extra(extra):
        delete_post_media_file(tok)


def strip_ai_image_variant_metadata(extra: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(extra) if isinstance(extra, dict) else {}
    out.pop(EXTRA_AI_IMAGE_VARIANTS, None)
    out.pop(EXTRA_AI_IMAGE_SELECTED_INDEX, None)
    return out


def ensure_variants_for_flat_ai_media(extra: Dict[str, Any]) -> Dict[str, Any]:
    """
    If we have ai_image flat token/url but no variants list, treat as a single option
    so downstream selection logic stays consistent.
    """
    variants = list_ai_image_variants(extra)
    if variants:
        return extra
    tok = str(extra.get("media_storage_token") or "").strip()
    url = str(extra.get("image_url") or "").strip()
    mm = str(extra.get("media_mode") or "").strip().lower()
    if tok and url and mm == "ai_image":
        out = dict(extra)
        out[EXTRA_AI_IMAGE_VARIANTS] = [{"media_storage_token": tok, "image_url": url}]
        out[EXTRA_AI_IMAGE_SELECTED_INDEX] = 0
        return out
    return extra


def apply_selected_variant_to_flat_fields(extra: Dict[str, Any]) -> Dict[str, Any]:
    """Set top-level image_url / media_storage_token from selected variant entry."""
    ex = ensure_variants_for_flat_ai_media(extra)
    variants = list_ai_image_variants(ex)
    if not variants:
        return ex
    idx = get_ai_image_selected_index(ex, len(variants))
    sel = variants[idx]
    out = dict(ex)
    out["image_url"] = sel["image_url"]
    out["media_storage_token"] = sel["media_storage_token"]
    out[EXTRA_AI_IMAGE_SELECTED_INDEX] = idx
    out[EXTRA_AI_IMAGE_VARIANTS] = variants
    return out


def build_extra_with_ai_variants(
    existing: Optional[Dict[str, Any]],
    *,
    media_mode: str,
    variants: List[Dict[str, str]],
    selected_index: int,
    ai_image_prompt: str,
) -> Dict[str, Any]:
    if not variants:
        raise ValueError("variants must be non-empty")
    idx = max(0, min(selected_index, len(variants) - 1))
    sel = variants[idx]
    base: Dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    out = dict(base)
    out["media_mode"] = media_mode
    out["image_url"] = sel["image_url"]
    out["media_storage_token"] = sel["media_storage_token"]
    out["ai_image_prompt"] = ai_image_prompt
    out[EXTRA_AI_IMAGE_VARIANTS] = variants
    out[EXTRA_AI_IMAGE_SELECTED_INDEX] = idx
    return out
