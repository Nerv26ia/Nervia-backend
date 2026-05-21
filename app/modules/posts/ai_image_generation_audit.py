"""
Append-only audit of AI image generation attempts on a single post (stored in ``extra_data``).

Does not affect publishing; complements ``generation_batch_id`` on variants / ``post_image_candidates``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

EXTRA_AI_IMAGE_GENERATION_AUDIT = "ai_image_generation_audit"
_MAX_AUDIT_ENTRIES = 30


def append_ai_image_generation_audit(
    extra: Dict[str, Any],
    *,
    action: str,
    candidate_count: int,
    generation_batch_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Return a copy of ``extra`` with one audit row appended (truncated to last ``_MAX_AUDIT_ENTRIES``).

    ``action`` examples: ``replace_all``, ``append``, ``replace_selected``, ``plan_attach``.
    """
    out = dict(extra)
    bid = str(generation_batch_id).strip() if generation_batch_id else None
    row: Dict[str, Any] = {
        "at": datetime.now(timezone.utc).isoformat(),
        "action": str(action),
        "candidate_count": max(0, int(candidate_count)),
        "generation_batch_id": bid,
    }
    log = out.get(EXTRA_AI_IMAGE_GENERATION_AUDIT)
    if not isinstance(log, list):
        log = []
    log = [*log, row]
    if len(log) > _MAX_AUDIT_ENTRIES:
        log = log[-_MAX_AUDIT_ENTRIES :]
    out[EXTRA_AI_IMAGE_GENERATION_AUDIT] = log
    return out
