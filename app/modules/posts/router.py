from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session
from app.database import get_db
from app.modules.campaigns.schemas import (
    PostUpdate,
    PostResponse,
    PostScheduleUpdate,
    PostGenerateAiImageRequest,
    PostSelectAiImageVariantRequest,
)
from app.modules.campaigns.service import CampaignService
from app.modules.publishing.schemas import PostPublicationExecutionsResponse
from app.modules.publishing.task_service import PublishingTaskService
from app.dependencies import get_current_agency_id

router = APIRouter(prefix="/posts", tags=["posts"])


@router.get("/{post_id}/publication-executions", response_model=PostPublicationExecutionsResponse)
def list_post_publication_executions(
    post_id: str,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    """Worker + manual publish attempts for this post (audit / debugging)."""
    return PublishingTaskService.list_post_publication_executions(db, post_id, agency_id)


@router.put("/{post_id}", response_model=PostResponse)
def update_post(
    post_id: str,
    data: PostUpdate,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    """Update post title, content, hashtags, link, and/or per-post destination. Marks post as edited while planning. Locked when the campaign is approved, scheduled, or later."""
    return CampaignService.update_post(
        db,
        post_id,
        agency_id,
        title=data.title,
        content=data.content,
        hashtags=data.hashtags,
        link=data.link,
        social_account_id=data.social_account_id,
        update_social_account="social_account_id" in data.model_fields_set,
        media_mode=data.media_mode,
        update_media_mode="media_mode" in data.model_fields_set,
    )


@router.post("/{post_id}/media-upload", response_model=PostResponse)
async def upload_post_media(
    post_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    """JPEG/PNG/WebP; stores file and sets extra_data for Instagram + LinkedIn image publish."""
    ct = (file.content_type or "application/octet-stream").strip()
    body = await file.read()
    if not body:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Empty file")
    try:
        post = CampaignService.apply_post_image_upload(
            db,
            post_id,
            agency_id,
            file_content=body,
            content_type=ct,
        )
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return PostResponse.model_validate(post)


@router.post("/{post_id}/ai-image", response_model=PostResponse)
def generate_post_ai_image(
    post_id: str,
    data: PostGenerateAiImageRequest,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    """Generate a square image via OpenAI and attach it like an upload (requires AI_API_KEY)."""
    post = CampaignService.apply_post_ai_image(
        db,
        post_id,
        agency_id,
        prompt_override=data.prompt,
        mode=data.mode or "replace_all",
        selected_index=data.selected_index,
        candidate_count=data.candidate_count,
    )
    return PostResponse.model_validate(post)


@router.put("/{post_id}/ai-image/selection", response_model=PostResponse)
def select_post_ai_image_variant(
    post_id: str,
    data: PostSelectAiImageVariantRequest,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    """Choose which stored AI image option is used for this post at publish time."""
    post = CampaignService.select_post_ai_image_variant(
        db,
        post_id,
        agency_id,
        selected_index=data.selected_index,
    )
    return PostResponse.model_validate(post)


@router.put("/{post_id}/schedule", response_model=PostResponse)
def schedule_post(
    post_id: str,
    data: PostScheduleUpdate,
    db: Session = Depends(get_db),
    agency_id: str = Depends(get_current_agency_id),
):
    """Manual override: set scheduled_date, scheduled_time for one post. Only for approved_final or scheduled; cannot edit canceled. Creates scheduling audit log."""
    return CampaignService.schedule_post_manual(
        db,
        post_id,
        agency_id,
        scheduled_date=data.scheduled_date,
        scheduled_time=data.scheduled_time,
        scheduling_note=data.scheduling_note,
        time_zone=data.time_zone,
    )
