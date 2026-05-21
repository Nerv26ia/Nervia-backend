"""Publication task operations (pause / cancel / retry / logs)."""
from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_agency_id, get_current_user
from app.modules.auth.models import User
from app.modules.publishing.mappers import publication_task_to_response
from app.modules.publishing.schemas import PublicationTaskResponse, TaskLogsResponse
from app.modules.publishing.task_service import PublishingTaskService

router = APIRouter(prefix="/publication-tasks", tags=["publication-tasks"])


@router.post("/{task_id}/pause", response_model=PublicationTaskResponse)
def pause_publication_task(
    task_id: str,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
    current_user: User = Depends(get_current_user),
):
    task = PublishingTaskService.pause_task(db, task_id, agency_id, actor_user_id=str(current_user.id))
    return publication_task_to_response(task)


@router.post("/{task_id}/cancel", response_model=PublicationTaskResponse)
def cancel_publication_task(
    task_id: str,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
    current_user: User = Depends(get_current_user),
):
    task = PublishingTaskService.cancel_task(db, task_id, agency_id, actor_user_id=str(current_user.id))
    return publication_task_to_response(task)


@router.post("/{task_id}/retry", response_model=PublicationTaskResponse)
def retry_publication_task(
    task_id: str,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
    current_user: User = Depends(get_current_user),
):
    task = PublishingTaskService.retry_task(db, task_id, agency_id, actor_user_id=str(current_user.id))
    return publication_task_to_response(task)


@router.get("/{task_id}/logs", response_model=TaskLogsResponse)
def get_publication_task_logs(
    task_id: str,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    return PublishingTaskService.get_task_logs(db, task_id, agency_id)
