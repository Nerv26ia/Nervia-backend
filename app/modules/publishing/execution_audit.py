"""Audit snapshots for publication execution logs (Checkpoint 10)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from app.modules.campaigns.models import Campaign, Post
    from app.modules.publishing.models import ScheduledPublicationTask
    from app.modules.social.models import SocialAccount


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def platform_str(account: Optional["SocialAccount"]) -> Optional[str]:
    if account is None:
        return None
    p = getattr(account, "platform", None)
    return p.value if hasattr(p, "value") else (str(p) if p is not None else None)


def build_audit_context(
    *,
    publish_source: str,
    result: str,
    tenant_id: str,
    campaign_id: Optional[str],
    client_id: Optional[str],
    post_id: Optional[str],
    post_title: Optional[str],
    social_account_id: Optional[str],
    social_account_label: Optional[str],
    platform: Optional[str],
    scheduled_at: Optional[datetime],
    execution_started_at: datetime,
    execution_finished_at: datetime,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "publish_source": publish_source,
        "result": result,
        "tenant_id": str(tenant_id),
        "campaign_id": str(campaign_id) if campaign_id else None,
        "client_id": str(client_id) if client_id else None,
        "post_id": str(post_id) if post_id else None,
        "post_title": (post_title[:500] if isinstance(post_title, str) else None),
        "social_account_id": str(social_account_id) if social_account_id else None,
        "social_account_label": social_account_label,
        "platform": platform,
        "scheduled_at": scheduled_at.isoformat() if scheduled_at else None,
        "execution_started_at": _iso_utc(execution_started_at),
        "execution_finished_at": _iso_utc(execution_finished_at),
    }
    if extra:
        ctx.update(extra)
    return ctx


def next_attempt_number_for_post(db: Session, tenant_id: str, post_id: str) -> int:
    """Monotonic attempt index per post across worker tasks and manual publishes."""
    from app.modules.publishing.models import PublicationExecutionLog, ScheduledPublicationTask

    m_direct = (
        db.query(func.coalesce(func.max(PublicationExecutionLog.attempt_number), 0))
        .filter(
            PublicationExecutionLog.tenant_id == tenant_id,
            PublicationExecutionLog.post_id == post_id,
        )
        .scalar()
    )
    m_via_task = (
        db.query(func.coalesce(func.max(PublicationExecutionLog.attempt_number), 0))
        .join(
            ScheduledPublicationTask,
            ScheduledPublicationTask.id == PublicationExecutionLog.scheduled_publication_task_id,
        )
        .filter(
            PublicationExecutionLog.tenant_id == tenant_id,
            ScheduledPublicationTask.post_id == post_id,
        )
        .scalar()
    )
    return int(max(int(m_direct or 0), int(m_via_task or 0))) + 1


def insert_publication_execution_log(
    db: Session,
    *,
    tenant_id: str,
    scheduled_publication_task_id: Optional[str],
    post_id: Optional[str],
    attempt_number: int,
    started_at: datetime,
    finished_at: datetime,
    http_status: Optional[int],
    external_publication_id: Optional[str],
    error_code: Optional[str],
    error_detail: Optional[str],
    publish_source: str,
    result: str,
    task: Optional["ScheduledPublicationTask"],
    post: Optional["Post"],
    account: Optional["SocialAccount"],
    campaign: Optional["Campaign"],
    extra: Optional[dict[str, Any]] = None,
) -> None:
    from app.modules.publishing.models import PublicationExecutionLog

    ctx = snapshot_from_entities(
        publish_source=publish_source,
        result=result,
        tenant_id=tenant_id,
        task=task,
        post=post,
        account=account,
        campaign=campaign,
        started=started_at,
        finished=finished_at,
        extra=extra,
    )
    row = PublicationExecutionLog(
        id=str(uuid.uuid4()),
        tenant_id=tenant_id,
        scheduled_publication_task_id=scheduled_publication_task_id,
        post_id=post_id,
        attempt_number=attempt_number,
        started_at=started_at,
        finished_at=finished_at,
        http_status=http_status,
        external_publication_id=external_publication_id,
        error_code=error_code,
        error_detail=error_detail,
        audit_context=ctx,
    )
    db.add(row)


def snapshot_from_entities(
    *,
    publish_source: str,
    result: str,
    tenant_id: str,
    task: Optional["ScheduledPublicationTask"],
    post: Optional["Post"],
    account: Optional["SocialAccount"],
    campaign: Optional["Campaign"],
    started: datetime,
    finished: datetime,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    post_id = str(post.id) if post else (str(task.post_id) if task else None)
    camp_id = str(task.campaign_id) if task else (str(post.campaign_id) if post and post.campaign_id else None)
    cid = str(campaign.client_id) if campaign and campaign.client_id else None
    scheduled_at = task.scheduled_at if task else getattr(post, "scheduled_at", None)
    sid = str(task.social_account_id) if task else (str(account.id) if account else None)
    title = getattr(post, "title", None) if post else None
    return build_audit_context(
        publish_source=publish_source,
        result=result,
        tenant_id=tenant_id,
        campaign_id=camp_id,
        client_id=cid,
        post_id=post_id,
        post_title=title if isinstance(title, str) else None,
        social_account_id=sid,
        social_account_label=getattr(account, "account_name", None) if account else None,
        platform=platform_str(account),
        scheduled_at=scheduled_at,
        execution_started_at=started,
        execution_finished_at=finished,
        extra=extra,
    )
