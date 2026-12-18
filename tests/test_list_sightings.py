import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from wabot.alerts import ALERT_COOLDOWN_SECONDS, AdminAlerts
from wabot.list_sightings import WATCH_FILE, ListSightings

KILL = {"id": 555, "system": 30000001, "time": 1_800_000_000}


def killmail(victim=1, attackers=(2, 3)):
    return {
        "victim": {"character_id": victim, "ship_type_id": 100},
        "attackers": [{"character_id": a, "ship_type_id": 200 + a} for a in attackers],
    }


def setup(tmp_path, *, switch=True, channel="88", admin="900"):
    (tmp_path / WATCH_FILE).write_text(
        json.dumps(
            {
                "pilots": {
                    "2": {"name": "Ann", "owner": "Spud", "pack": "spud 1"},
                    "3": {"name": "Bob", "owner": "Spud", "pack": "spud 1"},
                    "7": {"name": "Cid", "owner": "Moxy", "pack": "moxy"},
                }
            }
        ),
        encoding="utf-8",
    )
    client = Mock()
    user = Mock(dm_channel=None, create_dm=AsyncMock(return_value=SimpleNamespace(id=4242)))
    client.get_user.return_value = user
    sender = Mock(post_message=AsyncMock())
    now = [1000.0]
    alerts = AdminAlerts(
        client,
        admin,
        sender,
        list_channel_id=channel,
        list_pochven=switch,
        clock=lambda: now[0],
    )

    async def names(kind, entity):
        return {"system": "Kino", "type": f"Ship{entity}"}[kind]

    return ListSightings(tmp_path, alerts, names), sender, now


async def run(sightings, data, kill=KILL):
    sightings.check(kill, data)
    await sightings.drain()


async def test_listed_attackers_get_one_post_per_pack_in_the_channel_only(tmp_path):
    sightings, sender, _ = setup(tmp_path)
    await run(sightings, killmail())
    assert sender.post_message.await_count == 1
    channel, payload = sender.post_message.call_args.args
    assert channel == "88"  # no direct message to the admin
    text = payload["content"]
    assert "**Spud · spud 1** in **Kino**: 🟢 KILL for them, 2 pilots" in text
    assert "Ann (Ship202), Bob (Ship203)" in text
    assert "https://zkillboard.com/kill/555/" in text and "EVE" in text
    assert payload["allowed_mentions"]["parse"] == []


async def test_listed_victim_is_a_loss(tmp_path):
    sightings, sender, _ = setup(tmp_path)
    await run(sightings, killmail(victim=7, attackers=(9,)))
    assert (
        "**Moxy · moxy** in **Kino**: 🔴 LOSS for them, 1 pilot on it"
        in (sender.post_message.call_args.args[1]["content"])
    )


async def test_same_pack_and_system_at_most_once_per_30_minutes(tmp_path):
    sightings, sender, now = setup(tmp_path)
    await run(sightings, killmail())
    await run(sightings, killmail(attackers=(2,)), {**KILL, "id": 556})
    assert sender.post_message.await_count == 1
    # Another system is its own alert.
    await run(sightings, killmail(), {**KILL, "id": 557, "system": 30000002})
    assert sender.post_message.await_count == 2
    now[0] += ALERT_COOLDOWN_SECONDS
    await run(sightings, killmail(), {**KILL, "id": 558})
    assert sender.post_message.await_count == 3


async def test_off_by_default_and_without_channel(tmp_path):
    for options in ({"switch": False}, {"channel": None}):
        sightings, sender, _ = setup(tmp_path, **options)
        await run(sightings, killmail())
        sender.post_message.assert_not_awaited()


async def test_unlisted_killmail_and_missing_file_post_nothing(tmp_path):
    sightings, sender, _ = setup(tmp_path)
    await run(sightings, killmail(victim=11, attackers=(12,)))
    (tmp_path / WATCH_FILE).unlink()
    await run(sightings, killmail())
    sender.post_message.assert_not_awaited()


async def test_list_is_read_again_after_a_change(tmp_path):
    sightings, _, _ = setup(tmp_path)
    assert 11 not in sightings.pilots()
    (tmp_path / WATCH_FILE).write_text(
        json.dumps({"pilots": {"11": {"name": "New", "owner": "X", "pack": "x pack"}}}),
        encoding="utf-8",
    )
    assert set(sightings.pilots()) == {11}


async def test_failures_never_reach_the_killfeed(tmp_path):
    sightings, sender, _ = setup(tmp_path)
    sender.post_message.side_effect = RuntimeError("discord down")
    await run(sightings, killmail())

    async def broken(kind, entity):
        raise RuntimeError("esi down")

    sightings.names = broken
    await run(sightings, killmail(), {**KILL, "system": 30000003})
    sightings.check(KILL, {"victim": "garbage", "attackers": None})
    await asyncio.sleep(0)


def test_killfeed_hands_only_live_pochven_killmails_over():
    from wabot.pvp import PvpMonitor

    monitor = PvpMonitor.__new__(PvpMonitor)
    monitor.systems = {30000001}
    monitor.clock = lambda: 1_800_000_100
    monitor.sightings = Mock()
    packet = {
        "esi": {
            "killmail_id": 555,
            "solar_system_id": 30000001,
            "killmail_time": "2027-01-15T08:00:00Z",
            "victim": {"character_id": 1, "ship_type_id": 100},
            "attackers": [],
        },
        "zkb": {"totalValue": 1e9},
    }
    monitor._watch_list(packet)
    monitor.sightings.check.assert_called_once()
    monitor.sightings.reset_mock()
    monitor._watch_list({"esi": {**packet["esi"], "solar_system_id": 30000099}})
    monitor._watch_list({"esi": {"broken": True}})
    monitor.sightings.check.assert_not_called()
