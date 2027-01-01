"""Backups, killmail delivery and shutdown of the bot when something fails."""

import asyncio
import json
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import wabot.backup as backup
import wabot.bot as bot_module
import wabot.desktop_support as desktop_support
from tests.test_pvp import NOW, Feed, configure_routes, monitor, packet  # noqa: F401
from wabot.bot import Wabot
from wabot.config import Settings
from wabot.pvp import DELIVERY_KEEP_SECONDS, KILL_MAX_ATTEMPTS, MAX_KILL_AGE_SECONDS
from wabot.pvp_config import PvpSettings
from wabot.repository import Repository
from wabot.transport import PermanentDeliveryError, TransientDeliveryError


class FailingRepository:
    async def backup(self, destination):
        raise OSError("disk")


def _snapshot(directory: Path, when: datetime) -> Path:
    path = directory / f"wabot-{when.strftime('%Y%m%dT%H%M%S%fZ')}-00000000.sqlite3"
    path.write_bytes(b"x")
    return path


async def _run_briefly(manager):
    failures = []
    manager.on_failure = failures.append
    task = asyncio.create_task(manager.run())
    await asyncio.sleep(0.2)
    manager.stop()
    await asyncio.wait_for(task, 2)
    return failures


# The backup worker and odd file names -------------------------------------------------


async def test_backup_worker_survives_snapshot_with_impossible_date(tmp_path):
    bogus = tmp_path / "wabot-20261301T000000000000Z-00000000.sqlite3"  # month 13
    bogus.write_bytes(b"x")
    failures = await _run_briefly(backup.BackupManager(FailingRepository(), tmp_path))
    # The worker went on to make a snapshot (which failed and was reported).
    assert failures == ["OSError"]
    assert bogus.exists()


async def test_backup_worker_survives_unreadable_directory(tmp_path, monkeypatch):
    def denied(directory):
        raise PermissionError("denied")

    monkeypatch.setattr(backup, "_snapshots", denied)
    failures = await _run_briefly(backup.BackupManager(FailingRepository(), tmp_path))
    assert failures == ["OSError"]


def test_snapshot_list_skips_names_with_invalid_dates(tmp_path):
    bogus = tmp_path / "wabot-20261301T000000000000Z-00000000.sqlite3"
    bogus.write_bytes(b"x")
    real = _snapshot(tmp_path, datetime(2026, 11, 1, tzinfo=UTC))
    assert backup._snapshots(tmp_path) == [real]
    assert backup._newest_snapshot_age(tmp_path) > 0
    for day in range(1, 12):
        _snapshot(tmp_path, datetime(2026, 11, 1, tzinfo=UTC) + timedelta(days=day))
        backup._rotate(tmp_path, 7)
    assert bogus.exists()  # never treated as one of ours, so never rotated away


# Snapshots removed by another backup --------------------------------------------------


def test_rotation_tolerates_snapshot_removed_by_concurrent_backup(tmp_path, monkeypatch):
    start = datetime(2026, 11, 1, tzinfo=UTC)
    for day in range(8):
        _snapshot(tmp_path, start + timedelta(days=day))
    original = backup._snapshots

    def racy(directory):
        snapshots = original(directory)
        snapshots[0].unlink()  # a manual `wabot backup` rotated it first
        return snapshots

    monkeypatch.setattr(backup, "_snapshots", racy)
    backup._rotate(tmp_path, 7)
    assert len(original(tmp_path)) == 7


# Killmails during a Discord outage ----------------------------------------------------


async def test_short_discord_outage_does_not_drop_fresh_kill(monitor):  # noqa: F811
    worker, _, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.sender.post_message = AsyncMock(side_effect=TransientDeliveryError("503"))
    worker.feed = Feed([packet(1)])
    for scan in range(KILL_MAX_ATTEMPTS + 2):  # six minutes of Discord 5xx
        clock[0] = NOW + 30 * scan
        await worker.run_once()
        worker.feed = Feed([])
    assert worker.state["kills"]["1"]["attempts"] == 0
    worker.sender.post_message = AsyncMock()
    clock[0] = NOW + 400
    await worker.run_once()
    worker.sender.post_message.assert_awaited_once()
    assert worker.state["killmail_deliveries"]["1:22"]["status"] == "sent"


async def test_discord_reconnect_does_not_count_as_failed_attempt(monitor):  # noqa: F811
    worker, _, _ = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.client.is_ready.return_value = False
    worker.feed = Feed([packet(1)])
    for _ in range(KILL_MAX_ATTEMPTS + 1):
        await worker.run_once()
    assert worker.state["kills"]["1"]["attempts"] == 0
    worker.client.is_ready.return_value = True
    await worker.run_once()
    worker.sender.post_message.assert_awaited_once()


async def test_permanent_failures_still_drop_kill_after_max_attempts(monitor):  # noqa: F811
    worker, _, _ = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.sender.post_message = AsyncMock(side_effect=PermanentDeliveryError("403"))
    worker.feed = Feed([packet(1)])
    for _ in range(KILL_MAX_ATTEMPTS):
        await worker.run_once()
    assert "1" not in worker.state["kills"]
    assert worker.state["killmail_deliveries"]["1:22"]["status"] == "expired"


async def test_transient_failures_are_bounded_by_kill_age(monitor):  # noqa: F811
    worker, _, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.sender.post_message = AsyncMock(side_effect=TransientDeliveryError("503"))
    worker.feed = Feed([packet(1)])
    await worker.run_once()
    clock[0] = NOW + MAX_KILL_AGE_SECONDS
    await worker.run_once()
    assert "1" not in worker.state["kills"]
    assert worker.state["killmail_deliveries"]["1:22"]["status"] == "expired"


# Killmails that are on their way when the bot stops -----------------------------------


async def test_interrupted_post_becomes_unknown_and_is_pruned_not_retried(monitor):  # noqa: F811
    worker, _, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    started = asyncio.Event()

    async def hang(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    worker.sender.post_message = AsyncMock(side_effect=hang)
    worker.feed = Feed([packet(1)])
    task = asyncio.create_task(worker.run())
    await asyncio.wait_for(started.wait(), 2)
    worker.stop()
    task.cancel()  # the POST hung past the shutdown timeout
    await asyncio.gather(task, return_exceptions=True)
    saved = await worker.repository.load_pvp_state()
    assert saved["killmail_deliveries"]["1:22"]["status"] == "sending"

    worker.state = None
    worker._stop.clear()
    worker.sender.post_message = AsyncMock()
    worker.feed = Feed([packet(1)])  # the feed replays the kill after the restart
    await worker.run_once()
    worker.sender.post_message.assert_not_awaited()  # never a duplicate @everyone
    assert worker.state["killmail_deliveries"]["1:22"]["status"] == "delivery_unknown"
    worker.feed = Feed([])
    clock[0] = NOW + 10 * 86400
    await worker.run_once()
    assert "1:22" not in worker.state["killmail_deliveries"]


def _bot(tmp_path):
    repo = Repository(tmp_path / "db")
    settings = Settings(
        "unused",
        ("1",),
        repo.path,
        tmp_path / "backups",
        pvp=PvpSettings(enabled=True, system_channels={"Kino": "2"}),
    )
    client = Wabot(settings, repo)
    client.wait_until_ready = AsyncMock()
    client.backups.run = AsyncMock()
    client.pvp.close = AsyncMock()
    return client


async def test_close_lets_inflight_killmail_post_finish(tmp_path):
    client = _bot(tmp_path)
    started = asyncio.Event()
    finished = []

    async def scan():
        async with client.pvp._lock:
            started.set()
            await asyncio.sleep(0.2)  # the POST completes and "sent" is saved
            finished.append(True)

    client.pvp.run = scan
    async with client:
        await client.setup_hook()
        await asyncio.wait_for(started.wait(), 2)
        await client.close()
    assert finished == [True]


async def test_close_cancels_hung_killmail_post_after_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(bot_module, "PVP_STOP_SECONDS", 0.1)
    client = _bot(tmp_path)
    started = asyncio.Event()
    cancelled = []

    async def scan():
        async with client.pvp._lock:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

    client.pvp.run = scan
    async with client:
        await client.setup_hook()
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(client.close(), 5)
    assert cancelled == [True]


# Alliance kills after an outage -------------------------------------------------------


def _alliance_kill(kill_id, when):
    return {
        "id": kill_id,
        "system": 30002702,
        "time": when,
        "side": "loss",
        "victim": {
            "character_id": 1,
            "corporation_id": 2,
            "alliance_id": 21,
            "ship_type_id": 638,
        },
        "final_blow": {},
        "attackers": 3,
        "ours": 0,
        "value": 5e9,
        "solo": False,
        "npc": False,
    }


async def _alliance_worker(worker):
    await configure_routes(worker, {"Kino": "22"})
    worker.routes = {}
    config = replace(worker.servers[0][1], alliance_ids=["21"], alliance_channel="33")
    worker.servers = [("1", config)]
    worker.alliance_servers = [("1", config)]


async def test_stale_pending_alliance_kill_expires_after_downtime(monitor):  # noqa: F811
    worker, _, clock = monitor
    await _alliance_worker(worker)
    await worker.repository.save_pvp_state(
        {
            "sequence": 100,
            "alliance_kills": {
                "a:7:33": {"guild": "1", "kill": _alliance_kill(7, NOW - 60), "attempts": 0},
                "a:8:33": {
                    "guild": "1",
                    "kill": _alliance_kill(8, NOW + 2 * 86400 - 60),
                    "attempts": 0,
                },
            },
        }
    )
    clock[0] = NOW + 2 * 86400  # the bot was off for two days
    worker.feed = Feed([])
    await worker.run_once()
    calls = worker.sender.post_message.await_args_list
    assert [call.args[0] for call in calls] == ["33"]  # only the fresh kill 8
    assert "/kill/8/" in calls[0].args[1]["embeds"][0]["url"]
    marker = worker.state["killmail_deliveries"]["a:7:33"]
    assert marker["status"] == "expired" and marker["at"] == clock[0]
    assert worker.state["alliance_kills"] == {}


async def test_transient_alliance_failures_do_not_use_up_attempts(monitor):  # noqa: F811
    worker, _, _ = monitor
    await _alliance_worker(worker)
    await worker.repository.save_pvp_state(
        {
            "sequence": 100,
            "alliance_kills": {
                "a:7:33": {"guild": "1", "kill": _alliance_kill(7, NOW - 60), "attempts": 0}
            },
        }
    )
    worker.sender.post_message = AsyncMock(side_effect=TransientDeliveryError("503"))
    worker.feed = Feed([])
    for _ in range(6):
        await worker.run_once()
    assert worker.state["alliance_kills"]["a:7:33"]["attempts"] == 0


# Delivery markers and the clock -------------------------------------------------------


async def test_kill_stamped_ahead_of_local_clock_is_not_pinged_twice(monitor):  # noqa: F811
    worker, _, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    ahead = packet(1, age=-20 * 3600)  # EVE time 20 h ahead of a wrong local clock
    worker.feed = Feed([ahead])
    await worker.run_once()
    worker.sender.post_message.assert_awaited_once()
    marker = worker.state["killmail_deliveries"]["1:22"]
    assert marker["kill_time"] == NOW + 20 * 3600
    # Past the old pruning point, the feed still accepts and replays the same kill.
    clock[0] = NOW + DELIVERY_KEEP_SECONDS + 3600
    worker.feed = Feed([ahead])
    await worker.run_once()
    worker.sender.post_message.assert_awaited_once()
    assert "1:22" in worker.state["killmail_deliveries"]
    clock[0] = NOW + 20 * 3600 + DELIVERY_KEEP_SECONDS + 1
    worker.feed = Feed([])
    await worker.run_once()
    assert "1:22" not in worker.state["killmail_deliveries"]


async def test_old_markers_without_kill_time_are_still_pruned(monitor):  # noqa: F811
    worker, _, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    await worker.repository.save_pvp_state(
        {
            "sequence": 100,
            "killmail_deliveries": {"9:22": {"channel_id": "22", "status": "sent", "at": NOW}},
        }
    )
    worker.feed = Feed([])
    clock[0] = NOW + DELIVERY_KEEP_SECONDS + 1
    await worker.run_once()
    assert "9:22" not in worker.state["killmail_deliveries"]


# The bot token in old import copies ---------------------------------------------------

TOKEN = "example-token-for-offline-tests.abcdef.abcdefghijklmnopqrstuvwxyz"


def _fake_protect(data, *, decrypt=False):
    return data[len(b"dpapi:") :] if decrypt else b"dpapi:" + data


def _old_import_copy(directory: Path, stamp: int, *, token=True) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"before-import-{stamp}.wabot.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config.json", b'{"guild_ids": ["1"]}\n')
        archive.writestr("manifest.json", b'{"format": 1}\n')
        if token:
            archive.writestr("credentials.json", json.dumps({"discord_token": TOKEN}))
        archive.writestr("bot.sqlite3", b"database bytes" * 1000)
    return path


def _contents(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_rotation_moves_plain_token_out_of_old_import_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop_support, "protect_secret", _fake_protect)
    old = _old_import_copy(tmp_path, 1)
    before = _contents(old)
    clean = _old_import_copy(tmp_path, 2, token=False)
    desktop_support._rotate_import_backups(tmp_path)
    after = _contents(old)
    assert "credentials.json" not in after
    assert TOKEN.encode() not in old.read_bytes()
    assert after == {k: v for k, v in before.items() if k != "credentials.json"}
    token_file = tmp_path / "before-import-1.token.dpapi"
    assert _fake_protect(token_file.read_bytes(), decrypt=True).decode() == TOKEN
    assert not (tmp_path / "before-import-2.token.dpapi").exists()
    assert "config.json" in _contents(clean)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "before-import-1.token.dpapi",
        "before-import-1.wabot.zip",
        "before-import-2.wabot.zip",
    ]


def test_scrub_keeps_existing_token_file_and_survives_broken_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop_support, "protect_secret", _fake_protect)
    _old_import_copy(tmp_path, 1)
    existing = tmp_path / "before-import-1.token.dpapi"
    existing.write_bytes(b"dpapi:newer-token")
    broken = tmp_path / "before-import-2.wabot.zip"
    broken.write_bytes(b"not a zip")
    desktop_support._rotate_import_backups(tmp_path)  # no exception
    assert existing.read_bytes() == b"dpapi:newer-token"
    assert "credentials.json" not in _contents(tmp_path / "before-import-1.wabot.zip")
    assert broken.read_bytes() == b"not a zip"


def test_scrub_leaves_copy_untouched_when_token_cannot_be_protected(tmp_path, monkeypatch):
    def unavailable(data, *, decrypt=False):
        raise OSError("Saving the launcher token requires Windows.")

    monkeypatch.setattr(desktop_support, "protect_secret", unavailable)
    old = _old_import_copy(tmp_path, 1)
    before = old.read_bytes()
    desktop_support._rotate_import_backups(tmp_path)
    assert old.read_bytes() == before


def test_rotation_still_removes_copies_beyond_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop_support, "protect_secret", _fake_protect)
    for stamp in range(1, 5):
        _old_import_copy(tmp_path, stamp)
    desktop_support._rotate_import_backups(tmp_path)
    zips = sorted(p.name for p in tmp_path.glob("*.wabot.zip"))
    assert zips == [f"before-import-{stamp}.wabot.zip" for stamp in range(2, 5)]
