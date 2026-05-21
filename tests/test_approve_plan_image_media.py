"""Plan approval: image-mode posts must pass the same publish-time media resolution as workers."""

import pytest
from fastapi import HTTPException

from app.modules.campaigns.models import (
    CampaignStatus,
    MonthlyPlan,
    Post,
    PostPlatform,
    PostStatus,
)
from app.modules.campaigns.service import CampaignService

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _base_post(db, *, platform: str, media_mode: str, image_url: str | None, extra_data: dict):
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="apimg")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    campaign.status = CampaignStatus.PLANNING_EDITING
    plan = MonthlyPlan(campaign_id=campaign.id, total_posts=1)
    db.add(plan)
    db.flush()
    post = Post(
        tenant_id=campaign.tenant_id,
        campaign_id=campaign.id,
        monthly_plan_id=plan.id,
        week_number=1,
        title="T",
        content="Caption for approval",
        platform=platform,
        status=PostStatus.GENERATED,
        media_mode=media_mode,
        image_url=image_url,
        extra_data=extra_data,
    )
    db.add(post)
    db.commit()
    db.refresh(campaign)
    db.refresh(post)
    return agency, campaign, post


def test_approve_rejects_instagram_upload_image_with_http_url(db):
    agency, campaign, _post = _base_post(
        db,
        platform=PostPlatform.INSTAGRAM.value,
        media_mode="upload_image",
        image_url="http://cdn.example.com/x.jpg",
        extra_data={
            "media_mode": "upload_image",
            "image_url": "http://cdn.example.com/x.jpg",
        },
    )
    with pytest.raises(HTTPException) as exc:
        CampaignService.approve_plan(db, campaign.id, agency.id)
    assert exc.value.status_code == 400
    detail = str(exc.value.detail).lower()
    assert "instagram" in detail
    assert "post" in detail


def test_approve_rejects_linkedin_image_mode_missing_bytes(db):
    agency, campaign, _post = _base_post(
        db,
        platform=PostPlatform.LINKEDIN.value,
        media_mode="upload_image",
        image_url=None,
        extra_data={"media_mode": "upload_image"},
    )
    with pytest.raises(HTTPException) as exc:
        CampaignService.approve_plan(db, campaign.id, agency.id)
    assert exc.value.status_code == 400
    assert "linkedin" in str(exc.value.detail).lower()


def test_approve_allows_linkedin_text_only_without_image(db):
    agency, campaign, _post = _base_post(
        db,
        platform=PostPlatform.LINKEDIN.value,
        media_mode="text_only",
        image_url=None,
        extra_data={"media_mode": "text_only"},
    )
    CampaignService.approve_plan(db, campaign.id, agency.id)
