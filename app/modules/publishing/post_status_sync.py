"""Keep Post.status aligned with ScheduledPublicationTask lifecycle (Checkpoint 9)."""

from __future__ import annotations

from app.modules.campaigns.models import Post, PostStatus


def sync_post_on_worker_claim(post: Post | None) -> None:
    """When the worker claims a task (task → publishing), move eligible posts to publishing."""
    if not post:
        return
    if post.status in (PostStatus.SCHEDULED, PostStatus.APPROVED_FINAL):
        post.status = PostStatus.PUBLISHING


def sync_post_on_publish_soft_retry(post: Post | None) -> None:
    """Publish failed transiently; task re-queued — post returns to scheduled."""
    if not post:
        return
    post.status = PostStatus.SCHEDULED


def sync_post_on_task_pause(post: Post | None) -> None:
    if not post:
        return
    if post.status in (
        PostStatus.SCHEDULED,
        PostStatus.APPROVED_FINAL,
        PostStatus.PUBLISHING,
    ):
        post.status = PostStatus.PAUSED


def sync_post_on_task_cancel(post: Post | None) -> None:
    if not post:
        return
    if post.status == PostStatus.PUBLISHED:
        return
    post.status = PostStatus.CANCELED


def sync_post_on_task_retry_queued(post: Post | None) -> None:
    if not post:
        return
    if post.scheduled_at:
        post.status = PostStatus.SCHEDULED
    else:
        post.status = PostStatus.APPROVED_FINAL
