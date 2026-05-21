"""Tests for schedule-auto (service layer; no JWT — uses DB session directly)."""

import pytest
from fastapi import HTTPException

from app.modules.campaigns.models import CampaignStatus, MonthlyPlan, Post, PostStatus
from app.modules.campaigns.service import CampaignService

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _add_plan_and_posts(db, campaign, *, num_posts=3, status=PostStatus.APPROVED_FINAL):
    plan = MonthlyPlan(
        campaign_id=campaign.id,
        total_posts=num_posts,
    )
    db.add(plan)
    db.flush()
    for i in range(num_posts):
        post = Post(
            tenant_id=campaign.tenant_id,
            campaign_id=campaign.id,
            monthly_plan_id=plan.id,
            week_number=1,
            title=f"Post {i + 1}",
            content="Test content",
            platform="linkedin",
            status=status,
        )
        db.add(post)
    db.commit()
    db.refresh(campaign)
    return plan


def _setup_planning_approved_campaign(db):
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="sched")
    campaign = create_campaign_for_tests(
        db,
        agency_id=agency.id,
        user_id=user.id,
        client_id=client.id,
        name="Schedule Auto Campaign",
        description="Schedule auto test",
    )
    campaign.status = CampaignStatus.PLANNING_APPROVED
    db.commit()
    db.refresh(campaign)
    return agency, campaign


def test_schedule_auto_uses_default_windows_when_no_custom_windows(db):
    """
    Campaign has planning_approved + approved_final posts and no custom windows.
    Expect schedule_auto to succeed using default LinkedIn windows.
    """
    agency, campaign = _setup_planning_approved_campaign(db)
    _add_plan_and_posts(db, campaign, num_posts=3, status=PostStatus.APPROVED_FINAL)

    debug = CampaignService.schedule_auto_campaign_debug(db, campaign.id, agency.id, None)

    assert debug.get("success") is True
    assert debug.get("approved_final_count") == 3
    assert debug.get("assigned_count") == 3
    wu = debug.get("window_usage") or {}
    assert wu.get("linkedin", {}).get("default_windows") is True
    assert wu.get("linkedin", {}).get("custom_windows") is False


def test_schedule_auto_returns_422_when_no_approved_posts(db):
    """Campaign has only generated posts — cannot auto-schedule."""
    agency, campaign = _setup_planning_approved_campaign(db)
    _add_plan_and_posts(db, campaign, num_posts=2, status=PostStatus.GENERATED)

    with pytest.raises(HTTPException) as exc_info:
        CampaignService.schedule_auto_campaign(db, campaign.id, agency.id, None)

    assert exc_info.value.status_code == 422
    assert "approved_final" in str(exc_info.value.detail).lower()


def test_schedule_auto_returns_409_for_invalid_campaign_status(db):
    """Campaign must be planning_approved (or scheduled) for auto-scheduling."""
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="sched409")
    campaign = create_campaign_for_tests(
        db,
        agency_id=agency.id,
        user_id=user.id,
        client_id=client.id,
        name="Draft Campaign",
    )
    assert campaign.status == CampaignStatus.DRAFT
    _add_plan_and_posts(db, campaign, num_posts=1, status=PostStatus.APPROVED_FINAL)

    with pytest.raises(HTTPException) as exc_info:
        CampaignService.schedule_auto_campaign(db, campaign.id, agency.id, None)

    assert exc_info.value.status_code == 409
    assert "valid status" in str(exc_info.value.detail).lower()
