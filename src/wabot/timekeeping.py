import re
from datetime import UTC, datetime, timedelta

from wabot.models import TIMER_SECONDS

INVALID_TIME = "Invalid payout time. Use HH:MM in EVE Time (UTC)."
EXPIRED_TIME = "The respawn time has already passed. No completion was recorded."
CLOCK_SLACK = timedelta(minutes=3)  # a typed time this far ahead is still today


def resolve_payout(value: str, now: datetime) -> tuple[int, int]:
    """Resolve the last occurrence of HH:MM using the interaction's UTC creation time."""
    payout, due, late = resolve_payout_allow_late(value, now)
    if late:
        raise ValueError(EXPIRED_TIME)
    return payout, due


def resolve_payout_allow_late(value: str, now: datetime) -> tuple[int, int, bool]:
    """Like resolve_payout, but a passed respawn time returns late=True instead of failing.

    The site board's Done still records such a site for /stats and /rank, without a ping.
    """
    if now.tzinfo is None:
        raise ValueError("Interaction creation time must be timezone-aware.")
    value = value.strip()
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError(INVALID_TIME)
    now = now.astimezone(UTC)
    hour, minute = map(int, value.split(":"))
    payout = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    # A minute or two ahead is the PC clock running ahead of Discord's, not yesterday
    # (audit 2026-12-16): only a time more than CLOCK_SLACK ahead means the day before.
    if payout > now + CLOCK_SLACK:
        payout -= timedelta(days=1)
    elif payout + timedelta(days=1) <= now + CLOCK_SLACK:  # 00:01 typed at 23:59
        payout += timedelta(days=1)
    due = payout + timedelta(seconds=TIMER_SECONDS)
    return int(payout.timestamp()), int(due.timestamp()), due <= now


def eve_time(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d %H:%M EVE Time (UTC)")
