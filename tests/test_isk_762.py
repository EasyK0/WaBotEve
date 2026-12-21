"""7.62 ISK killed and lost per EVE day, week and month (2.1.0)."""

from datetime import UTC, datetime

from tests.test_alliance import OURS, killmail, monitor  # noqa: F401 (pytest fixture)
from tests.test_pvp import NOW, VALE, Feed
from wabot import panel_data
from wabot.panel_data import isk_add, isk_record, isk_summary, isk_week_start

OTHER = 99000002
DAY = 86400


def record(packet, alliances=frozenset({OURS}), pochven=frozenset({VALE})):
    return isk_record(packet["esi"], packet["zkb"], set(alliances), set(pochven))


def test_record_sides_value_and_place():
    kill = record(killmail(1, system=VALE, value=7e8))
    assert kill == {"id": 1, "time": int(NOW - 60), "side": "kill", "value": 7e8, "pochven": True}
    loss = record(killmail(2, victim_alliance=OURS, attackers=(OURS, 5)))
    assert loss["side"] == "loss" and loss["pochven"] is False
    assert record(killmail(3, attackers=(5,))) is None


def test_empty_pod_is_left_out_but_implants_count():
    empty, implants = killmail(1, value=10_000), killmail(2, value=2.5e9)
    for packet in (empty, implants):
        packet["esi"]["victim"]["ship_type_id"] = 670
    assert record(empty) is None
    assert record(implants)["value"] == 2.5e9


def test_week_starts_monday_eve_time():
    # NOW is Monday 21 Sep 2026 01:35 UTC (03:35 in Warsaw in summer).
    assert isk_week_start(NOW) == datetime(2026, 9, 21, tzinfo=UTC).timestamp()
    sunday = datetime(2026, 9, 20, 23, 59, tzinfo=UTC).timestamp()
    assert isk_week_start(sunday) == datetime(2026, 9, 14, tzinfo=UTC).timestamp()


def test_days_weeks_months_and_split():
    store = {}
    rows = [
        (1, NOW - 60, "kill", 1e9, True),
        (2, NOW - 120, "loss", 4e8, False),
        (3, NOW - 2 * DAY, "kill", 3e8, False),  # Saturday: last week
        (4, NOW - 40 * DAY, "loss", 5e8, True),  # August
    ]
    for kill_id, when, side, value, pochven in rows:
        item = {"id": kill_id, "time": int(when), "side": side, "value": value, "pochven": pochven}
        isk_add(store, item, NOW, old=True)
    assert not isk_add(store, {**item, "id": 1, "time": int(NOW - 60)}, NOW)  # counted once
    data = isk_summary(store, NOW)
    today = data["today"]
    assert today["pochven"] == {"killed": 1e9, "kills": 1, "lost": 0, "losses": 0}
    assert today["other"] == {"killed": 0, "kills": 0, "lost": 4e8, "losses": 1}
    assert data["week"]["pochven"]["killed"] == 1e9
    assert data["last"]["other"]["killed"] == 3e8
    assert [d["killed"] for d in data["days"]] == [1e9, 0, 0, 0, 0, 0, 0]
    # Last week draws its own days, not this week's (tester report 2.9.3).
    assert [d["killed"] for d in data["last"]["days"]] == [0, 0, 0, 0, 0, 3e8, 0]
    assert data["month"]["key"] == "2026-09" and len(data["month"]["days"]) == 30
    assert data["first"] == "2026-08"
    august = isk_summary(store, NOW, "2026-08")["month"]
    assert august["pochven"]["lost"] == 5e8 and len(august["days"]) == 31
    # A month in the future or a bad value shows the current month.
    assert isk_summary(store, NOW, "2027-01")["month"]["key"] == "2026-09"
    assert isk_summary(store, NOW, "x")["month"]["key"] == "2026-09"
    assert isk_summary({}, NOW)["week"]["other"]["kills"] == 0


def test_live_feed_ignores_old_killmails_without_history():
    store = {}
    item = {"id": 9, "time": int(NOW - 20 * DAY), "side": "kill", "value": 1.0, "pochven": False}
    assert not isk_add(store, item, NOW)
    assert isk_add(store, item, NOW, old=True)
    assert "9" not in store["seen"]  # only the last 14 days of IDs are kept


class HistoryFeed(Feed):
    def __init__(self, packets, months):
        super().__init__(packets)
        self.months = months
        self.asked = []

    async def alliance_month(self, alliance, year, month, page=1):
        self.asked.append((alliance, f"{year}-{month:02d}", page))
        rows = self.months.get((alliance, f"{year}-{month:02d}"), [])
        return rows[(page - 1) * 200 : page * 200]


async def test_bot_loads_history_and_counts_live(monitor):  # noqa: F811
    monitor.isk_alliances = {OURS, OTHER}
    monitor.isk_fixed = {}
    old = killmail(50, age=10 * DAY)  # 11 Sep, before the bot started counting
    both = killmail(51, victim_alliance=OTHER, attackers=(OURS,), age=12 * DAY)
    page = [killmail(1000 + n, age=3 * DAY) for n in range(200)]
    months = {(OURS, "2026-09"): [old, both, *page], (OTHER, "2026-09"): [both]}
    live = killmail(60, age=-30, value=2e9, victim_alliance=OURS, attackers=(5,))
    monitor.feed = HistoryFeed([live], months)
    for _ in range(20):
        await monitor.run_once()
    store = monitor.state["isk762"]
    assert store["live_from"] == int(NOW) and not store["backfill"]["todo"]
    # 13 months (Sep 2025 - Sep 2026) for 2 alliances, the busy month on two pages.
    assert len(monitor.feed.asked) == 27
    data = isk_summary(store, NOW + 60)
    assert data["today"]["other"] == {"killed": 0, "kills": 0, "lost": 2e9, "losses": 1}
    assert data["last"]["other"]["kills"] == 200  # 18 Sep; 50 and 51 are the week before
    # 51 has both alliances on it (a loss of OTHER) and counts once.
    assert data["month"]["other"]["kills"] == 201 and data["month"]["other"]["losses"] == 2


def test_panel_reads_the_bot_state(tmp_path):
    import json
    import sqlite3

    db = sqlite3.connect(tmp_path / "bot.sqlite3")
    db.execute("CREATE TABLE pvp_state (id INTEGER PRIMARY KEY, payload TEXT)")
    db.execute("INSERT INTO pvp_state VALUES (1, ?)", (json.dumps({"isk762": {"days": {}}}),))
    db.commit()
    db.row_factory = sqlite3.Row
    assert panel_data.isk_store(db) == {"days": {}}
    db.execute("UPDATE pvp_state SET payload = '{\"isk762\": 5}'")
    assert panel_data.isk_store(db) == {}


async def test_history_goes_newest_month_first_and_shows_progress(monitor):  # noqa: F811
    monitor.feed = HistoryFeed([], {})
    monitor.isk_fixed = {}
    monitor.state = await monitor.repository.load_pvp_state()
    monitor.state["isk762"] = {
        "live_from": int(NOW),
        "backfill": {
            "todo": [[OURS, "2025-09"], [OURS, "2026-08"], [OURS, "2026-09"]],
            "page": 1,
            "ids": [],
        },
    }
    assert isk_summary(monitor.state["isk762"], NOW)["loading"] == ["2025-09", "2026-08", "2026-09"]
    await monitor.run_once()
    assert [m for _, m, _ in monitor.feed.asked] == ["2026-09", "2026-08"]
    assert isk_summary(monitor.state["isk762"], NOW)["loading"] == ["2025-09"]


async def test_iseeu_and_ark_have_their_own_stats(monitor):  # noqa: F811
    iseeu, ark = 99012403, 99014628
    assert {k: v[1] for k, v in panel_data.ISK_GROUPS.items()} == {"iseeu": (iseeu,), "ark": (ark,)}
    fight = killmail(70, victim_alliance=ark, attackers=(iseeu, OURS), age=-30, value=3e9)
    monitor.feed = HistoryFeed(
        [fight], {(iseeu, "2026-09"): [killmail(71, attackers=(iseeu,), age=DAY)]}
    )
    for _ in range(15):
        await monitor.run_once()
    state = monitor.state
    later = NOW + 60
    assert isk_summary(state["isk762"], later)["today"]["other"]["kills"] == 1
    assert isk_summary(state["isk_iseeu"], later)["today"]["other"]["kills"] == 1
    assert isk_summary(state["isk_iseeu"], later)["week"]["other"]["kills"] == 1  # 70 only
    assert isk_summary(state["isk_iseeu"], later)["last"]["other"]["kills"] == 1  # 71, Sunday
    assert isk_summary(state["isk_ark"], later)["today"]["other"]["losses"] == 1
    assert not state["isk_ark"]["backfill"]["todo"]


def test_empty_pods_are_left_off_the_killboard_and_map(tmp_path):
    import json
    import sqlite3

    def kill(kill_id, ship, value):
        return {"id": kill_id, "time": 1, "value": value, "victim": {"ship": ship}}

    recent = [kill(1, 670, 10_000.0), kill(2, 33328, 9_500), kill(3, 670, 3e8), kill(4, 587, 5e3)]
    db = sqlite3.connect(tmp_path / "bot.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE pvp_state (id INTEGER PRIMARY KEY, payload TEXT)")
    db.execute("INSERT INTO pvp_state VALUES (1, ?)", (json.dumps({"recent": recent}),))
    assert [k["id"] for k in panel_data.killfeed(db)] == [3, 4]
