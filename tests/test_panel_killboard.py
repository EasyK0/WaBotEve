import json
from datetime import UTC, datetime

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel_data
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import set_user
from wabot.panel_names import NameCache
from wabot.repository import Repository

NOW = int(datetime(2026, 11, 11, 12, 0, tzinfo=UTC).timestamp())
OURS = 99000001
HEADERS = {"X-Wabot-Panel": "1"}


def packet(kill_id, attackers, victim_alliance=None, value=2.5e9):
    return {
        "esi": {
            "killmail_id": kill_id,
            "killmail_time": "2026-11-11T11:59:00Z",
            "solar_system_id": 30000001,
            "victim": {
                "character_id": 2001,
                "corporation_id": 3001,
                "alliance_id": victim_alliance,
                "ship_type_id": 670,
                "damage_taken": 9000,
            },
            "attackers": attackers,
        },
        "zkb": {"totalValue": value, "droppedValue": 1e9, "destroyedValue": 1.5e9, "solo": False},
    }


def attacker(number, damage, *, final=False, alliance=None):
    return {
        "character_id": 4000 + number,
        "corporation_id": 5000 + number,
        "alliance_id": alliance,
        "ship_type_id": 587,
        "weapon_type_id": 2873,
        "damage_done": damage,
        "final_blow": final,
    }


def test_recent_kill_keeps_victim_and_top_attackers_with_the_final_blow():
    attackers = [attacker(i, 1000 - i) for i in range(30)]
    attackers.append(attacker(99, 1, final=True, alliance=OURS))
    entry = panel_data.recent_kill(packet(7, attackers), {"id": 7, "time": NOW - 60}, "Kino")
    assert entry["system"] == "Kino" and entry["system_id"] == 30000001
    assert entry["victim"] == {
        "character": 2001,
        "corporation": 3001,
        "alliance": None,
        "ship": 670,
        "damage": 9000,
    }
    assert entry["attackers"] == 31 and len(entry["party"]) == panel_data.KILL_PARTY
    assert entry["party"][0]["damage"] == 1000
    assert entry["party"][-1]["final"] and entry["party"][-1]["character"] == 4099
    assert entry["attacker_alliances"] == [OURS]
    assert entry["value"] == 2.5e9 and entry["dropped"] == 1e9


def test_kill_side_and_ids():
    loss = panel_data.recent_kill(
        packet(1, [attacker(1, 10, final=True)], victim_alliance=OURS), {"id": 1, "time": NOW}, None
    )
    kill = panel_data.recent_kill(
        packet(2, [attacker(2, 10, final=True, alliance=OURS)]), {"id": 2, "time": NOW}, None
    )
    other = panel_data.recent_kill(packet(3, [attacker(3, 10)]), {"id": 3, "time": NOW}, None)
    assert panel_data.kill_side(loss, {OURS}) == "loss"
    assert panel_data.kill_side(kill, {OURS}) == "kill"
    assert panel_data.kill_side(other, {OURS}) is None
    assert panel_data.kill_side(kill, set()) is None
    types, others = panel_data.kill_ids([kill])
    assert types == {670, 587, 2873}
    assert {30000001, 2001, 3001, 4002, 5002, OURS} <= others


async def test_name_cache_asks_once_and_survives_failures(tmp_path):
    calls = []

    async def fetch(ids):
        calls.append(ids)
        if len(calls) == 2:
            raise RuntimeError("ESI down")
        return {i: f"Name {i}" for i in ids}

    clock = [0.0]
    cache = NameCache(tmp_path / "names.json", fetch=fetch, clock=lambda: clock[0])
    assert await cache.resolve([1, 2]) == {1: "Name 1", 2: "Name 2"}
    assert await cache.resolve([1, 2]) == {1: "Name 1", 2: "Name 2"}
    assert len(calls) == 1
    assert await cache.resolve([1, 3]) == {1: "Name 1"}  # ESI down: no name yet
    assert await cache.resolve([3]) == {}  # no retry for a minute
    clock[0] += 61
    assert await cache.resolve([3]) == {3: "Name 3"}
    reloaded = NameCache(tmp_path / "names.json", fetch=fetch)
    assert reloaded.known([1, 2, 3]) == {1: "Name 1", 2: "Name 2", 3: "Name 3"}


async def test_killboard_endpoint_names_and_alliance_view(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    recent = [
        panel_data.recent_kill(
            packet(2, [attacker(2, 10, final=True, alliance=OURS)]), {"id": 2, "time": NOW}, "Kino"
        ),
        panel_data.recent_kill(packet(3, [attacker(3, 10)]), {"id": 3, "time": NOW - 5}, None),
        # A kill whose victim has no details still shows; one saved before 1.14 (no victim) does not.
        {"id": 1, "system": "Kino", "time": NOW - 60, "value": 5e8, "attackers": 3, "victim": {}},
        {"id": 8, "system": "Kino", "time": NOW - 70, "value": 1e6, "attackers": 1},
    ]
    # The 24 h totals count against the panel's clock; 77 is a kill past the board's limit.
    fresh = NOW - 60
    await repo.save_pvp_state(
        {"recent": recent, "kills24": {"2": [fresh, 5e8], "77": [fresh, 1e9]}}
    )
    await repo.close()
    config = {
        "servers": [
            {
                "id": "111111111111111111",
                "features": {"timers": True},
                "pvp": {"alliance_ids": [str(OURS)], "alliance_channel": "5"},
            }
        ]
    }
    (tmp_path / "config.json").write_bytes(json_bytes(config))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", "long enough password", admin=False)

    async def fetch(ids):
        return {i: f"N{i}" for i in ids}

    class Catalog:
        by_id = {
            670: type("I", (), {"name": "Capsule"})(),
            587: type("I", (), {"name": "Rifter"})(),
        }

    class Watch:
        def _catalog(self):
            return Catalog()

        async def close(self):
            pass

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        database_path=tmp_path / "bot.sqlite3",
        market_watch=Watch(),
        names=NameCache(None, fetch=fetch),
        show_status=lambda service: None,
        clock=lambda: float(NOW),
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "viewer", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        data = await (await client.get("/api/kills")).json()
        assert [kill["id"] for kill in data["kills"]] == [2, 3, 1]
        assert [kill["side"] for kill in data["kills"]] == ["kill", None, None]
        assert data["names"]["670"] == "Capsule" and data["names"]["587"] == "Rifter"
        assert data["names"]["2001"] == "N2001" and data["names"][str(OURS)] == f"N{OURS}"
        assert data["alliances"] == [OURS]
        assert data["day"]["kills"] == 2 and data["day"]["value"] == 1.5e9
        assert data["day"]["top"]["id"] == 77 and data["day"]["top"]["value"] == 1e9
        ours = await (await client.get("/api/kills?view=ours")).json()
        assert [kill["id"] for kill in ours["kills"]] == [2]
        assert ours["isk"]["week"]["pochven"]["kills"] == 0
        iseeu = await (await client.get("/api/kills?view=iseeu&month=2026-01")).json()
        assert iseeu["kills"] == [] and iseeu["isk"]["month"]["key"] == "2026-01"
        assert (await (await client.get("/api/kills")).json())["isk"] is None
        assert (await client.get("/api/kills")).headers["Server"] == "Wabot"
        assert (
            "images.evetech.net"
            in (await client.get("/api/kills")).headers["Content-Security-Policy"]
        )
    finally:
        await client.close()
    json.dumps(data)


def test_killfeed_is_newest_first_and_day_totals_count_past_the_board(tmp_path):
    import sqlite3

    def kill(kill_id, stamp, ship=587, value=1e8):
        return {"id": kill_id, "time": stamp, "value": value, "victim": {"ship": ship}}

    # zKillboard sends killmails out of time order; the board shows the newest first.
    recent = [kill(1, NOW - 60), kill(2, NOW - 10), kill(3, NOW - 30)]
    db = sqlite3.connect(tmp_path / "bot.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE pvp_state (id INTEGER PRIMARY KEY, payload TEXT)")
    db.execute("INSERT INTO pvp_state VALUES (1, ?)", (json.dumps({"recent": recent}),))
    assert [k["id"] for k in panel_data.killfeed(db)] == [2, 3, 1]

    store = {}
    for number in range(panel_data.RECENT_KILLS + 50):
        store = panel_data.day_add(store, kill(number + 10, NOW - number), NOW)
    store = panel_data.day_add(store, kill(10, NOW), NOW)  # the same killmail again
    store = panel_data.day_add(store, kill(5, NOW - 5, ship=670, value=10_000), NOW)  # empty pod
    store = panel_data.day_add(store, kill(6, NOW - 90_000), NOW)  # older than a day
    store = panel_data.day_add(store, kill(7, NOW - 80_000, value=9e9), NOW)  # off the board
    totals = panel_data.day_totals(store, NOW)
    assert totals == {
        "kills": panel_data.RECENT_KILLS + 51,
        "value": (panel_data.RECENT_KILLS + 50) * 1e8 + 9e9,
        "top": {"id": 7, "time": NOW - 80_000, "value": 9e9},
    }
    assert panel_data.day_totals(store, NOW + 86400)["kills"] == 0
    assert panel_data.day_totals(None, NOW) == {"kills": 0, "value": 0}


def test_roster_parsing():
    text = "Quiet Lark\r\n\n  Mr  Toad lIllllIlll \nquiet lark\nSoft Ember\n"
    assert panel_data.parse_roster(text) == [
        "Quiet Lark",
        "Mr Toad lIllllIlll",
        "Soft Ember",
    ]
    for bad in ("<script>", "ab", "x" * 40):
        try:
            panel_data.parse_roster(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_roster_pilots_count_on_the_762_tab():
    kill = panel_data.recent_kill(
        packet(4, [attacker(4, 10, final=True)]), {"id": 4, "time": NOW}, None
    )
    assert panel_data.kill_side(kill, set(), {4004}) == "kill"
    assert panel_data.kill_side(kill, set(), {2001}) == "loss"
    assert panel_data.kill_side(kill, set(), {1}) is None


async def test_name_cache_finds_character_ids_once(tmp_path):
    asked = []

    async def fetch_ids(names):
        asked.append(list(names))
        return {"Kowal": 7} if "kowal" in [n.lower() for n in names] else {}

    clock = [0.0]
    cache = NameCache(
        tmp_path / "names.json", fetch=None, fetch_ids=fetch_ids, clock=lambda: clock[0]
    )
    assert await cache.character_ids(["kowal", "Nobody Here"]) == {"kowal": 7}
    assert await cache.character_ids(["Kowal", "Nobody Here"]) == {"Kowal": 7}
    assert asked == [["kowal", "Nobody Here"]]  # known and unknown names are not asked again
    clock[0] += 3601
    await cache.character_ids(["Nobody Here"])
    assert asked[-1] == ["Nobody Here"]
    assert NameCache(tmp_path / "names.json").known([7]) == {7: "Kowal"}


async def test_a_name_is_unknown_only_after_esi_answered_for_it(tmp_path):
    down = [True]

    async def fetch_ids(names):
        if down[0]:
            raise OSError("ESI is down")
        return {}

    clock = [0.0]
    cache = NameCache(None, fetch=None, fetch_ids=fetch_ids, clock=lambda: clock[0])
    assert await cache.character_ids(["Real Pilot"]) == {}
    assert not cache.is_unknown("Real Pilot")  # not asked: the 7.62 count stays clean
    down[0] = False
    clock[0] += 3600
    await cache.character_ids(["Real Pilot"])
    assert cache.is_unknown("real pilot")


async def test_roster_endpoints(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", "long enough password", admin=False)

    async def fetch_ids(names):
        return {"Kowal": 7}

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        roster_path=tmp_path / "panel" / "roster.txt",
        names=NameCache(None, fetch=None, fetch_ids=fetch_ids),
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:

        async def login(name):
            client.session.cookie_jar.clear()
            body = {"username": name, "password": "long enough password"}
            assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200

        await login("viewer")
        assert (await (await client.get("/api/roster")).json())["pilots"] == []
        body = {"text": "Kowal\nMira"}
        assert (await client.put("/api/admin-roster", json=body, headers=HEADERS)).status == 403
        await login("boss")
        bad = await client.put("/api/admin-roster", json={"text": "<b>x</b>"}, headers=HEADERS)
        assert bad.status == 400
        saved = await (await client.put("/api/admin-roster", json=body, headers=HEADERS)).json()
        assert saved == {"ok": True, "count": 2}
        await login("viewer")
        pilots = (await (await client.get("/api/roster")).json())["pilots"]
        assert pilots == [{"name": "Kowal", "id": 7}, {"name": "Mira", "id": None}]
        assert (await (await client.get("/api/roster")).json())["unknown"] == 0
    finally:
        await client.close()


PACK_POST = """# Varek
🚫 One person, banned for RMT (reported)
**Accounts: 3 | Packs: 2**
**Pack list:**
- Alpha01: 2 accounts, Example Corp One, peak 16–22 EVE time
## Pack Alpha01 (2 accounts)
Example Corp One | peak 16–22 EVE time | <https://zkillboard.com/corporation/98000101/>
- **Scorpion Navy Issue** (2), also **Raven**: Alpha01, Alpha02
## Pack Delta D11 (1 accounts) — 💤 inactive, last killmail 2026-09-27
Delta Works | <https://zkillboard.com/corporation/98000102/>
- **Raven** (1): Delta D13
"""


def test_pack_rows_give_owner_pack_corporation_and_status():
    rows = panel_data.pack_rows(
        [
            {"title": "Varek (3 accounts)", "text": PACK_POST},
            {"title": "Vantus (1 accounts)", "text": PACK_POST.replace("🚫 One", "✅ One")},
        ]
    )
    assert [row["name"] for row in rows] == ["Alpha01", "Alpha02", "Delta D13"]
    assert rows[0] == {
        "name": "Alpha01",
        "owner": "Varek",
        "note": "One person, banned for RMT (reported)",
        "pack": "Alpha01",
        "corp": "Example Corp One",
        "corp_id": 98000101,
        "peak": "16–22",
        "ship": "Scorpion Navy Issue",
        "also": ["Raven"],
        "status": "banned",
    }
    assert rows[2]["corp_id"] == 98000102 and rows[2]["peak"] == ""
    # A pilot listed twice is kept once; an inactive pack marks its pilots inactive.
    other = panel_data.pack_rows(
        [{"title": "Vantus", "text": PACK_POST.replace("🚫 One", "✅ One")}]
    )
    assert [row["status"] for row in other] == ["active", "active", "inactive"]


async def test_not_found_in_eve_counts_the_names_the_762_list_shows(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", "long enough password", admin=False)
    folder = tmp_path / "panel"
    folder.mkdir()

    def forum(text):
        threads = [{"title": "Varek", "text": text}]
        (folder / "roster-forum.json").write_text(
            json.dumps({"fetched_at": NOW, "threads": threads})
        )

    async def fetch_ids(names):
        return {"Alpha01": 7}

    async def fetch(ids):
        return {7: "Alpha01"}

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        names=NameCache(None, fetch=fetch, fetch_ids=fetch_ids),
        show_status=lambda service: None,
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "viewer", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        # A forum without pack lines: the 7.62 list is empty, so its heading and notes
        # are not "not found in EVE" pilots.
        forum("Our pilots\nAlpha01\nSee you in Kino")
        assert (await (await client.get("/api/list762")).json())["pilots"] == []
        roster = await (await client.get("/api/roster")).json()
        assert roster["pilots"] == [{"name": "Alpha01", "id": 7}] and roster["unknown"] == 0
        forum(PACK_POST)
        listed = (await (await client.get("/api/list762")).json())["pilots"]
        missing = [p["name"] for p in listed if not p["id"]]
        assert missing == ["Alpha02", "Delta D13"]
        assert (await (await client.get("/api/roster")).json())["unknown"] == len(missing)
    finally:
        await client.close()


async def test_list762_endpoint(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", "long enough password", admin=False)
    folder = tmp_path / "panel"
    folder.mkdir()
    (folder / "roster-forum.json").write_text(
        json.dumps({"fetched_at": NOW, "threads": [{"title": "Varek", "text": PACK_POST}]})
    )

    async def fetch_ids(names):
        return {"Alpha01": 7}

    async def fetch(ids):  # the pilot was renamed in EVE after the forum listed it
        return {7: "Golem Renamed"}

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        names=NameCache(None, fetch=fetch, fetch_ids=fetch_ids),
        show_status=lambda service: None,
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        assert (await client.get("/api/list762")).status == 401
        body = {"username": "viewer", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        data = await (await client.get("/api/list762")).json()
        assert data["fetched_at"] == NOW
        assert data["posts"] == [{"id": "", "title": "Varek", "text": PACK_POST}]
        assert [(p["name"], p["id"]) for p in data["pilots"]] == [
            ("Alpha01", 7),
            ("Alpha02", None),
            ("Delta D13", None),
        ]
        # The listed name stays (moves and the post view use it); `now` is today's name.
        assert data["pilots"][0]["now"] == "Golem Renamed"
        assert "now" not in data["pilots"][1]
    finally:
        await client.close()


async def test_current_names_are_refreshed_without_touching_first_names(tmp_path):
    clock, asked = [1000.0], []
    answers = {5: "Old Name"}

    async def fetch(ids):
        asked.append(list(ids))
        return {i: answers[i] for i in ids if i in answers}

    (tmp_path / "names.json").write_text(json.dumps({"5": "Old Name"}))
    cache = NameCache(tmp_path / "names.json", fetch=fetch, clock=lambda: clock[0])
    assert await cache.current([5, 0, "x"]) == {5: "Old Name"}
    answers[5] = "New Name"  # renamed in EVE
    clock[0] += 3600
    assert await cache.current([5]) == {5: "Old Name"}  # still fresh enough
    assert asked == [[5]]
    clock[0] += 6 * 3600
    assert await cache.current([5]) == {5: "New Name"}
    assert asked == [[5], [5]]
    # Kept on disk next to names.json, which keeps the first name for the forum and the bot.
    reloaded = NameCache(tmp_path / "names.json", fetch=fetch, clock=lambda: clock[0])
    assert await reloaded.current([5]) == {5: "New Name"} and asked == [[5], [5]]
    assert json.loads((tmp_path / "names.json").read_text()) == {"5": "Old Name"}
    assert await reloaded.character_ids(["Old Name"]) == {"Old Name": 5}
