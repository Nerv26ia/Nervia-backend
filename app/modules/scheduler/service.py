from sqlalchemy.orm import Session
from app.modules.scheduler.models import ScheduledPost, ScheduledPostStatus
from app.modules.scheduler.schemas import ScheduledPostCreate
from app.modules.campaigns.models import Post, PostStatus
from app.modules.publishing.campaign_service import CampaignPublishingService
from app.modules.social.service import SocialService
from fastapi import HTTPException, status
from typing import List
from datetime import datetime, timezone


class SchedulerService:
    @staticmethod
    def schedule_post(
        db: Session,
        schedule_data: ScheduledPostCreate,
        tenant_id: str,
    ) -> ScheduledPost:
        """Schedule a post for future publishing (legacy scheduled_posts table)."""
        post = db.query(Post).filter(
            Post.id == schedule_data.post_id,
            Post.tenant_id == tenant_id,
        ).first()

        if not post:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Post not found",
            )

        if post.status not in (PostStatus.APPROVED_FINAL, PostStatus.SCHEDULED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Post must be approved_final or scheduled before legacy scheduling",
            )

        if schedule_data.scheduled_at <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Scheduled time must be in the future",
            )

        campaign = CampaignPublishingService.resolve_campaign_for_post(db, tenant_id, post)
        if not campaign:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Post has no campaign; cannot validate social account for scheduling",
            )
        CampaignPublishingService._validate_social_for_campaign(
            db, campaign, schedule_data.social_account_id
        )

        scheduled_post = ScheduledPost(
            tenant_id=tenant_id,
            post_id=schedule_data.post_id,
            social_account_id=schedule_data.social_account_id,
            scheduled_at=schedule_data.scheduled_at,
            status=ScheduledPostStatus.SCHEDULED,
        )

        db.add(scheduled_post)
        post.status = PostStatus.SCHEDULED
        db.commit()
        db.refresh(scheduled_post)
        return scheduled_post

    @staticmethod
    def get_scheduled_posts(
        db: Session,
        tenant_id: str,
        status_filter: ScheduledPostStatus = None,
    ) -> List[ScheduledPost]:
        """Get scheduled posts for tenant"""
        query = db.query(ScheduledPost).filter(ScheduledPost.tenant_id == tenant_id)
        if status_filter:
            query = query.filter(ScheduledPost.status == status_filter)
        return query.order_by(ScheduledPost.scheduled_at).all()

    @staticmethod
    def pause_scheduled_post(
        db: Session,
        scheduled_post_id: str,
        tenant_id: str,
    ) -> ScheduledPost:
        """Pause a scheduled post"""
        scheduled_post = (
            db.query(ScheduledPost)
            .filter(
                ScheduledPost.id == scheduled_post_id,
                ScheduledPost.tenant_id == tenant_id,
            )
            .first()
        )

        if not scheduled_post:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Scheduled post not found",
            )

        if scheduled_post.status not in [
            ScheduledPostStatus.SCHEDULED,
            ScheduledPostStatus.PENDING,
        ]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Can only pause scheduled or pending posts",
            )

        scheduled_post.status = ScheduledPostStatus.PAUSED
        db.commit()
        db.refresh(scheduled_post)
        return scheduled_post

    @staticmethod
    def cancel_scheduled_post(
        db: Session,
        scheduled_post_id: str,
        tenant_id: str,
    ) -> ScheduledPost:
        """Cancel a scheduled post"""
        scheduled_post = (
            db.query(ScheduledPost)
            .filter(
                ScheduledPost.id == scheduled_post_id,
                ScheduledPost.tenant_id == tenant_id,
            )
            .first()
        )

        if not scheduled_post:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Scheduled post not found",
            )

        if scheduled_post.status == ScheduledPostStatus.PUBLISHED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot cancel already published post",
            )

        scheduled_post.status = ScheduledPostStatus.CANCELLED
        db.commit()
        db.refresh(scheduled_post)
        return scheduled_post

    @staticmethod
    def process_due_posts(db: Session) -> List[ScheduledPost]:
        """Process posts that are due for publishing (legacy worker; prefer publishing worker)."""
        now = datetime.now(timezone.utc)

        due_posts = (
            db.query(ScheduledPost)
            .filter(
                ScheduledPost.status == ScheduledPostStatus.SCHEDULED,
                ScheduledPost.scheduled_at <= now,
            )
            .all()
        )

        published = []
        for scheduled_post in due_posts:
            try:
                scheduled_post.status = ScheduledPostStatus.PUBLISHING
                db.commit()

                SocialService.publish_post(
                    db,
                    scheduled_post.post_id,
                    scheduled_post.social_account_id,
                    scheduled_post.tenant_id,
                )

                scheduled_post.status = ScheduledPostStatus.PUBLISHED
                scheduled_post.published_at = datetime.now(timezone.utc)
                db.commit()
                published.append(scheduled_post)

            except Exception as e:
                scheduled_post.status = ScheduledPostStatus.FAILED
                scheduled_post.error_message = str(e)
                db.commit()

        return published
