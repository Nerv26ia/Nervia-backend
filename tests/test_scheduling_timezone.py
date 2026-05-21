"""Scheduling time zone resolution (Checkpoint 6)."""

from datetime import datetime, time, timezone

from app.modules.scheduling.services.window_scheduler import effective_campaign_tz


def test_effective_campaign_tz_paris():
    from zoneinfo import ZoneInfo

    assert effective_campaign_tz("Europe/Paris") == ZoneInfo("Europe/Paris")


def test_effective_campaign_tz_empty_uses_utc():
    assert effective_campaign_tz(None) == timezone.utc
    assert effective_campaign_tz("") == timezone.utc
    assert effective_campaign_tz("   ") == timezone.utc


def test_effective_campaign_tz_invalid_falls_back_utc():
    assert effective_campaign_tz("NotA/ValidZone") == timezone.utc


def test_manual_combine_paris_winter_vs_utc():
    """Wall 2026-01-15 10:00 Europe/Paris is 09:00 UTC in standard time."""
    from zoneinfo import ZoneInfo

    local_tz = effective_campaign_tz("Europe/Paris")
    d = datetime(2026, 1, 15).date()
    local_dt = datetime.combine(d, time(10, 0), tzinfo=local_tz)
    utc_dt = local_dt.astimezone(timezone.utc)
    assert utc_dt.hour == 9
    assert utc_dt.minute == 0
