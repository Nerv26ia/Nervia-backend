"""Audit trail for per-post AI image generation (extra_data.ai_image_generation_audit)."""

from app.modules.posts.ai_image_generation_audit import (
    EXTRA_AI_IMAGE_GENERATION_AUDIT,
    append_ai_image_generation_audit,
)


def test_append_audit_truncates():
    ex: dict = {}
    for i in range(35):
        ex = append_ai_image_generation_audit(
            ex, action="append", candidate_count=1, generation_batch_id=f"b{i}"
        )
    log = ex.get(EXTRA_AI_IMAGE_GENERATION_AUDIT)
    assert isinstance(log, list)
    assert len(log) == 30
    assert log[-1]["action"] == "append"
    assert log[-1]["generation_batch_id"] == "b34"


def test_append_preserves_other_keys():
    ex = {"hashtags": ["#x"], "media_mode": "ai_image"}
    out = append_ai_image_generation_audit(
        ex, action="replace_all", candidate_count=3, generation_batch_id="abatch"
    )
    assert out["hashtags"] == ["#x"]
    assert len(out[EXTRA_AI_IMAGE_GENERATION_AUDIT]) == 1
    assert out[EXTRA_AI_IMAGE_GENERATION_AUDIT][0]["candidate_count"] == 3
