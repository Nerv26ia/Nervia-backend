"""
Publication window scheduling: assign real scheduled datetimes to posts
using campaign publication windows (or platform defaults).

Rules:
- Each post is scheduled only once.
- Different posts are distributed across different valid time windows.
- Spread posts across available week days; avoid stacking all on one day.
- Pick a random or evenly spaced minute within the window; avoid collisions.
"""

from __future__ import annotations

import logging
import random
from datetime import date, time, datetime, timedelta, timezone, tzinfo
from typing import TYPE_CHECKING

from sqlalchemy import text

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover — Python < 3.9
    ZoneInfo = None  # type: ignore[misc, assignment]

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class NoPublicationWindowsError(ValueError):
    """Raised when no publication windows (custom or default) exist for a platform."""


class NoApprovedPostsError(ValueError):
    """Raised when no approved_final posts exist to schedule for a campaign."""


def effective_campaign_tz(time_zone: str | None) -> tzinfo:
    """
    IANA zone for interpreting publication window wall times and plan weeks.
    Falls back to UTC if missing or invalid.
    """
    name = (time_zone or "").strip()
    if not name or ZoneInfo is None:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except Exception:
        logger.warning(
            "Invalid IANA time_zone for scheduling; using UTC.",
            extra={"time_zone": name},
        )
        return timezone.utc


# Default sample windows: (day_of_week, start_time, end_time)
# Times are naive; we combine with UTC dates.
DEFAULT_WINDOWS_LINKEDIN = [
    ("tuesday", time(10, 0), time(12, 0)),
    ("thursday", time(14, 0), time(16, 0)),
    ("friday", time(9, 0), time(11, 0)),
]

DEFAULT_WINDOWS_INSTAGRAM = [
    ("monday", time(11, 0), time(13, 0)),
    ("wednesday", time(15, 0), time(17, 0)),
    ("saturday", time(18, 0), time(20, 0)),
]

# Python weekday: Monday=0 .. Sunday=6
DAY_NAME_TO_WEEKDAY = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def get_default_windows_for_platform(platform: str) -> list[dict]:
    """
    Return default publication windows for a platform.

    LinkedIn: Tuesday 10:00-12:00, Thursday 14:00-16:00, Friday 09:00-11:00
    Instagram: Monday 11:00-13:00, Wednesday 15:00-17:00, Saturday 18:00-20:00

    Each item: {"day_of_week": str, "start_time": time, "end_time": time}
    """
    platform_lower = (platform or "").strip().lower()
    if platform_lower == "linkedin":
        return [
            {"day_of_week": d, "start_time": s, "end_time": e}
            for d, s, e in DEFAULT_WINDOWS_LINKEDIN
        ]
    if platform_lower == "instagram":
        return [
            {"day_of_week": d, "start_time": s, "end_time": e}
            for d, s, e in DEFAULT_WINDOWS_INSTAGRAM
        ]
    return []


def pick_datetime_within_window(
    week_number: int,
    day_of_week: str,
    start_time: time,
    end_time: time,
    plan_start_date: date,
    slot_index: int = 0,
    total_slots: int = 1,
    tz: timezone = timezone.utc,
) -> datetime:
    """
    Pick a single datetime inside the given window for the given plan week.

    - week_number: 1-4 (week 1 = first 7 days of plan month, etc.)
    - day_of_week: "monday" .. "sunday"
    - start_time, end_time: naive time (interpreted in tz)
    - plan_start_date: first day of the plan month (e.g. 2026-04-01)
    - slot_index, total_slots: when multiple posts share the same window,
      use evenly spaced minutes to avoid collision (slot_index 0 of 3 = early third)

    Returns timezone-aware datetime in tz.
    """
    target_weekday = DAY_NAME_TO_WEEKDAY.get((day_of_week or "").strip().lower())
    if target_weekday is None:
        target_weekday = 0  # monday fallback

    # Week 1 = days 0-6, week 2 = 7-13, week 3 = 14-20, week 4 = 21-27
    week_start = plan_start_date + timedelta(days=(week_number - 1) * 7)
    week_end = week_start + timedelta(days=6)

    # Find the date in this week that matches day_of_week
    d = week_start
    while d <= week_end:
        if d.weekday() == target_weekday:
            break
        d += timedelta(days=1)
    else:
        d = week_start  # fallback to first day of week

    # Pick a minute between start_time and end_time (evenly spaced if total_slots > 1)
    start_minutes = start_time.hour * 60 + start_time.minute
    end_minutes = end_time.hour * 60 + end_time.minute
    if end_minutes <= start_minutes:
        end_minutes += 24 * 60
    span = end_minutes - start_minutes
    if total_slots > 1 and span >= total_slots:
        # Evenly space: slot 0 gets first slot, etc.
        offset_minutes = (span * slot_index) // total_slots
    else:
        offset_minutes = random.randint(0, max(0, span - 1)) if span > 1 else 0
    chosen_minutes = start_minutes + offset_minutes
    if chosen_minutes >= 24 * 60:
        chosen_minutes -= 24 * 60
        d += timedelta(days=1)
    chosen_time = time(chosen_minutes // 60, chosen_minutes % 60, 0)

    dt = datetime.combine(d, chosen_time, tzinfo=tz)
    return dt


def assign_dates_and_times_for_campaign(
    db: Session,
    campaign_id: str,
    plan_start_date: date | None = None,
    *,
    campaign_time_zone: str | None = None,
) -> dict:
    """
    Assign scheduled_date, scheduled_time, scheduled_at, scheduling_window_id,
    and status=scheduled to all approved_final posts in the campaign, using
    publication windows (campaign's or platform defaults). Spread posts across
    days and windows; avoid collisions.

    If plan_start_date is None, uses the first day of the next month (from today).

    campaign_time_zone: IANA name (e.g. Europe/Madrid). Window times and picked slots are
    interpreted in this zone; scheduled_at is stored in UTC.

    Returns a summary dict: {
        "campaign_id": str,
        "assigned_count": int,
        "schedule_by_week": { 1: [...], 2: [...], 3: [...], 4: [...] },
    }
    """
    from app.modules.campaigns.models import (
        Campaign,
        Post,
        MonthlyPlan,
        PublicationWindow,
        SchedulingLog,
        PostStatus,
    )

    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise ValueError(f"Campaign not found: {campaign_id}")

    if plan_start_date is None:
        today = date.today()
        if today.month == 12:
            plan_start_date = date(today.year + 1, 1, 1)
        else:
            plan_start_date = date(today.year, today.month + 1, 1)

    # Collect approved_final posts from the campaign's current plan(s)
    plans = db.query(MonthlyPlan).filter(MonthlyPlan.campaign_id == campaign_id).all()
    posts: list[Post] = []
    for plan in plans:
        for p in plan.posts:
            if p.status == PostStatus.APPROVED_FINAL and not p.scheduled_at:
                posts.append(p)

    if not posts:
        logger.info(
            "No approved_final posts to auto-schedule for campaign.",
            extra={"campaign_id": campaign_id},
        )
        raise NoApprovedPostsError(
            "Cannot auto schedule because no approved_final posts exist for this campaign."
        )

    # Load publication_windows for this campaign (may be empty -> use defaults)
    db_windows_list = (
        db.query(PublicationWindow)
        .filter(
            PublicationWindow.campaign_id == campaign_id,
            PublicationWindow.is_active == True,
        )
        .all()
    )

    # Detect if scheduling_logs table exists so we can safely write logs;
    # if not present (e.g. migrations not yet applied), we skip log writes
    logging_enabled = True
    try:
        db.execute(text("SELECT 1 FROM scheduling_logs LIMIT 1"))
    except Exception:
        logging_enabled = False
        logger.warning(
            "Scheduling logs table not available; skipping scheduling audit logs.",
            extra={"campaign_id": campaign_id},
        )

    # Track which platforms used custom vs default windows for observability
    window_usage: dict[str, dict[str, bool]] = {}

    def get_effective_windows(
        platform_value,
    ) -> list[tuple[str, time, time, str | None]]:
        """
        Resolve effective windows for a platform:
        1) campaign-specific windows if present and valid
        2) otherwise, default windows by platform
        Raises NoPublicationWindowsError if none exist at all.
        """
        platform_str = (
            platform_value.value if hasattr(platform_value, "value") else str(platform_value)
        )
        campaign_windows = [
            w
            for w in db_windows_list
            if (
                w.platform.value == platform_str
                if hasattr(w.platform, "value")
                else str(w.platform) == platform_str
            )
        ]
        has_custom = bool(campaign_windows)
        if campaign_windows:
            window_usage[platform_str] = {
                "custom_windows": True,
                "default_windows": False,
            }
            valid_windows = []
            for w in campaign_windows:
                if not (w.start_time and w.end_time):
                    logger.warning(
                        "Skipping publication window with null times.",
                        extra={
                            "campaign_id": campaign_id,
                            "window_id": getattr(w, "id", None),
                            "platform": platform_str,
                        },
                    )
                    continue
                valid_windows.append(w)
            if valid_windows:
                return [
                    (
                        w.day_of_week.value
                        if hasattr(w.day_of_week, "value")
                        else str(w.day_of_week),
                        w.start_time,
                        w.end_time,
                        w.id,
                    )
                    for w in sorted(
                        valid_windows,
                        key=lambda x: (
                            x.day_of_week.value
                            if hasattr(x.day_of_week, "value")
                            else str(x.day_of_week),
                            x.start_time or time(0),
                        ),
                    )
                ]
            # No usable custom windows; fall through to defaults
            has_custom = False

        defaults = get_default_windows_for_platform(platform_str)
        if defaults:
            window_usage[platform_str] = {
                "custom_windows": has_custom,
                "default_windows": True,
            }
            return [
                (w["day_of_week"], w["start_time"], w["end_time"], None) for w in defaults
            ]

        # No custom or default windows at all for this platform
        window_usage.setdefault(
            platform_str,
            {"custom_windows": has_custom, "default_windows": False},
        )
        logger.warning(
            "No publication windows configured for platform.",
            extra={
                "campaign_id": campaign_id,
                "platform": platform_str,
            },
        )
        raise NoPublicationWindowsError(
            f"Cannot auto schedule because no publication windows are configured for platform {platform_str}"
        )

    # Group posts by (week_number, platform) to spread across windows
    by_week_platform: dict[tuple[int, str], list[Post]] = {}
    for p in posts:
        platform_str = (
            p.platform.value
            if hasattr(p.platform, "value")
            else str(p.platform)
            if p.platform
            else "linkedin"
        )
        key = (p.week_number, platform_str)
        by_week_platform.setdefault(key, []).append(p)

    tz = effective_campaign_tz(campaign_time_zone)
    schedule_by_week: dict[int, list[dict]] = {1: [], 2: [], 3: [], 4: []}
    used_minutes_per_day: dict[
        tuple[int, date, str], set[int]
    ] = {}  # (week, date, platform) -> set of minute-of-day

    for (week_num, platform_str), group in sorted(by_week_platform.items()):
        windows = get_effective_windows(platform_str)
        W = len(windows)
        group_sorted = sorted(group, key=lambda p: p.id)
        N = len(group_sorted)
        for i, post in enumerate(group_sorted):
            # Round-robin across windows so we don't stack all posts on one day
            win_index = i % W
            day_of_week, start_t, end_t, window_id = windows[win_index]
            # How many posts share this window (indices i where i % W == win_index)
            total_in_window = (N - win_index + W - 1) // W
            slot_index = i // W  # 0-based index within this window

            dt_local = pick_datetime_within_window(
                week_number=week_num,
                day_of_week=day_of_week,
                start_time=start_t,
                end_time=end_t,
                plan_start_date=plan_start_date,
                slot_index=slot_index,
                total_slots=max(1, total_in_window),
                tz=tz,
            )

            # Avoid collision: if this minute was used for same (week, date, platform), nudge
            day_date = dt_local.date()
            minute_key = (week_num, day_date, platform_str)
            used = used_minutes_per_day.setdefault(minute_key, set())
            minute_of_day = dt_local.hour * 60 + dt_local.minute
            while minute_of_day in used and minute_of_day < 24 * 60 - 1:
                minute_of_day += 1
                dt_local = dt_local.replace(minute=minute_of_day % 60, hour=minute_of_day // 60)
            used.add(minute_of_day)

            dt_utc = dt_local.astimezone(timezone.utc)
            post.scheduled_date = dt_local.date()
            post.scheduled_time = time(dt_local.hour, dt_local.minute, 0)
            post.scheduled_at = dt_utc
            post.scheduling_window_id = window_id
            post.status = PostStatus.SCHEDULED

            scheduled_at_iso = dt_utc.isoformat().replace("+00:00", "Z")
            schedule_entry = {
                "post_id": post.id,
                "platform": platform_str,
                "scheduled_at": scheduled_at_iso,
                "scheduled_date": dt_local.date().isoformat(),
                "day_of_week": day_of_week,
                "title": getattr(post, "title", None),
                "status": post.status.value
                if hasattr(post.status, "value")
                else str(post.status),
            }
            schedule_by_week[week_num].append(schedule_entry)

            logger.info(
                "Auto-scheduled post.",
                extra={
                    "campaign_id": campaign_id,
                    "post_id": post.id,
                    "platform": platform_str,
                    "week_number": week_num,
                    "scheduled_at": schedule_entry["scheduled_at"],
                    "scheduled_date": schedule_entry["scheduled_date"],
                    "day_of_week": day_of_week,
                    "used_custom_windows": window_usage.get(platform_str, {}).get(
                        "custom_windows", False
                    ),
                    "used_default_windows": window_usage.get(platform_str, {}).get(
                        "default_windows", False
                    ),
                },
            )

            if logging_enabled:
                log = SchedulingLog(
                    campaign_id=campaign_id,
                    post_id=post.id,
                    scheduled_at=dt_utc,
                    window_id=window_id,
                    scheduling_reason="auto_windowed",
                )
                db.add(log)

    # Validation: do not schedule all posts on the same day unless total_posts == 1
    if len(posts) > 1:
        distinct_dates = {p.scheduled_date for p in posts if p.scheduled_date}
        if len(distinct_dates) < 2:
            db.rollback()
            logger.warning(
                "Scheduling would assign all posts to the same day.",
                extra={
                    "campaign_id": campaign_id,
                    "total_posts": len(posts),
                    "distinct_dates": [d.isoformat() for d in distinct_dates],
                },
            )
            raise ValueError(
                "Scheduling would assign all posts to the same day. "
                "Ensure multiple publication windows across different days."
            )

    db.commit()
    logger.info(
        "Completed auto-scheduling for campaign.",
        extra={
            "campaign_id": campaign_id,
            "approved_posts_count": len(posts),
            "assigned_count": len(
                [p for p in posts if p.scheduled_date and p.scheduled_at]
            ),
            "plan_start_date": plan_start_date.isoformat(),
            "window_usage": window_usage,
        },
    )
    return {
        "campaign_id": campaign_id,
        "assigned_count": len(posts),
        "plan_start_date": plan_start_date.isoformat(),
        "schedule_by_week": schedule_by_week,
        "window_usage": window_usage,
    }


def build_schedule_summary_by_week(schedule_by_week: dict) -> list[dict]:
    """
    Helper: format schedule_by_week for display (e.g. API response).
    Returns list of { "week": int, "posts": [ { "post_id", "platform", "scheduled_at" } ] }.
    """
    return [
        {"week": w, "posts": schedule_by_week.get(w, [])}
        for w in sorted(schedule_by_week.keys())
    ]
