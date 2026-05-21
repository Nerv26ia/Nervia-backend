from app.modules.publishing.models import PublicationExecutionLog, ScheduledPublicationTask
from app.modules.publishing.schemas import PublicationExecutionLogResponse, PublicationTaskResponse


def publication_task_to_response(task: ScheduledPublicationTask) -> PublicationTaskResponse:
    st = task.status.value if hasattr(task.status, "value") else str(task.status)
    return PublicationTaskResponse(
        id=str(task.id),
        campaign_id=str(task.campaign_id),
        post_id=str(task.post_id),
        social_account_id=str(task.social_account_id),
        scheduled_at=task.scheduled_at,
        run_after=task.run_after,
        status=st,
        attempt_count=task.attempt_count,
        max_attempts=task.max_attempts,
        last_error_code=task.last_error_code,
        last_error_message=task.last_error_message,
        external_publication_id=task.external_publication_id,
        created_at=task.created_at,
        completed_at=task.completed_at,
    )


def execution_log_to_response(log: PublicationExecutionLog) -> PublicationExecutionLogResponse:
    ac = log.audit_context if isinstance(log.audit_context, dict) else {}
    r = ac.get("result")
    return PublicationExecutionLogResponse(
        id=str(log.id),
        attempt_number=log.attempt_number,
        started_at=log.started_at,
        finished_at=log.finished_at,
        http_status=log.http_status,
        external_publication_id=log.external_publication_id,
        error_code=log.error_code,
        error_detail=log.error_detail,
        audit_context=log.audit_context,
        result=r if isinstance(r, str) else None,
    )
