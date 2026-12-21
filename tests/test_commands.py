from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
import pytest_asyncio

from wabot.bot import Wabot
from wabot.commands import (
    ADMIN_ERROR,
    AUTHOR_LIMIT_ERROR,
    CONTEXT_ERROR,
    GUILD_LIMIT_ERROR,
    MAX_ACTIVE_PER_GUILD,
    PERMISSION_ERROR,
    SAVE_ERROR,
    CommandHandlers,
)
from wabot.config import Settings
from wabot.formatting import rank_message
from wabot.models import RankEntry, RankPage
from wabot.queue import DeliveryQueue
from wabot.repository import Repository
from wabot.transport import Delivery, reminder_payload


def interaction(
    *,
    identity=100,
    guild=1,
    system_channel=discord.ChannelType.text,
    mention=True,
    send=True,
    now=None,
    name="Pilot",
):
    result = Mock(spec=discord.Interaction)
    result.id = identity
    result.guild_id = guild
    result.channel_id = 10
    result.guild = Mock(spec=discord.Guild) if guild else None
    if result.guild:
        result.guild.get_member.return_value = None
    result.channel = Mock(spec=discord.TextChannel)
    result.channel.type = system_channel
    result.app_permissions = SimpleNamespace(
        view_channel=True, send_messages=send, mention_everyone=mention
    )
    result.user = SimpleNamespace(id=20, display_name=name)
    result.created_at = now or datetime(2026, 9, 18, 20, 25, tzinfo=UTC)
    result.response = Mock()
    result.response.is_done.return_value = False

    async def defer(**kwargs):
        result.response.is_done.return_value = True

    result.response.defer = AsyncMock(side_effect=defer)
    result.response.send_message = AsyncMock()
    result.edit_original_response = AsyncMock()
    result.delete_original_response = AsyncMock()
    result.followup = SimpleNamespace(send=AsyncMock())
    return result


@pytest_asyncio.fixture
async def setup(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    settings = Settings("unused", ("1",), repo.path, tmp_path / "backups")
    try:
        yield repo, settings, CommandHandlers(repo, settings)
    finally:
        await repo.close()


async def test_committed_success_public_with_mentions_disabled(setup):
    repo, _, commands = setup
    call = interaction(name="**Pilot** @everyone <@123>")
    await commands.timer(call, "20:20", "kino")
    row = await repo.get_timer(1)
    assert row.created_at == int(call.created_at.timestamp())
    assert row.due_at - row.payout_at == 1380
    assert (await repo.stats("1"))["total"] == 1
    call.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    assert call.followup.send.call_args.args[0] is None
    embed = call.followup.send.call_args.kwargs["embed"]
    assert embed.colour.value == 0x23A55A and embed.title.startswith("✅ Kino done · ")
    assert "@everyone" not in embed.title and "<@123>" not in embed.title
    assert "\\*\\*Pilot\\*\\*" in embed.title
    respawn = int(datetime(2026, 9, 18, 20, 43, tzinfo=UTC).timestamp())
    assert [(f.name, f.value) for f in embed.fields] == [
        ("Payout", "20:20 EVE"),
        ("Respawn", f"20:43 EVE · <t:{respawn}:R>"),
    ]
    assert embed.footer.text == "Timer 1 · counts toward /stats and /rank"
    assert call.edit_original_response.call_args.kwargs["embed"] is embed
    assert call.followup.send.call_args.kwargs["ephemeral"] is False
    assert call.followup.send.call_args.kwargs["allowed_mentions"].to_dict()["parse"] == []


async def test_timer_without_ping_does_not_require_mention_permission(setup):
    from dataclasses import replace

    from wabot.messages import MessageSettings

    repo, settings, commands = setup
    commands.settings = replace(
        settings,
        messages=MessageSettings({"timer_reminder": "Check the systems! Timer {timer_id}"}),
    )
    call = interaction(mention=False)
    await commands.timer(call, "20:20", "kino")
    assert (await repo.stats("1"))["total"] == 1
    call.followup.send.assert_awaited_once()


@pytest.mark.parametrize(
    "overrides,error",
    [
        ({"guild": None}, CONTEXT_ERROR),
        ({"guild": 2}, CONTEXT_ERROR),
        ({"system_channel": discord.ChannelType.public_thread}, CONTEXT_ERROR),
        ({"system_channel": discord.ChannelType.forum}, CONTEXT_ERROR),
        ({"system_channel": discord.ChannelType.news}, CONTEXT_ERROR),
        ({"send": False}, PERMISSION_ERROR),
    ],
)
async def test_context_and_permission_rejections_save_nothing(setup, overrides, error):
    repo, _, commands = setup
    call = interaction(**overrides)
    await commands.timer(call, "20:20", "kino")
    assert (await repo.stats("1"))["total"] == 0
    call.response.send_message.assert_awaited_once()
    assert call.response.send_message.call_args.args[0] == error
    assert call.response.send_message.call_args.kwargs["ephemeral"] is True
    call.followup.send.assert_not_called()


@pytest.mark.parametrize(
    "value,system,error",
    [
        ("9:05", "kino", "Invalid payout time. Use HH:MM in EVE Time (UTC)."),
        ("20:00", "kino", "The respawn time has already passed. No completion was recorded."),
        ("20:20", "jita", "Choose Kino, Niarja or Archee."),
    ],
)
async def test_bad_arguments_do_not_record(setup, value, system, error):
    repo, _, commands = setup
    call = interaction()
    await commands.timer(call, value, system)
    assert call.response.send_message.call_args.args[0] == error
    assert (await repo.stats("1"))["total"] == 0


async def test_failed_save_only_reports_private_failure(setup):
    repo, _, commands = setup
    commands.repository = SimpleNamespace(record_timer=AsyncMock(side_effect=OSError("secret")))
    call = interaction()
    await commands.timer(call, "20:20", "kino")
    assert call.edit_original_response.call_args.kwargs["content"] == SAVE_ERROR
    call.followup.send.assert_not_called()
    assert (await repo.stats("1"))["total"] == 0


async def test_duplicate_and_identical_new_interaction(setup):
    repo, _, commands = setup
    await commands.timer(interaction(), "20:20", "kino")
    duplicate = interaction()
    await commands.timer(duplicate, "20:20", "kino")
    title = duplicate.followup.send.call_args.kwargs["embed"].title
    assert title.endswith("· already recorded")
    # Another report of the same system and payout is the same site (also from the site board).
    same_site = interaction(identity=101)
    await commands.timer(same_site, "20:20", "kino")
    assert "already recorded" in same_site.edit_original_response.call_args.kwargs["content"]
    same_site.followup.send.assert_not_called()
    # Kino, Niarja and Archee share one site that respawns 23 minutes after a payout, so a
    # payout a minute later or in another of the three is the same site too.
    for identity, clock, system in ((102, "20:21", "kino"), (103, "20:20", "niarja")):
        same = member(interaction(identity=identity), identity - 80)
        await commands.timer(same, clock, system)
        assert "already recorded" in same.edit_original_response.call_args.kwargs["content"]
    assert (await repo.stats("1"))["total"] == 1


async def test_member_can_have_one_waiting_timer(setup):
    repo, _, commands = setup
    await commands.timer(interaction(), "20:20", "kino")
    # The same member cannot queue a second ping while the first one is waiting.
    # (Half an hour later: a payout within the 23-minute respawn is the same site.)
    second = interaction(identity=101, now=datetime(2026, 9, 18, 20, 55, tzinfo=UTC))
    await commands.timer(second, "20:50", "kino")
    assert second.edit_original_response.call_args.kwargs["content"] == AUTHOR_LIMIT_ERROR
    second.followup.send.assert_not_called()
    assert (await repo.stats("1"))["total"] == 1


def member(call, user_id):
    call.user = SimpleNamespace(id=user_id, display_name=f"Pilot {user_id}")
    return call


async def test_server_limit_counts_only_waiting_timers(setup):
    repo, _, commands = setup
    # Sites half an hour apart whose reminders have not gone out yet.
    start = datetime(2026, 9, 18, 20, 25, tzinfo=UTC)
    for i in range(MAX_ACTIVE_PER_GUILD + 1):
        now = start + timedelta(minutes=30 * i)
        call = member(interaction(identity=200 + i, now=now), 30 + i)
        await commands.timer(call, f"{now - timedelta(minutes=5):%H:%M}", "kino")
    refused = call
    assert refused.edit_original_response.call_args.kwargs["content"] == GUILD_LIMIT_ERROR
    assert (await repo.stats("1"))["total"] == MAX_ACTIVE_PER_GUILD
    # A timer in another server does not count against this one.
    other = await repo.record_timer(
        interaction_id="x",
        guild_id="2",
        channel_id="10",
        author_id="99",
        author_name="X",
        system="kino",
        payout_at=0,
        due_at=1380,
        created_at=0,
        max_per_author=1,
        max_per_guild=MAX_ACTIVE_PER_GUILD,
    )
    assert other[1]


def admin(call, is_admin=True):
    call.permissions = SimpleNamespace(administrator=is_admin)
    return call


async def test_admin_cancels_a_timer_and_it_stops_counting(setup):
    repo, _, commands = setup
    await commands.timer(interaction(), "20:20", "kino")
    listing = admin(interaction(identity=300))
    await commands.cancel_timer(listing)
    text = listing.edit_original_response.call_args.kwargs["content"]
    assert "Timer ID 1: Kino" in text and "by Pilot" in text
    call = admin(interaction(identity=301))
    await commands.cancel_timer(call, 1)
    assert "Timer ID 1 (Kino) cancelled" in call.edit_original_response.call_args.kwargs["content"]
    assert (await repo.get_timer(1)).status == "cancelled"
    assert (await repo.stats("1"))["total"] == 0
    assert await repo.claim_next_due(10**10) is None
    again = admin(interaction(identity=302))
    await commands.cancel_timer(again, 1)
    assert "is not waiting" in again.edit_original_response.call_args.kwargs["content"]
    # After the cancel the member can record the real completion.
    await commands.timer(interaction(identity=303), "20:20", "kino")
    assert (await repo.stats("1"))["total"] == 1


async def test_cancel_needs_admin_and_stays_in_its_server(setup):
    repo, _, commands = setup
    await commands.timer(interaction(), "20:20", "kino")
    call = admin(interaction(identity=400), is_admin=False)
    await commands.cancel_timer(call, 1)
    assert call.response.send_message.call_args.args[0] == ADMIN_ERROR
    assert await repo.cancel_timer("2", 1) is None
    assert (await repo.get_timer(1)).status == "pending"


async def test_empty_stats_and_private_empty_ranking(setup):
    _, _, commands = setup
    stats = interaction()
    await commands.stats(stats)
    message = stats.followup.send.call_args.args[0]
    for text in ["Kino: 0", "Niarja: 0", "Archee: 0", "Total: 0"]:
        assert text in message
    rank = interaction()
    await commands.rank(rank)
    assert rank.edit_original_response.call_args.kwargs["content"] == "No sites recorded yet."
    rank.followup.send.assert_not_called()


async def test_invalid_ranking_page_private(setup):
    _, _, commands = setup
    await commands.timer(interaction(), "20:20", "kino")
    call = interaction()
    await commands.rank(call, 2)
    assert (
        call.edit_original_response.call_args.kwargs["content"]
        == "Invalid page. Choose a page between 1 and 1."
    )
    call.followup.send.assert_not_called()


def test_leaderboard_name_fallbacks():
    guild = Mock()
    guild.get_member.side_effect = [SimpleNamespace(display_name="New **name**"), None, None]
    page = RankPage(
        [RankEntry("1", "Old", 3, 1), RankEntry("2", "Saved", 2, 2), RankEntry("3", "", 1, 3)],
        1,
        1,
        3,
    )
    text = rank_message(page, guild)
    assert "New \\*\\*name\\*\\*" in text and "Saved" in text and "User 3" in text
    assert "Old" not in text


async def test_complete_payout_to_respawn_to_archee_cycle_with_restart(setup):
    repo, settings, commands = setup
    await commands.timer(interaction(), "20:20", "kino")
    now = [int(datetime(2026, 9, 18, 20, 42, 59, tzinfo=UTC).timestamp())]
    payloads = []

    class Sender:
        async def send(self, timer, *, delayed):
            payloads.append(reminder_payload(timer, delayed=delayed, mention_everyone=True))
            return Delivery(str(1000 + len(payloads)))

    await repo.close()
    await repo.initialize()
    worker = DeliveryQueue(repo, Sender(), clock=lambda: now[0])
    assert not await worker.run_once()
    now[0] += 1
    assert await worker.run_once()
    assert (
        "@everyone" not in payloads[0]["content"]
        and "Kino, Niarja and Archee" in payloads[0]["content"]
    )
    assert (await repo.stats("1"))["total"] == 1
    await commands.timer(
        interaction(identity=101, now=datetime(2026, 9, 18, 20, 50, tzinfo=UTC)), "20:50", "archee"
    )
    assert await repo.stats("1") == {"kino": 1, "niarja": 0, "archee": 1, "total": 2}
    now[0] = int(datetime(2026, 9, 18, 21, 13, tzinfo=UTC).timestamp())
    assert await worker.run_once()
    assert len(payloads) == 2
    assert not await worker.run_once()
    assert (await repo.leaderboard("1")).entries[0].count == 2


async def test_command_schema_and_no_privileged_intents(setup):
    repo, settings, _ = setup
    bot = Wabot(settings, repo)
    try:
        guild = discord.Object(id=1)
        commands = {
            command.name: command.to_dict(bot.tree)
            for command in bot.tree.get_commands(guild=guild)
        }
        assert set(commands) == {"timer", "stats", "rank", "cancel-timer"}
        assert commands["cancel-timer"]["default_member_permissions"] == 8
        assert commands["timer"]["default_member_permissions"] is None
        options = commands["timer"]["options"]
        assert all(option["required"] for option in options)
        assert options[1]["choices"] == [
            {"name": "Kino", "value": "kino"},
            {"name": "Niarja", "value": "niarja"},
            {"name": "Archee", "value": "archee"},
        ]
        assert not bot.intents.members and not bot.intents.message_content
        assert bot.intents.guilds
    finally:
        await bot.close()
