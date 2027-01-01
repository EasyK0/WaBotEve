"""Audit 5, 5B-1, 5B-2, 5B-4 and 5B-5: per-channel rate limits, character IDs from
names.json, /link off the event loop and failed panel actions."""

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from wabot import panel_link
from wabot.panel_bridge import PanelBridge, register_link_command
from wabot.panel_names import NameCache, Names
from wabot.transport import DiscordReminderSender, TransientDeliveryError

GUILD = "111111111111111111"


# 5B-1 ----------------------------------------------------------------------------------


class Response:
    def __init__(self, status, body, headers=None):
        self.status, self.body, self.headers = status, body, headers or {}

    async def json(self, content_type=None):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class Session:
    def __init__(self, limited):
        self.limited = limited  # channel ID -> (body, headers) of its 429
        self.calls = []

    def post(self, url, json=None, allow_redirects=False):
        channel = url.split("/channels/")[1].split("/")[0]
        self.calls.append(channel)
        if channel in self.limited:
            return Response(429, *self.limited[channel])
        return Response(200, {"id": "999"})


def sender(limited):
    session = Session(limited)
    return DiscordReminderSender(None, "tok", ["1"], session=session), session


async def test_a_route_429_pauses_only_that_channel():
    send, session = sender(
        {"111": ({"retry_after": 4.0, "global": False}, {"X-RateLimit-Scope": "user"})}
    )
    with pytest.raises(TransientDeliveryError):
        await send.post_message("111", {"content": "kill"}, retry_server_errors=False)
    assert (await send.post_message("222", {"content": "respawn"})).message_id == "999"
    with pytest.raises(TransientDeliveryError) as caught:
        await send.post_message("111", {"content": "kill"})
    # Windows' monotonic clock ticks every ~16 ms, so (t + 4.0) - t can land a hair over 4.0.
    assert 0 < caught.value.retry_after <= 4.0 + 1e-6
    assert session.calls == ["111", "222"]  # the paused channel was not asked again


@pytest.mark.parametrize(
    "body,headers",
    [
        ({"retry_after": 3.0, "global": True}, {}),
        ({"retry_after": 3.0}, {"X-RateLimit-Global": "true"}),
        ({"retry_after": 3.0}, {"X-RateLimit-Scope": "global"}),
    ],
)
async def test_a_global_429_pauses_every_channel(body, headers):
    send, session = sender({"111": (body, headers)})
    with pytest.raises(TransientDeliveryError):
        await send.post_message("111", {"content": "kill"})
    with pytest.raises(TransientDeliveryError):
        await send.post_message("222", {"content": "respawn"})
    assert session.calls == ["111"]


async def test_expired_channel_pauses_are_forgotten():
    send, _ = sender({"111": ({"retry_after": 0.0}, {})})
    with pytest.raises(TransientDeliveryError):
        await send.post_message("111", {"content": "kill"})
    send._channel_limited_until["333"] = 0.0
    await send.post_message("222", {"content": "respawn"})
    assert "333" not in send._channel_limited_until
    assert "111" not in send._channel_limited_until


# 5B-2 ----------------------------------------------------------------------------------


async def test_a_corporation_named_like_a_pilot_is_not_its_character_id(tmp_path):
    asked = []

    async def fetch(ids):  # the corporation is called like the pilot
        return {98000001: "Wabot Pilot", 2112000001: "Other Guy"}

    async def fetch_ids(names):
        asked.append(list(names))
        return {"Wabot Pilot": 2112999999}

    cache = NameCache(tmp_path / "names.json", fetch=fetch, fetch_ids=fetch_ids)
    await cache.resolve([98000001, 2112000001])
    assert await cache.character_ids(["Wabot Pilot", "other guy"]) == {
        "Wabot Pilot": 2112999999,
        "other guy": 2112000001,
    }
    assert asked == [["Wabot Pilot"]]


async def test_esi_categories_are_kept_beside_names_json(tmp_path):
    asked = []

    async def fetch(ids):  # IDs outside the usual ranges: only the category tells
        return Names({5: "Same Name", 6: "Pilot Six"}, categories={5: "alliance", 6: "character"})

    async def fetch_ids(names):
        asked.append(list(names))
        return {}

    cache = NameCache(tmp_path / "names.json", fetch=fetch, fetch_ids=fetch_ids)
    await cache.resolve([5, 6])
    # names.json keeps its old shape for roster_watch and older versions.
    assert json.loads((tmp_path / "names.json").read_text()) == {"5": "Same Name", "6": "Pilot Six"}
    reloaded = NameCache(tmp_path / "names.json", fetch=None, fetch_ids=fetch_ids)
    assert await reloaded.character_ids(["Same Name", "Pilot Six"]) == {"Pilot Six": 6}
    assert asked == [["Same Name"]]


async def test_an_old_names_json_still_answers_for_characters(tmp_path):
    (tmp_path / "names.json").write_text(json.dumps({"7": "Kowal", "98000002": "Corp Name"}))

    async def fetch_ids(names):
        return {}

    cache = NameCache(tmp_path / "names.json", fetch=None, fetch_ids=fetch_ids)
    assert await cache.character_ids(["Kowal", "Corp Name"]) == {"Kowal": 7}


# 5B-4 ----------------------------------------------------------------------------------


async def test_link_command_defers_and_waits_off_the_event_loop(tmp_path):
    tree = Mock()
    bridge = PanelBridge(Mock(), Mock(), tmp_path)
    seen = {}

    def slow_link(*args):
        seen["thread"] = threading.current_thread() is not threading.main_thread()
        return "Linked."

    bridge.link = slow_link
    register_link_command(tree, bridge, guilds=[])
    command = tree.add_command.call_args.args[0]
    interaction = Mock(spec=discord.Interaction)
    interaction.user = SimpleNamespace(id=7, display_name="Kowal")
    interaction.guild_id = int(GUILD)
    interaction.response = Mock()
    interaction.response.defer = AsyncMock()
    interaction.followup = Mock()
    interaction.followup.send = AsyncMock()
    await command.callback(interaction, "ABCD-2345")
    assert interaction.response.defer.await_args.kwargs["ephemeral"] is True
    interaction.followup.send.assert_awaited_once_with("Linked.", ephemeral=True)
    assert seen["thread"] is True


async def test_avatar_bookkeeping_runs_off_the_event_loop(tmp_path):
    panel_link.write_json(
        tmp_path / panel_link.LINKS_FILE, {"kowal": {"discord_id": "7", "avatar_at": 0}}
    )
    client = Mock()
    client.get_user.return_value = SimpleNamespace(avatar=None)
    bridge = PanelBridge(client, Mock(), tmp_path, clock=lambda: 10_000_000.0)
    threads = []
    store = bridge._store_avatar

    def recording(*args):
        threads.append(threading.current_thread() is not threading.main_thread())
        return store(*args)

    bridge._store_avatar = recording
    await bridge.refresh_avatars()
    assert threads == [True]
    link = panel_link.read_json(tmp_path / panel_link.LINKS_FILE)["kowal"]
    assert link["avatar"] is None and link["avatar_at"] == 10_000_000


# 5B-5 ----------------------------------------------------------------------------------


async def test_a_failing_action_is_answered_and_the_batch_goes_on(tmp_path):
    now = time.time()
    bridge = PanelBridge(Mock(), Mock(), tmp_path, clock=lambda: now)
    actions = tmp_path / panel_link.ACTIONS_DIR
    results = tmp_path / panel_link.RESULTS_DIR
    for request_id in ("a" * 16, "b" * 16):
        panel_link.write_json(
            actions / f"{request_id}.json",
            {"user": "kowal", "guild_id": GUILD, "created_at": now, "action": "claim"},
        )
    old = results / "old.json"
    panel_link.write_json(old, {"ok": True})
    stale = now - panel_link.RESULT_SECONDS - 60
    os.utime(old, (stale, stale))
    calls = []

    async def handle(request):
        calls.append(request["id"])
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return True, "Done."

    bridge.handle = handle
    await bridge.process()
    assert len(calls) == 2
    answers = {path.stem: json.loads(path.read_text()) for path in results.glob("*.json")}
    failed = answers[calls[0]]
    assert failed["ok"] is False and failed["message"] == "Server error. Try again in a moment."
    assert answers[calls[1]]["ok"] is True
    assert "old" not in answers  # the clean-up still ran
    assert not list(actions.glob("*.json"))


def test_the_failure_message_is_translated():
    static = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static" / "i18n"
    for lang in ("ru", "zh"):
        words = json.loads((static / f"{lang}.json").read_text(encoding="utf-8"))
        assert "Server error. Try again in a moment." in words
