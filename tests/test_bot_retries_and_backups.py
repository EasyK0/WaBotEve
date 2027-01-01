"""PvP retries, delivery markers, shutdown, backups, caches."""

import asyncio
import json
import os
import sqlite3
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import wabot.pvp as pvp_module
from tests.test_pvp import (
    NOW,
    Feed,
    configure_routes,
    monitor,  # noqa: F401  (fixture)
    packet,
)
from wabot.backup import BACKUP_INTERVAL_SECONDS, BackupManager
from wabot.bot import Wabot
from wabot.market_esi import MAX_CACHE_ENTRIES, ESIClient
from wabot.panel_link import ROSTER_FORUM_FILE, write_json
from wabot.pvp import KILL_MAX_ATTEMPTS, MAX_KILL_AGE_SECONDS
from wabot.repository import Repository
from wabot.roster_watch import WATCH_FILE, RosterWatch

# Killmails that could not be posted ---------------------------------------------------


async def test_kills_held_back_by_permissions_are_not_sent_hours_later(monitor):  # noqa: F811
    worker, channel, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.servers = [("1", replace(worker.servers[0][1], ping="everyone"))]
    worker.routes = {}
    channel.permissions_for.return_value.embed_links = False
    worker.feed = Feed([packet(i) for i in range(1, 51)])
    await worker.run_once()
    worker.sender.post_message.assert_not_awaited()
    assert len(worker.state["kills"]) == 50
    # The admin fixes the permission two days later: no flood of old @everyone pings.
    clock[0] = NOW + 2 * 86400
    channel.permissions_for.return_value.embed_links = True
    worker.feed = Feed([])
    await worker.run_once()
    worker.sender.post_message.assert_not_awaited()
    assert worker.state["kills"] == {}
    assert worker.state["killmail_deliveries"]["1:22"]["status"] == "expired"


async def test_kill_is_dropped_after_repeated_failures(monitor):  # noqa: F811
    worker, channel, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.routes = {}
    channel.permissions_for.return_value.embed_links = False
    worker.feed = Feed([packet(1)])
    for _ in range(KILL_MAX_ATTEMPTS):
        await worker.run_once()
        worker.feed = Feed([])
    assert worker.state["kills"] == {}
    channel.permissions_for.return_value.embed_links = True
    await worker.run_once()
    worker.sender.post_message.assert_not_awaited()


async def test_kill_still_fresh_is_retried_and_sent(monitor):  # noqa: F811
    worker, channel, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.routes = {}
    channel.permissions_for.return_value.embed_links = False
    worker.feed = Feed([packet(1)])
    await worker.run_once()
    assert worker.state["kills"]["1"]["attempts"] == 1
    channel.permissions_for.return_value.embed_links = True
    worker.feed = Feed([])
    clock[0] = NOW + 60
    await worker.run_once()
    worker.sender.post_message.assert_awaited_once()
    assert worker.state["kills"] == {}


# Delivery markers and the saved state -------------------------------------------------


async def test_old_delivery_markers_are_pruned(monitor):  # noqa: F811
    worker, _, clock = monitor
    await configure_routes(worker, {"Kino": "22"})
    worker.feed = Feed([packet(i) for i in range(1, 21)])
    await worker.run_once()
    delivered = worker.state["killmail_deliveries"]
    assert len(delivered) == 20 and all("at" in entry for entry in delivered.values())
    # A marker from an older version (no time) and one still being sent.
    delivered["999:22"] = {"channel_id": "22", "status": "sent"}
    delivered["998:22"] = {"channel_id": "22", "status": "sending", "at": NOW}
    clock[0] = NOW + 30 * 86400
    worker.feed = Feed([])
    await worker.run_once()
    # The old marker got a time first; the uncertain one is never forgotten.
    assert set(worker.state["killmail_deliveries"]) == {"999:22", "998:22"}
    clock[0] += 2 * MAX_KILL_AGE_SECONDS + 1
    await worker.run_once()
    assert set(worker.state["killmail_deliveries"]) == {"998:22"}


async def test_pvp_state_is_serialized_on_the_event_loop(tmp_path, monkeypatch):
    # json.dumps holds the GIL, so a worker thread would gain nothing.
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    calls = []
    original = asyncio.to_thread

    async def to_thread(function, *args, **kwargs):
        calls.append(function)
        return await original(function, *args, **kwargs)

    monkeypatch.setattr("wabot.repository.asyncio.to_thread", to_thread)
    try:
        await repo.save_pvp_state({"kills": {"1": {"id": 1}}})
        assert json.dumps not in calls
        assert await repo.load_pvp_state() == {"kills": {"1": {"id": 1}}}
    finally:
        await repo.close()


# The 7.62 list check at shutdown ------------------------------------------------------


class SlowApi:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def ids(self, names):
        await asyncio.sleep(3600)
        return {}

    async def affiliation(self, ids):
        await asyncio.sleep(3600)
        return {}


async def test_roster_watch_stops_during_a_long_check(tmp_path):
    write_json(
        tmp_path / ROSTER_FORUM_FILE,
        {"threads": [{"title": "x", "text": "Pack A (Owner)\nSome Pilot"}]},
    )
    watch = RosterWatch(tmp_path, api_factory=SlowApi, clock=lambda: 2_000_000_000 + 10 * 3600)
    task = asyncio.create_task(watch.run())
    await asyncio.sleep(0.2)
    assert json.loads((tmp_path / WATCH_FILE).read_text())["running_since"]
    watch.stop()
    done, _ = await asyncio.wait({task}, timeout=2)
    assert done and task.exception() is None
    state = json.loads((tmp_path / WATCH_FILE).read_text())
    assert state["running_since"] is None and not state.get("error")


# Snapshots of the database ------------------------------------------------------------


@pytest.fixture
async def repo(tmp_path):
    repo = Repository(tmp_path / "live.sqlite3")
    await repo.initialize()
    yield repo
    await repo.close()


def snapshot_name(when):
    return f"wabot-{when:%Y%m%dT%H%M%S%f}Z-0123abcd.sqlite3"


async def test_restart_skips_snapshot_when_a_recent_one_exists(repo, tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    recent = backups / snapshot_name(datetime.now(UTC) - timedelta(hours=2))
    recent.write_bytes(b"x")
    manager = BackupManager(repo, backups)
    task = asyncio.create_task(manager.run())
    await asyncio.sleep(0.3)
    manager.stop()
    await task
    assert [p.name for p in backups.iterdir()] == [recent.name]


async def test_startup_snapshot_when_the_newest_is_a_day_old(repo, tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    old = datetime.now(UTC) - timedelta(seconds=BACKUP_INTERVAL_SECONDS + 60)
    (backups / snapshot_name(old)).write_bytes(b"x")
    manager = BackupManager(repo, backups)
    task = asyncio.create_task(manager.run())
    for _ in range(50):
        await asyncio.sleep(0.05)
        if len(list(backups.iterdir())) == 2:
            break
    manager.stop()
    await task
    assert len(list(backups.iterdir())) == 2


async def test_many_snapshots_in_one_day_keep_the_older_days(repo, tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    days = [backups / snapshot_name(datetime.now(UTC) - timedelta(days=d)) for d in range(1, 7)]
    for path in days:
        path.write_bytes(b"x")
    manager = BackupManager(repo, backups)
    made = [await manager.create_backup() for _ in range(8)]
    assert all(path.exists() for path in days)
    assert all(path.exists() for path in made[-7:])
    assert not made[0].exists()


async def test_snapshot_leaves_no_wal_files_and_uses_a_rollback_journal(repo, tmp_path):
    manager = BackupManager(repo, tmp_path / "backups")
    path = await manager.create_backup()
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [path.name]
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"


# Caches with a limit ------------------------------------------------------------------


def test_esi_cache_is_bounded():
    client = ESIClient()
    for number in range(MAX_CACHE_ENTRIES + 10):
        client._remember(("/path", (("n", str(number)),)), object())
    assert len(client._cache) == MAX_CACHE_ENTRIES
    assert ("/path", (("n", "0"),)) not in client._cache


async def test_pvp_name_cache_is_bounded(monitor, monkeypatch):  # noqa: F811
    worker, _, _ = monitor
    monkeypatch.setattr(pvp_module, "MAX_NAMES", 3)

    async def name(kind, entity):
        return f"name {entity}"

    worker.esi.name = name
    for entity in range(1, 6):
        assert await worker._name("character", entity) == f"name {entity}"
    assert list(worker._names) == [("character", 3), ("character", 4), ("character", 5)]


# Copies made before an import ---------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="DPAPI requires Windows")
def test_before_import_copy_has_no_plain_token_and_only_a_few_are_kept(tmp_path):
    from test_desktop import TOKEN

    from wabot.desktop_support import KEEP_IMPORT_BACKUPS, DesktopProfile, json_bytes

    source = tmp_path / "source"
    source.mkdir()
    (source / "config.json").write_bytes(json_bytes({"guild_ids": ["123"]}))
    (source / "credentials.json").write_text(json.dumps({"discord_token": TOKEN}))
    profile = DesktopProfile(tmp_path / "installed")
    profile.bootstrap(source)
    for _ in range(KEEP_IMPORT_BACKUPS + 2):
        profile.import_folder(source)
    backups = profile.directory / "backups"
    copies = sorted(backups.glob("before-import-*.wabot.zip"))
    assert len(copies) == KEEP_IMPORT_BACKUPS
    assert len(list(backups.glob("before-import-*.token.dpapi"))) == KEEP_IMPORT_BACKUPS
    for copy in copies:
        with zipfile.ZipFile(copy) as archive:
            assert "credentials.json" not in archive.namelist()
            assert TOKEN not in b"".join(archive.read(n) for n in archive.namelist()).decode(
                "utf-8", "replace"
            )
        assert (
            TOKEN.encode()
            not in copy.with_name(
                copy.name.removesuffix(".wabot.zip") + ".token.dpapi"
            ).read_bytes()
        )
    assert profile.token() == TOKEN


# Shutdown of a worker -----------------------------------------------------------------


async def test_failed_worker_shutdown_task_is_kept_referenced():
    finished = asyncio.Event()

    async def close_after_failure(name, error):
        await finished.wait()

    bot = SimpleNamespace(
        _closing=False,
        background_failed=False,
        _failure_tasks=set(),
        _close_after_failure=close_after_failure,
    )

    async def worker():
        raise RuntimeError("boom")

    task = asyncio.create_task(worker(), name="market-reports")
    await asyncio.gather(task, return_exceptions=True)
    Wabot.worker_finished(bot, task)
    assert len(bot._failure_tasks) == 1
    finished.set()
    await asyncio.gather(*bot._failure_tasks)
    await asyncio.sleep(0)
    assert bot._failure_tasks == set()
