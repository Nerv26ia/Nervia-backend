"""Per-post AI image: multiple candidates per request + generation_batch_id."""

import pytest

from app import config as app_config
from app.modules.ai.service import AIService
from app.modules.campaigns.models import PostImageCandidate
from app.modules.campaigns.schemas import ChannelConfig, GeneratePlanRequest
from app.modules.campaigns.service import CampaignService
from app.modules.posts.ai_image_variants import VARIANT_GENERATION_BATCH_ID

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _fake_one_post(*args, **kwargs):
    return [
        {
            "week_number": 1,
            "platform": "linkedin",
            "title": "Title one",
            "content": "Caption body for the post.",
            "hashtags": [],
            "link": "",
            "campaign_goal_tag": "awareness",
            "content_objective": "education",
        }
    ]


@pytest.fixture
def _png_bytes():
    return bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 40


def test_apply_post_ai_image_replace_all_candidate_count(db, monkeypatch, tmp_path, _png_bytes):
    monkeypatch.setattr(app_config.settings, "APP_PUBLIC_API_URL", "https://app.test")
    monkeypatch.setattr(app_config.settings, "AI_API_KEY", "sk-test-key")
    monkeypatch.setattr(
        "app.modules.posts.media_service.post_media_storage_dir",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "app.modules.ai.image_gen.generate_image_bytes",
        lambda **kw: (_png_bytes, "image/png"),
    )
    monkeypatch.setattr(
        AIService,
        "generate_monthly_plan_posts",
        staticmethod(_fake_one_post),
    )

    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="multiimg")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    CampaignService.generate_plan(
        db,
        campaign.id,
        agency.id,
        GeneratePlanRequest(
            channels=[ChannelConfig(name="linkedin", posts_per_week=1)],
            include_ai_images=False,
        ),
    )
    from app.modules.campaigns.models import MonthlyPlan

    plan = db.query(MonthlyPlan).filter(MonthlyPlan.campaign_id == campaign.id).first()
    post = plan.posts[0]
    post_id = post.id

    CampaignService.apply_post_ai_image(
        db,
        post_id,
        agency.id,
        mode="replace_all",
        candidate_count=3,
    )
    db.expire_all()
    post2 = CampaignService.load_post_for_content_mutation(db, post_id, agency.id)
    ex = post2.extra_data or {}
    var = ex.get("ai_image_variants") or []
    assert len(var) == 3
    bids = {v.get(VARIANT_GENERATION_BATCH_ID) for v in var if isinstance(v, dict)}
    assert len(bids) == 1
    batch = next(iter(bids))
    assert batch

    rows = db.query(PostImageCandidate).filter(PostImageCandidate.post_id == post_id).all()
    assert len(rows) == 3
    assert {r.generation_batch_id for r in rows} == {batch}


def test_apply_post_ai_image_append_two_batches_distinct_ids(db, monkeypatch, tmp_path, _png_bytes):
    monkeypatch.setattr(app_config.settings, "APP_PUBLIC_API_URL", "https://app.test")
    monkeypatch.setattr(app_config.settings, "AI_API_KEY", "sk-test-key")
    monkeypatch.setattr(
        "app.modules.posts.media_service.post_media_storage_dir",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "app.modules.ai.image_gen.generate_image_bytes",
        lambda **kw: (_png_bytes, "image/png"),
    )
    monkeypatch.setattr(
        AIService,
        "generate_monthly_plan_posts",
        staticmethod(_fake_one_post),
    )

    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="multiap")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    CampaignService.generate_plan(
        db,
        campaign.id,
        agency.id,
        GeneratePlanRequest(
            channels=[ChannelConfig(name="linkedin", posts_per_week=1)],
            include_ai_images=False,
        ),
    )
    from app.modules.campaigns.models import MonthlyPlan

    plan = db.query(MonthlyPlan).filter(MonthlyPlan.campaign_id == campaign.id).first()
    post_id = plan.posts[0].id

    CampaignService.apply_post_ai_image(
        db, post_id, agency.id, mode="replace_all", candidate_count=2
    )
    CampaignService.apply_post_ai_image(
        db, post_id, agency.id, mode="append", candidate_count=2
    )
    db.expire_all()
    post2 = CampaignService.load_post_for_content_mutation(db, post_id, agency.id)
    ex = post2.extra_data or {}
    var = ex.get("ai_image_variants") or []
    assert len(var) == 4
    bids = [v.get(VARIANT_GENERATION_BATCH_ID) for v in var if isinstance(v, dict)]
    assert len(set(bids)) == 2

    rows = db.query(PostImageCandidate).filter(PostImageCandidate.post_id == post_id).all()
    assert len(rows) == 4
    assert len({r.generation_batch_id for r in rows}) == 2

    ex = post2.extra_data or {}
    audit = ex.get("ai_image_generation_audit")
    assert isinstance(audit, list) and len(audit) >= 2
    assert audit[-1]["action"] == "append"
    assert audit[-2]["action"] == "replace_all"
