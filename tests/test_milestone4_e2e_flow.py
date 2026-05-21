"""
Milestone 4 / Checkpoint 16 — automated slice of the publish pipeline.

These tests mock outbound LinkedIn API calls. They do NOT replace manual / VPS validation for:
OAuth in a real browser, Instagram Graph quirks, Meta app review, or visibility on live platforms.

See repository docs: docs/MILESTONE4_E2E_VALIDATION.md
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.modules.campaigns.models import CampaignStatus, MonthlyPlan, Post, PostStatus
from app.modules.campaigns.service import CampaignService
from app.modules.publishing.campaign_service import CampaignPublishingService
from app.modules.publishing.models import PublicationExecutionLog, PublicationTaskStatus
from app.modules.publishing.schemas import CampaignDestinationAccountItem
from app.modules.publishing.task_service import PublishingTaskService
from app.modules.social.models import PlatformType, SocialAccount
from app.modules.social.publishers.base import PublishResult
from app.modules.social.publishers.linkedin_publisher import LinkedInPublisher

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def _linkedin_pair(db, tenant_id: str, client_id: str) -> tuple[SocialAccount, SocialAccount]:
    li_default = SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        client_id=client_id,
        platform=PlatformType.LINKEDIN,
        account_name="LI Default",
        account_id="urn:li:organization:1",
        access_token="test-access-token",
        is_active=True,
    )
    li_alt = SocialAccount(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        client_id=client_id,
        platform=PlatformType.LINKEDIN,
        account_name="LI Alt",
        is_active=True,
    )
    db.add_all([li_default, li_alt])
    db.commit()
    db.refresh(li_default)
    db.refresh(li_alt)
    return li_default, li_alt


def _scheduled_linkedin_post(
    db,
    *,
    campaign,
    when: datetime,
    status: PostStatus = PostStatus.SCHEDULED,
    social_account_id: str | None = None,
) -> Post:
    plan = MonthlyPlan(campaign_id=campaign.id, total_posts=1)
    db.add(plan)
    db.flush()
    post = Post(
        tenant_id=campaign.tenant_id,
        campaign_id=campaign.id,
        monthly_plan_id=plan.id,
        week_number=1,
        title="E2E",
        content="Hello from Milestone 4 automated test.",
        platform="linkedin",
        status=status,
        scheduled_at=when,
        social_account_id=social_account_id,
    )
    db.add(post)
    db.commit()
    db.refresh(post)
    return post


@pytest.fixture
def linkedin_publish_stub(monkeypatch):
    def _publish_text(self, content: str, account_id=None):
        return PublishResult(
            external_post_id="urn:li:ugcPost:stub-e2e",
            raw={"stub": True},
            http_status=201,
        )

    monkeypatch.setattr(LinkedInPublisher, "publish_text", _publish_text)


def test_milestone4_materialize_worker_publishes_and_writes_execution_log(
    db, linkedin_publish_stub
):
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="m4pub")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li_default, _li_alt = _linkedin_pair(db, campaign.tenant_id, client.id)
    CampaignPublishingService.set_publishing_accounts(
        db,
        campaign.id,
        agency.id,
        [
            CampaignDestinationAccountItem(
                social_account_id=li_default.id,
                platform="linkedin",
                is_default_for_platform=True,
            ),
        ],
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    post = _scheduled_linkedin_post(db, campaign=campaign, when=past, status=PostStatus.SCHEDULED)

    out = CampaignPublishingService.materialize_publication_tasks(db, campaign.id, agency.id)
    assert out["created"] == 1
    task_id = out["task_ids"][0]

    n = PublishingTaskService.process_due_batch(db, batch_size=5, worker_id="e2e-worker")
    assert n == 1

    db.refresh(campaign)
    assert campaign.status == CampaignStatus.COMPLETED

    db.refresh(post)
    task = PublishingTaskService._get_task_for_agency(db, task_id, agency.id)
    db.refresh(task)
    assert post.status == PostStatus.PUBLISHED
    assert post.published_post_id == "urn:li:ugcPost:stub-e2e"
    assert task.status == PublicationTaskStatus.PUBLISHED

    logs = (
        db.query(PublicationExecutionLog)
        .filter(PublicationExecutionLog.scheduled_publication_task_id == task_id)
        .all()
    )
    assert len(logs) >= 1
    success_rows = [r for r in logs if r.http_status == 201 and r.external_publication_id]
    assert success_rows


def test_milestone4_pause_retry_then_publish(db, linkedin_publish_stub):
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="m4pause")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li_default, _ = _linkedin_pair(db, campaign.tenant_id, client.id)
    CampaignPublishingService.set_publishing_accounts(
        db,
        campaign.id,
        agency.id,
        [
            CampaignDestinationAccountItem(
                social_account_id=li_default.id,
                platform="linkedin",
                is_default_for_platform=True,
            ),
        ],
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    post = _scheduled_linkedin_post(db, campaign=campaign, when=past)
    out = CampaignPublishingService.materialize_publication_tasks(db, campaign.id, agency.id)
    task_id = out["task_ids"][0]

    task = PublishingTaskService.pause_task(db, task_id, agency.id, actor_user_id=str(user.id))
    assert task.status == PublicationTaskStatus.PAUSED
    db.refresh(post)
    assert post.status == PostStatus.PAUSED

    PublishingTaskService.retry_task(db, task_id, agency.id, actor_user_id=str(user.id))
    db.refresh(post)
    assert post.status == PostStatus.SCHEDULED

    n = PublishingTaskService.process_due_batch(db, batch_size=5, worker_id="e2e-worker")
    assert n == 1
    db.refresh(post)
    assert post.status == PostStatus.PUBLISHED


def test_milestone4_cancel_prevents_publish(db, linkedin_publish_stub):
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="m4can")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li_default, _ = _linkedin_pair(db, campaign.tenant_id, client.id)
    CampaignPublishingService.set_publishing_accounts(
        db,
        campaign.id,
        agency.id,
        [
            CampaignDestinationAccountItem(
                social_account_id=li_default.id,
                platform="linkedin",
                is_default_for_platform=True,
            ),
        ],
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    post = _scheduled_linkedin_post(db, campaign=campaign, when=past)
    out = CampaignPublishingService.materialize_publication_tasks(db, campaign.id, agency.id)
    task_id = out["task_ids"][0]

    PublishingTaskService.cancel_task(db, task_id, agency.id, actor_user_id=str(user.id))
    db.refresh(post)
    assert post.status == PostStatus.CANCELED

    n = PublishingTaskService.process_due_batch(db, batch_size=5, worker_id="e2e-worker")
    assert n == 0
    db.refresh(post)
    assert post.status == PostStatus.CANCELED


def test_milestone4_materialize_is_idempotent(db):
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="m4idem")
    campaign = create_campaign_for_tests(db, agency_id=agency.id, user_id=user.id, client_id=client.id)
    li_default, _ = _linkedin_pair(db, campaign.tenant_id, client.id)
    CampaignPublishingService.set_publishing_accounts(
        db,
        campaign.id,
        agency.id,
        [
            CampaignDestinationAccountItem(
                social_account_id=li_default.id,
                platform="linkedin",
                is_default_for_platform=True,
            ),
        ],
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=2)
    _post = _scheduled_linkedin_post(db, campaign=campaign, when=past)

    first = CampaignPublishingService.materialize_publication_tasks(db, campaign.id, agency.id)
    second = CampaignPublishingService.materialize_publication_tasks(db, campaign.id, agency.id)
    assert first["created"] == 1
    assert second["created"] == 0
    assert second["skipped"] >= 1


def test_milestone4_cross_agency_cannot_load_campaign_or_task(db):
    _, agency_a, client_a, user_a = make_tenant_agency_client_user(db, email_prefix="m4a")
    _, agency_b, _client_b, _user_b = make_tenant_agency_client_user(db, email_prefix="m4b")
    campaign = create_campaign_for_tests(
        db, agency_id=agency_a.id, user_id=user_a.id, client_id=client_a.id
    )
    li_default, _ = _linkedin_pair(db, campaign.tenant_id, client_a.id)
    CampaignPublishingService.set_publishing_accounts(
        db,
        campaign.id,
        agency_a.id,
        [
            CampaignDestinationAccountItem(
                social_account_id=li_default.id,
                platform="linkedin",
                is_default_for_platform=True,
            ),
        ],
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    _scheduled_linkedin_post(db, campaign=campaign, when=past)
    out = CampaignPublishingService.materialize_publication_tasks(db, campaign.id, agency_a.id)
    task_id = out["task_ids"][0]

    with pytest.raises(HTTPException) as exc:
        CampaignService.get_campaign(db, campaign.id, agency_b.id)
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc2:
        PublishingTaskService.pause_task(db, task_id, agency_b.id)
    assert exc2.value.status_code == 404
