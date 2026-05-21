"""Checkpoint 5: plan approval validates content/platform; preserves destinations; edit locks."""

import uuid

import pytest
from fastapi import HTTPException

from app.modules.campaigns.models import (
    CampaignStatus,
    MonthlyPlan,
    Post,
    PostStatus,
    PostPlatform,
)
from app.modules.campaigns.service import CampaignService
from app.modules.social.models import PlatformType, SocialAccount

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _campaign_with_plan_and_posts(db, *, post_content="Hello", post_status=PostStatus.GENERATED):
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="cp5")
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
        content=post_content,
        platform=PostPlatform.LINKEDIN.value,
        status=post_status,
    )
    db.add(post)
    db.commit()
    db.refresh(campaign)
    db.refresh(post)
    return agency, campaign, post


def test_approve_plan_rejects_empty_content(db):
    agency, campaign, _post = _campaign_with_plan_and_posts(db, post_content="   ")
    with pytest.raises(HTTPException) as exc:
        CampaignService.approve_plan(db, campaign.id, agency.id)
    assert exc.value.status_code == 400
    assert "empty content" in str(exc.value.detail).lower()


def test_approve_plan_rejects_missing_platform(db):
    agency, campaign, post = _campaign_with_plan_and_posts(db, post_content="Body")
    post.platform = None
    db.commit()
    with pytest.raises(HTTPException) as exc:
        CampaignService.approve_plan(db, campaign.id, agency.id)
    assert exc.value.status_code == 400
    assert "platform" in str(exc.value.detail).lower()


def test_approve_plan_skips_canceled_preserves_social_account(db):
    agency, campaign, post = _campaign_with_plan_and_posts(db, post_content="Keep me")
    acc = SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=campaign.tenant_id,
        client_id=campaign.client_id,
        platform=PlatformType.LINKEDIN,
        account_name="Dest",
        is_active=True,
    )
    db.add(acc)
    db.flush()
    post.social_account_id = acc.id
    canceled = Post(
        tenant_id=campaign.tenant_id,
        campaign_id=campaign.id,
        monthly_plan_id=post.monthly_plan_id,
        week_number=1,
        title="X",
        content="Canceled body",
        platform=PostPlatform.LINKEDIN.value,
        status=PostStatus.CANCELED,
    )
    db.add(canceled)
    db.commit()
    db.refresh(post)
    db.refresh(canceled)

    CampaignService.approve_plan(db, campaign.id, agency.id)
    db.refresh(post)
    db.refresh(canceled)
    assert post.status == PostStatus.APPROVED_FINAL
    assert post.social_account_id == acc.id
    assert canceled.status == PostStatus.CANCELED


def test_update_post_rejects_when_campaign_scheduled(db):
    agency, campaign, post = _campaign_with_plan_and_posts(db, post_content="Body")
    post.status = PostStatus.APPROVED_FINAL
    campaign.status = CampaignStatus.SCHEDULED
    db.commit()

    with pytest.raises(HTTPException) as exc:
        CampaignService.update_post(db, post.id, agency.id, title="New title")
    assert exc.value.status_code == 400
