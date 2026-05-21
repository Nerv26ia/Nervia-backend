"""Campaign publishing destinations: defaults validation and post override resolution."""

import uuid

import pytest
from fastapi import HTTPException

from app.modules.campaigns.models import MonthlyPlan, Post, PostStatus
from app.modules.publishing.campaign_service import CampaignPublishingService
from app.modules.publishing.schemas import CampaignDestinationAccountItem
from app.modules.social.models import PlatformType, SocialAccount

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _linkedin_accounts(db, tenant_id: str, client_id: str) -> tuple[SocialAccount, SocialAccount]:
    a1 = SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        client_id=client_id,
        platform=PlatformType.LINKEDIN,
        account_name="LI One",
        is_active=True,
    )
    a2 = SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        client_id=client_id,
        platform=PlatformType.LINKEDIN,
        account_name="LI Two",
        is_active=True,
    )
    db.add_all([a1, a2])
    db.commit()
    db.refresh(a1)
    db.refresh(a2)
    return a1, a2


def test_set_publishing_accounts_rejects_zero_defaults_for_platform(db):
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="cp4zero")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li1, li2 = _linkedin_accounts(db, tenant.id, client.id)
    items = [
        CampaignDestinationAccountItem(
            social_account_id=li1.id, platform="linkedin", is_default_for_platform=False
        ),
        CampaignDestinationAccountItem(
            social_account_id=li2.id, platform="linkedin", is_default_for_platform=False
        ),
    ]
    with pytest.raises(HTTPException) as exc:
        CampaignPublishingService.set_publishing_accounts(db, campaign.id, agency.id, items)
    assert exc.value.status_code == 400
    assert "defaults" in str(exc.value.detail).lower() or "default" in str(exc.value.detail).lower()


def test_set_publishing_accounts_rejects_two_defaults_for_platform(db):
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="cp4two")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li1, li2 = _linkedin_accounts(db, tenant.id, client.id)
    items = [
        CampaignDestinationAccountItem(
            social_account_id=li1.id, platform="linkedin", is_default_for_platform=True
        ),
        CampaignDestinationAccountItem(
            social_account_id=li2.id, platform="linkedin", is_default_for_platform=True
        ),
    ]
    with pytest.raises(HTTPException) as exc:
        CampaignPublishingService.set_publishing_accounts(db, campaign.id, agency.id, items)
    assert exc.value.status_code == 400


def test_set_publishing_accounts_single_default_ok(db):
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="cp4ok")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li1, li2 = _linkedin_accounts(db, tenant.id, client.id)
    items = [
        CampaignDestinationAccountItem(
            social_account_id=li1.id, platform="linkedin", is_default_for_platform=True
        ),
        CampaignDestinationAccountItem(
            social_account_id=li2.id, platform="linkedin", is_default_for_platform=False
        ),
    ]
    rows = CampaignPublishingService.set_publishing_accounts(db, campaign.id, agency.id, items)
    assert len(rows) == 2
    assert sum(1 for r in rows if r.is_default_for_platform) == 1


def test_resolve_override_rejects_platform_mismatch(db):
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="cp4plat")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    ig = SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=tenant.id,
        client_id=client.id,
        platform=PlatformType.INSTAGRAM,
        account_name="IG",
        is_active=True,
    )
    db.add(ig)
    plan = MonthlyPlan(campaign_id=campaign.id)
    db.add(plan)
    db.flush()
    post = Post(
        tenant_id=campaign.tenant_id,
        campaign_id=campaign.id,
        monthly_plan_id=plan.id,
        week_number=1,
        title="T",
        content="body",
        platform="linkedin",
        status=PostStatus.GENERATED,
        social_account_id=ig.id,
    )
    db.add(post)
    db.commit()
    db.refresh(campaign)
    db.refresh(post)

    sid, reason = CampaignPublishingService._resolve_social_account_id(db, campaign, post)
    assert sid is None
    assert reason and "platform" in reason.lower()
