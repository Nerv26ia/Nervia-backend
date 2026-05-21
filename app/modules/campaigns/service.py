import logging
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import text
from app.modules.campaigns.models import (
    Campaign,
    Post,
    MonthlyPlan,
    CampaignStatus,
    PostStatus,
    PostPlatform,
    SchedulingMode,
)

# Campaign statuses that allow AI monthly plan generation or regeneration (before approval/schedule/publish).
ALLOWED_PLAN_GENERATION_STATUSES = frozenset({
    CampaignStatus.DRAFT,
    CampaignStatus.PLANNING_GENERATED,
    CampaignStatus.PLANNING_EDITING,
})

# Campaign statuses that block "Reset Planning" (scheduled/published or later).
RESET_PLAN_BLOCKED_STATUSES = frozenset({
    CampaignStatus.SCHEDULED,
    CampaignStatus.PUBLISHING,
    CampaignStatus.COMPLETED,
    CampaignStatus.CANCELLED,
})

# Campaign statuses where plan post content / destinations must not be edited via PUT /posts.
_CONTENT_EDIT_BLOCKED_CAMPAIGN_STATUSES = frozenset({
    CampaignStatus.PLANNING_APPROVED,
    CampaignStatus.SCHEDULED,
    CampaignStatus.PUBLISHING,
    CampaignStatus.COMPLETED,
    CampaignStatus.CANCELLED,
    CampaignStatus.POSTS_GENERATED,
    CampaignStatus.POSTS_APPROVED,
})
from app.modules.campaigns.schemas import (
    CampaignCreate,
    CampaignUpdate,
    CampaignResponse,
    MonthlyPlanResponse,
    MonthlyPlanPost,
    GeneratePlanRequest,
    GeneratePlanResponse,
    GenerationOptions,
    resolve_generation_options,
)
from app.modules.ai.commercial_image_prompt import persist_default_ai_image_prompt_on_post
from app.modules.ai.service import AIService, validate_content_language
from app.modules.planning.services.distribution_service import distribute_posts_across_weeks
from app.modules.campaigns.communication_objective_classifier import (
    classify_communication_objective,
)
from app.modules.campaigns.constants import (
    MIN_POSTS_PER_WEEK_DEFAULT,
    MAX_POSTS_PER_WEEK_DEFAULT,
)
from app.modules.scheduling.services.window_scheduler import (
    assign_dates_and_times_for_campaign,
    NoPublicationWindowsError,
    NoApprovedPostsError,
)
from app.modules.clients.models import Client
from app.modules.agencies.models import Agency
from fastapi import HTTPException, status
from typing import Any, Dict, List, Optional
import uuid
from datetime import datetime, timezone, date, time

logger = logging.getLogger(__name__)

# Post statuses that are not yet part of the social publish pipeline (ignore for completion).
_POST_PRE_PUBLISH_PIPELINE: frozenset[PostStatus] = frozenset(
    {
        PostStatus.GENERATED,
        PostStatus.EDITED,
        PostStatus.READY_FOR_FINAL_REVIEW,
    }
)


def _post_platform_key(post: Post) -> str:
    raw = post.platform
    if raw is None:
        return ""
    return (raw.value if hasattr(raw, "value") else str(raw)).strip().lower()


def _ensure_client_in_agency(db: Session, client_id: str, agency_id: str) -> Client:
    client = db.query(Client).filter(
        Client.id == client_id,
        Client.agency_id == agency_id,
    ).first()
    if not client:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client not found or does not belong to your agency",
        )
    return client


def _scheduled_at_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    """Serialize post.scheduled_at for APIs/calendar as UTC with Z suffix (JS-friendly)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


class CampaignService:
    @staticmethod
    def get_plan(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> "GetPlanResponse":
        """
        Return the existing monthly plan (if any) for a campaign.
        If no plan exists yet, returns plan=null to match frontend's GetPlanResponse.
        """
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        # Assume at most one monthly plan per campaign.
        plan = (
            db.query(MonthlyPlan)
            .filter(MonthlyPlan.campaign_id == campaign.id)
            .first()
        )
        if not plan:
            from app.modules.campaigns.schemas import GetPlanResponse  # local import to avoid cycle

            return GetPlanResponse(plan=None)

        posts = sorted(plan.posts, key=lambda p: (p.week_number, p.id))
        from app.modules.campaigns.schemas import MonthlyPlanPost, MonthlyPlanResponse, GetPlanResponse  # local import

        plan_schema = MonthlyPlanResponse(
            id=plan.id,
            campaign_id=plan.campaign_id,
            posts=[
                MonthlyPlanPost(
                    id=p.id,
                    week_number=p.week_number,
                    title=p.title,
                    content=p.content,
                    platform=(
                        p.platform.value
                        if hasattr(p.platform, "value")
                        else str(p.platform)
                        if p.platform
                        else None
                    ),
                    status=p.status,
                    hashtags=getattr(p, "hashtags", None),
                    link=getattr(p, "link", None),
                    content_objective=getattr(p, "content_objective", None),
                    communication_objective=getattr(p, "communication_objective", None),
                    social_account_id=getattr(p, "social_account_id", None),
                    media_mode=getattr(p, "media_mode", None),
                    image_url=getattr(p, "image_url", None),
                    ai_image_prompt=getattr(p, "ai_image_prompt", None),
                    selected_post_image_candidate_id=getattr(
                        p, "selected_post_image_candidate_id", None
                    ),
                    image_generation_status=getattr(p, "image_generation_status", None),
                    final_media_source=getattr(p, "final_media_source", None),
                    extra_data=p.extra_data if isinstance(getattr(p, "extra_data", None), dict) else None,
                )
                for p in posts
            ],
            created_at=plan.created_at,
            updated_at=plan.updated_at,
            generation_config=plan.generation_config,
            total_posts=plan.total_posts,
            distribution_json=plan.distribution_json,
        )
        return GetPlanResponse(plan=plan_schema)

    @staticmethod
    def create_campaign(
        db: Session,
        campaign_data: CampaignCreate,
        agency_id: str,
        user_id: str,
    ) -> Campaign:
        client = _ensure_client_in_agency(db, campaign_data.client_id, agency_id)
        # Get tenant_id from client's agency
        tenant_id = client.agency.tenant_id
        campaign = Campaign(
            tenant_id=tenant_id,
            name=campaign_data.name,
            description=campaign_data.description,
            language=campaign_data.language,
            client_id=campaign_data.client_id,
            created_by=user_id,
            status=CampaignStatus.DRAFT,
        )
        db.add(campaign)
        db.commit()
        db.refresh(campaign)
        return campaign

    @staticmethod
    def get_campaigns(
        db: Session,
        agency_id: str,
        client_id: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
    ) -> List[Campaign]:
        q = db.query(Campaign).join(Client).filter(Client.agency_id == agency_id)
        if client_id:
            q = q.filter(Campaign.client_id == client_id)
        rows = q.offset(skip).limit(limit).all()
        for c in rows:
            if c.status == CampaignStatus.CANCELLED:
                continue
            try:
                CampaignService.sync_campaign_aggregate_publish_status(db, str(c.id))
            except Exception:
                logger.exception(
                    "sync_campaign_aggregate_publish_status failed during list (campaign_id=%s)",
                    c.id,
                )
        db.commit()
        return rows

    @staticmethod
    def get_campaign(
        db: Session,
        campaign_id: str,
        agency_id: str,
        with_names: bool = False,
    ) -> Campaign:
        campaign = (
            db.query(Campaign)
            .join(Client)
            .filter(
                Campaign.id == campaign_id,
                Client.agency_id == agency_id,
            )
            .first()
        )
        if not campaign:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Campaign not found",
            )
        return campaign

    @staticmethod
    def get_campaign_with_names(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> tuple[Campaign, str, str]:
        campaign = (
            db.query(Campaign, Agency.name.label("agency_name"), Client.name.label("client_name"))
            .join(Client, Campaign.client_id == Client.id)
            .join(Agency, Client.agency_id == Agency.id)
            .filter(Campaign.id == campaign_id, Client.agency_id == agency_id)
            .first()
        )
        if not campaign:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Campaign not found",
            )
        c, agency_name, client_name = campaign
        return c, agency_name or "", client_name or ""

    @staticmethod
    def update_campaign(
        db: Session,
        campaign_id: str,
        agency_id: str,
        campaign_data: CampaignUpdate,
    ) -> Campaign:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        update_data = campaign_data.model_dump(exclude_unset=True)
        for field, value in update_data.items():
            setattr(campaign, field, value)
        db.commit()
        db.refresh(campaign)
        return campaign

    @staticmethod
    def delete_campaign(db: Session, campaign_id: str, agency_id: str) -> None:
        """Delete a campaign and its related plans/posts (cascade). Fails if not found or wrong agency."""
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        db.delete(campaign)
        db.commit()

    @staticmethod
    def _attach_ai_image_to_generated_post(
        db: Session,
        post: Post,
        campaign: Campaign,
        plan: Optional[MonthlyPlan],
        *,
        variant_count: int = 1,
    ) -> None:
        """
        Persist one or more AI image options + public URLs on a freshly generated post (same outcome as
        apply_post_ai_image but leaves status GENERATED for the plan-generation flow).
        """
        from app.modules.ai.commercial_image_prompt import build_default_ai_image_prompt_for_post
        from app.modules.ai.image_gen import AiImageGenerationError, generate_image_bytes
        from app.modules.posts.ai_image_variants import (
            VARIANT_GENERATION_BATCH_ID,
            build_extra_with_ai_variants,
        )
        from app.modules.posts.media_constants import MEDIA_MODE_AI_IMAGE
        from app.modules.posts.media_service import delete_post_media_file, save_post_media_file
        from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

        ex = post.extra_data if isinstance(post.extra_data, dict) else {}
        n = max(1, min(5, int(variant_count)))
        base = build_default_ai_image_prompt_for_post(post, campaign, plan)
        batch_id = str(uuid.uuid4())
        variants: List[Dict[str, str]] = []
        try:
            for _ in range(n):
                img_bytes, mime = generate_image_bytes(prompt=base)
                token, url = save_post_media_file(img_bytes, mime)
                variants.append(
                    {
                        "media_storage_token": token,
                        "image_url": url,
                        VARIANT_GENERATION_BATCH_ID: batch_id,
                    }
                )
        except AiImageGenerationError:
            for v in variants:
                delete_post_media_file(v.get("media_storage_token"))
            raise
        merged = build_extra_with_ai_variants(
            ex,
            media_mode=MEDIA_MODE_AI_IMAGE,
            variants=variants,
            selected_index=0,
            ai_image_prompt=base[:4000],
        )
        from app.modules.posts.ai_image_generation_audit import append_ai_image_generation_audit

        merged = append_ai_image_generation_audit(
            merged,
            action="plan_attach",
            candidate_count=len(variants),
            generation_batch_id=batch_id,
        )
        post.extra_data = merged
        sync_post_media_columns_from_extra(post)
        from app.modules.campaigns.post_image_orchestration import (
            refresh_post_image_candidates_from_media_state,
        )

        refresh_post_image_candidates_from_media_state(db, post)
        db.flush()

    @staticmethod
    def generate_plan(
        db: Session,
        campaign_id: str,
        agency_id: str,
        request: Optional[GeneratePlanRequest] = None,
    ) -> GeneratePlanResponse:
        """
        Generate or regenerate the AI monthly plan for a campaign.
        When the campaign already has a non-approved plan, it is fully replaced:
        existing MonthlyPlan(s) and their Post rows are deleted (cascade), then
        a new plan and posts are created. Only one active plan per campaign;
        GET plan and GET posts therefore return only the latest plan.
        Optional request body provides generation parameters; defaults used when omitted.
        Regeneration is blocked after approval (PLANNING_APPROVED and beyond); use reset_plan first.
        """
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        if campaign.status not in ALLOWED_PLAN_GENERATION_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Approved planning cannot be regenerated directly. Reset or reopen planning first.",
            )
        options = resolve_generation_options(request, campaign.language)
        # Full replacement: delete existing plan(s) and their posts (cascade); old data is removed, not archived.
        for existing_plan in list(campaign.monthly_plans):
            db.delete(existing_plan)
        db.flush()
        try:
            raw_posts = AIService.generate_monthly_plan_posts(
                campaign_name=campaign.name,
                description=campaign.description or "",
                options=options,
            )
            for p in raw_posts:
                validate_content_language(p.get("content", ""), options.language)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            )

        total_posts = len(raw_posts)

        # When total_posts is an exact multiple of 4 weeks, prefer a perfectly even
        # weekly distribution (e.g. 24 -> [6, 6, 6, 6]). This matches per-channel
        # generation where we compute a fixed posts-per-week total up front
        # (sum of posts_per_channel_per_week) and expect every week to have the
        # same volume. For other totals (e.g. 13, 14, 15) we fall back to the
        # balanced distribution helper which spreads "extra" posts.
        if total_posts > 0 and total_posts % 4 == 0:
            per_week = total_posts // 4
            distribution = [per_week] * 4
        else:
            distribution = distribute_posts_across_weeks(
                total_posts,
                min_per_week=MIN_POSTS_PER_WEEK_DEFAULT,
                max_per_week=MAX_POSTS_PER_WEEK_DEFAULT,
            )
        # Build week_number for each post in order: first distribution[0] -> week 1, etc.
        week_assignments: List[int] = []
        for w in range(4):
            week_assignments.extend([w + 1] * distribution[w])

        # Store generation config for audit/debugging
        generation_config = options.model_dump()
        plan = MonthlyPlan(
            campaign_id=campaign.id,
            generation_config=generation_config,
            total_posts=total_posts,
            distribution_json=distribution,
        )
        db.add(plan)
        db.flush()
        # Resolve tenant_id for posts via campaign -> client -> agency.
        tenant_id = campaign.client.agency.tenant_id  # type: ignore[assignment]
        from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

        created_posts: List[Post] = []
        for i, p in enumerate(raw_posts):
            extra = {}
            if p.get("hashtags") is not None:
                extra["hashtags"] = p["hashtags"] if isinstance(p["hashtags"], list) else []
            if p.get("link") is not None and str(p.get("link", "")).strip():
                extra["link"] = str(p.get("link", "")).strip()
            if p.get("campaign_goal_tag") is not None:
                extra["campaign_goal_tag"] = str(p.get("campaign_goal_tag", ""))
            platform_raw = p.get("platform")
            platform = (
                PostPlatform(platform_raw.lower())
                if platform_raw and str(platform_raw).lower() in ("linkedin", "instagram")
                else None
            )
            week_number = week_assignments[i] if i < len(week_assignments) else 1
            cg_tag = p.get("campaign_goal_tag")
            cg_tag_s = str(cg_tag).strip() if cg_tag is not None and str(cg_tag).strip() else None
            post = Post(
                tenant_id=tenant_id,
                campaign_id=campaign.id,
                monthly_plan_id=plan.id,
                week_number=week_number,
                title=p.get("title"),
                content=p.get("content", ""),
                platform=platform,
                status=PostStatus.GENERATED,
                content_objective=p.get("content_objective"),
                communication_objective=classify_communication_objective(
                    content_objective=p.get("content_objective"),
                    title=p.get("title"),
                    content=p.get("content", ""),
                    campaign_goal_tag=cg_tag_s,
                ),
                extra_data=extra if extra else None,
            )
            db.add(post)
            sync_post_media_columns_from_extra(post)
            db.flush()
            if not options.include_ai_images:
                from app.modules.campaigns.post_image_orchestration import (
                    mark_post_text_only_planning_defaults,
                    refresh_post_image_candidates_from_media_state,
                )

                mark_post_text_only_planning_defaults(post)
                sync_post_media_columns_from_extra(post)
                refresh_post_image_candidates_from_media_state(db, post)
                # Per-post default image brief (no image bytes); used when user later enables AI images.
                persist_default_ai_image_prompt_on_post(post, campaign, plan)
            created_posts.append(post)

        if options.include_ai_images:
            from app.config import public_api_base_origin, settings
            from app.modules.ai.image_gen import AiImageGenerationError

            if not (settings.AI_API_KEY or "").strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="include_ai_images requires AI_API_KEY to be configured on the server.",
                )
            if not public_api_base_origin():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "include_ai_images requires APP_PUBLIC_API_URL so each image has a public HTTPS URL "
                        "that LinkedIn and Instagram can use at publish time."
                    ),
                )
            try:
                vcount = max(1, min(5, int(getattr(options, "ai_image_variants_per_post", 1) or 1)))
                for post in created_posts:
                    CampaignService._attach_ai_image_to_generated_post(
                        db, post, campaign, plan, variant_count=vcount
                    )
            except AiImageGenerationError as e:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=str(e)[:800],
                ) from e
            except ValueError as e:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(e)[:800],
                ) from e

        campaign.status = CampaignStatus.PLANNING_GENERATED
        db.commit()
        db.refresh(campaign)
        db.refresh(plan)
        plan_posts = sorted(plan.posts, key=lambda p: (p.week_number, p.id))
        campaign_schema = CampaignResponse.model_validate(campaign)
        plan_schema = MonthlyPlanResponse(
            id=plan.id,
            campaign_id=plan.campaign_id,
            posts=[
                MonthlyPlanPost(
                    id=p.id,
                    week_number=p.week_number,
                    title=p.title,
                    content=p.content,
                    platform=(
                        p.platform.value
                        if hasattr(p.platform, "value")
                        else str(p.platform)
                        if p.platform
                        else None
                    ),
                    status=p.status,
                    hashtags=getattr(p, "hashtags", None),
                    link=getattr(p, "link", None),
                    content_objective=getattr(p, "content_objective", None),
                    communication_objective=getattr(p, "communication_objective", None),
                    social_account_id=getattr(p, "social_account_id", None),
                    media_mode=getattr(p, "media_mode", None),
                    image_url=getattr(p, "image_url", None),
                    ai_image_prompt=getattr(p, "ai_image_prompt", None),
                    selected_post_image_candidate_id=getattr(
                        p, "selected_post_image_candidate_id", None
                    ),
                    image_generation_status=getattr(p, "image_generation_status", None),
                    final_media_source=getattr(p, "final_media_source", None),
                    extra_data=p.extra_data if isinstance(getattr(p, "extra_data", None), dict) else None,
                )
                for p in plan_posts
            ],
            created_at=plan.created_at,
            updated_at=plan.updated_at,
            generation_config=plan.generation_config,
            total_posts=plan.total_posts,
            distribution_json=plan.distribution_json,
        )
        # Backend currently always uses mock generator (see AIService.generate_monthly_plan_posts).
        return GeneratePlanResponse(
            campaign=campaign_schema,
            plan=plan_schema,
            generation_mode="mock",
        )

    @staticmethod
    def approve_plan(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> Campaign:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        if campaign.status not in (
            CampaignStatus.PLANNING_GENERATED,
            CampaignStatus.PLANNING_EDITING,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Campaign must have a generated plan to approve",
            )
        # Content + platform checks so approved posts are scheduler-ready; canceled posts stay canceled.
        posts_to_approve: List[Post] = []
        for plan in campaign.monthly_plans:
            for post in plan.posts:
                if post.status == PostStatus.CANCELED:
                    continue
                posts_to_approve.append(post)
        if not posts_to_approve:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No posts can be approved (all posts are canceled).",
            )
        from app.modules.posts.post_media_state import post_needs_image_for_post
        from app.modules.posts.publish_media_resolution import resolve_publish_media

        for post in posts_to_approve:
            if not post.content or not str(post.content).strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Post {post.id} has empty content; save drafts before approving.",
                )
            raw_pf = post.platform
            plat = (
                (raw_pf.value if hasattr(raw_pf, "value") else str(raw_pf or "")).strip().lower()
            )
            if plat not in ("linkedin", "instagram"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Post {post.id} must have platform linkedin or instagram before approval "
                        f"(got {plat!r})."
                    ),
                )
            if post_needs_image_for_post(post):
                r = resolve_publish_media(post)
                if plat == "instagram" and r.instagram_blocked_reason:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Post {post.id} cannot be approved for Instagram: {r.instagram_blocked_reason}",
                    )
                if plat == "linkedin" and r.linkedin_blocked_reason:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Post {post.id} cannot be approved for LinkedIn: {r.linkedin_blocked_reason}",
                    )

        now = datetime.now(timezone.utc)
        campaign.status = CampaignStatus.PLANNING_APPROVED
        campaign.approved_at = now
        for plan in campaign.monthly_plans:
            for post in plan.posts:
                if post.status == PostStatus.CANCELED:
                    continue
                post.status = PostStatus.APPROVED_FINAL
                post.approved_at = now
        db.commit()
        db.refresh(campaign)

        # If any plan uses auto_windowed scheduling, assign dates/times and mark campaign as scheduled
        for plan in campaign.monthly_plans:
            if plan.scheduling_mode == SchedulingMode.AUTO_WINDOWED:
                try:
                    assign_dates_and_times_for_campaign(db, campaign_id, plan_start_date=None)
                    db.refresh(campaign)
                    campaign.status = CampaignStatus.SCHEDULED
                    db.commit()
                    db.refresh(campaign)
                except ValueError:
                    pass  # e.g. no posts to assign
                break
        return campaign

    @staticmethod
    def reset_plan(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> Campaign:
        """
        Remove the campaign's monthly plan and all generated posts; set status to DRAFT.
        Not allowed when campaign is scheduled, publishing, or completed.
        """
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        if campaign.status in RESET_PLAN_BLOCKED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset planning is not allowed when the campaign is scheduled or published.",
            )
        for existing_plan in list(campaign.monthly_plans):
            db.delete(existing_plan)
        campaign.status = CampaignStatus.DRAFT
        campaign.approved_at = None
        db.flush()
        db.commit()
        db.refresh(campaign)
        return campaign

    @staticmethod
    def get_posts_by_campaign(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> List[Post]:
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        out = []
        for plan in campaign.monthly_plans:
            for post in plan.posts:
                out.append(post)
        return sorted(out, key=lambda p: (p.week_number, p.id))

    @staticmethod
    def sync_campaign_aggregate_publish_status(db: Session, campaign_id: str) -> None:
        """
        Move campaign.status toward scheduled / publishing / completed from post outcomes.

        When every LinkedIn/Instagram post that is in the publish pipeline is published,
        sets status to completed (UI: Finished). Safe to call after worker or manual publish.
        """
        campaign = (
            db.query(Campaign)
            .options(
                selectinload(Campaign.monthly_plans).selectinload(MonthlyPlan.posts),
            )
            .filter(Campaign.id == campaign_id)
            .first()
        )
        if not campaign or campaign.status == CampaignStatus.CANCELLED:
            return

        posts: list[Post] = []
        for plan in campaign.monthly_plans:
            posts.extend(plan.posts)

        counted: list[Post] = []
        for p in posts:
            if p.status == PostStatus.CANCELED:
                continue
            if _post_platform_key(p) not in ("linkedin", "instagram"):
                continue
            if p.status in _POST_PRE_PUBLISH_PIPELINE:
                continue
            in_pipeline = p.scheduled_at is not None or p.status in (
                PostStatus.SCHEDULED,
                PostStatus.PUBLISHING,
                PostStatus.PUBLISHED,
                PostStatus.PUBLISH_FAILED,
                PostStatus.PAUSED,
            )
            if not in_pipeline:
                continue
            counted.append(p)

        if not counted:
            return

        all_published = all(p.status == PostStatus.PUBLISHED for p in counted)
        any_publishing = any(p.status == PostStatus.PUBLISHING for p in counted)
        any_scheduled_or_queued = any(
            p.status in (PostStatus.SCHEDULED, PostStatus.APPROVED_FINAL, PostStatus.PAUSED)
            for p in counted
        )
        any_failed = any(p.status == PostStatus.PUBLISH_FAILED for p in counted)

        if all_published:
            campaign.status = CampaignStatus.COMPLETED
            return

        if any_publishing:
            campaign.status = CampaignStatus.PUBLISHING
            return

        if any_failed or any_scheduled_or_queued:
            if campaign.status in (
                CampaignStatus.DRAFT,
                CampaignStatus.PLANNING_GENERATED,
                CampaignStatus.PLANNING_EDITING,
                CampaignStatus.PLANNING_APPROVED,
                CampaignStatus.POSTS_GENERATED,
                CampaignStatus.POSTS_APPROVED,
            ):
                campaign.status = CampaignStatus.SCHEDULED
            elif campaign.status in (CampaignStatus.COMPLETED, CampaignStatus.PUBLISHING):
                campaign.status = CampaignStatus.SCHEDULED

    @staticmethod
    def load_post_for_content_mutation(db: Session, post_id: str, agency_id: str) -> Post:
        """Same access and lock rules as PUT /posts (title, body, media, destination)."""
        post = (
            db.query(Post)
            .join(MonthlyPlan)
            .join(Campaign)
            .join(Client)
            .filter(
                Post.id == post_id,
                Client.agency_id == agency_id,
            )
            .first()
        )
        if not post:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Post not found",
            )
        campaign = post.monthly_plan.campaign
        if campaign.status in _CONTENT_EDIT_BLOCKED_CAMPAIGN_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Editing is locked for this campaign status",
            )
        if post.status in (
            PostStatus.APPROVED_FINAL,
            PostStatus.SCHEDULED,
            PostStatus.PUBLISHING,
            PostStatus.PUBLISHED,
            PostStatus.PUBLISH_FAILED,
            PostStatus.CANCELED,
            PostStatus.PAUSED,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This post cannot be edited in its current status",
            )
        return post

    @staticmethod
    def update_post(
        db: Session,
        post_id: str,
        agency_id: str,
        title: Optional[str] = None,
        content: Optional[str] = None,
        hashtags: Optional[str] = None,
        link: Optional[str] = None,
        *,
        social_account_id: Optional[str] = None,
        update_social_account: bool = False,
        media_mode: Optional[str] = None,
        update_media_mode: bool = False,
    ) -> Post:
        post = CampaignService.load_post_for_content_mutation(db, post_id, agency_id)
        campaign = post.monthly_plan.campaign
        if campaign.status == CampaignStatus.PLANNING_GENERATED:
            campaign.status = CampaignStatus.PLANNING_EDITING
        if title is not None:
            post.title = title
        if content is not None:
            post.content = content
        if hashtags is not None:
            post.hashtags = hashtags if hashtags.strip() else None
        if link is not None:
            post.link = link.strip() or None
        if update_social_account:
            from app.modules.publishing.campaign_service import CampaignPublishingService

            if social_account_id is None or (isinstance(social_account_id, str) and not social_account_id.strip()):
                post.social_account_id = None
            else:
                sid = social_account_id.strip()
                acc = CampaignPublishingService._validate_social_for_campaign(db, campaign, sid)
                raw_pf = post.platform
                if raw_pf is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Post has no platform; cannot assign a social account",
                    )
                post_plat = (
                    raw_pf.value if hasattr(raw_pf, "value") else str(raw_pf)
                ).strip().lower()
                acc_plat = (
                    acc.platform.value
                    if hasattr(acc.platform, "value")
                    else str(acc.platform)
                ).strip().lower()
                if acc_plat != post_plat:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Account platform {acc_plat} does not match post platform {post_plat}",
                    )
                post.social_account_id = sid
        if update_media_mode and media_mode is not None:
            from app.modules.posts.media_constants import (
                ALLOWED_MEDIA_MODES,
                MEDIA_MODE_AI_IMAGE,
                MEDIA_MODE_TEXT_ONLY,
                MEDIA_MODE_UPLOAD_IMAGE,
            )
            from app.modules.posts.ai_image_variants import (
                delete_all_post_media_tokens_from_extra,
                strip_ai_image_variant_metadata,
            )
            from app.modules.posts.media_service import (
                clear_image_fields,
                merge_extra_for_media_mode,
            )

            mode = str(media_mode).strip().lower()
            if mode not in ALLOWED_MEDIA_MODES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid media_mode",
                )
            ex = post.extra_data if isinstance(post.extra_data, dict) else {}
            if mode == MEDIA_MODE_TEXT_ONLY:
                delete_all_post_media_tokens_from_extra(ex)
                post.extra_data = clear_image_fields(ex)
            elif mode in (MEDIA_MODE_UPLOAD_IMAGE, MEDIA_MODE_AI_IMAGE):
                delete_all_post_media_tokens_from_extra(ex)
                cleaned = strip_ai_image_variant_metadata(ex)
                post.extra_data = merge_extra_for_media_mode(
                    cleaned,
                    media_mode=mode,
                    image_url=None,
                    media_storage_token=None,
                )
            from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

            sync_post_media_columns_from_extra(post)
            from app.modules.campaigns.post_image_orchestration import (
                refresh_post_image_candidates_from_media_state,
            )

            refresh_post_image_candidates_from_media_state(db, post)
        post.status = PostStatus.EDITED
        db.commit()
        db.refresh(post)
        return post

    @staticmethod
    def apply_post_image_upload(
        db: Session,
        post_id: str,
        agency_id: str,
        *,
        file_content: bytes,
        content_type: str,
    ) -> Post:
        from app.modules.posts.ai_image_variants import (
            delete_all_post_media_tokens_from_extra,
            strip_ai_image_variant_metadata,
        )
        from app.modules.posts.media_constants import MEDIA_MODE_UPLOAD_IMAGE
        from app.modules.posts.media_service import merge_extra_for_media_mode, save_post_media_file

        post = CampaignService.load_post_for_content_mutation(db, post_id, agency_id)
        campaign = post.monthly_plan.campaign
        if campaign.status == CampaignStatus.PLANNING_GENERATED:
            campaign.status = CampaignStatus.PLANNING_EDITING
        ex = post.extra_data if isinstance(post.extra_data, dict) else {}
        delete_all_post_media_tokens_from_extra(ex)
        token, url = save_post_media_file(file_content, content_type)
        cleaned = strip_ai_image_variant_metadata(ex)
        post.extra_data = merge_extra_for_media_mode(
            cleaned,
            media_mode=MEDIA_MODE_UPLOAD_IMAGE,
            image_url=url,
            media_storage_token=token,
        )
        from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

        sync_post_media_columns_from_extra(post)
        from app.modules.campaigns.post_image_orchestration import (
            refresh_post_image_candidates_from_media_state,
        )

        refresh_post_image_candidates_from_media_state(db, post)
        post.status = PostStatus.EDITED
        db.commit()
        db.refresh(post)
        return post

    @staticmethod
    def apply_post_ai_image(
        db: Session,
        post_id: str,
        agency_id: str,
        *,
        prompt_override: Optional[str] = None,
        mode: str = "replace_all",
        selected_index: Optional[int] = None,
        candidate_count: int = 1,
    ) -> Post:
        from app.modules.ai.commercial_image_prompt import build_default_ai_image_prompt_for_post
        from app.modules.ai.image_gen import AiImageGenerationError, generate_image_bytes
        from app.modules.posts.ai_image_variants import (
            VARIANT_GENERATION_BATCH_ID,
            build_extra_with_ai_variants,
            delete_all_post_media_tokens_from_extra,
            ensure_variants_for_flat_ai_media,
            get_ai_image_selected_index,
            list_ai_image_variants,
            strip_ai_image_variant_metadata,
        )
        from app.modules.posts.ai_image_generation_audit import append_ai_image_generation_audit
        from app.modules.posts.media_constants import MEDIA_MODE_AI_IMAGE
        from app.modules.posts.media_service import delete_post_media_file, save_post_media_file

        post = CampaignService.load_post_for_content_mutation(db, post_id, agency_id)
        campaign = post.monthly_plan.campaign
        if campaign.status == CampaignStatus.PLANNING_GENERATED:
            campaign.status = CampaignStatus.PLANNING_EDITING
        ex = post.extra_data if isinstance(post.extra_data, dict) else {}
        ex = ensure_variants_for_flat_ai_media(ex)
        variants = list_ai_image_variants(ex)
        base = (prompt_override or "").strip()
        if not base:
            plan = getattr(post, "monthly_plan", None)
            base = build_default_ai_image_prompt_for_post(post, campaign, plan)
        mode_l = (mode or "replace_all").strip().lower()
        if mode_l not in ("replace_all", "append", "replace_selected"):
            mode_l = "replace_all"

        n_gen = (
            1
            if mode_l == "replace_selected"
            else max(1, min(5, int(candidate_count or 1)))
        )

        def _one_variant_image() -> Dict[str, str]:
            img_bytes, mime = generate_image_bytes(prompt=base)
            token, url = save_post_media_file(img_bytes, mime)
            return {"media_storage_token": token, "image_url": url}

        try:
            if mode_l == "replace_all":
                delete_all_post_media_tokens_from_extra(ex)
                batch_id = str(uuid.uuid4())
                built: List[Dict[str, str]] = []
                try:
                    for _ in range(n_gen):
                        v = _one_variant_image()
                        v[VARIANT_GENERATION_BATCH_ID] = batch_id
                        built.append(v)
                except AiImageGenerationError:
                    for v in built:
                        delete_post_media_file(v.get("media_storage_token"))
                    raise
                merged = build_extra_with_ai_variants(
                    strip_ai_image_variant_metadata(ex),
                    media_mode=MEDIA_MODE_AI_IMAGE,
                    variants=built,
                    selected_index=0,
                    ai_image_prompt=base[:4000],
                )
                merged = append_ai_image_generation_audit(
                    merged,
                    action="replace_all",
                    candidate_count=len(built),
                    generation_batch_id=batch_id,
                )
            elif mode_l == "append":
                batch_id = str(uuid.uuid4())
                new_chunk: List[Dict[str, str]] = []
                try:
                    for _ in range(n_gen):
                        v = _one_variant_image()
                        v[VARIANT_GENERATION_BATCH_ID] = batch_id
                        new_chunk.append(v)
                except AiImageGenerationError:
                    for v in new_chunk:
                        delete_post_media_file(v.get("media_storage_token"))
                    raise
                if not variants:
                    new_variants = new_chunk
                    sel = len(new_variants) - 1
                else:
                    new_variants = [*variants, *new_chunk]
                    sel = len(new_variants) - 1
                merged = build_extra_with_ai_variants(
                    strip_ai_image_variant_metadata(ex),
                    media_mode=MEDIA_MODE_AI_IMAGE,
                    variants=new_variants,
                    selected_index=sel,
                    ai_image_prompt=base[:4000],
                )
                merged = append_ai_image_generation_audit(
                    merged,
                    action="append",
                    candidate_count=len(new_chunk),
                    generation_batch_id=batch_id,
                )
            else:  # replace_selected
                if not variants:
                    delete_all_post_media_tokens_from_extra(ex)
                    img_bytes, mime = generate_image_bytes(prompt=base)
                    token, url = save_post_media_file(img_bytes, mime)
                    one = {
                        "media_storage_token": token,
                        "image_url": url,
                        VARIANT_GENERATION_BATCH_ID: str(uuid.uuid4()),
                    }
                    merged = build_extra_with_ai_variants(
                        strip_ai_image_variant_metadata(ex),
                        media_mode=MEDIA_MODE_AI_IMAGE,
                        variants=[one],
                        selected_index=0,
                        ai_image_prompt=base[:4000],
                    )
                    merged = append_ai_image_generation_audit(
                        merged,
                        action="replace_selected",
                        candidate_count=1,
                        generation_batch_id=one.get(VARIANT_GENERATION_BATCH_ID),
                    )
                else:
                    idx = (
                        int(selected_index)
                        if selected_index is not None
                        else get_ai_image_selected_index(ex, len(variants))
                    )
                    idx = max(0, min(idx, len(variants) - 1))
                    old_tok = variants[idx]["media_storage_token"]
                    delete_post_media_file(old_tok)
                    img_bytes, mime = generate_image_bytes(prompt=base)
                    token, url = save_post_media_file(img_bytes, mime)
                    new_variants = list(variants)
                    new_variants[idx] = {
                        "media_storage_token": token,
                        "image_url": url,
                        VARIANT_GENERATION_BATCH_ID: str(uuid.uuid4()),
                    }
                    merged = build_extra_with_ai_variants(
                        strip_ai_image_variant_metadata(ex),
                        media_mode=MEDIA_MODE_AI_IMAGE,
                        variants=new_variants,
                        selected_index=idx,
                        ai_image_prompt=base[:4000],
                    )
                    _bid = new_variants[idx].get(VARIANT_GENERATION_BATCH_ID)
                    merged = append_ai_image_generation_audit(
                        merged,
                        action="replace_selected",
                        candidate_count=1,
                        generation_batch_id=_bid if isinstance(_bid, str) else None,
                    )
        except AiImageGenerationError as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(e)[:800],
            ) from e

        post.extra_data = merged
        from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

        sync_post_media_columns_from_extra(post)
        from app.modules.campaigns.post_image_orchestration import (
            refresh_post_image_candidates_from_media_state,
        )

        refresh_post_image_candidates_from_media_state(db, post)
        post.status = PostStatus.EDITED
        db.commit()
        db.refresh(post)
        return post

    @staticmethod
    def select_post_ai_image_variant(
        db: Session,
        post_id: str,
        agency_id: str,
        *,
        selected_index: int,
    ) -> Post:
        from app.modules.posts.ai_image_variants import (
            apply_selected_variant_to_flat_fields,
            ensure_variants_for_flat_ai_media,
            list_ai_image_variants,
        )
        from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

        post = CampaignService.load_post_for_content_mutation(db, post_id, agency_id)
        campaign = post.monthly_plan.campaign
        if campaign.status == CampaignStatus.PLANNING_GENERATED:
            campaign.status = CampaignStatus.PLANNING_EDITING
        ex = post.extra_data if isinstance(post.extra_data, dict) else {}
        ex = ensure_variants_for_flat_ai_media(ex)
        variants = list_ai_image_variants(ex)
        if not variants:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No AI image options to select",
            )
        idx = max(0, min(int(selected_index), len(variants) - 1))
        ex["ai_image_selected_index"] = idx
        merged = apply_selected_variant_to_flat_fields(ex)
        post.extra_data = merged
        sync_post_media_columns_from_extra(post)
        from app.modules.campaigns.post_image_orchestration import (
            refresh_post_image_candidates_from_media_state,
        )

        refresh_post_image_candidates_from_media_state(db, post)
        post.status = PostStatus.EDITED
        db.commit()
        db.refresh(post)
        return post

    @staticmethod
    def schedule_campaign(
        db: Session,
        campaign_id: str,
        agency_id: str,
        plan_start_date: Optional[date] = None,
        time_zone: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Assign scheduled_date, scheduled_time, scheduled_at, and scheduling_window_id
        to all approved_final posts using publication windows; set post status to scheduled
        and campaign status to scheduled. Use after final approval (manual or auto).
        """
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        if campaign.status not in (
            CampaignStatus.PLANNING_APPROVED,
            CampaignStatus.SCHEDULED,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Campaign must be approved before scheduling posts.",
            )
        try:
            result = assign_dates_and_times_for_campaign(
                db,
                campaign_id,
                plan_start_date=plan_start_date,
                campaign_time_zone=time_zone,
            )
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
        if result["assigned_count"] > 0:
            db.refresh(campaign)
            campaign.status = CampaignStatus.SCHEDULED
            db.commit()
            db.refresh(campaign)
        return result

    @staticmethod
    def schedule_auto_campaign(
        db: Session,
        campaign_id: str,
        agency_id: str,
        plan_start_date: Optional[date] = None,
        time_zone: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Auto-schedule only for campaigns with planning approved; only posts with
        status approved_final. Uses balanced distribution and publication windows.
        Returns schedule grouped by week and by date.
        """
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        if campaign.status not in (
            CampaignStatus.PLANNING_APPROVED,
            CampaignStatus.SCHEDULED,
        ):
            # Business rule: campaign must be in a valid state for auto-scheduling
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Campaign is not in a valid status for auto-scheduling.",
            )
        try:
            result = assign_dates_and_times_for_campaign(
                db,
                campaign_id,
                plan_start_date=plan_start_date,
                campaign_time_zone=time_zone,
            )
        except NoApprovedPostsError as e:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(e),
            )
        except NoPublicationWindowsError as e:
            # No windows at all (custom or default) for at least one platform
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(e),
            )
        except ValueError as e:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            )
        if result["assigned_count"] > 0:
            db.refresh(campaign)
            campaign.status = CampaignStatus.SCHEDULED
            db.commit()
            db.refresh(campaign)

        # Build by_week (each week has by_date) and by_date (flat)
        schedule_by_week = result.get("schedule_by_week") or {}
        by_week_list: List[dict] = []
        all_by_date: dict[str, list] = {}
        for week_num in sorted(schedule_by_week.keys()):
            items = schedule_by_week[week_num]
            by_date_in_week: dict[str, list] = {}
            for item in items:
                d = item.get("scheduled_date") or (item.get("scheduled_at", "")[:10])
                if d:
                    by_date_in_week.setdefault(d, []).append(item)
                    all_by_date.setdefault(d, []).append(item)
            by_week_list.append({
                "week": week_num,
                "by_date": [
                    {"date": d, "posts": by_date_in_week[d]}
                    for d in sorted(by_date_in_week.keys())
                ],
            })
        by_date_list = [
            {"date": d, "posts": all_by_date[d]}
            for d in sorted(all_by_date.keys())
        ]
        result["by_week"] = by_week_list
        result["by_date"] = by_date_list
        return result

    @staticmethod
    def schedule_auto_campaign_debug(
        db: Session,
        campaign_id: str,
        agency_id: str,
        plan_start_date: Optional[date] = None,
        time_zone: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Debug helper: run auto-scheduling and return detailed diagnostics, including:
        - campaign status
        - post counts and platform grouping
        - window usage (custom vs default)
        - schedule grouped by week/date
        """
        from app.modules.campaigns.models import Post, PostStatus

        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        posts = (
            db.query(Post)
            .filter(Post.campaign_id == campaign_id)
            .all()
        )
        total_posts = len(posts)
        approved_posts = [p for p in posts if p.status == PostStatus.APPROVED_FINAL]
        by_platform: dict[str, int] = {}
        for p in posts:
            plat = p.platform.value if hasattr(p.platform, "value") else str(p.platform) if p.platform else "unknown"
            by_platform[plat] = by_platform.get(plat, 0) + 1

        debug: dict[str, Any] = {
            "campaign_id": campaign_id,
            "campaign_status": campaign.status.value if hasattr(campaign.status, "value") else str(campaign.status),
            "total_posts": total_posts,
            "approved_final_count": len(approved_posts),
            "posts_by_platform": by_platform,
        }

        try:
            result = CampaignService.schedule_auto_campaign(
                db, campaign_id, agency_id, plan_start_date, time_zone
            )
        except HTTPException as exc:
            debug["success"] = False
            debug["error"] = {
                "status_code": exc.status_code,
                "detail": exc.detail,
            }
            return debug

        debug["success"] = True
        debug["assigned_count"] = result.get("assigned_count", 0)
        debug["window_usage"] = result.get("window_usage", {})
        debug["by_week"] = result.get("by_week", [])
        debug["by_date"] = result.get("by_date", [])
        return debug

    @staticmethod
    def get_campaign_calendar(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> dict[str, Any]:
        """Return calendar grouped by week and by date; include platform, title, status, client, campaign."""
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        _, agency_name, client_name = CampaignService.get_campaign_with_names(
            db, campaign_id, agency_id
        )
        posts = CampaignService.get_posts_by_campaign(db, campaign_id, agency_id)
        by_week: dict[int, dict[str, list]] = {}
        by_date_flat: dict[str, list] = {}
        for p in posts:
            item = {
                "post_id": p.id,
                "platform": (
                    p.platform.value
                    if hasattr(p.platform, "value")
                    else str(p.platform)
                    if p.platform
                    else None
                ),
                "title": p.title,
                "status": p.status.value if hasattr(p.status, "value") else str(p.status),
                "week_number": p.week_number,
                "scheduled_at": _scheduled_at_utc_iso(p.scheduled_at),
                "scheduled_date": p.scheduled_date.isoformat() if p.scheduled_date else None,
                "scheduled_time": p.scheduled_time.strftime("%H:%M:%S") if p.scheduled_time else None,
                "client_name": client_name,
                "campaign_name": campaign.name,
            }
            wn = p.week_number
            by_week.setdefault(wn, {})
            if p.scheduled_date:
                d = p.scheduled_date.isoformat()
                by_week[wn].setdefault(d, []).append(item)
                by_date_flat.setdefault(d, []).append(item)
            else:
                by_week[wn].setdefault("_unscheduled", []).append(item)
        by_week_list = []
        for w in sorted(by_week.keys()):
            dated = [{"date": d, "posts": posts_list} for d, posts_list in sorted(by_week[w].items()) if d != "_unscheduled"]
            if "_unscheduled" in by_week[w]:
                dated.append({"date": "_unscheduled", "posts": by_week[w]["_unscheduled"]})
            by_week_list.append({"week": w, "by_date": dated})
        by_date_list = [
            {"date": d, "posts": by_date_flat[d]}
            for d in sorted(by_date_flat.keys())
        ]
        return {
            "campaign_id": campaign_id,
            "campaign_name": campaign.name,
            "client_name": client_name,
            "by_week": by_week_list,
            "by_date": by_date_list,
        }

    @staticmethod
    def get_publication_windows(
        db: Session,
        campaign_id: str,
        agency_id: str,
    ) -> List[Any]:
        """List publication windows for a campaign."""
        from app.modules.campaigns.models import PublicationWindow
        CampaignService.get_campaign(db, campaign_id, agency_id)
        windows = (
            db.query(PublicationWindow)
            .filter(PublicationWindow.campaign_id == campaign_id)
            .order_by(PublicationWindow.platform, PublicationWindow.day_of_week, PublicationWindow.start_time)
            .all()
        )
        return windows

    @staticmethod
    def save_publication_windows(
        db: Session,
        campaign_id: str,
        agency_id: str,
        windows: List[Any],
    ) -> List[Any]:
        """Replace campaign publication windows with the given list (schema objects with platform, day_of_week, start_time, end_time, priority, is_active)."""
        from app.modules.campaigns.models import PublicationWindow, PostPlatform, DayOfWeek
        campaign = CampaignService.get_campaign(db, campaign_id, agency_id)
        existing = (
            db.query(PublicationWindow)
            .filter(PublicationWindow.campaign_id == campaign_id)
            .all()
        )
        for w in existing:
            db.delete(w)
        db.flush()
        created = []
        for w in windows:
            platform_str = getattr(w, "platform", "linkedin")
            day_str = getattr(w, "day_of_week", "monday")
            platform_enum = PostPlatform(platform_str) if isinstance(platform_str, str) else platform_str
            day_enum = DayOfWeek(day_str) if isinstance(day_str, str) else day_str
            pw = PublicationWindow(
                campaign_id=campaign_id,
                platform=platform_enum,
                day_of_week=day_enum,
                start_time=getattr(w, "start_time", time(9, 0)),
                end_time=getattr(w, "end_time", time(17, 0)),
                priority=getattr(w, "priority", 1),
                is_active=getattr(w, "is_active", True),
            )
            db.add(pw)
            created.append(pw)
        db.commit()
        for p in created:
            db.refresh(p)
        return created

    @staticmethod
    def schedule_post_manual(
        db: Session,
        post_id: str,
        agency_id: str,
        scheduled_date: date,
        scheduled_time: "time",
        scheduling_note: Optional[str] = None,
        time_zone: Optional[str] = None,
    ) -> Post:
        """Manual override: set scheduled_date, scheduled_time, scheduled_at for one post. Audit log created."""
        from app.modules.campaigns.models import SchedulingLog
        from app.modules.scheduling.services.window_scheduler import effective_campaign_tz
        post = (
            db.query(Post)
            .join(MonthlyPlan)
            .join(Campaign)
            .join(Client)
            .filter(
                Post.id == post_id,
                Client.agency_id == agency_id,
            )
            .first()
        )
        if not post:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Post not found",
            )
        if post.status == PostStatus.CANCELED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot schedule a canceled post.",
            )
        if post.status == PostStatus.PUBLISHING:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot reschedule a post while it is publishing.",
            )
        if post.status not in (PostStatus.APPROVED_FINAL, PostStatus.SCHEDULED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only approved_final or already scheduled posts can be (re)scheduled.",
            )
        local_tz = effective_campaign_tz(time_zone)
        local_dt = datetime.combine(scheduled_date, scheduled_time, tzinfo=local_tz)
        dt_utc = local_dt.astimezone(timezone.utc)
        post.scheduled_date = scheduled_date
        post.scheduled_time = scheduled_time
        post.scheduled_at = dt_utc
        post.status = PostStatus.SCHEDULED
        # Only write audit log if scheduling_logs table exists (e.g. after migrations)
        try:
            db.execute(text("SELECT 1 FROM scheduling_logs LIMIT 1"))
            log = SchedulingLog(
                campaign_id=post.campaign_id,
                post_id=post.id,
                scheduled_at=dt_utc,
                window_id=None,
                scheduling_reason=scheduling_note or "manual_override",
            )
            db.add(log)
        except Exception:
            pass  # table missing; skip audit log, post update still applies
        db.commit()
        db.refresh(post)
        return post
