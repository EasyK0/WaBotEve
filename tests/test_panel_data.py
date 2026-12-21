import json
from datetime import UTC, datetime

import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel_data
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import set_user
from wabot.repository import Repository

GUILD = "111111111111111111"
HEADERS = {"X-Wabot-Panel": "1"}
# Wednesday 2026-11-11 12:00 UTC.
NOW = int(datetime(2026, 11, 11, 12, 0, tzinfo=UTC).timestamp())


async def timer(repo, number, system, pilot, payout, author_id=None):
    timer, _ = await repo.record_timer(
        interaction_id=f"i{number}",
        guild_id=GUILD,
        channel_id="5",
        author_id=author_id or f"id-{pilot}",
        author_name=pilot,
        system=system,
        payout_at=payout,
        due_at=payout + 1380,
        created_at=payout,
    )
    return timer


async def board_run(repo, number, system, finder, runner, found, claimed, payout):
    site, _ = await repo.report_board_site(
        guild_id=GUILD,
        channel_id="6",
        system=system,
        finder_id=f"id-{finder}",
        finder_name=finder,
        now=found,
        cooldown=0,
    )
    await repo.claim_board_site(site.id, f"id-{runner}", runner, claimed)
    await repo.complete_board_site(
        site_id=site.id,
        user_id=f"id-{runner}",
        interaction_id=f"done{number}",
        timer_channel_id="5",
        payout_at=payout,
        due_at=payout + 1380,
        created_at=payout,
        late=False,
    )


@pytest.fixture
async def database(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    # Kino: Kowal ran it (found 10:00, claimed 10:05, payout 10:25), respawn 10:48.
    await board_run(repo, 1, "kino", "Ranger", "Kowal", NOW - 7200, NOW - 6900, NOW - 5700)
    # Niarja: a finished site whose respawn is still ahead.
    await timer(repo, 2, "niarja", "Mira", NOW - 600)
    # Archee: last week, plus a site being run right now.
    await timer(repo, 3, "archee", "Mira", NOW - 8 * 86400)
    site, _ = await repo.report_board_site(
        guild_id=GUILD,
        channel_id="6",
        system="archee",
        finder_id="id-Varek",
        finder_name="Varek",
        now=NOW - 300,
        cooldown=0,
    )
    await repo.claim_board_site(site.id, "id-Kowal", "Kowal", NOW - 240)
    await repo.save_pvp_state(
        {
            "recent": [
                {
                    "id": 9,
                    "system": "Kino",
                    "time": NOW - 60,
                    "value": 5e8,
                    "attackers": 3,
                    "victim": {},
                }
            ]
        }
    )
    await repo.close()
    return tmp_path / "bot.sqlite3"


def test_overview_shows_what_the_board_shows(database):
    db = panel_data.connect(database)
    data = panel_data.overview(db, GUILD, NOW)["systems"]
    assert data["kino"]["site"] is None
    assert data["kino"]["last"] == {
        "pilot": "Kowal",
        "payout_at": NOW - 5700,
        "respawn_at": NOW - 5700 + 1380,
    }
    assert data["niarja"]["last"]["respawn_at"] > NOW
    assert data["niarja"]["today"] == 1
    archee = data["archee"]
    assert archee["site"]["status"] == "claimed" and archee["site"]["runner"] == "Kowal"
    assert archee["today"] == 0


def test_the_open_site_is_found_through_the_status_index(database):
    """Not by reading every site a system ever had: that was most of each overview's time
    with a year of sites (load test 2026-12-18)."""
    db = panel_data.connect(database)
    plans = []
    real = db.execute

    class Spy:
        def execute(self, sql, params=()):
            if "FROM board_sites" in sql:
                plans.append(" ".join(row[3] for row in real("EXPLAIN QUERY PLAN " + sql, params)))
            return real(sql, params)

    panel_data.overview(Spy(), GUILD, NOW)
    assert len(plans) == 3
    assert all("idx_board_sites_status" in plan for plan in plans), plans


def test_read_only_connection_cannot_write(database):
    db = panel_data.connect(database)
    with pytest.raises(Exception, match="readonly"):
        db.execute("DELETE FROM timers")


def test_ranking_by_period(database):
    db = panel_data.connect(database)
    week = panel_data.ranking(db, GUILD, "week", NOW)
    assert [(row["pilot"], row["total"], row["place"]) for row in week] == [
        ("Kowal", 1, 1),
        ("Mira", 1, 1),
    ]
    everything = panel_data.ranking(db, GUILD, "all", NOW)
    assert everything[0]["pilot"] == "Mira" and everything[0]["archee"] == 1
    assert everything[0]["total"] == 2 and everything[1]["place"] == 2
    with pytest.raises(ValueError):
        panel_data.ranking(db, GUILD, "year", NOW)


def test_period_starts_follow_eve_time():
    assert panel_data.period_start("day", NOW) == NOW - 12 * 3600
    assert panel_data.period_start("week", NOW) == NOW - 2 * 86400 - 12 * 3600
    month = datetime(2026, 11, 1, tzinfo=UTC).timestamp()
    assert panel_data.period_start("month", NOW) == month
    assert panel_data.period_start("all", NOW) is None


def test_history_and_killfeed(database):
    db = panel_data.connect(database)
    history = panel_data.history(db, GUILD)
    assert [row["system"] for row in history] == ["niarja", "kino", "archee"]
    assert panel_data.killfeed(db)[0]["system"] == "Kino"


def test_history_takes_a_limit_and_carries_the_fixed_payout(database):
    db = panel_data.connect(database)
    assert len(panel_data.history(db, GUILD, 2)) == 2
    rows = panel_data.history(db, GUILD, payout={"isk_per_site": 7, "lp_per_site": 3})
    assert rows[0]["isk"] == 7 and rows[0]["lp"] == 3
    assert "isk" not in panel_data.history(db, GUILD)[0]


def test_intel_run_times_per_day_and_isk(database):
    db = panel_data.connect(database)
    data = panel_data.intel(db, GUILD, "7d", NOW, {"kino": 100_000_000, "niarja": 50_000_000})
    kino = data["systems"]["kino"]
    assert kino["avg_run"] == 1200  # claimed 10:05, payout 10:25
    assert kino["avg_wait"] == 300
    assert kino["done"] == 1 and kino["isk_total"] == 100_000_000
    assert data["systems"]["all"]["done"] == 2  # the Archee site last week is outside
    assert data["systems"]["all"]["reported"] == 2
    assert data["systems"]["all"]["done_per_day"] == pytest.approx(2 / 7)
    assert data["systems"]["all"]["isk_per_day"] == pytest.approx(150_000_000 / 7)
    assert sum(data["hours"]) == 2 and len(data["daily"]) == 8  # with the part day
    kowal = next(row for row in data["pilots"] if row["pilot"] == "Kowal")
    assert kowal["avg_run"] == 1200 and kowal["isk"] == 100_000_000
    ranger = next(row for row in data["pilots"] if row["pilot"] == "Ranger")
    assert ranger["reported"] == 1 and ranger["done"] == 0
    with pytest.raises(ValueError):
        panel_data.intel(db, GUILD, "1y", NOW, {})


def test_intel_goes_back_month_by_month(database):
    from datetime import UTC, datetime, timedelta

    db = panel_data.connect(database)
    today = datetime.fromtimestamp(NOW, UTC)
    this_month = panel_data.intel(db, GUILD, today.strftime("%Y-%m"), NOW, {})
    everything = panel_data.intel(db, GUILD, "all", NOW, {})["systems"]["all"]["done"]
    last = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    before = panel_data.intel(db, GUILD, last, NOW, {})
    # Every finished site is in exactly one of the two months the test data spans.
    done = [m["systems"]["all"]["done"] for m in (this_month, before)]
    assert sum(done) == everything and this_month["period"] == today.strftime("%Y-%m")
    assert len(this_month["daily"]) == today.day  # the days of the month so far
    assert all(d["day"].startswith(last) for d in before["daily"]) and len(before["daily"]) >= 28
    assert sum(d["done"] for d in before["daily"]) == done[1]
    ahead = panel_data.intel(db, GUILD, "2099-01", NOW, {})
    assert ahead["systems"]["all"]["done"] == 0 and ahead["daily"] == []
    # The month browser stops at the first month with a record (tester report 2.9.3).
    assert ahead["first"] == this_month["first"] in (last, today.strftime("%Y-%m"))
    with pytest.raises(ValueError):
        panel_data.intel(db, GUILD, "2026-13", NOW, {})


@pytest.fixture
async def viewer(database, tmp_path):
    config = {
        "guild_ids": [GUILD],
        "servers": [{"id": GUILD, "name": "Main", "features": {"timers": True}}],
    }
    (tmp_path / "config.json").write_bytes(json_bytes(config))
    set_user(store_at(tmp_path / "auth.json"), "admin", "admin password 1", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "pilot", "pilot password 1")
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "panel" / "request",
        database_path=database,
        market_path=tmp_path / "market.json",
        options_path=tmp_path / "options.json",
        clock=lambda: NOW,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.panel = panel
    body = {"username": "pilot", "password": "pilot password 1"}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
    yield client
    await client.close()


async def test_a_viewer_sees_live_data_but_changes_nothing(viewer, tmp_path):
    guilds = await (await viewer.get("/api/guilds")).json()
    assert guilds["servers"] == [{"id": GUILD, "name": "Main"}]
    overview = await (await viewer.get("/api/overview")).json()
    assert overview["guild"] == GUILD and overview["data"]["systems"]["archee"]["site"]
    ranking = await viewer.get(f"/api/ranking?guild={GUILD}&period=all")
    assert (await ranking.json())["data"][0]["pilot"] == "Mira"
    assert (await viewer.get("/api/ranking?period=x")).status == 400
    assert (await viewer.get("/api/overview?guild=999")).status == 404
    assert (await (await viewer.get("/api/kills")).json())["kills"][0]["id"] == 9
    assert (await (await viewer.get("/api/market")).json())["market"] is None
    intel = await (await viewer.get("/api/intel?period=7d")).json()
    assert intel["data"]["systems"]["kino"]["avg_run"] == 1200
    for method, path in (
        ("GET", "/api/settings"),
        ("GET", "/api/logs"),
        ("POST", "/api/control"),
        ("PUT", f"/api/servers/{GUILD}"),
        ("PUT", "/api/admin"),
        ("PUT", "/api/isk"),
        ("GET", "/api/users"),
    ):
        response = await viewer.request(method, path, json={"action": "stop"}, headers=HEADERS)
        assert response.status == 403, path
    assert not (tmp_path / "panel" / "request").exists()


async def test_viewers_asking_at_once_share_one_ranking_read(viewer, monkeypatch):
    """600 pages opened at once each read the ranking while the first read still ran (load
    test 2026-12-18): now the ones who ask meanwhile wait for the same answer."""
    import asyncio
    import time

    reads = []
    real = panel_data.ranking

    def slow(*args):
        reads.append(args[2])
        time.sleep(0.2)
        return real(*args)

    monkeypatch.setattr(panel_data, "ranking", slow)
    paths = [f"/api/ranking?guild={GUILD}&period=week"] * 5 + [
        f"/api/ranking?guild={GUILD}&period=day"
    ]
    answers = await asyncio.gather(*(viewer.get(path) for path in paths))
    assert [answer.status for answer in answers] == [200] * 6
    bodies = [await answer.json() for answer in answers]
    assert all(body == bodies[0] for body in bodies[:5])
    assert sorted(reads) == ["day", "week"]  # one read per answer, not one per viewer
    assert (await viewer.get(paths[0])).status == 200
    assert len(reads) == 2  # shared for 5 s
    assert viewer.panel._shared_running == {}


async def test_history_shows_more_on_request_with_the_payout(viewer):
    """History's Show more asks for 30 more rows; each row says what the site paid."""
    rows = (await (await viewer.get(f"/api/history?guild={GUILD}&limit=2")).json())["data"]
    assert len(rows) == 2
    assert rows[0]["isk"] == 1_608_750_000 and rows[0]["lp"] == 128_704
    for bad in ("0", "601", "x"):
        assert (await viewer.get(f"/api/history?limit={bad}")).status == 400


async def test_payout_per_site_is_fixed(viewer):
    """One site pays the same everywhere and nobody can change it (Dawid, 2026-12-18)."""
    viewer.panel.store.save_document(
        "options", {"isk_per_site": {"kino": 5}, "lp_per_site": {"kino": 1}}
    )  # saved by an older version: ignored
    body = {"username": "admin", "password": "admin password 1"}
    await viewer.post("/api/login", json=body, headers=HEADERS)
    put = await viewer.put("/api/isk", json={"isk": {"kino": "1"}}, headers=HEADERS)
    assert put.status == 405
    payout = await (await viewer.get("/api/isk")).json()
    assert payout["isk_per_site"] == dict.fromkeys(panel_data.SYSTEMS, 1_608_750_000)
    assert payout["lp_per_site"] == dict.fromkeys(panel_data.SYSTEMS, 128_704)
    intel = (await (await viewer.get("/api/intel?period=7d")).json())["data"]
    assert intel["systems"]["kino"]["lp_total"] == 128_704
    assert intel["systems"]["all"]["lp_per_day"] == pytest.approx(2 * 128_704 / 7)
    kowal = next(row for row in intel["pilots"] if row["pilot"] == "Kowal")
    assert kowal["lp"] == 128_704 and kowal["isk"] == 1_608_750_000


def test_market_snapshot_for_the_panel():
    from decimal import Decimal

    from wabot.market_config import MarketItem, MarketSettings
    from wabot.market_report import ItemSnapshot

    settings = MarketSettings.from_config(None, environ={})
    item = settings.enabled_items[0] if settings.enabled_items else MarketItem(34, "Tritanium")
    now = datetime(2026, 11, 11, 12, tzinfo=UTC)
    orders = [
        {
            "location_id": settings.jita_location_id,
            "price": 10.5,
            "volume_remain": 100,
            "is_buy_order": True,
        },
        {
            "location_id": settings.jita_location_id,
            "price": 12,
            "volume_remain": 50,
            "is_buy_order": False,
        },
    ]
    data = panel_data.market_snapshot(
        settings,
        [ItemSnapshot(item, orders, now, "Live"), ItemSnapshot(item, [], None, "Error")],
        {settings.jita_location_id: "Jita IV - Moon 4"},
        now,
    )
    first, broken = data["items"]
    assert first["best_buy"] == 10.5 and first["best_sell"] == 12
    assert first["locations"][0]["name"] == "Jita IV - Moon 4"
    assert broken["state"] == "Error" and "best_buy" not in broken
    json.dumps(data)
    assert Decimal(str(first["spread_percent"])) > 0


async def test_reset_statistics_keeps_waiting_reminders_and_open_sites(database):
    repo = Repository(database)
    await repo.initialize()
    try:
        # Niarja's reminder (payout 10 minutes ago) is still waiting to be sent.
        counts = await repo.reset_statistics(NOW)
        assert counts == {"board_sites": 1, "timers": 2, "corrections": 0}
        stats = await repo.stats(GUILD)
        assert stats["total"] == 1 and stats["niarja"] == 1
        assert [site.system for site in await repo.active_board_sites(GUILD)] == ["archee"]
    finally:
        await repo.close()


async def test_payout_defaults_to_the_measured_site(viewer):
    intel = (await (await viewer.get("/api/intel?period=7d")).json())["data"]
    assert intel["systems"]["kino"]["isk_per_site"] == 1_608_750_000
    assert intel["systems"]["niarja"]["lp_per_site"] == 128_704
    assert intel["systems"]["all"]["isk_total"] == 2 * 1_608_750_000


def test_kino_niarja_and_archee_share_one_site(database):
    db = panel_data.connect(database)
    site = panel_data.overview(db, GUILD, NOW)["site"]
    # The site is being run in Archee; the respawn of the last one came from Niarja.
    assert site["active"]["system"] == "archee" and site["active"]["status"] == "claimed"
    assert site["last"]["system"] == "niarja" and site["last"]["respawn_at"] == NOW - 600 + 1380
    assert site["today"] == 2


async def test_periods_count_by_payout_and_corrections_only_all_time(tmp_path):
    """Audit 2 (M13, B2): a Done clicked the next morning counts on the payout's day in
    Ranking too; a correction changes only the all-time total."""
    import sqlite3

    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    # Paid yesterday 22:00, recorded today 07:59.
    payout = NOW - 14 * 3600
    await repo.record_timer(
        interaction_id="late",
        guild_id=GUILD,
        channel_id="5",
        author_id="id-Late",
        author_name="Late",
        system="kino",
        payout_at=payout,
        due_at=payout + 1380,
        created_at=NOW - 4 * 3600,
    )
    await repo.close()
    raw = sqlite3.connect(tmp_path / "bot.sqlite3")
    raw.execute(
        "INSERT INTO statistics_adjustments (guild_id, author_id, author_name, system, "
        "before_count, after_count, delta, created_at) VALUES (?, ?, ?, ?, 0, 50, 50, ?)",
        (GUILD, "id-Vet", "Veteran", "kino", NOW - 60),
    )
    raw.execute("UPDATE pvp_state SET payload = ? WHERE id = 1", ('{"recent": null}',))
    raw.commit()
    raw.close()
    db = panel_data.connect(tmp_path / "bot.sqlite3")
    assert panel_data.ranking(db, GUILD, "day", NOW) == []
    week = panel_data.ranking(db, GUILD, "week", NOW)
    assert [row["pilot"] for row in week] == ["Late"]
    everything = panel_data.ranking(db, GUILD, "all", NOW)
    assert [row["pilot"] for row in everything] == ["Veteran", "Late"]
    assert panel_data.killfeed(db) == []


async def test_web_pilots_can_be_corrected(tmp_path):
    """Audit B10: "web:<login>" pilots (site buttons without Discord) too."""
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    await repo.set_statistic(
        guild_id=GUILD,
        author_id="web:kowal",
        author_name="Kowal",
        system="kino",
        count=3,
        expected_count=0,
    )
    with pytest.raises(ValueError):
        await repo.set_statistic(
            guild_id=GUILD,
            author_id="web:../x",
            author_name="X",
            system="kino",
            count=1,
            expected_count=0,
        )
    await repo.close()


async def test_the_weeks_top_pilots_wear_a_crab_in_the_chat(viewer, database):
    assert panel_data.top_crabs(panel_data.connect(database), GUILD, NOW) == {
        "id-Kowal": 1,
        "id-Mira": 1,
    }
    viewer.panel._add_chat("discord:id-Mira", "hi", shown="Mira", extra={"discord": True})
    assert (await viewer.post("/api/chat", json={"text": "o7"}, headers=HEADERS)).status == 200
    messages = (await (await viewer.get("/api/chat")).json())["messages"]
    assert [m["crab"] for m in messages] == [1, None]
    viewer.panel._add_chat("discord:id-Mira", "hi", room="map", shown="Mira")
    messages = (await (await viewer.get("/api/map-chat")).json())["messages"]
    assert [m["crab"] for m in messages] == [None]  # only the Live chat shows it
