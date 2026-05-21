"""Pydantic schemas for Milestone 4 publishing APIs."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_serializer


def _datetime_to_utc_z_iso(dt: Optional[datetime]) -> Optional[str]:
    """Match calendar/post APIs: UTC instant with Z suffix so browsers parse consistently."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


class CampaignDestinationAccountItem(BaseModel):
    social_account_id: str = Field(..., description="UUID of SocialAccount under the campaign client")
    platform: str = Field(..., pattern="^(linkedin|instagram)$")
    is_default_for_platform: bool = False


class CampaignPublishingAccountsPut(BaseModel):
    accounts: List[CampaignDestinationAccountItem] = Field(default_factory=list)


class CampaignPublishingAccountResponse(BaseModel):
    id: str
    campaign_id: str
    social_account_id: str
    platform: str
    is_default_for_platform: bool

    model_config = ConfigDict(from_attributes=True)


class MaterializePublicationsResponse(BaseModel):
    campaign_id: str
    created: int
    skipped: int
    task_ids: List[str]
    skip_reasons: List[str] = Field(default_factory=list)


class PublicationSummaryResponse(BaseModel):
    campaign_id: str
    by_status: dict[str, int]
    next_run_at: Optional[datetime] = None

    @field_serializer("next_run_at")
    def _ser_next_run_at(self, v: Optional[datetime]) -> Optional[str]:
        return _datetime_to_utc_z_iso(v)


class PublicationTaskResponse(BaseModel):
    id: str
    campaign_id: str
    post_id: str
    social_account_id: str
    scheduled_at: datetime
    run_after: Optional[datetime] = None
    status: str
    attempt_count: int
    max_attempts: int
    last_error_code: Optional[str] = None
    last_error_message: Optional[str] = None
    external_publication_id: Optional[str] = None
    created_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    @field_serializer("scheduled_at", "run_after", "created_at", "completed_at")
    def _ser_task_datetimes(self, v: Optional[datetime]) -> Optional[str]:
        return _datetime_to_utc_z_iso(v)

    model_config = ConfigDict(from_attributes=True)


class PublicationExecutionLogResponse(BaseModel):
    id: str
    attempt_number: int
    started_at: datetime
    finished_at: Optional[datetime] = None
    http_status: Optional[int] = None
    external_publication_id: Optional[str] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    audit_context: Optional[Dict[str, Any]] = None
    result: Optional[str] = Field(
        default=None,
        description="Outcome: success, failed, internal_error, preflight_failed (mirrors audit_context.result when present)",
    )

    @field_serializer("started_at", "finished_at")
    def _ser_log_datetimes(self, v: Optional[datetime]) -> Optional[str]:
        return _datetime_to_utc_z_iso(v)

    model_config = ConfigDict(from_attributes=True)


class PublishingStatusHistoryResponse(BaseModel):
    id: str
    from_status: Optional[str] = None
    to_status: str
    reason: Optional[str] = None
    actor_type: str
    actor_user_id: Optional[str] = None
    extra_data: Optional[Dict[str, Any]] = None
    created_at: Optional[datetime] = None

    @field_serializer("created_at")
    def _ser_history_created_at(self, v: Optional[datetime]) -> Optional[str]:
        return _datetime_to_utc_z_iso(v)

    model_config = ConfigDict(from_attributes=True)


class PublicationTaskLogSummary(BaseModel):
    """Denormalized task context for audit UI (same data is embedded per execution in audit_context)."""

    campaign_id: str
    client_id: Optional[str] = None
    post_id: str
    post_title: Optional[str] = None
    platform: Optional[str] = None
    social_account_id: str
    social_account_label: Optional[str] = None
    scheduled_at: datetime

    @field_serializer("scheduled_at")
    def _ser_summary_scheduled_at(self, v: datetime) -> str:
        return _datetime_to_utc_z_iso(v) or ""


class TaskLogsResponse(BaseModel):
    task_id: str
    task_summary: PublicationTaskLogSummary
    executions: List[PublicationExecutionLogResponse]
    history: List[PublishingStatusHistoryResponse]


class PostPublicationExecutionsResponse(BaseModel):
    post_id: str
    executions: List[PublicationExecutionLogResponse]
