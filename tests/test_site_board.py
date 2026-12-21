import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
import pytest_asyncio

from wabot.config import Settings
from wabot.desktop_support import validate_config
from wabot.messages import MessageSettings
from wabot.repository import DuplicatePayoutError, Repository
from wabot.servers import ServerSettings, SiteBoardSettings
from wabot.site_board import (
    CLAIM_SECONDS,
    OFF,
    OPEN_SITE_SECONDS,
    REPORT_COOLDOWN_SECONDS,
    BoardButton,
    SiteBoard,
    TimeModal,
    board_embed,
    site_message,
)
from wabot.timekeeping import EXPIRED_TIME, INVALID_TIME, resolve_payout_allow_late

GUILD = "111111111111111111"
BOARD = "222222222222222222"
TIMERS = "333333333333333333"
ROLES = {"kino": "441", "niarja": "442", "archee": "443"}

HOUR = 3600


def board_json(**changes):
    value = {"channel_id": BOARD, "timer_channel_id": TIMERS, "roles": dict(ROLES)}
    value.update(changes)
    return value


def server_json(**changes):
    value = {
        "id": GUILD,
        "name": "Test",
        "features": {"timers": True, "market": False, "pvp": False},
        "market": {"channel_id": None},
        "site_board": board_json(),
    }
    value.update(changes)
    return value


# Settings ------------------------------------------------------------------


def test_board_settings_round_trip_and_validation():
    board = SiteBoardSettings.from_json(board_json())
    assert board.configured and board.role_id("niarja") == "442"
    assert SiteBoardSettings.from_json(board.to_json()) == board
    assert not SiteBoardSettings.from_json({}).configured
    # Without a reminder channel everything goes to the board channel.
    single = SiteBoardSettings.from_json(board_json(timer_channel_id=None))
    assert single.timer_channel_id == BOARD and single.one_channel
    assert SiteBoardSettings.from_json(board_json(timer_channel_id=BOARD)).one_channel
    assert not board.one_channel
    with pytest.raises(ValueError, match="role IDs"):
        SiteBoardSettings.from_json(board_json(roles={"kino": "1"}))
    with pytest.raises(ValueError):
        SiteBoardSettings.from_json(board_json(channel_id="abc"))


def test_board_runs_only_with_timers_and_a_free_channel():
    server = ServerSettings.from_json(server_json())
    assert server.board_active and server.board_conflict() is None
    assert ServerSettings.from_json(server.to_json()) == server
    off = ServerSettings.from_json(
        server_json(features={"timers": False, "market": False, "pvp": False})
    )
    assert not off.board_active
    shared = ServerSettings.from_json(
        server_json(
            features={"timers": True, "market": True, "pvp": False},
            market={"channel_id": BOARD},
        )
    )
    assert "market" in shared.board_conflict()


def test_launcher_refuses_a_shared_board_channel_and_keeps_alerts():
    config = {"servers": [server_json()], "alerts": {"admin_user_id": "555"}}
    assert validate_config(config)["alerts"] == {"admin_user_id": "555"}
    # An alerts channel saved by the first betas is dropped on the next save.
    old = {"servers": [server_json()], "alerts": {"channel_id": "555"}}
    assert validate_config(old)["alerts"] == {"admin_user_id": None}
    shared = server_json(
        features={"timers": True, "market": True, "pvp": False}, market={"channel_id": BOARD}
    )
    with pytest.raises(ValueError, match="also used"):
        validate_config({"servers": [shared]})


def test_settings_skip_a_conflicting_board(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "servers": [
                    server_json(
                        features={"timers": True, "market": True, "pvp": False},
                        market={"channel_id": BOARD},
                    )
                ],
                "alerts": {"admin_user_id": "555"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CONFIG_PATH", str(path))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bot.sqlite3"))
    monkeypatch.setenv("DISCORD_TOKEN", "x")
    settings = Settings.from_env()
    assert settings.alerts_admin_id == "555"
    assert settings.board_servers() == ()
    path.write_text(json.dumps({"servers": [server_json()]}), encoding="utf-8")
    assert [s.guild_id for s in Settings.from_env().board_servers()] == [GUILD]


def test_payout_allow_late():
    now = datetime(2026, 9, 18, 20, 30, tzinfo=UTC)
    payout, due, late = resolve_payout_allow_late("20:20", now)
    assert not late and due - payout == 1380
    payout, due, late = resolve_payout_allow_late("19:00", now)
    assert late and datetime.fromtimestamp(payout, UTC).hour == 19
    with pytest.raises(ValueError, match="Invalid payout time"):
        resolve_payout_allow_late("25:00", now)


# Repository ----------------------------------------------------------------


@pytest_asyncio.fixture
async def repository(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    try:
        yield repo
    finally:
        await repo.close()


async def report(repo, system="kino", now=1000, finder="1", guild=GUILD):
    return await repo.report_board_site(
        guild_id=guild,
        channel_id=BOARD,
        system=system,
        finder_id=finder,
        finder_name="Finder",
        now=now,
        cooldown=REPORT_COOLDOWN_SECONDS,
    )


async def test_report_cooldown_per_system(repository):
    site, created = await report(repository)
    assert created and site.status == "open"
    again, created = await report(repository, now=1000 + REPORT_COOLDOWN_SECONDS - 1)
    assert not created and again.id == site.id
    await repository.dismiss_board_site(site.id, "1", 1001)
    other, created = await report(repository, system="niarja", now=1001)
    assert created and other.id != site.id
    await repository.dismiss_board_site(other.id, "1", 1002)
    later, created = await report(repository, now=1000 + REPORT_COOLDOWN_SECONDS)
    assert created and later.id != site.id


async def test_one_open_report_holds_the_other_two_systems(repository):
    """Kino, Niarja and Archee share one site: one open report in a server at a time."""
    site, _ = await report(repository, "kino")
    for system in ("niarja", "archee"):
        held, created = await report(repository, system, now=1000 + REPORT_COOLDOWN_SECONDS + 1)
        assert not created and held.id == site.id
    elsewhere, created = await report(repository, "niarja", guild="999")
    assert created  # another Discord server has its own site
    await repository.claim_board_site(site.id, "7", "Runner", 1001)
    held, created = await report(repository, "archee", now=1002)
    assert not created and held.id == site.id and held.status == "claimed"
    await repository.dismiss_board_site(site.id, "7", 1003)
    archee, created = await report(repository, "archee", now=1004)
    assert created and archee.system == "archee"


async def test_first_claim_wins_and_only_claimer_releases(repository):
    site, _ = await report(repository)
    claimed, ok = await repository.claim_board_site(site.id, "7", "Runner", 1010)
    assert ok and claimed.claimer_name == "Runner"
    taken, ok = await repository.claim_board_site(site.id, "8", "Late", 1011)
    assert not ok and taken.claimer_id == "7"
    _, ok = await repository.release_board_site(site.id, "8")
    assert not ok
    released, ok = await repository.release_board_site(site.id, "7")
    assert ok and released.status == "open" and released.claimer_id is None
    again, ok = await repository.claim_board_site(site.id, "8", "Late", 1012)
    assert ok and again.claimer_id == "8"


async def complete(repo, site_id, user="7", interaction="900", payout=2000, late=False):
    return await repo.complete_board_site(
        site_id=site_id,
        user_id=user,
        interaction_id=interaction,
        timer_channel_id=TIMERS,
        payout_at=payout,
        due_at=payout + 1380,
        created_at=payout + 60,
        late=late,
    )


async def test_done_records_timer_counts_in_stats_and_blocks_duplicates(repository):
    site, _ = await report(repository)
    await repository.claim_board_site(site.id, "7", "Runner", 1010)
    with pytest.raises(ValueError, match="Only the pilot"):
        await complete(repository, site.id, user="8")
    done, timer = await complete(repository, site.id)
    assert done.status == "done" and done.timer_id == timer.id
    assert timer.channel_id == TIMERS and timer.author_id == "7" and timer.status == "pending"
    assert (await repository.stats(GUILD))["kino"] == 1
    # /timer for the same site afterwards is rejected, not counted twice.
    with pytest.raises(DuplicatePayoutError):
        await repository.record_timer(
            interaction_id="901",
            guild_id=GUILD,
            channel_id="5",
            author_id="9",
            author_name="Other",
            system="kino",
            payout_at=2000,
            due_at=3380,
            created_at=2100,
            reject_duplicate_payout=True,
        )
    second, _ = await report(repository, now=5000)
    await repository.claim_board_site(second.id, "7", "Runner", 5001)
    with pytest.raises(DuplicatePayoutError):
        await complete(repository, second.id, interaction="902")
    assert (await repository.get_board_site(second.id)).status == "claimed"
    assert (await repository.stats(GUILD))["kino"] == 1


async def test_late_done_is_counted_without_a_reminder(repository):
    site, _ = await report(repository)
    await repository.claim_board_site(site.id, "7", "Runner", 1010)
    _, timer = await complete(repository, site.id, late=True)
    assert timer.status == "skipped_expired"
    assert await repository.claim_next_due(10**9) is None
    assert (await repository.stats(GUILD))["total"] == 1


async def test_only_unclaimed_reports_expire(repository):
    open_site, _ = await report(repository, now=1000, guild="999")
    claimed, _ = await report(repository, system="niarja", now=1000)
    await repository.claim_board_site(claimed.id, "7", "Runner", 1001)
    assert await repository.expire_board_sites(1000 + HOUR - 1, HOUR) == []
    expired = await repository.expire_board_sites(1000 + HOUR, HOUR)
    assert [site.id for site in expired] == [open_site.id]
    active = await repository.active_board_sites(GUILD)
    assert [site.id for site in active] == [claimed.id]


async def test_board_message_is_stored_per_server(repository):
    assert await repository.board_message(GUILD) is None
    await repository.save_board_message(GUILD, BOARD, "1")
    await repository.save_board_message(GUILD, BOARD, "2")
    assert await repository.board_message(GUILD) == (BOARD, "2")


# Discord handlers ----------------------------------------------------------


def settings():
    return SimpleNamespace(
        board_servers=lambda: (ServerSettings.from_json(server_json()),),
        messages=MessageSettings(),
    )


def interaction(*, user=7, name="Runner", channel=BOARD, identity=900, now=None, moderator=False):
    result = Mock(spec=discord.Interaction)
    result.permissions = SimpleNamespace(manage_messages=moderator)
    result.id = identity
    result.guild_id = int(GUILD)
    result.channel_id = int(channel)
    result.user = SimpleNamespace(id=user, display_name=name)
    result.created_at = now or datetime(2026, 9, 18, 20, 25, tzinfo=UTC)
    result.response = Mock()
    result.response.send_message = AsyncMock()
    result.response.edit_message = AsyncMock()
    result.response.send_modal = AsyncMock()
    result.original_response = AsyncMock(return_value=SimpleNamespace(id=555))
    return result


@pytest_asyncio.fixture
async def board(repository):
    sender = Mock()
    sender.post_message = AsyncMock()
    client = Mock()
    client.get_channel.return_value = None
    client.fetch_channel = AsyncMock(side_effect=discord.NotFound(Mock(status=404), "x"))
    clock = [int(datetime(2026, 9, 18, 20, 25, tzinfo=UTC).timestamp())]
    result = SiteBoard(client, settings(), repository, sender=sender, clock=lambda: clock[0])
    result.test_clock = clock
    return result


async def test_find_pings_only_the_system_role_once(board, repository):
    first = interaction(user=1, name="Finder")
    await board.button(first, "find", "kino")
    kwargs = first.response.send_message.call_args.kwargs
    assert kwargs["content"] == "<@&441>"
    embed = kwargs["embed"]
    assert (embed.title, embed.colour.value) == ("📍 Site in Kino · free", 0x23A55A)
    assert [(f.name, f.value) for f in embed.fields] == [
        ("Found by", "Finder"),
        ("Reported", f"<t:{board.test_clock[0]}:R>"),
    ]
    mentions = kwargs["allowed_mentions"]
    assert not mentions.everyone and [role.id for role in mentions.roles] == [441]
    site = (await repository.active_board_sites(GUILD))[0]
    assert site.message_id == "555"
    again = interaction(user=2, name="Other")
    await board.button(again, "find", "kino")
    text = again.response.send_message.call_args.args[0]
    assert "already reported by Finder" in text
    assert again.response.send_message.call_args.kwargs["ephemeral"] is True


async def test_buttons_work_only_in_the_board_channel(board):
    for action, arg in (("direct", "kino"), ("claim", "1")):
        wrong = interaction(channel="999")
        await board.button(wrong, action, arg)
        assert "not active" in wrong.response.send_message.call_args.args[0]


async def test_system_button_under_the_reminder_pings_on_the_board(board, repository):
    channel = web_channel()
    board.client.get_channel.return_value = channel
    click = interaction(user=1, name="Finder", channel=TIMERS)
    click.response.defer = AsyncMock()
    click.followup = Mock(send=AsyncMock())
    await board.button(click, "find", "kino")
    # The ping goes to the board channel, the presser gets a private answer.
    kwargs = channel.send.call_args.kwargs
    assert kwargs["content"] == "<@&441>" and kwargs["embed"].title == "📍 Site in Kino · free"
    assert [role.id for role in kwargs["allowed_mentions"].roles] == [441]
    click.response.send_message.assert_not_called()
    assert click.response.defer.call_args.kwargs["ephemeral"] is True
    answer = click.followup.send.call_args
    assert f"<#{BOARD}>" in answer.args[0] and answer.kwargs["ephemeral"] is True
    site = (await repository.active_board_sites(GUILD))[0]
    assert (site.channel_id, site.message_id) == (BOARD, "777")
    # A second press only answers, like on the board.
    again = interaction(user=2, name="Other", channel=TIMERS)
    again.response.defer = AsyncMock()
    again.followup = Mock(send=AsyncMock())
    await board.button(again, "find", "kino")
    assert "already reported by Finder" in again.followup.send.call_args.args[0]
    assert channel.send.await_count == 1


async def test_failed_ping_drops_the_report(board, repository):
    first = interaction()
    first.response.send_message.side_effect = discord.HTTPException(Mock(status=500), "x")
    await board.button(first, "find", "archee")
    assert await repository.active_board_sites(GUILD) == []


async def test_ping_keeps_the_site_when_only_the_message_lookup_fails(board, repository):
    """Audit 5, 5B-3: the ping is out, so the site (and its cooldown) stays."""
    first = interaction(user=1, name="Finder")
    first.original_response.side_effect = discord.HTTPException(Mock(status=503), "x")
    await board.button(first, "find", "kino")
    sites = await repository.active_board_sites(GUILD)
    assert len(sites) == 1 and sites[0].message_id is None
    again = interaction(user=2, name="Other")
    await board.button(again, "find", "kino")
    assert "nobody was pinged again" in again.response.send_message.call_args.args[0]


async def test_ping_message_id_comes_from_the_send_result(board, repository):
    first = interaction(user=1, name="Finder")
    first.response.send_message.return_value = SimpleNamespace(message_id=777)
    first.original_response.side_effect = AssertionError("not needed")
    await board.button(first, "find", "kino")
    assert (await repository.active_board_sites(GUILD))[0].message_id == "777"


async def test_claim_release_and_done_flow(board, repository):
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site_id = str((await repository.active_board_sites(GUILD))[0].id)
    runner = interaction()
    await board.button(runner, "claim", site_id)
    kwargs = runner.response.edit_message.call_args.kwargs
    assert kwargs["content"] == "<@&441>"
    embed = kwargs["embed"]
    assert (embed.title, embed.colour.value) == ("🛠️ Site in Kino · running", 0xF2A93B)
    assert [(f.name, f.value) for f in embed.fields] == [
        ("Pilot", "Runner"),
        ("Since", "20:25 EVE"),
        ("Found by", "Finder"),
    ]
    other = interaction(user=8, name="Late")
    await board.button(other, "claim", site_id)
    assert "already taken by Runner" in other.response.send_message.call_args.args[0]
    not_mine = interaction(user=8)
    await board.button(not_mine, "done", site_id)
    assert "Only the pilot" in not_mine.response.send_message.call_args.args[0]
    await board.button(not_mine, "release", site_id)
    assert "Only the pilot" in not_mine.response.send_message.call_args.args[0]
    done = interaction()
    await board.button(done, "done", site_id)
    modal = done.response.send_modal.call_args.args[0]
    assert isinstance(modal, TimeModal)
    bad = interaction(identity=901)
    await board.finish(bad, int(site_id), "2020")
    assert bad.response.send_message.call_args.args[0] == INVALID_TIME
    submit = interaction(identity=902)
    await board.finish(submit, int(site_id), "20:20")
    assert "Recorded." in submit.response.send_message.call_args.args[0]
    timer = await repository.get_timer(1)
    assert timer.channel_id == TIMERS and timer.status == "pending"
    assert timer.due_at == int(datetime(2026, 9, 18, 20, 43, tzinfo=UTC).timestamp())
    payload = board.sender.post_message.call_args.args[1]
    assert payload["allowed_mentions"]["parse"] == []
    assert board.sender.post_message.call_args.args[0] == TIMERS
    (card,) = payload["embeds"]
    assert "content" not in payload
    assert card["title"] == "✅ Kino done · Runner" and card["color"] == 0x23A55A
    assert [(f["name"], f["value"]) for f in card["fields"]] == [
        ("Payout", "20:20 EVE"),
        ("Respawn", f"20:43 EVE · <t:{timer.due_at}:R>"),
    ]
    assert card["footer"]["text"] == "Timer 1 · counts toward /stats and /rank"
    assert payload["components"][0]["components"][0]["custom_id"] == "wabot:board:fix:1"
    assert await repository.active_board_sites(GUILD) == []


async def test_done_long_after_payout_counts_without_ping(board, repository):
    await board.button(interaction(user=1), "find", "niarja")
    site_id = (await repository.active_board_sites(GUILD))[0].id
    await board.button(interaction(), "claim", str(site_id))
    submit = interaction(identity=903, now=datetime(2026, 9, 18, 21, 0, tzinfo=UTC))
    await board.finish(submit, site_id, "20:20")
    assert "no reminder" in submit.response.send_message.call_args.args[0]
    assert EXPIRED_TIME not in submit.response.send_message.call_args.args[0]
    assert (await repository.get_timer(1)).status == "skipped_expired"
    # The unpinged confirmation still goes to the timer channel, with the fix button.
    payload = board.sender.post_message.call_args.args[1]
    assert "Recorded without a reminder" in payload["embeds"][0]["description"]
    assert payload["components"][0]["components"][0]["custom_id"] == "wabot:board:fix:1"


async def test_an_edited_confirmation_stays_plain_text(repository):
    sender = Mock(post_message=AsyncMock())
    client = Mock()
    edited = settings()
    edited.messages = MessageSettings({"timer_confirmation": "Done {system} #{timer_id}"})
    board = SiteBoard(client, edited, repository, sender=sender)
    await board.finish_direct(interaction(identity=930), "kino", "20:20")
    payload = sender.post_message.call_args.args[1]
    assert payload["content"] == "Done Kino #1" and "embeds" not in payload
    fix = interaction(channel=TIMERS, identity=931)
    await board.apply_fix(fix, 1, "20:15")
    kwargs = fix.response.edit_message.call_args.kwargs
    assert kwargs["embed"] is None
    assert kwargs["content"] == "Done Kino #1\nPayout time corrected by Runner."


async def test_board_deletes_other_peoples_messages(board):
    board.client.user = SimpleNamespace(id=1)
    message = Mock()
    message.guild = SimpleNamespace(id=int(GUILD))
    message.channel = SimpleNamespace(id=int(BOARD))
    message.author = SimpleNamespace(id=2)
    message.delete = AsyncMock()
    await board.on_message(message)
    message.delete.assert_awaited_once()
    own = Mock(guild=message.guild, channel=message.channel, author=SimpleNamespace(id=1))
    own.delete = AsyncMock()
    await board.on_message(own)
    own.delete.assert_not_called()
    elsewhere = Mock(guild=message.guild, channel=SimpleNamespace(id=5), author=message.author)
    elsewhere.delete = AsyncMock()
    await board.on_message(elsewhere)
    elsewhere.delete.assert_not_called()


async def test_unclaimed_reports_stay_until_someone_clicks(board, repository):
    assert OPEN_SITE_SECONDS is None
    channel = Mock(spec=discord.TextChannel)
    partial = Mock()
    partial.delete = AsyncMock()
    channel.get_partial_message.return_value = partial
    board.client.get_channel.return_value = channel
    await board.button(interaction(user=1), "find", "kino")
    board.test_clock[0] += 24 * 3600
    await board.sweep()
    partial.delete.assert_not_awaited()
    assert len(await repository.active_board_sites(GUILD)) == 1


async def test_persistent_buttons_parse_their_custom_ids():
    match = BoardButton.__discord_ui_compiled_template__.fullmatch("wabot:board:claim:42")
    button = await BoardButton.from_custom_id(None, None, match)
    assert (button.action, button.arg) == ("claim", "42")
    with pytest.raises(ValueError):
        await BoardButton.from_custom_id(
            None,
            None,
            BoardButton.__discord_ui_compiled_template__.fullmatch("wabot:board:find:x1"),
        )


def test_site_message_escapes_names():
    from wabot.models import BoardSite

    site = BoardSite(1, GUILD, BOARD, "archee", "1", "@everyone **x**", 1000)
    message = site_message(site, "443")
    assert message["content"] == "<@&443>"
    finder = message["embed"].fields[0].value
    assert "@everyone" not in finder and "**" not in finder


def test_board_message_is_a_card():
    embed = board_embed()
    assert (embed.title, embed.colour.value) == ("📍 Site board", 0x5865F2)
    assert "second row" in embed.description and embed.fields[0].name == "Under each ping"
    assert embed.footer.text.startswith("Done counts toward /stats and /rank")
    assert len(embed) <= 6000


async def test_an_old_plain_text_board_gets_the_card_on_start(board, repository):
    channel = board_channel()
    board.client.get_channel.return_value = channel
    old = Mock(content="**📍 Site board**\nFound a site?", embeds=[], edit=AsyncMock())
    channel.fetch_message = AsyncMock(return_value=old)
    channel.purge = AsyncMock(return_value=[])
    await repository.save_board_message(GUILD, BOARD, "777")
    board.publish = AsyncMock()
    await board.ensure_board(GUILD)
    kwargs = old.edit.call_args.kwargs
    assert kwargs["content"] is None and kwargs["embed"].title == "📍 Site board"
    assert [item.custom_id for item in kwargs["view"].children][0] == "wabot:board:find:kino"
    board.publish.assert_not_called()
    # Already in the new look: no edit.
    current = Mock(content="", embeds=[board_embed()], edit=AsyncMock())
    channel.fetch_message = AsyncMock(return_value=current)
    await board.ensure_board(GUILD)
    current.edit.assert_not_called()


async def test_bot_registers_site_board_command_for_board_servers(tmp_path):
    from wabot.bot import Wabot

    repository = Repository(tmp_path / "db.sqlite3")
    settings = Settings(
        "unused",
        (GUILD,),
        repository.path,
        tmp_path / "backups",
        servers=(ServerSettings.from_json(server_json()),),
        alerts_admin_id="555",
    )
    bot = Wabot(settings, repository, unclean_start=True)
    try:
        commands = {
            command.name: command.to_dict(bot.tree)
            for command in bot.tree.get_commands(guild=discord.Object(id=int(GUILD)))
        }
        # With a working board /timer is gone; everyone uses the buttons.
        assert set(commands) == {"stats", "rank", "site-board", "cancel-timer"}
        assert int(commands["site-board"]["default_member_permissions"]) == (
            discord.Permissions(manage_guild=True).value
        )
        assert bot.intents.guild_messages and not bot.intents.message_content
        assert bot.site_board is not None and bot.alerts.enabled
        bot.alerts.notify = Mock()
        bot._connection.user = SimpleNamespace(id=1)
        await bot.on_ready()
        await bot.on_ready()
        keys = [call.args[0] for call in bot.alerts.notify.call_args_list]
        assert keys.count("unclean-start") == 1
        assert f"missing-guild:{GUILD}" in keys
    finally:
        await bot.close()


async def test_bot_without_board_keeps_message_events_off(tmp_path):
    from wabot.bot import Wabot

    repository = Repository(tmp_path / "db.sqlite3")
    bot = Wabot(Settings("unused", (GUILD,), repository.path, tmp_path / "b"), repository)
    try:
        assert bot.site_board is None and not bot.intents.guild_messages
        assert not bot.alerts.enabled
    finally:
        await bot.close()


async def test_upgrade_keeps_a_copy_the_old_version_can_open(tmp_path):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "bot.sqlite3"
    repo = Repository(path)
    await repo.initialize()
    await repo.close()
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "DROP TABLE board_sites; DROP TABLE board_messages; "
            "DROP INDEX idx_timers_guild_system_payout; DROP TABLE removed_duplicate_timers; "
            "PRAGMA user_version = 3;"
        )
    repo = Repository(path)
    await repo.initialize()
    await repo.close()
    copy = tmp_path / "bot.sqlite3.before-upgrade-v3"
    with closing(sqlite3.connect(copy)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (7,)
    # A current database is not copied again.
    copy.unlink()
    repo = Repository(path)
    await repo.initialize()
    await repo.close()
    assert not copy.exists()


async def test_timer_command_is_off_with_a_board_unless_kept(tmp_path):
    from wabot.bot import Wabot
    from wabot.commands import CommandHandlers

    repository = Repository(tmp_path / "db.sqlite3")
    await repository.initialize()

    def make(**board):
        return Settings(
            "unused",
            (GUILD,),
            repository.path,
            tmp_path / "backups",
            servers=(ServerSettings.from_json(server_json(site_board=board_json(**board))),),
        )

    try:
        settings = make()
        assert settings.buttons_only_guilds() == {GUILD: BOARD}
        call = interaction(channel="10")
        call.response.is_done = Mock(return_value=False)
        await CommandHandlers(repository, settings).timer(call, "20:20", "kino")
        text = call.response.send_message.call_args.args[0]
        assert "/timer is turned off" in text and f"<#{BOARD}>" in text
        assert (await repository.stats(GUILD))["total"] == 0

        kept = make(keep_timer_command=True)
        assert kept.buttons_only_guilds() == {}
        assert SiteBoardSettings.from_json(board_json(keep_timer_command=True)).to_json()[
            "keep_timer_command"
        ]
        bot = Wabot(kept, repository)
        try:
            names = {c.name for c in bot.tree.get_commands(guild=discord.Object(id=int(GUILD)))}
            assert names == {"timer", "stats", "rank", "site-board", "cancel-timer"}
        finally:
            await bot.close()
        # No board channel: /timer works as before.
        plain = make(channel_id=None)
        assert plain.buttons_only_guilds() == {}
    finally:
        await repository.close()
    with pytest.raises(ValueError):
        SiteBoardSettings.from_json(board_json(keep_timer_command="yes"))


async def test_gone_removes_a_site_another_group_finished(board, repository):
    channel = Mock(spec=discord.TextChannel)
    partial = Mock()
    partial.delete = AsyncMock()
    channel.get_partial_message.return_value = partial
    board.client.get_channel.return_value = channel
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site_id = str((await repository.active_board_sites(GUILD))[0].id)
    anyone = interaction(user=9, name="Scout")
    await board.button(anyone, "gone", site_id)
    assert "Nothing was recorded" in anyone.response.send_message.call_args.args[0]
    partial.delete.assert_awaited_once()
    assert await repository.active_board_sites(GUILD) == []
    assert (await repository.stats(GUILD))["total"] == 0
    assert await repository.get_timer(1) is None
    # Reporting the same system right after Gone does not ping again (no ping spam).
    again = interaction(user=2, name="Other")
    await board.button(again, "find", "kino")
    assert "nobody was pinged again" in again.response.send_message.call_args.args[0]
    assert await repository.active_board_sites(GUILD) == []
    board.test_clock[0] += REPORT_COOLDOWN_SECONDS
    later = interaction(user=2, name="Other")
    await board.button(later, "find", "kino")
    assert later.response.send_message.call_args.kwargs["content"] == "<@&441>"
    # A claimed site can be closed only by the pilot running it.
    site_id = str((await repository.active_board_sites(GUILD))[0].id)
    await board.button(interaction(user=7), "claim", site_id)
    other = interaction(user=9, name="Scout")
    await board.button(other, "gone", site_id)
    assert "Only they or a moderator" in other.response.send_message.call_args.args[0]
    assert len(await repository.active_board_sites(GUILD)) == 1
    # A moderator can clear a site whose pilot went away.
    await board.button(interaction(user=5, moderator=True), "gone", site_id)
    assert await repository.active_board_sites(GUILD) == []
    twice = interaction(user=7)
    await board.button(twice, "gone", site_id)
    assert "no longer on the board" in twice.response.send_message.call_args.args[0]


async def test_board_has_a_second_row_for_finished_sites():
    from wabot.site_board import board_view

    rows = board_view().to_components()
    assert [b["custom_id"] for b in rows[0]["components"]] == [
        "wabot:board:find:kino",
        "wabot:board:find:niarja",
        "wabot:board:find:archee",
    ]
    assert [b["label"] for b in rows[1]["components"]] == [
        "Kino done",
        "Niarja done",
        "Archee done",
    ]


async def test_direct_done_records_without_any_role_ping(board, repository):
    click = interaction(user=7)
    await board.button(click, "direct", "archee")
    modal = click.response.send_modal.call_args.args[0]
    assert isinstance(modal, TimeModal)
    submit = interaction(identity=910)
    await modal.submit(submit, "20:20")
    assert "Recorded." in submit.response.send_message.call_args.args[0]
    timer = await repository.get_timer(1)
    assert (timer.system, timer.author_id, timer.channel_id) == ("archee", "7", TIMERS)
    assert timer.status == "pending"
    assert await repository.active_board_sites(GUILD) == []
    payload = board.sender.post_message.call_args.args[1]
    assert "content" not in payload and payload["allowed_mentions"]["roles"] == []
    assert payload["embeds"][0]["title"] == "✅ Archee done · Runner"
    # The same site cannot be counted twice.
    twice = interaction(identity=911, user=8)
    await board.finish_direct(twice, "archee", "20:20")
    assert "already recorded" in twice.response.send_message.call_args.args[0]
    bad = interaction(identity=912)
    await board.finish_direct(bad, "archee", "abc")
    assert bad.response.send_message.call_args.args[0] == INVALID_TIME
    assert (await repository.stats(GUILD))["total"] == 1


async def test_payout_fix_only_for_reporter_or_moderator(board, repository):
    await board.finish_direct(interaction(identity=920, user=7), "kino", "20:20")
    stranger = interaction(user=8, channel=TIMERS)
    await board.button(stranger, "fix", "1")
    assert "Only the pilot who reported" in stranger.response.send_message.call_args.args[0]
    stranger.response.send_modal.assert_not_called()
    # The reporter fixes a typo; the reminder moves with the payout.
    owner = interaction(user=7, channel=TIMERS)
    await board.button(owner, "fix", "1")
    modal = owner.response.send_modal.call_args.args[0]
    submit = interaction(user=7, channel=TIMERS, identity=921)
    await modal.submit(submit, "20:15")
    timer = await repository.get_timer(1)
    assert timer.payout_at == int(datetime(2026, 9, 18, 20, 15, tzinfo=UTC).timestamp())
    assert timer.due_at == timer.payout_at + 1380 == timer.next_attempt_at
    assert timer.status == "pending"
    kwargs = submit.response.edit_message.call_args.kwargs
    assert kwargs["content"] is None
    assert "Payout time corrected by Runner" in kwargs["embed"].description
    assert kwargs["embed"].fields[0].value == "20:15 EVE"
    # A moderator can fix it too; a passed respawn time means no reminder.
    moderator = interaction(user=5, name="Admin", channel=TIMERS, identity=922, moderator=True)
    await board.apply_fix(moderator, 1, "19:00")
    timer = await repository.get_timer(1)
    assert timer.status == "skipped_expired"
    assert await repository.claim_next_due(10**10) is None
    # ...and back to a time that still gets a reminder.
    await board.apply_fix(
        interaction(user=5, channel=TIMERS, identity=923, moderator=True), 1, "20:20"
    )
    assert (await repository.get_timer(1)).status == "pending"
    assert (await repository.stats(GUILD))["total"] == 1
    # A stranger cannot submit a forged correction either.
    forged = interaction(user=8, channel=TIMERS, identity=924)
    await board.apply_fix(forged, 1, "20:10")
    assert "Only the pilot" in forged.response.send_message.call_args.args[0]


async def test_payout_fix_rejects_duplicates_and_sent_reminders(board, repository):
    await board.finish_direct(interaction(identity=930, user=7), "kino", "20:20")
    await board.finish_direct(interaction(identity=931, user=7), "kino", "19:50")
    clash = interaction(user=7, channel=TIMERS, identity=932)
    await board.apply_fix(clash, 2, "20:20")
    assert "already recorded" in clash.response.send_message.call_args.args[0]
    claimed = await repository.claim_next_due(10**10)
    await repository.update_delivery(claimed.id, "sent", sent_at=1, message_id="1")
    sent = interaction(user=7, channel=TIMERS, identity=933)
    await board.button(sent, "fix", str(claimed.id))
    assert "already sent" in sent.response.send_message.call_args.args[0]
    late = interaction(user=7, channel=TIMERS, identity=934)
    await board.apply_fix(late, claimed.id, "20:05")
    assert "already sent" in late.response.send_message.call_args.args[0]


def board_channel(*, manage=True, mention_everyone=False, roles=None):
    channel = Mock(spec=discord.TextChannel)
    channel.id = int(BOARD)
    channel.guild = Mock()
    channel.guild.id = int(GUILD)
    channel.guild.me = object()
    channel.guild.unavailable = False
    channel.permissions_for.return_value = SimpleNamespace(
        view_channel=True,
        send_messages=True,
        read_message_history=True,
        manage_messages=manage,
        mention_everyone=mention_everyone,
    )
    roles = roles or {}
    channel.guild.get_role.side_effect = lambda role_id: roles.get(role_id)
    return channel


async def test_broken_board_brings_timer_back_until_it_works(board, repository):
    from wabot.commands import CommandHandlers

    board.alerts = Mock()
    changes = []

    async def changed(guild_id, healthy):
        changes.append((guild_id, healthy))

    board.on_health = changed
    board.ensure_board = AsyncMock()
    assert board.healthy(GUILD)
    await board.update_health(GUILD)  # channel lookup fails in this fixture
    assert not board.healthy(GUILD) and changes == [(GUILD, False)]
    assert board.alerts.notify.call_args.args[0] == f"board-down:{GUILD}"
    await board.update_health(GUILD)
    assert len(changes) == 1

    settings = Settings(
        "unused",
        (GUILD,),
        repository.path,
        repository.path.parent / "backups",
        servers=(ServerSettings.from_json(server_json()),),
    )
    handlers = CommandHandlers(repository, settings)
    handlers.board_healthy = board.healthy
    call = interaction(channel="10")
    call.guild = None  # stops in the normal context check, i.e. /timer is not refused up front
    call.response.is_done = Mock(return_value=False)
    await handlers.timer(call, "20:20", "kino")
    assert "/timer is turned off" not in call.response.send_message.call_args.args[0]

    board.client.get_channel.return_value = board_channel()
    await board.update_health(GUILD)
    assert board.healthy(GUILD) and changes[-1] == (GUILD, True)
    assert board.alerts.notify.call_args.args[0] == f"board-up:{GUILD}"
    board.ensure_board.assert_awaited_once()
    board.client.get_channel.return_value = board_channel(manage=False)
    await board.update_health(GUILD)
    assert not board.healthy(GUILD)


async def test_bot_restores_and_removes_timer_command(tmp_path):
    from wabot.bot import Wabot

    repository = Repository(tmp_path / "db.sqlite3")
    settings = Settings(
        "unused",
        (GUILD,),
        repository.path,
        tmp_path / "backups",
        servers=(ServerSettings.from_json(server_json()),),
    )
    bot = Wabot(settings, repository)
    guild = discord.Object(id=int(GUILD))
    try:
        bot.tree.sync = AsyncMock()
        bot.tree.fetch_commands = AsyncMock(return_value=[SimpleNamespace(name="stats")])
        await bot.board_health_changed(GUILD, False)
        assert bot.tree.get_command("timer", guild=guild) is not None
        bot.tree.sync.assert_awaited_once()
        # Healthy on the first check and Discord has no /timer: nothing to sync.
        bot.tree.sync.reset_mock()
        await bot.board_health_changed(GUILD, True)
        assert bot.tree.get_command("timer", guild=guild) is None
        bot.tree.sync.assert_not_called()
        # /timer left registered by an earlier outage is removed.
        bot.tree.fetch_commands.return_value = [SimpleNamespace(name="timer")]
        await bot.board_health_changed(GUILD, True)
        bot.tree.sync.assert_awaited_once()
    finally:
        await bot.close()


async def test_role_problems_alert_the_admin(board):
    board.alerts = Mock()
    good = SimpleNamespace(mentionable=True)
    silent = SimpleNamespace(mentionable=False)
    board.client.get_channel.return_value = board_channel(roles={441: good, 442: silent})
    await board.check_roles(GUILD)
    key, text = board.alerts.notify.call_args.args
    assert key == f"board-roles:{GUILD}"
    assert "Niarja role is not mentionable" in text and "Archee role does not exist" in text
    assert "Kino" not in text
    # With Mention Everyone the bot can ping any existing role.
    board.alerts.reset_mock()
    board.client.get_channel.return_value = board_channel(
        mention_everyone=True, roles={441: good, 442: silent, 443: silent}
    )
    await board.check_roles(GUILD)
    board.alerts.notify.assert_not_called()


async def test_deleted_board_comes_back_and_deleted_ping_closes_its_site(board, repository):
    board.publish = AsyncMock()
    await repository.save_board_message(GUILD, BOARD, "777")
    await board.on_message_delete(int(GUILD), 5, 777)
    await board.on_message_delete(int(GUILD), int(BOARD), 778)
    board.publish.assert_not_called()
    await board.on_message_delete(int(GUILD), int(BOARD), 777)
    board.publish.assert_awaited_once_with(GUILD)
    await board.button(interaction(user=1), "find", "kino")
    await board.button(interaction(user=7), "claim", "1")
    await board.on_message_delete(int(GUILD), int(BOARD), 555)
    assert await repository.active_board_sites(GUILD) == []


async def test_payout_fix_is_refused_for_an_old_completion(board, repository):
    await board.finish_direct(interaction(identity=940, user=7), "kino", "20:20")
    old = interaction(
        user=7, channel=TIMERS, identity=941, now=datetime(2026, 9, 19, 0, 0, tzinfo=UTC)
    )
    await board.button(old, "fix", "1")
    assert "too old to correct" in old.response.send_message.call_args.args[0]
    old.response.send_modal.assert_not_called()
    await board.apply_fix(old, 1, "20:10")
    assert (await repository.get_timer(1)).payout_at == int(
        datetime(2026, 9, 18, 20, 20, tzinfo=UTC).timestamp()
    )


async def test_direct_done_closes_every_report_of_the_shared_site(board, repository):
    board._delete_ping = AsyncMock()
    # Three open sites at once, as a board from before the one-site rule may still hold.
    async with repository._transaction() as db:
        for system in ("kino", "niarja", "archee"):
            await db.execute(
                "INSERT INTO board_sites (guild_id, channel_id, system, finder_id, finder_name, "
                "found_at) VALUES (?, ?, ?, '1', 'Finder', 1000)",
                (GUILD, BOARD, system),
            )
    other = next(s for s in await repository.active_board_sites(GUILD) if s.system == "archee")
    await repository.claim_board_site(other.id, "9", "Other", 1001)
    # Kino, Niarja and Archee share one site: "Kino done" closes all three, also a claim.
    await board.finish_direct(interaction(identity=950, user=7), "kino", "20:20")
    assert await repository.active_board_sites(GUILD) == []
    assert board._delete_ping.await_count == 3
    assert (await repository.get_board_site(other.id)).status == "expired"


async def test_discord_outage_is_not_a_broken_board(board):
    board.alerts = Mock()
    board.on_health = AsyncMock()
    board.client.fetch_channel = AsyncMock(side_effect=RuntimeError("network"))
    assert await board.check_health(GUILD) is None
    await board.update_health(GUILD)
    assert board.healthy(GUILD)
    board.on_health.assert_not_called()
    board.alerts.notify.assert_not_called()
    away = board_channel()
    away.guild.unavailable = True
    board.client.get_channel.return_value = away
    assert await board.check_health(GUILD) is None
    board.client.get_channel.return_value = board_channel(manage=False)
    assert await board.check_health(GUILD) is False


async def test_timer_channel_problems_alert_the_admin(board):
    board.alerts = Mock()
    good = SimpleNamespace(mentionable=True)
    roles = {441: good, 442: good, 443: good}
    channel = board_channel(roles=roles)
    muted = board_channel(roles=roles)
    muted.permissions_for.return_value = SimpleNamespace(view_channel=True, send_messages=False)
    board.client.get_channel.side_effect = lambda channel_id: (
        channel if channel_id == int(BOARD) else muted
    )
    await board.check_roles(GUILD)
    assert "cannot send messages in the timer channel" in board.alerts.notify.call_args.args[1]
    board.alerts.reset_mock()
    board.client.get_channel.side_effect = lambda channel_id: (
        channel if channel_id == int(BOARD) else None
    )
    await board.check_roles(GUILD)
    assert "timer channel does not exist" in board.alerts.notify.call_args.args[1]


async def test_one_channel_keeps_confirmations_and_reminders_for_an_hour(board, repository):
    single = ServerSettings.from_json(server_json(site_board=board_json(timer_channel_id=None)))
    assert single.board_conflict() is None and BOARD not in single.other_channels()
    board.servers = {GUILD: single}
    board.client.user = SimpleNamespace(id=99)
    now = board.test_clock[0]
    channel = board_channel()
    channel.purge = AsyncMock(return_value=[])
    board.client.get_channel.return_value = channel
    await repository.save_board_message(GUILD, BOARD, "777")
    await board.purge(GUILD)
    removable = channel.purge.call_args.kwargs["check"]

    def message(identity, author, age):
        created = datetime.fromtimestamp(now - age, UTC)
        return SimpleNamespace(id=identity, author=SimpleNamespace(id=author), created_at=created)

    assert not removable(message(777, 99, 10**6))  # the board itself
    assert not removable(message(1, 99, 60))  # a fresh confirmation or reminder
    assert removable(message(2, 99, 3601))  # ...is cleaned up after an hour
    assert removable(message(3, 5, 1))  # other people's messages go at once
    # A finished site lands in the board channel.
    await board.finish_direct(interaction(identity=960, user=7), "kino", "20:20")
    assert board.sender.post_message.call_args.args[0] == BOARD
    assert (await repository.get_timer(1)).channel_id == BOARD
    # With a separate reminder channel the board channel holds nothing else.
    board.servers = {GUILD: ServerSettings.from_json(server_json())}
    await board.purge(GUILD)
    assert channel.purge.call_args.kwargs["check"](message(1, 99, 60))


# Buttons pressed on the web panel -----------------------------------------


def web_channel():
    channel = board_channel()
    channel.send = AsyncMock(return_value=SimpleNamespace(id=777))
    ping = Mock()
    ping.edit = AsyncMock()
    ping.delete = AsyncMock()
    channel.get_partial_message.return_value = ping
    channel.ping = ping
    return channel


async def test_a_report_in_another_shared_system_is_refused_on_discord_and_web(board, repository):
    board.client.get_channel.return_value = web_channel()
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    niarja = interaction(user=2, name="Other")
    await board.button(niarja, "find", "niarja")
    args, kwargs = niarja.response.send_message.call_args
    assert args[0] == (
        "A site is already reported in Kino – press Gone there if it is gone, "
        "or Done if you ran it."
    )
    assert kwargs["ephemeral"] is True
    other = SimpleNamespace(id=2, display_name="Other")
    ok, text = await board.web_action(GUILD, other, {"action": "report", "system": "archee"})
    assert not ok and text == args[0]
    site = (await repository.active_board_sites(GUILD))[0]
    await board.web_action(GUILD, other, {"action": "claim", "site_id": site.id})
    ok, text = await board.web_action(GUILD, other, {"action": "report", "system": "archee"})
    assert text == "A site is already being run in Kino – finish it or press Gone there first."
    assert [s.system for s in await repository.active_board_sites(GUILD)] == ["kino"]


async def test_web_actions_do_what_the_buttons_do(board, repository):
    channel = web_channel()
    board.client.get_channel.return_value = channel
    board._announce = AsyncMock()
    finder = SimpleNamespace(id=1, display_name="Finder")
    runner = SimpleNamespace(id=7, display_name="Runner")
    ok, text = await board.web_action(GUILD, finder, {"action": "report", "system": "kino"})
    assert ok and "Reported Kino" in text
    kwargs = channel.send.call_args.kwargs
    assert kwargs["content"] == "<@&441>" and kwargs["embed"].fields[0].value == "Finder"
    assert [role.id for role in kwargs["allowed_mentions"].roles] == [441]
    site = (await repository.active_board_sites(GUILD))[0]
    assert site.message_id == "777"
    ok, text = await board.web_action(GUILD, runner, {"action": "report", "system": "kino"})
    assert not ok and "already reported" in text

    ok, _ = await board.web_action(GUILD, runner, {"action": "claim", "site_id": site.id})
    edit = channel.ping.edit.call_args.kwargs
    assert ok and edit["content"] == "<@&441>" and edit["embed"].fields[0].value == "Runner"
    ok, text = await board.web_action(GUILD, finder, {"action": "claim", "site_id": site.id})
    assert not ok and "already taken by Runner" in text
    ok, text = await board.web_action(
        GUILD, finder, {"action": "done", "site_id": site.id, "payout": "20:20", "id": "a"}
    )
    assert not ok and "Only the pilot running" in text
    ok, text = await board.web_action(
        GUILD, runner, {"action": "done", "site_id": site.id, "payout": "2020", "id": "a"}
    )
    assert not ok and text == INVALID_TIME
    ok, text = await board.web_action(
        GUILD, runner, {"action": "done", "site_id": site.id, "payout": "20:20", "id": "a"}
    )
    assert ok and "Recorded" in text
    channel.ping.delete.assert_awaited()
    board._announce.assert_awaited()
    assert await repository.active_board_sites(GUILD) == []
    ok, text = await board.web_action(GUILD, runner, {"action": "release", "site_id": site.id})
    assert not ok and "no longer on the board" in text


async def test_web_actions_release_gone_and_wrong_input(board, repository):
    board.client.get_channel.return_value = web_channel()
    pilot = SimpleNamespace(id=5, display_name="Pilot")
    other = SimpleNamespace(id=6, display_name="Other")
    assert not (await board.web_action(GUILD, pilot, {"action": "report", "system": "x"}))[0]
    assert not (await board.web_action("999", pilot, {"action": "report", "system": "kino"}))[0]
    await board.web_action(GUILD, pilot, {"action": "report", "system": "archee"})
    site = (await repository.active_board_sites(GUILD))[0]
    assert not (await board.web_action(GUILD, pilot, {"action": "claim", "site_id": "1"}))[0]
    await board.web_action(GUILD, pilot, {"action": "claim", "site_id": site.id})
    ok, text = await board.web_action(GUILD, other, {"action": "gone", "site_id": site.id})
    assert not ok and "Pilot is running" in text
    ok, _ = await board.web_action(GUILD, pilot, {"action": "release", "site_id": site.id})
    assert ok
    ok, text = await board.web_action(GUILD, other, {"action": "gone", "site_id": site.id})
    assert ok and "Nothing was recorded" in text
    assert await repository.active_board_sites(GUILD) == []


async def test_web_actions_work_for_a_pilot_without_discord(board, repository):
    # Role Trusted+ on the web panel: no Discord account, the profile name instead.
    from wabot.panel_bridge import WebMember

    channel = web_channel()
    board.client.get_channel.return_value = channel
    board._announce = AsyncMock()
    pilot = WebMember(id="web:mira", display_name="Mira Vex")
    other = WebMember(id="web:kowal", display_name="Kowal")
    ok, text = await board.web_action(GUILD, pilot, {"action": "report", "system": "kino"})
    assert ok and "The role was pinged" in text
    assert channel.send.call_args.kwargs["embed"].fields[0].value == "Mira Vex"
    site = (await repository.active_board_sites(GUILD))[0]
    ok, _ = await board.web_action(GUILD, pilot, {"action": "claim", "site_id": site.id})
    assert ok and channel.ping.edit.call_args.kwargs["embed"].fields[0].value == "Mira Vex"
    ok, text = await board.web_action(
        GUILD, other, {"action": "done", "site_id": site.id, "payout": "20:20", "id": "b"}
    )
    assert not ok and "Only the pilot running" in text
    ok, text = await board.web_action(
        GUILD, pilot, {"action": "done", "site_id": site.id, "payout": "20:20", "id": "b"}
    )
    assert ok and "Recorded" in text
    timer = board._announce.call_args.args[0]
    assert timer.author_id == "web:mira" and timer.author_name == "Mira Vex"


async def test_release_takes_back_a_misclicked_report(board, repository):
    # Discord: the finder presses Release on their own open report.
    channel = web_channel()
    board.client.get_channel.return_value = channel
    await board.button(interaction(user=1, name="Finder"), "find", "niarja")
    site_id = str((await repository.active_board_sites(GUILD))[0].id)
    other = interaction(user=2, name="Other")
    await board.button(other, "release", site_id)
    assert "Only the pilot running" in other.response.send_message.call_args.args[0]
    finder = interaction(user=1, name="Finder")
    await board.button(finder, "release", site_id)
    assert "Taken back" in finder.response.send_message.call_args.args[0]
    assert await repository.active_board_sites(GUILD) == []
    channel.ping.delete.assert_awaited()
    # No cooldown is left behind: the right system can be reported at once.
    again = interaction(user=1, name="Finder")
    await board.button(again, "find", "niarja")
    assert again.response.send_message.call_args.kwargs["content"] == "<@&442>"


async def test_web_release_takes_back_a_report_only_early_and_unclaimed(board, repository):
    board.client.get_channel.return_value = web_channel()
    board._announce = AsyncMock()
    finder = SimpleNamespace(id=1, display_name="Finder")
    runner = SimpleNamespace(id=7, display_name="Runner")
    await board.web_action(GUILD, finder, {"action": "report", "system": "kino"})
    site = (await repository.active_board_sites(GUILD))[0]
    board.test_clock[0] += 11 * 60
    ok, text = await board.web_action(GUILD, finder, {"action": "release", "site_id": site.id})
    assert not ok and "first 10 minutes" in text
    board.test_clock[0] -= 11 * 60
    await board.web_action(GUILD, runner, {"action": "claim", "site_id": site.id})
    # Claimed: Release is the runner's again, the report stays.
    ok, text = await board.web_action(GUILD, finder, {"action": "release", "site_id": site.id})
    assert not ok and "Only the pilot running" in text
    ok, _ = await board.web_action(GUILD, runner, {"action": "release", "site_id": site.id})
    assert ok and (await repository.active_board_sites(GUILD))[0].status == "open"
    ok, text = await board.web_action(GUILD, finder, {"action": "release", "site_id": site.id})
    assert ok and "Taken back" in text
    assert await repository.active_board_sites(GUILD) == []


async def test_admins_release_and_clear_anyones_site(board, repository):
    board.client.get_channel.return_value = web_channel()
    finder = SimpleNamespace(id=1, display_name="Finder")
    runner = SimpleNamespace(id=7, display_name="Runner")
    admin = SimpleNamespace(id=9, display_name="Boss")
    await board.web_action(GUILD, finder, {"action": "report", "system": "kino"})
    site = (await repository.active_board_sites(GUILD))[0]
    await board.web_action(GUILD, runner, {"action": "claim", "site_id": site.id})
    ok, _ = await board.web_action(GUILD, admin, {"action": "release", "site_id": site.id})
    assert not ok  # not an admin request
    request = {"action": "release", "site_id": site.id, "admin": True}
    ok, _ = await board.web_action(GUILD, admin, request)
    assert ok and (await repository.active_board_sites(GUILD))[0].status == "open"
    # An hour later an admin can still take a report back; the finder no longer can.
    board.test_clock[0] += 3600
    ok, _ = await board.web_action(GUILD, finder, {"action": "release", "site_id": site.id})
    assert not ok
    ok, text = await board.web_action(GUILD, admin, request)
    assert ok and "Taken back" in text and await repository.active_board_sites(GUILD) == []
    # Gone on someone else's run.
    await board.web_action(GUILD, finder, {"action": "report", "system": "archee"})
    site = (await repository.active_board_sites(GUILD))[0]
    await board.web_action(GUILD, runner, {"action": "claim", "site_id": site.id})
    ok, _ = await board.web_action(GUILD, finder, {"action": "gone", "site_id": site.id})
    assert not ok
    ok, _ = await board.web_action(
        GUILD, admin, {"action": "gone", "site_id": site.id, "admin": True}
    )
    assert ok and await repository.active_board_sites(GUILD) == []


async def test_discord_moderators_release_anyones_site(board, repository):
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site_id = str((await repository.active_board_sites(GUILD))[0].id)
    await board.button(interaction(user=7), "claim", site_id)
    plain = interaction(user=3, name="Other")
    await board.button(plain, "release", site_id)
    assert "Only the pilot running" in plain.response.send_message.call_args.args[0]
    moderator = interaction(user=3, name="Mod", moderator=True)
    await board.button(moderator, "release", site_id)
    moderator.response.edit_message.assert_awaited()
    assert (await repository.active_board_sites(GUILD))[0].status == "open"
    board.test_clock[0] += 3600
    await board.button(interaction(user=3, name="Mod", moderator=True), "release", site_id)
    assert await repository.active_board_sites(GUILD) == []


# Site bugged (2026-12-03) ---------------------------------------------------


def ping_channel(board):
    channel = web_channel()
    board.client.get_channel.return_value = channel
    return channel


async def test_bugged_button_has_its_own_row_and_survives_a_restart():
    from wabot.models import BoardSite
    from wabot.site_board import site_view

    site = BoardSite(
        id=42,
        guild_id=GUILD,
        channel_id="2",
        system="kino",
        finder_id="1",
        finder_name="F",
        found_at=1,
    )
    rows = site_view(site).to_components()
    assert [b["custom_id"] for b in rows[0]["components"]] == [
        "wabot:board:claim:42",
        "wabot:board:release:42",
        "wabot:board:done:42",
        "wabot:board:gone:42",
    ]
    assert [b["custom_id"] for b in rows[1]["components"]] == ["wabot:board:bugged:42"]
    assert rows[1]["components"][0]["label"] == "⚠️ Site bugged"
    match = BoardButton.__discord_ui_compiled_template__.fullmatch("wabot:board:bugged:42")
    button = await BoardButton.from_custom_id(None, None, match)
    assert (button.action, button.arg) == ("bugged", "42")


async def test_discord_click_only_asks_and_yes_closes_and_tells_the_channel(board, repository):
    channel = ping_channel(board)
    seen = []
    board.on_bug = lambda site, name: seen.append((site.system, name))
    board.trusted = lambda user_id: user_id == "9"
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    # Not Trusted or higher on the panel: refused at the first click, no question.
    stranger = interaction(user=1, name="Finder")
    await board.button(stranger, "bugged", str((await repository.active_board_sites(GUILD))[0].id))
    assert "Only Trusted and higher" in stranger.response.send_message.call_args.args[0]
    assert "view" not in stranger.response.send_message.call_args.kwargs
    site = (await repository.active_board_sites(GUILD))[0]

    first = interaction(user=9, name="Scout")
    await board.button(first, "bugged", str(site.id))
    args, kwargs = first.response.send_message.call_args
    assert "Is the Kino site bugged" in args[0] and kwargs["ephemeral"] is True
    labels = [b["label"] for b in kwargs["view"].to_components()[0]["components"]]
    assert labels == ["Yes, it is bugged", "Cancel"]
    # Only a question so far: the site is still there and nothing was posted.
    assert len(await repository.active_board_sites(GUILD)) == 1
    board.sender.post_message.assert_not_awaited()

    yes = interaction(user=9, name="Scout")
    await board.bugged(yes, site.id)
    assert "Marked the Kino site as bugged" in yes.response.edit_message.call_args.kwargs["content"]
    assert await repository.active_board_sites(GUILD) == []
    assert (await repository.stats(GUILD))["total"] == 0
    channel.ping.delete.assert_awaited()
    target, payload = board.sender.post_message.call_args.args
    assert target == site.channel_id
    (card,) = payload["embeds"]
    assert (card["title"], card["color"]) == ("⚠️ Kino site bugged", 0x80848E)
    assert card["description"].startswith("Marked by Scout.") and "content" not in payload
    assert payload["allowed_mentions"] == {"parse": [], "users": [], "roles": []}
    assert seen == [("kino", "Scout")]
    # A second Yes (the old question still open) changes nothing.
    again = interaction(user=9, name="Scout")
    await board.bugged(again, site.id)
    assert "no longer on the board" in again.response.edit_message.call_args.kwargs["content"]


async def test_a_run_is_marked_bugged_only_by_its_pilot_or_a_moderator(board, repository):
    ping_channel(board)
    board.trusted = lambda user_id: user_id in ("7", "9")
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site = (await repository.active_board_sites(GUILD))[0]
    await board.button(interaction(user=7, name="Runner"), "claim", str(site.id))

    other = interaction(user=9, name="Scout")
    await board.button(other, "bugged", str(site.id))
    assert "Only they or a moderator" in other.response.send_message.call_args.args[0]
    assert "view" not in other.response.send_message.call_args.kwargs
    sneaky = interaction(user=9, name="Scout")
    await board.bugged(sneaky, site.id)
    assert "Only they or a moderator" in sneaky.response.edit_message.call_args.kwargs["content"]
    assert len(await repository.active_board_sites(GUILD)) == 1

    # A moderator needs no panel role.
    await board.bugged(interaction(user=5, name="Mod", moderator=True), site.id)
    assert await repository.active_board_sites(GUILD) == []


async def test_without_a_panel_only_moderators_mark_bugged(board, repository):
    ping_channel(board)
    assert board.trusted is None
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site = (await repository.active_board_sites(GUILD))[0]
    pilot = interaction(user=1, name="Finder")
    await board.bugged(pilot, site.id)
    assert "Only Trusted and higher" in pilot.response.edit_message.call_args.kwargs["content"]
    board.trusted = Mock(side_effect=OSError("disk"))  # a broken check refuses too
    await board.bugged(pilot, site.id)
    assert len(await repository.active_board_sites(GUILD)) == 1
    await board.bugged(interaction(user=5, name="Mod", moderator=True), site.id)
    assert await repository.active_board_sites(GUILD) == []


async def test_web_action_bugged_follows_the_same_rules(board, repository):
    ping_channel(board)
    pilot = SimpleNamespace(id=5, display_name="Pilot")
    other = SimpleNamespace(id=6, display_name="Other")
    await board.web_action(GUILD, pilot, {"action": "report", "system": "niarja"})
    site = (await repository.active_board_sites(GUILD))[0]
    await board.web_action(GUILD, pilot, {"action": "claim", "site_id": site.id})
    # Without the panel's "trusted" flag nothing happens.
    ok, text = await board.web_action(GUILD, pilot, {"action": "bugged", "site_id": site.id})
    assert not ok and "Only Trusted and higher" in text
    bug = {"action": "bugged", "site_id": site.id, "trusted": True}
    ok, text = await board.web_action(GUILD, other, bug)
    assert not ok and "Pilot is running" in text
    ok, text = await board.web_action(GUILD, pilot, bug)
    assert ok and "Marked the Niarja site as bugged" in text
    assert "Pilot" in board.sender.post_message.call_args.args[1]["embeds"][0]["description"]
    assert await repository.active_board_sites(GUILD) == []
    ok, text = await board.web_action(GUILD, pilot, bug)
    assert not ok and "no longer on the board" in text


# One shared site, claim expiry, reminder buttons -------------------------------


async def test_an_open_or_claimed_report_blocks_the_same_system_after_the_cooldown(repository):
    site, _ = await report(repository)
    later = 1000 + REPORT_COOLDOWN_SECONDS + 1
    again, created = await report(repository, now=later)
    assert not created and again.id == site.id
    await repository.claim_board_site(site.id, "7", "Runner", later)
    again, created = await report(repository, now=later + 1)
    assert not created and again.id == site.id and again.status == "claimed"
    await repository.dismiss_board_site(site.id, "7", later + 2)
    _, created = await report(repository, now=later + 3)
    assert created


async def test_a_claim_expires_after_an_hour_and_its_pilot_can_still_finish(repository):
    site, _ = await report(repository)
    await repository.claim_board_site(site.id, "7", "Runner", 1001)
    assert await repository.expire_board_sites(1001 + HOUR - 1, None, HOUR) == []
    expired = await repository.expire_board_sites(1001 + HOUR, None, HOUR)
    assert [s.id for s in expired] == [site.id]
    assert await repository.active_board_sites(GUILD) == []
    # The expired claim no longer blocks the shared site.
    _, created = await report(repository, system="niarja", now=1001 + HOUR)
    assert created
    with pytest.raises(ValueError):
        await complete(repository, site.id, user="8")
    done, timer = await complete(repository, site.id)
    assert done.status == "done" and done.timer_id == timer.id


async def test_the_sweep_ends_old_claims_and_done_still_works(board, repository):
    channel = web_channel()
    board.client.get_channel.return_value = channel
    board._announce = AsyncMock()
    runner = SimpleNamespace(id=7, display_name="Runner")
    await board.web_action(GUILD, runner, {"action": "report", "system": "kino"})
    site = (await repository.active_board_sites(GUILD))[0]
    await board.web_action(GUILD, runner, {"action": "claim", "site_id": site.id})
    board.test_clock[0] += CLAIM_SECONDS
    await board.sweep()
    assert await repository.active_board_sites(GUILD) == []
    channel.ping.delete.assert_awaited()
    other = SimpleNamespace(id=8, display_name="Other")
    ok, _ = await board.web_action(
        GUILD, other, {"action": "done", "site_id": site.id, "payout": "20:20", "id": 1}
    )
    assert not ok
    ok, text = await board.web_action(
        GUILD, runner, {"action": "done", "site_id": site.id, "payout": "20:20", "id": 2}
    )
    assert ok and text.startswith("Recorded.")
    assert (await repository.get_board_site(site.id)).status == "done"


def reminder_click():
    click = interaction(user=1, name="Finder", channel=TIMERS)
    click.response.defer = AsyncMock()
    click.followup = Mock()
    click.followup.send = AsyncMock()
    return click


async def test_reminder_buttons_respect_a_broken_board(board):
    board.health[GUILD] = False
    click = reminder_click()
    await board.button(click, "find", "kino")
    click.response.send_message.assert_awaited_once_with(OFF, ephemeral=True)
    click.response.defer.assert_not_called()


async def test_a_failed_reminder_report_answers_instead_of_thinking_forever(board):
    board.web_report = AsyncMock(side_effect=RuntimeError("db"))
    click = reminder_click()
    await board.button(click, "find", "kino")
    click.response.defer.assert_awaited_once()
    text = click.followup.send.call_args.args[0]
    assert text == "The report could not be saved. Try the site board."
