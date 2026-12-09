"""Audit 6, 6C-1..6C-7: the panel's helper modules (forum parsing, names, killboard
values, Discord avatars, /link tries, market cache, push bookkeeping)."""

import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import discord

from wabot import panel_bridge, panel_link
from wabot.panel_bridge import PanelBridge
from wabot.panel_data import pack_rows, recent_kill
from wabot.panel_market import CACHE_KEPT, MarketWatch
from wabot.panel_names import NameCache, Names, NamesNotFound
from wabot.panel_push import PushCenter

# 6C-1 ----------------------------------------------------------------------------------


def test_long_forum_lines_are_parsed_in_linear_time():
    line = "## Pack x" + " " * 3990 + "y"
    corp = "a" + " " * 3990 + "b"
    text = "\n".join([line, "## Pack A (2 accounts)", corp] * 50)
    started = time.perf_counter()
    pack_rows([{"title": "Owner", "text": text}])
    # Before: about 1.4 s (quadratic backtracking), on the panel's event loop.
    assert time.perf_counter() - started < 0.3


def test_pack_headers_and_corporations_read_as_before():
    text = "\n".join(
        [
            "## Pack Main (old) (10 accounts) inactive",
            "Corp One | peak 18-22 https://zkillboard.com/corporation/98000001/",
            "- **Raven** (10): Pilot One, Pilot Two",
            "##Pack  Second(1 account)",
            "No corp <here> | x",
            "- **Loki** (1): Pilot Three",
        ]
    )
    rows = pack_rows([{"title": "Owner (11 accounts)", "text": text}])
    first, second, third = rows
    assert first["pack"] == "Main (old)" and first["status"] == "inactive"
    assert first["corp"] == "Corp One" and first["corp_id"] == 98000001
    assert first["peak"] == "18-22" and second["name"] == "Pilot Two"
    assert third["pack"] == "Second" and third["corp"] == "" and third["status"] == "active"
    assert first["owner"] == "Owner"


# 6C-2 ----------------------------------------------------------------------------------


async def test_one_unknown_id_does_not_stop_current_names(tmp_path):
    calls = []

    async def fetch(ids):
        calls.append(list(ids))
        if 666 in ids:
            raise NamesNotFound("ESI names HTTP 404")
        return Names({i: f"Pilot {i}" for i in ids}, categories=dict.fromkeys(ids, "character"))

    cache = NameCache(tmp_path / "names.json", fetch=fetch, clock=lambda: 1_000_000.0)
    found = await cache.current([90000001, 666, 90000002])
    assert found == {90000001: "Pilot 90000001", 90000002: "Pilot 90000002"}
    # No pause for everyone else, and the bad ID is not asked again at once.
    assert cache._retry_at == 0.0
    calls.clear()
    assert await cache.resolve([90000003]) == {90000003: "Pilot 90000003"}
    await cache.current([666])
    assert all(666 not in call for call in calls)


# 6C-3 ----------------------------------------------------------------------------------


def test_killmail_values_that_are_not_finite_are_left_out():
    packet = {
        "esi": {"victim": {}, "attackers": []},
        "zkb": {"totalValue": float("inf"), "droppedValue": 10**400, "destroyedValue": 5},
    }
    entry = recent_kill(packet, {"id": 1, "time": 1_700_000_000}, "Kino")
    assert entry["value"] is None and entry["dropped"] is None and entry["destroyed"] == 5.0
    json.dumps(entry, allow_nan=False)  # what the browser can parse


# 6C-4 ----------------------------------------------------------------------------------


def _avatar_bridge(tmp_path, error):
    async def fetch_user(_):
        raise error

    client = SimpleNamespace(get_user=lambda _: None, fetch_user=fetch_user)
    folder = tmp_path / panel_link.DISCORD_AVATARS_DIR
    folder.mkdir()
    (folder / "kept.png").write_bytes(b"\x89PNG\r\n\x1a\nold")
    panel_link.write_json(
        tmp_path / panel_link.LINKS_FILE,
        {"kowal": {"discord_id": "42", "avatar": "kept.png", "avatar_at": 0}},
    )
    return PanelBridge(client, None, tmp_path, clock=lambda: 10_000_000.0), folder


async def test_a_discord_hiccup_keeps_the_old_avatar(tmp_path):
    bridge, folder = _avatar_bridge(tmp_path, discord.HTTPException(Mock(status=503), "x"))
    await bridge.refresh_avatars()
    link = panel_link.read_json(tmp_path / panel_link.LINKS_FILE)["kowal"]
    assert link["avatar"] == "kept.png" and link["avatar_at"] == 10_000_000
    assert (folder / "kept.png").exists()


async def test_a_user_discord_does_not_know_loses_the_avatar(tmp_path):
    bridge, folder = _avatar_bridge(tmp_path, discord.NotFound(Mock(status=404), "x"))
    await bridge.refresh_avatars()
    link = panel_link.read_json(tmp_path / panel_link.LINKS_FILE)["kowal"]
    assert link["avatar"] is None and not (folder / "kept.png").exists()


# 6C-5 ----------------------------------------------------------------------------------


def test_old_link_tries_are_forgotten(tmp_path):
    clock = [1_000_000.0]
    bridge = PanelBridge(Mock(), None, tmp_path, clock=lambda: clock[0])
    for user in range(panel_bridge.MAX_TRIES_KEPT):
        bridge.link(user, "x", "1", "AAAA-AAAA")
    assert len(bridge._tries) == panel_bridge.MAX_TRIES_KEPT
    clock[0] += panel_bridge.LINK_LOCK_SECONDS + 1
    bridge.link(10**9, "x", "1", "AAAA-AAAA")
    assert list(bridge._tries) == [10**9]


# 6C-6 ----------------------------------------------------------------------------------


async def test_failed_market_lookups_do_not_grow_the_cache(tmp_path):
    watch = MarketWatch(settings=None, store_path=tmp_path / "watchlists.json")

    async def failing():
        raise RuntimeError("ESI down")

    async def working():
        return "orders"

    store = {}
    for key in range(CACHE_KEPT + 300):
        try:
            await watch._cached(store, key, 60, failing)
        except RuntimeError:
            pass
    assert len(store) == CACHE_KEPT
    await watch._cached(store, -1, 60, working)
    assert len(store) == CACHE_KEPT and store[-1][1] == "orders"


# 6C-7 ----------------------------------------------------------------------------------


def test_taking_a_push_reads_the_subscriptions_once(tmp_path):
    center = PushCenter(tmp_path, clock=lambda: 1000.0)
    for number in range(20):
        center.subscribe(
            f"user{number}", f"https://fcm.googleapis.com/fcm/send/{number:030d}", None
        )
        center.delivered[f"https://fcm.googleapis.com/fcm/send/{number:030d}"] = 1
    reads = []
    read = center._read
    center._read = lambda: reads.append(1) or read()
    center.take("user0", "https://fcm.googleapis.com/fcm/send/" + "0" * 30)
    assert len(reads) <= 2
