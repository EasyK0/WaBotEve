from datetime import UTC, datetime

import discord

from wabot.messages import MessageSettings, clip_text
from wabot.models import SYSTEMS, RankPage, Timer
from wabot.timekeeping import eve_time

NO_MENTIONS = discord.AllowedMentions.none()
# Card colours of the site messages (Discord's own green, amber, blurple and grey).
GREEN = 0x23A55A
AMBER = 0xF2A93B
BLURPLE = 0x5865F2
GREY = 0x80848E


def safe_name(value: str) -> str:
    # Keep each author on one line and neutralize markdown and Discord mention syntax.
    clean = " ".join(value.split())[:80]
    clean = clean.replace("<", "‹").replace(">", "›")
    return discord.utils.escape_markdown(discord.utils.escape_mentions(clean))


def timer_values(timer: Timer) -> dict:
    return {
        "system": SYSTEMS[timer.system],
        "payout": eve_time(timer.payout_at),
        "respawn": eve_time(timer.due_at),
        "remaining": f"<t:{timer.due_at}:R>",
        "timer_id": str(timer.id),
        "author": safe_name(timer.author_name) or "User " + timer.author_id,
    }


def eve_clock(timestamp: int) -> str:
    """Short EVE time for cards, e.g. 15:51 EVE."""
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%H:%M EVE")


def timer_message(timer: Timer, *, inserted: bool, messages: MessageSettings | None = None) -> str:
    title = "Completion recorded" if inserted else "Completion already recorded"
    increment = "+1" if inserted else "+0 (duplicate interaction)"
    return (messages or MessageSettings()).render(
        "timer_confirmation", title=title, increment=increment, **timer_values(timer)
    )


def timer_reply(
    timer: Timer, *, inserted: bool, messages: MessageSettings | None = None
) -> tuple[str | None, discord.Embed | None]:
    """(content, embed) of a completion: an admin's edited text stays plain text."""
    messages = messages or MessageSettings()
    if "timer_confirmation" in messages.overrides:
        return timer_message(timer, inserted=inserted, messages=messages), None
    title = f"✅ {SYSTEMS[timer.system]} done · {timer_values(timer)['author']}"
    if not inserted:
        title += " · already recorded"
    embed = discord.Embed(title=clip_text(title, 256), colour=GREEN)
    embed.add_field(name="Payout", value=eve_clock(timer.payout_at))
    embed.add_field(name="Respawn", value=f"{eve_clock(timer.due_at)} · <t:{timer.due_at}:R>")
    embed.set_footer(text=f"Timer {timer.id} · counts toward /stats and /rank")
    return None, embed


def stats_message(counts: dict[str, int], messages: MessageSettings | None = None) -> str:
    rows = "\n".join(f"{name}: {counts[key]}" for key, name in SYSTEMS.items())
    return (messages or MessageSettings()).render("stats", rows=rows, total=counts["total"])


def rank_message(
    result: RankPage, guild: discord.Guild, messages: MessageSettings | None = None
) -> str:
    rows = []
    for entry in result.entries:
        # Pilots from the web panel without Discord (Trusted+) have IDs like web:login.
        member = guild.get_member(int(entry.author_id)) if entry.author_id.isdigit() else None
        name = member.display_name if member else entry.author_name
        name = safe_name(name) if name else ""
        name = name or f"User {entry.author_id}"
        rows.append(f"{entry.rank}. {name} — {entry.count}")
    return (messages or MessageSettings()).render(
        "rank", rows="\n".join(rows), page=result.page, pages=result.total_pages
    )
