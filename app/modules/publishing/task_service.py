"""Publication task lifecycle: pause, cancel, retry, worker batch processing."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.modules.campaigns.models import Campaign, MonthlyPlan, Post, PostStatus
from app.modules.clients.models import Client
from app.modules.campaigns.service import CampaignService
from app.modules.publishing.campaign_service import CampaignPublishingService
from app.modules.publishing.execution_audit import (
    insert_publication_execution_log,
    next_attempt_number_for_post,
)
from app.modules.publishing.models import (
    PublicationExecutionLog,
    PublicationTaskStatus,
    PublishingActorType,
    PublishingStatusHistory,
    ScheduledPublicationTask,
)
from app.modules.publishing.post_status_sync import (
    sync_post_on_publish_soft_retry,
    sync_post_on_task_cancel,
    sync_post_on_task_pause,
    sync_post_on_task_retry_queued,
    sync_post_on_worker_claim,
)
from app.modules.publishing.mappers import execution_log_to_response
from app.modules.publishing.schemas import (
    PostPublicationExecutionsResponse,
    PublicationTaskLogSummary,
    PublishingStatusHistoryResponse,
    TaskLogsResponse,
)
from app.modules.social.models import PlatformType, SocialAccount
from app.modules.social.instagram import InstagramApiError, account_uses_instagram_native_graph
from app.modules.social.instagram_publish_prepare import (
    instagram_publish_audit_context,
    instagram_require_graph_image_url,
)
from app.modules.social.linkedin import LinkedInApiError
from app.modules.social.publishers.instagram_publisher import InstagramPublisher
from app.modules.social.publishers.linkedin_publisher import LinkedInPublisher
from app.modules.social.service import SocialService
from app.modules.social.linkedin_publish_prepare import (
    linkedin_resolve_image_bytes_for_ugc,
    linkedin_ugc_audit_context,
    linkedin_unresolved_image_publish_message,
)
from app.modules.posts.post_media_state import post_extra_data_for_publish, post_needs_image_for_post
from app.modules.posts.scheduled_publish_media import (
    refresh_post_row_for_worker_publish,
    scheduled_publish_validate_media_for_platform,
    worker_compose_publish_caption,
    worker_claim_media_extra,
)
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


def _publication_execution_post_id(post: Optional[Post]) -> Optional[str]:
    """Persist post_id on execution rows so lookups and UI filters are straightforward."""
    return str(post.id) if post else None


class PublishingTaskService:
    @staticmethod
    def _get_task_for_agency(
        db: Session,
        task_id: str,
        agency_id: str,
    ) -> ScheduledPublicationTask:
        task = (
            db.query(ScheduledPublicationTask)
            .filter(ScheduledPublicationTask.id == task_id)
            .first()
        )
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Publication task not found")
        CampaignService.get_campaign(db, task.campaign_id, agency_id)
        return task

    @staticmethod
    def _append_history(
        db: Session,
        task: ScheduledPublicationTask,
        from_status: Optional[str],
        to_status: PublicationTaskStatus,
        reason: Optional[str],
        actor: PublishingActorType = PublishingActorType.SYSTEM,
        user_id: Optional[str] = None,
        extra_data: Optional[dict] = None,
    ) -> None:
        row = PublishingStatusHistory(
            id=str(uuid.uuid4()),
            tenant_id=task.tenant_id,
            scheduled_publication_task_id=task.id,
            from_status=from_status,
            to_status=to_status.value,
            reason=reason,
            actor_type=actor,
            actor_user_id=user_id,
            extra_data=extra_data,
        )
        db.add(row)

    @staticmethod
    def pause_task(
        db: Session,
        task_id: str,
        agency_id: str,
        actor_user_id: Optional[str] = None,
    ) -> ScheduledPublicationTask:
        task = PublishingTaskService._get_task_for_agency(db, task_id, agency_id)
        if task.status in (
            PublicationTaskStatus.PUBLISHED,
            PublicationTaskStatus.CANCELLED,
            PublicationTaskStatus.FAILED,
            PublicationTaskStatus.PUBLISHING,
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="Task cannot be paused in this state (cannot pause while publishing is in progress).",
            )
        old = task.status.value
        task.status = PublicationTaskStatus.PAUSED
        paused_at = datetime.now(timezone.utc).isoformat()
        PublishingTaskService._append_history(
            db,
            task,
            old,
            PublicationTaskStatus.PAUSED,
            "user_pause",
            actor=PublishingActorType.USER,
            user_id=actor_user_id,
            extra_data={"control": "pause", "paused_at": paused_at},
        )
        post = db.query(Post).filter(Post.id == task.post_id).first()
        sync_post_on_task_pause(post)
        PublishingTaskService._sync_campaign_publish_status_safe(db, task.campaign_id)
        db.commit()
        db.refresh(task)
        return task

    @staticmethod
    def cancel_task(
        db: Session,
        task_id: str,
        agency_id: str,
        actor_user_id: Optional[str] = None,
    ) -> ScheduledPublicationTask:
        task = PublishingTaskService._get_task_for_agency(db, task_id, agency_id)
        if task.status == PublicationTaskStatus.PUBLISHED:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Cannot cancel a published task")
        if task.status == PublicationTaskStatus.CANCELLED:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Task is already cancelled")
        if task.status == PublicationTaskStatus.PUBLISHING:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="Cannot cancel while this publication task is publishing; wait for completion or contact support.",
            )
        old = task.status.value
        task.status = PublicationTaskStatus.CANCELLED
        task.completed_at = datetime.now(timezone.utc)
        cancelled_at = datetime.now(timezone.utc).isoformat()
        PublishingTaskService._append_history(
            db,
            task,
            old,
            PublicationTaskStatus.CANCELLED,
            "user_cancel",
            actor=PublishingActorType.USER,
            user_id=actor_user_id,
            extra_data={"control": "cancel", "cancelled_at": cancelled_at},
        )
        post = db.query(Post).filter(Post.id == task.post_id).first()
        sync_post_on_task_cancel(post)
        PublishingTaskService._sync_campaign_publish_status_safe(db, task.campaign_id)
        db.commit()
        db.refresh(task)
        return task

    @staticmethod
    def retry_task(
        db: Session,
        task_id: str,
        agency_id: str,
        actor_user_id: Optional[str] = None,
    ) -> ScheduledPublicationTask:
        task = PublishingTaskService._get_task_for_agency(db, task_id, agency_id)
        if task.status not in (PublicationTaskStatus.FAILED, PublicationTaskStatus.PAUSED):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="Only failed or paused tasks can be retried",
            )
        post = db.query(Post).filter(Post.id == task.post_id).first()
        if post and post.status == PostStatus.CANCELED:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="Cannot retry this task because the post was cancelled.",
            )
        if post and post.status == PostStatus.PUBLISHED:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="Cannot retry: this post is already published.",
            )
        old = task.status.value
        task.status = PublicationTaskStatus.QUEUED
        task.run_after = None
        task.attempt_count = 0
        retried_at = datetime.now(timezone.utc).isoformat()
        PublishingTaskService._append_history(
            db,
            task,
            old,
            PublicationTaskStatus.QUEUED,
            "user_retry",
            actor=PublishingActorType.USER,
            user_id=actor_user_id,
            extra_data={"control": "retry", "retried_at": retried_at},
        )
        sync_post_on_task_retry_queued(post)
        PublishingTaskService._sync_campaign_publish_status_safe(db, task.campaign_id)
        db.commit()
        db.refresh(task)
        return task

    @staticmethod
    def _execute_publish(
        db: Session,
        task: ScheduledPublicationTask,
    ) -> None:
        """Run one publish attempt; always writes a PublicationExecutionLog row."""
        started = datetime.now(timezone.utc)
        attempt_run = task.attempt_count + 1
        attempt_log = next_attempt_number_for_post(db, task.tenant_id, task.post_id)

        post = db.query(Post).filter(Post.id == task.post_id).first()
        account = (
            db.query(SocialAccount)
            .filter(
                SocialAccount.id == task.social_account_id,
                SocialAccount.tenant_id == task.tenant_id,
            )
            .first()
        )
        campaign = (
            db.query(Campaign).filter(Campaign.id == task.campaign_id).first() if task.campaign_id else None
        )

        def _preflight_fail(msg: str, *, error_code: str = "preflight_error") -> None:
            finished = datetime.now(timezone.utc)
            logger.error(
                "Publication preflight failed task=%s post_id=%s code=%s: %s",
                task.id,
                task.post_id,
                error_code,
                msg[:8000],
            )
            insert_publication_execution_log(
                db,
                tenant_id=task.tenant_id,
                scheduled_publication_task_id=task.id,
                post_id=_publication_execution_post_id(post),
                attempt_number=attempt_log,
                started_at=started,
                finished_at=finished,
                http_status=None,
                external_publication_id=None,
                error_code=error_code,
                error_detail=msg[:8000],
                publish_source="worker",
                result="preflight_failed",
                task=task,
                post=post,
                account=account,
                campaign=campaign,
            )
            task.attempt_count = attempt_run
            task.status = PublicationTaskStatus.FAILED
            task.completed_at = finished
            task.last_error_code = error_code
            task.last_error_message = msg[:500]
            if post and post.status != PostStatus.PUBLISHED:
                post.status = PostStatus.PUBLISH_FAILED
            PublishingTaskService._append_history(
                db,
                task,
                PublicationTaskStatus.PUBLISHING.value,
                PublicationTaskStatus.FAILED,
                msg[:200],
                actor=PublishingActorType.WORKER,
            )

        if not post:
            _preflight_fail("Post missing for task")
            return
        if post.status == PostStatus.CANCELED:
            finished = datetime.now(timezone.utc)
            insert_publication_execution_log(
                db,
                tenant_id=task.tenant_id,
                scheduled_publication_task_id=task.id,
                post_id=_publication_execution_post_id(post),
                attempt_number=attempt_log,
                started_at=started,
                finished_at=finished,
                http_status=None,
                external_publication_id=None,
                error_code="skipped_post_canceled",
                error_detail="Post is canceled; publish attempt skipped.",
                publish_source="worker",
                result="skipped",
                task=task,
                post=post,
                account=account,
                campaign=campaign,
            )
            task.attempt_count = attempt_run
            task.status = PublicationTaskStatus.CANCELLED
            task.completed_at = finished
            task.last_error_code = None
            task.last_error_message = None
            PublishingTaskService._append_history(
                db,
                task,
                PublicationTaskStatus.PUBLISHING.value,
                PublicationTaskStatus.CANCELLED,
                "post_canceled_at_execute",
                actor=PublishingActorType.WORKER,
                extra_data={"control": "worker_skip", "cause": "post_status_canceled"},
            )
            return
        if post.status == PostStatus.PAUSED:
            finished = datetime.now(timezone.utc)
            insert_publication_execution_log(
                db,
                tenant_id=task.tenant_id,
                scheduled_publication_task_id=task.id,
                post_id=_publication_execution_post_id(post),
                attempt_number=attempt_log,
                started_at=started,
                finished_at=finished,
                http_status=None,
                external_publication_id=None,
                error_code="skipped_post_paused",
                error_detail="Post is paused; publish attempt skipped.",
                publish_source="worker",
                result="skipped",
                task=task,
                post=post,
                account=account,
                campaign=campaign,
            )
            task.attempt_count = attempt_run
            task.status = PublicationTaskStatus.PAUSED
            task.last_error_code = None
            task.last_error_message = None
            PublishingTaskService._append_history(
                db,
                task,
                PublicationTaskStatus.PUBLISHING.value,
                PublicationTaskStatus.PAUSED,
                "post_paused_at_execute",
                actor=PublishingActorType.WORKER,
                extra_data={"control": "worker_skip", "cause": "post_status_paused"},
            )
            return
        if campaign is None:
            _preflight_fail("Campaign missing for publication task")
            return
        try:
            CampaignPublishingService.assert_publish_account_safe_for_execution(
                db,
                campaign,
                post,
                str(task.social_account_id),
            )
        except ValueError as e:
            logger.warning(
                "Publication ownership preflight failed: task=%s post=%s detail=%s",
                task.id,
                task.post_id,
                str(e),
            )
            _preflight_fail(str(e), error_code="ownership_violation")
            return
        if not account or not account.is_active or account.disconnected_at is not None:
            _preflight_fail("Social account inactive or disconnected")
            return

        refresh_post_row_for_worker_publish(db, post)
        plat = (
            account.platform.value
            if hasattr(account.platform, "value")
            else str(account.platform or "")
        ).strip().lower()
        pre_media = scheduled_publish_validate_media_for_platform(post, plat)
        if pre_media:
            _preflight_fail(pre_media, error_code="scheduled_media_unavailable")
            return

        if post.status == PostStatus.PUBLISHED and post.published_post_id:
            finished = datetime.now(timezone.utc)
            insert_publication_execution_log(
                db,
                tenant_id=task.tenant_id,
                scheduled_publication_task_id=task.id,
                post_id=_publication_execution_post_id(post),
                attempt_number=attempt_log,
                started_at=started,
                finished_at=finished,
                http_status=None,
                external_publication_id=post.published_post_id,
                error_code="skipped_already_published",
                error_detail="Post already published; skipping outbound publish to avoid duplicates.",
                publish_source="worker",
                result="skipped",
                task=task,
                post=post,
                account=account,
                campaign=campaign,
            )
            task.attempt_count = attempt_run
            task.status = PublicationTaskStatus.PUBLISHED
            task.external_publication_id = post.published_post_id
            task.completed_at = finished
            task.last_error_code = None
            task.last_error_message = None
            PublishingTaskService._append_history(
                db,
                task,
                PublicationTaskStatus.PUBLISHING.value,
                PublicationTaskStatus.PUBLISHED,
                "publish_already_done",
                actor=PublishingActorType.WORKER,
                extra_data={"control": "idempotent_skip", "external_publication_id": post.published_post_id},
            )
            return

        try:
            worker_publish_extra: Optional[dict[str, Any]] = None
            try:
                access = SocialService.get_plaintext_access_token(db, account)
            except HTTPException as e:
                raise RuntimeError(str(e.detail)) from e

            if account.platform == PlatformType.LINKEDIN:
                pub = LinkedInPublisher(access)
                img_pair = linkedin_resolve_image_bytes_for_ugc(post)
                worker_publish_extra = linkedin_ugc_audit_context(post, image_pair=img_pair)
                worker_publish_extra["scheduler_caption_composed"] = True
                worker_publish_extra["scheduler_caption_preview"] = worker_compose_publish_caption(post)[
                    :240
                ]
                if post_needs_image_for_post(post) and not img_pair:
                    raise RuntimeError(
                        linkedin_unresolved_image_publish_message(post)
                        or "LinkedIn publish blocked: image bytes could not be loaded."
                    )
                result = pub.publish_text_or_image(
                    worker_compose_publish_caption(post),
                    account.account_id,
                    image_bytes=img_pair[0] if img_pair else None,
                    image_mime=img_pair[1] if img_pair else None,
                )
            elif account.platform == PlatformType.INSTAGRAM:
                if not account.account_id:
                    raise RuntimeError("Instagram account_id (IG user id) is required")
                extra = post_extra_data_for_publish(post)
                worker_publish_extra = instagram_publish_audit_context(post)
                image_url = instagram_require_graph_image_url(post)
                worker_publish_extra["scheduler_caption_composed"] = True
                worker_publish_extra["scheduler_caption_preview"] = worker_compose_publish_caption(post)[
                    :240
                ]
                native_host = account_uses_instagram_native_graph(
                    account.extra_data if isinstance(account.extra_data, dict) else None
                )
                pub = InstagramPublisher(
                    access,
                    account.account_id,
                    use_instagram_graph_host=native_host,
                )
                result = pub.publish_image_caption(
                    worker_compose_publish_caption(post),
                    image_url,
                    extra_data=extra if extra else None,
                )
            else:
                raise RuntimeError(f"Unsupported platform {account.platform}")

            finished = datetime.now(timezone.utc)
            insert_publication_execution_log(
                db,
                tenant_id=task.tenant_id,
                scheduled_publication_task_id=task.id,
                post_id=_publication_execution_post_id(post),
                attempt_number=attempt_log,
                started_at=started,
                finished_at=finished,
                http_status=result.http_status,
                external_publication_id=result.external_post_id,
                error_code=None,
                error_detail=None,
                publish_source="worker",
                result="success",
                task=task,
                post=post,
                account=account,
                campaign=campaign,
                extra=worker_publish_extra,
            )

            task.status = PublicationTaskStatus.PUBLISHED
            task.external_publication_id = result.external_post_id
            task.completed_at = finished
            task.attempt_count = attempt_run
            task.last_error_code = None
            task.last_error_message = None

            post.status = PostStatus.PUBLISHED
            post.published_post_id = result.external_post_id
            post.published_at = finished

            PublishingTaskService._append_history(
                db,
                task,
                PublicationTaskStatus.PUBLISHING.value,
                PublicationTaskStatus.PUBLISHED,
                "publish_ok",
                actor=PublishingActorType.WORKER,
            )
        except Exception as e:
            finished = datetime.now(timezone.utc)
            err_msg = str(e)[:500]
            http_st: Optional[int] = None
            detail = err_msg
            if isinstance(e, (LinkedInApiError, InstagramApiError)):
                http_st = e.status_code
                if e.response_text:
                    detail = (err_msg + " | " + e.response_text)[:8000]

            plat_label = (
                account.platform.value
                if account and hasattr(account.platform, "value")
                else (str(account.platform) if account else "?")
            )
            logger.error(
                "Publish failed platform=%s post_id=%s task_id=%s http_status=%s\n%s",
                plat_label,
                post.id if post else None,
                task.id,
                http_st,
                (detail if detail else err_msg)[:12000],
            )

            worker_fail_audit: Optional[dict[str, Any]] = None
            if account.platform == PlatformType.LINKEDIN:
                _lip = linkedin_resolve_image_bytes_for_ugc(post)
                worker_fail_audit = linkedin_ugc_audit_context(post, image_pair=_lip)
            elif account.platform == PlatformType.INSTAGRAM:
                worker_fail_audit = instagram_publish_audit_context(post)

            insert_publication_execution_log(
                db,
                tenant_id=task.tenant_id,
                scheduled_publication_task_id=task.id,
                post_id=_publication_execution_post_id(post),
                attempt_number=attempt_log,
                started_at=started,
                finished_at=finished,
                http_status=http_st,
                external_publication_id=None,
                error_code="publish_error",
                error_detail=detail[:8000] if detail else err_msg,
                publish_source="worker",
                result="failed",
                task=task,
                post=post,
                account=account,
                campaign=campaign,
                extra=worker_fail_audit,
            )

            task.attempt_count = attempt_run
            task.last_error_code = "publish_error"
            # Surface provider body in the task row (truncated); full text remains in publication_execution_logs.error_detail.
            task.last_error_message = (detail if detail else err_msg)[:512]

            if attempt_run >= task.max_attempts:
                task.status = PublicationTaskStatus.FAILED
                task.completed_at = finished
                post.status = PostStatus.PUBLISH_FAILED
                PublishingTaskService._append_history(
                    db,
                    task,
                    PublicationTaskStatus.PUBLISHING.value,
                    PublicationTaskStatus.FAILED,
                    err_msg,
                    actor=PublishingActorType.WORKER,
                )
            else:
                task.status = PublicationTaskStatus.QUEUED
                task.run_after = finished + timedelta(seconds=60)
                sync_post_on_publish_soft_retry(post)
                PublishingTaskService._append_history(
                    db,
                    task,
                    PublicationTaskStatus.PUBLISHING.value,
                    PublicationTaskStatus.QUEUED,
                    "retry_scheduled",
                    actor=PublishingActorType.WORKER,
                )

            logger.warning(
                "Publish failed (summary) task=%s post=%s code=%s — see ERROR log above for full detail",
                task.id,
                post.id if post else None,
                "publish_error",
            )

    @staticmethod
    def _sync_campaign_publish_status_safe(db: Session, campaign_id: Optional[str]) -> None:
        if not campaign_id:
            return
        try:
            CampaignService.sync_campaign_aggregate_publish_status(db, str(campaign_id))
        except Exception:
            logger.exception(
                "sync_campaign_aggregate_publish_status failed (campaign_id=%s)",
                campaign_id,
            )

    @staticmethod
    def process_due_batch(db: Session, batch_size: int = 10, worker_id: str = "worker") -> int:
        """Claim due tasks with SKIP LOCKED and process. Returns number of tasks handled.

        One task is claimed and committed per DB transaction so we never release FOR UPDATE
        locks on sibling rows while still processing them (avoids double-claim races).
        """
        processed = 0
        for _ in range(batch_size):
            now = datetime.now(timezone.utc)
            task = (
                db.query(ScheduledPublicationTask)
                .join(Post, Post.id == ScheduledPublicationTask.post_id)
                .filter(
                    ScheduledPublicationTask.status.in_(
                        [PublicationTaskStatus.PENDING, PublicationTaskStatus.QUEUED]
                    ),
                    Post.status != PostStatus.PAUSED,
                    Post.status != PostStatus.CANCELED,
                    ScheduledPublicationTask.scheduled_at <= now,
                    or_(
                        ScheduledPublicationTask.run_after.is_(None),
                        ScheduledPublicationTask.run_after <= now,
                    ),
                )
                .with_for_update(skip_locked=True)
                .limit(1)
                .first()
            )
            if task is None:
                break

            post = db.query(Post).filter(Post.id == task.post_id).first()
            if post:
                refresh_post_row_for_worker_publish(db, post)
            if post and post.status == PostStatus.PAUSED:
                old = task.status.value
                task.status = PublicationTaskStatus.PAUSED
                PublishingTaskService._append_history(
                    db,
                    task,
                    old,
                    PublicationTaskStatus.PAUSED,
                    "post_paused_race",
                    actor=PublishingActorType.SYSTEM,
                    extra_data={"control": "auto_pause", "cause": "post_status_paused"},
                )
                logger.info("Task %s auto-paused: post %s is paused (race or desync)", task.id, post.id)
                PublishingTaskService._sync_campaign_publish_status_safe(db, task.campaign_id)
                db.commit()
                continue

            if post and post.status == PostStatus.CANCELED:
                old = task.status.value
                task.status = PublicationTaskStatus.CANCELLED
                task.completed_at = datetime.now(timezone.utc)
                PublishingTaskService._append_history(
                    db,
                    task,
                    old,
                    PublicationTaskStatus.CANCELLED,
                    "post_canceled_race",
                    actor=PublishingActorType.SYSTEM,
                    extra_data={"control": "auto_cancel", "cause": "post_status_canceled"},
                )
                logger.info("Task %s auto-cancelled: post %s is canceled (race or desync)", task.id, post.id)
                PublishingTaskService._sync_campaign_publish_status_safe(db, task.campaign_id)
                db.commit()
                continue

            old = task.status.value
            task.status = PublicationTaskStatus.PUBLISHING
            task.locked_at = now
            task.locked_by = worker_id
            claim_started = datetime.now(timezone.utc)
            sync_post_on_worker_claim(post)
            claim_extra: dict[str, Any] = {"control": "worker_claim"}
            if post:
                claim_extra.update(worker_claim_media_extra(post))
            PublishingTaskService._append_history(
                db,
                task,
                old,
                PublicationTaskStatus.PUBLISHING,
                "worker_claim",
                actor=PublishingActorType.WORKER,
                extra_data=claim_extra,
            )
            try:
                PublishingTaskService._execute_publish(db, task)
                processed += 1
            except Exception as e:
                logger.exception("Task %s failed hard: %s", task.id, e)
                finished = datetime.now(timezone.utc)
                attempt_run = task.attempt_count + 1
                attempt_log = next_attempt_number_for_post(db, task.tenant_id, task.post_id)
                account = (
                    db.query(SocialAccount)
                    .filter(
                        SocialAccount.id == task.social_account_id,
                        SocialAccount.tenant_id == task.tenant_id,
                    )
                    .first()
                )
                campaign = (
                    db.query(Campaign).filter(Campaign.id == task.campaign_id).first()
                    if task.campaign_id
                    else None
                )
                insert_publication_execution_log(
                    db,
                    tenant_id=task.tenant_id,
                    scheduled_publication_task_id=task.id,
                    post_id=_publication_execution_post_id(post),
                    attempt_number=attempt_log,
                    started_at=claim_started,
                    finished_at=finished,
                    http_status=None,
                    external_publication_id=None,
                    error_code="internal_error",
                    error_detail=str(e)[:8000],
                    publish_source="worker",
                    result="internal_error",
                    task=task,
                    post=post,
                    account=account,
                    campaign=campaign,
                )
                task.status = PublicationTaskStatus.FAILED
                task.last_error_code = "internal_error"
                task.last_error_message = str(e)[:500]
                task.completed_at = finished
                task.attempt_count = attempt_run
                if post and post.status != PostStatus.PUBLISHED:
                    post.status = PostStatus.PUBLISH_FAILED
                PublishingTaskService._append_history(
                    db,
                    task,
                    PublicationTaskStatus.PUBLISHING.value,
                    PublicationTaskStatus.FAILED,
                    str(e)[:200],
                    actor=PublishingActorType.WORKER,
                )
            finally:
                task.locked_at = None
                task.locked_by = None
                PublishingTaskService._sync_campaign_publish_status_safe(db, task.campaign_id)
            db.commit()
        return processed

    @staticmethod
    def get_task_logs(
        db: Session,
        task_id: str,
        agency_id: str,
    ) -> TaskLogsResponse:
        task = (
            db.query(ScheduledPublicationTask)
            .options(
                joinedload(ScheduledPublicationTask.post),
                joinedload(ScheduledPublicationTask.social_account),
                joinedload(ScheduledPublicationTask.campaign),
            )
            .filter(ScheduledPublicationTask.id == task_id)
            .first()
        )
        if not task:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Publication task not found")
        CampaignService.get_campaign(db, task.campaign_id, agency_id)

        execs = (
            db.query(PublicationExecutionLog)
            .filter(
                PublicationExecutionLog.scheduled_publication_task_id == task.id,
            )
            .order_by(PublicationExecutionLog.started_at)
            .all()
        )
        hist = (
            db.query(PublishingStatusHistory)
            .filter(
                PublishingStatusHistory.scheduled_publication_task_id == task.id,
            )
            .order_by(PublishingStatusHistory.created_at)
            .all()
        )

        post = task.post
        sa = task.social_account
        camp = task.campaign
        plat = sa.platform.value if sa and hasattr(sa.platform, "value") else (str(sa.platform) if sa else None)

        summary = PublicationTaskLogSummary(
            campaign_id=str(task.campaign_id),
            client_id=str(camp.client_id) if camp and camp.client_id else None,
            post_id=str(task.post_id),
            post_title=post.title if post and isinstance(post.title, str) else None,
            platform=plat,
            social_account_id=str(task.social_account_id),
            social_account_label=sa.account_name if sa else None,
            scheduled_at=task.scheduled_at,
        )

        return TaskLogsResponse(
            task_id=str(task.id),
            task_summary=summary,
            executions=[execution_log_to_response(e) for e in execs],
            history=[PublishingStatusHistoryResponse.model_validate(h) for h in hist],
        )

    @staticmethod
    def list_post_publication_executions(
        db: Session,
        post_id: str,
        agency_id: str,
    ) -> PostPublicationExecutionsResponse:
        post = (
            db.query(Post)
            .join(MonthlyPlan, MonthlyPlan.id == Post.monthly_plan_id)
            .join(Campaign, Campaign.id == MonthlyPlan.campaign_id)
            .join(Client, Client.id == Campaign.client_id)
            .filter(Post.id == post_id, Client.agency_id == agency_id)
            .first()
        )
        if not post:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Post not found")

        execs = (
            db.query(PublicationExecutionLog)
            .filter(
                or_(
                    PublicationExecutionLog.post_id == post_id,
                    PublicationExecutionLog.scheduled_publication_task_id.in_(
                        db.query(ScheduledPublicationTask.id).filter(ScheduledPublicationTask.post_id == post_id)
                    ),
                )
            )
            .order_by(PublicationExecutionLog.started_at)
            .all()
        )
        return PostPublicationExecutionsResponse(
            post_id=post_id,
            executions=[execution_log_to_response(e) for e in execs],
        )
