"""generate-plan with include_ai_images attaches ai_image media to each new post."""

import pytest

from app import config as app_config
from app.modules.ai.service import AIService
from app.modules.campaigns.models import CampaignStatus, PostImageCandidate, PostStatus
from app.modules.campaigns.post_image_domain import (
    FINAL_MEDIA_SOURCE_AI,
    FINAL_MEDIA_SOURCE_NONE,
    IMAGE_GENERATION_STATUS_IDLE,
    IMAGE_GENERATION_STATUS_READY,
)
from app.modules.campaigns.schemas import ChannelConfig, GeneratePlanRequest
from app.modules.campaigns.service import CampaignService
from app.modules.posts.media_constants import MEDIA_MODE_AI_IMAGE, MEDIA_MODE_TEXT_ONLY

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _fake_monthly_posts(*args, **kwargs):
    return [
        {
            "week_number": 1,
            "platform": "linkedin",
            "title": "Title one",
            "content": "Caption body for the post.",
            "hashtags": ["#Test"],
            "link": "",
            "campaign_goal_tag": "awareness",
            "content_objective": "education",
        }
    ]


@pytest.fixture
def _png_bytes():
    return bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 40


def test_generate_plan_include_ai_images_sets_ai_mode(db, monkeypatch, tmp_path, _png_bytes):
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
        staticmethod(_fake_monthly_posts),
    )

    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="gpimg")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    assert campaign.status == CampaignStatus.DRAFT

    req = GeneratePlanRequest(
        channels=[ChannelConfig(name="linkedin", posts_per_week=1)],
        include_ai_images=True,
    )
    out = CampaignService.generate_plan(db, campaign.id, agency.id, req)
    assert len(out.plan.posts) == 1
    p = out.plan.posts[0]
    assert p.media_mode == MEDIA_MODE_AI_IMAGE
    assert p.image_url and str(p.image_url).startswith("https://app.test/")
    assert p.status == PostStatus.GENERATED
    assert p.image_generation_status == IMAGE_GENERATION_STATUS_READY
    assert p.final_media_source == FINAL_MEDIA_SOURCE_AI
    assert p.selected_post_image_candidate_id
    assert db.query(PostImageCandidate).filter(PostImageCandidate.post_id == p.id).count() == 1


def test_generate_plan_text_only_sets_per_post_orchestration(db, monkeypatch):
    monkeypatch.setattr(
        AIService,
        "generate_monthly_plan_posts",
        staticmethod(_fake_monthly_posts),
    )
    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="gptxt")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    req = GeneratePlanRequest(
        channels=[ChannelConfig(name="linkedin", posts_per_week=1)],
        include_ai_images=False,
    )
    out = CampaignService.generate_plan(db, campaign.id, agency.id, req)
    p = out.plan.posts[0]
    assert p.media_mode == MEDIA_MODE_TEXT_ONLY
    assert p.image_generation_status == IMAGE_GENERATION_STATUS_IDLE
    assert p.final_media_source == FINAL_MEDIA_SOURCE_NONE
    assert p.selected_post_image_candidate_id is None
    assert db.query(PostImageCandidate).filter(PostImageCandidate.post_id == p.id).count() == 0
    ex = p.extra_data or {}
    assert ex.get("hashtags") == ["#Test"]
    assert ex.get("media_mode") == MEDIA_MODE_TEXT_ONLY
    assert p.ai_image_prompt and len(p.ai_image_prompt) > 80
    assert "Title one" in p.ai_image_prompt
    assert "#Test" not in p.ai_image_prompt


def _fake_two_posts_for_prompts(*args, **kwargs):
    return [
        {
            "week_number": 1,
            "platform": "linkedin",
            "title": "Why annual checkups matter",
            "content": "Education copy about prevention. #Health #Tips",
            "hashtags": ["#Health"],
            "link": "https://example.com/book",
            "campaign_goal_tag": "awareness",
            "content_objective": "education",
        },
        {
            "week_number": 1,
            "platform": "instagram",
            "title": "20% off premium kits this week",
            "content": "Shop the bundle — limited time. #sale #deal",
            "hashtags": ["#sale"],
            "link": "",
            "campaign_goal_tag": "sales",
            "content_objective": "product_promotion",
        },
    ]


def test_generate_plan_text_only_distinct_ai_image_prompts_per_post(db, monkeypatch):
    monkeypatch.setattr(
        AIService,
        "generate_monthly_plan_posts",
        staticmethod(_fake_two_posts_for_prompts),
    )
    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="gptxt2")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    req = GeneratePlanRequest(
        channels=[ChannelConfig(name="linkedin", posts_per_week=2)],
        include_ai_images=False,
    )
    out = CampaignService.generate_plan(db, campaign.id, agency.id, req)
    assert len(out.plan.posts) == 2
    a, b = out.plan.posts[0], out.plan.posts[1]
    assert a.ai_image_prompt != b.ai_image_prompt
    assert "checkups" in a.ai_image_prompt.lower() or "prevention" in a.ai_image_prompt.lower()
    assert "bundle" in b.ai_image_prompt.lower() or "kits" in b.ai_image_prompt.lower()
    assert "#sale" not in b.ai_image_prompt and "#deal" not in b.ai_image_prompt
    assert "example.com" not in a.ai_image_prompt


def test_generate_plan_include_ai_images_three_variants(db, monkeypatch, tmp_path, _png_bytes):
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
        staticmethod(_fake_monthly_posts),
    )

    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="gpimg3")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    req = GeneratePlanRequest(
        channels=[ChannelConfig(name="linkedin", posts_per_week=1)],
        include_ai_images=True,
        ai_image_variants_per_post=3,
    )
    out = CampaignService.generate_plan(db, campaign.id, agency.id, req)
    p = out.plan.posts[0]
    ex = p.extra_data or {}
    assert isinstance(ex.get("ai_image_variants"), list)
    assert len(ex["ai_image_variants"]) == 3
    assert ex.get("ai_image_selected_index") == 0
    assert p.media_mode == MEDIA_MODE_AI_IMAGE
    assert p.image_generation_status == IMAGE_GENERATION_STATUS_READY
    assert p.final_media_source == FINAL_MEDIA_SOURCE_AI
    assert p.selected_post_image_candidate_id
    assert db.query(PostImageCandidate).filter(PostImageCandidate.post_id == p.id).count() == 3
    rows = db.query(PostImageCandidate).filter(PostImageCandidate.post_id == p.id).all()
    batch_ids = {r.generation_batch_id for r in rows}
    assert len(batch_ids) == 1
    assert all(r.generation_batch_id for r in rows)


def test_generate_plan_include_ai_images_requires_api_key(db, monkeypatch):
    monkeypatch.setattr(app_config.settings, "APP_PUBLIC_API_URL", "https://app.test")
    monkeypatch.setattr(app_config.settings, "AI_API_KEY", "")
    monkeypatch.setattr(
        AIService,
        "generate_monthly_plan_posts",
        staticmethod(_fake_monthly_posts),
    )

    _tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="gpimg2")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    req = GeneratePlanRequest(
        channels=[ChannelConfig(name="linkedin", posts_per_week=1)],
        include_ai_images=True,
    )
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        CampaignService.generate_plan(db, campaign.id, agency.id, req)
    assert exc.value.status_code == 400
    assert "AI_API_KEY" in str(exc.value.detail)
