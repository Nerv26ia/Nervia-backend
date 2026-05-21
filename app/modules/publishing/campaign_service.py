"""Campaign destination accounts and materialize publication tasks."""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.modules.campaigns.models import Campaign, MonthlyPlan, Post, PostStatus
from app.modules.campaigns.service import CampaignService
from app.modules.publishing.models import (
    CampaignSocialAccount,
    PublicationTaskStatus,
    ScheduledPublicationTask,
)
from app.modules.publishing.schemas import (
    CampaignDestinationAccountItem,
    CampaignPublishingAccountResponse,
)
from app.modules.social.models import SocialAccount
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


def _idempotency_key(
    tenant_id: str,
    post_id: str,
    social_account_id: str,
    scheduled_at: datetime,
) -> str:
    raw = f"{tenant_id}:{post_id}:{social_account_id}:{scheduled_at.isoformat()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _scheduled_at_utc(dt: datetime) -> datetime:
    """Normalize ORM datetimes (e.g. SQLite naive) for comparison with timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CampaignPublishingService:
    @staticmethod
    def _validate_social_for_campaign(
        db: Session,
        campaign: Campaign,
        social_account_id: str,
    ) -> SocialAccount:
        acc = (
            db.query(SocialAccount)
            .filter(
                SocialAccount.id == social_account_id,
                SocialAccount.tenant_id == campaign.tenant_id,
            )
            .first()
        )
        if not acc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Social account not found")
        if acc.client_id and acc.client_id != campaign.client_id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="Social account does not belong to this campaign's client",
            )
        if not acc.client_id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="Social account must be linked to a client before use in campaigns",
            )
        return acc

    @staticmethod
    def set_publishing_accounts(
        db: Session,
        campaign_id: str,
        agency_id: str,
        items: List[CampaignDestinationAccountItem],
    ) -> List[CampaignPublishingAccountResponse]:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        db.query(CampaignSocialAccount).filter(
            CampaignSocialAccount.campaign_id == campaign.id
        ).delete()
        db.flush()

        out: List[CampaignSocialAccount] = []
        for item in items:
            acc = CampaignPublishingService._validate_social_for_campaign(
                db, campaign, item.social_account_id
            )
            plat = item.platform.lower()
            if acc.platform.value != plat:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail=f"Account platform {acc.platform.value} does not match {plat}",
                )
            row = CampaignSocialAccount(
                id=str(uuid.uuid4()),
                tenant_id=campaign.tenant_id,
                campaign_id=campaign.id,
                social_account_id=acc.id,
                platform=plat,
                is_default_for_platform=item.is_default_for_platform,
            )
            db.add(row)
            out.append(row)

        by_platform: dict[str, list[CampaignDestinationAccountItem]] = {}
        for item in items:
            by_platform.setdefault(item.platform.lower(), []).append(item)
        for plat, group in by_platform.items():
            if not group:
                continue
            defaults_count = sum(1 for x in group if x.is_default_for_platform)
            if defaults_count != 1:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Exactly one default account required per platform with configured "
                        f"destinations ({plat}: {defaults_count} defaults)"
                    ),
                )

        db.commit()
        for r in out:
            db.refresh(r)
        return [CampaignPublishingAccountResponse.model_validate(r) for r in out]

    @staticmethod
    def get_publishing_accounts(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> List[CampaignPublishingAccountResponse]:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        rows = (
            db.query(CampaignSocialAccount)
            .filter(CampaignSocialAccount.campaign_id == campaign.id)
            .all()
        )
        return [CampaignPublishingAccountResponse.model_validate(r) for r in rows]

    @staticmethod
    def _resolve_social_account_id(
        db: Session,
        campaign: Campaign,
        post: Post,
    ) -> Tuple[Optional[str], Optional[str]]:
        """Return (social_account_id, skip_reason)."""
        raw = post.platform
        if raw is None:
            plat = ""
        elif hasattr(raw, "value"):
            plat = str(raw.value).strip().lower()
        else:
            plat = str(raw).strip().lower()
        if plat not in ("linkedin", "instagram"):
            return None, f"post {post.id} has no valid platform"
        if post.social_account_id:
            acc = (
                db.query(SocialAccount)
                .filter(
                    SocialAccount.id == post.social_account_id,
                    SocialAccount.tenant_id == campaign.tenant_id,
                )
                .first()
            )
            if not acc:
                return None, f"override social account not found for post {post.id}"
            if acc.client_id != campaign.client_id:
                return None, f"override social account client mismatch for post {post.id}"
            acc_plat = acc.platform.value if hasattr(acc.platform, "value") else str(acc.platform)
            if acc_plat.strip().lower() != plat:
                return (
                    None,
                    f"override social account platform {acc_plat} does not match post platform "
                    f"{plat} (post {post.id})",
                )
            return acc.id, None

        row = (
            db.query(CampaignSocialAccount)
            .filter(
                CampaignSocialAccount.campaign_id == campaign.id,
                CampaignSocialAccount.platform == plat,
                CampaignSocialAccount.is_default_for_platform.is_(True),
            )
            .first()
        )
        if not row:
            return None, f"no default destination for platform {plat} (post {post.id})"
        return row.social_account_id, None

    @staticmethod
    def resolve_campaign_for_post(db: Session, tenant_id: str, post: Post) -> Optional[Campaign]:
        """Campaign that owns this post (direct link or via monthly plan)."""
        cid = post.campaign_id
        if not cid and post.monthly_plan_id:
            mp = (
                getattr(post, "monthly_plan", None)
                or db.query(MonthlyPlan).filter(MonthlyPlan.id == post.monthly_plan_id).first()
            )
            cid = mp.campaign_id if mp else None
        if not cid:
            return None
        return (
            db.query(Campaign)
            .filter(Campaign.id == cid, Campaign.tenant_id == tenant_id)
            .first()
        )

    @staticmethod
    def assert_publish_account_safe_for_execution(
        db: Session,
        campaign: Campaign,
        post: Post,
        task_social_account_id: str,
    ) -> None:
        """
        Worker-time guard: post belongs to this campaign, account belongs to the client,
        and the task's destination matches materialization rules (prevents cross-client or stale tasks).
        """
        expected = CampaignPublishingService.resolve_campaign_for_post(db, campaign.tenant_id, post)
        if not expected or str(expected.id) != str(campaign.id):
            raise ValueError("Post does not belong to this publication task's campaign")

        acc = (
            db.query(SocialAccount)
            .filter(
                SocialAccount.id == task_social_account_id,
                SocialAccount.tenant_id == campaign.tenant_id,
            )
            .first()
        )
        if not acc:
            raise ValueError("Social account not found for publication task")
        if not acc.client_id or str(acc.client_id) != str(campaign.client_id):
            raise ValueError("Social account is not owned by this campaign's client")

        resolved, reason = CampaignPublishingService._resolve_social_account_id(db, campaign, post)
        if not resolved:
            raise ValueError(reason or "Could not resolve campaign publish destination for this post")
        if str(resolved) != str(task_social_account_id):
            raise ValueError(
                "Publication task uses a different destination than campaign rules for this post; "
                "re-materialize publication tasks."
            )

    @staticmethod
    def materialize_publication_tasks(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> dict[str, Any]:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        posts = CampaignService.get_posts_by_campaign(db, campaign_id, agency_id)
        now = datetime.now(timezone.utc)
        created = 0
        skipped = 0
        task_ids: List[str] = []
        skip_reasons: List[str] = []

        for post in posts:
            if post.status not in (PostStatus.SCHEDULED, PostStatus.APPROVED_FINAL):
                skipped += 1
                skip_reasons.append(f"post {post.id}: status {post.status.value} not eligible")
                continue
            if not post.scheduled_at:
                skipped += 1
                skip_reasons.append(f"post {post.id}: no scheduled_at")
                continue

            sched_at = _scheduled_at_utc(post.scheduled_at)

            sid, reason = CampaignPublishingService._resolve_social_account_id(db, campaign, post)
            if not sid:
                skipped += 1
                if reason:
                    skip_reasons.append(reason)
                continue

            ikey = _idempotency_key(campaign.tenant_id, post.id, sid, sched_at)
            exists = (
                db.query(ScheduledPublicationTask)
                .filter(ScheduledPublicationTask.idempotency_key == ikey)
                .first()
            )
            if exists:
                skipped += 1
                skip_reasons.append(f"task already exists for post {post.id}")
                continue

            initial = (
                PublicationTaskStatus.QUEUED
                if sched_at <= now
                else PublicationTaskStatus.PENDING
            )
            task = ScheduledPublicationTask(
                id=str(uuid.uuid4()),
                tenant_id=campaign.tenant_id,
                campaign_id=campaign.id,
                post_id=post.id,
                social_account_id=sid,
                scheduled_at=sched_at,
                status=initial,
                idempotency_key=ikey,
            )
            db.add(task)
            db.flush()
            created += 1
            task_ids.append(task.id)

        db.commit()
        if skipped > 0:
            logger.info(
                "Publication materialize campaign_id=%s created=%s skipped=%s sample_skip_reasons=%s",
                campaign.id,
                created,
                skipped,
                skip_reasons[:15],
            )
        return {
            "campaign_id": campaign.id,
            "created": created,
            "skipped": skipped,
            "task_ids": task_ids,
            "skip_reasons": skip_reasons[:50],
        }

    @staticmethod
    def publication_summary(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> dict[str, Any]:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        q = db.query(ScheduledPublicationTask).filter(
            ScheduledPublicationTask.campaign_id == campaign.id
        )
        rows = q.all()
        by_status: dict[str, int] = {}
        next_run: Optional[datetime] = None
        for t in rows:
            k = t.status.value if hasattr(t.status, "value") else str(t.status)
            by_status[k] = by_status.get(k, 0) + 1
            if t.status in (
                PublicationTaskStatus.PENDING,
                PublicationTaskStatus.QUEUED,
            ):
                cand = t.scheduled_at
                if next_run is None or cand < next_run:
                    next_run = cand
        return {"campaign_id": campaign.id, "by_status": by_status, "next_run_at": next_run}

    @staticmethod
    def list_publication_tasks(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> List[ScheduledPublicationTask]:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        return (
            db.query(ScheduledPublicationTask)
            .filter(ScheduledPublicationTask.campaign_id == campaign.id)
            .order_by(ScheduledPublicationTask.scheduled_at)
            .all()
        )
