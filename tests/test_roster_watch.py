import json
from datetime import UTC, datetime

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import set_user, store_at
from test_audit6_frontend import _function, _node, _translate, needs_node

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.roster_watch import REVIEW_FILE, SCORING, WATCH_FILE, RosterWatch, summary

NOW = int(datetime(2026, 11, 11, 12, 0, tzinfo=UTC).timestamp())
DAY = 86400
HEADERS = {"X-Wabot-Panel": "1"}
CORP_ONE, DELTA = 98000101, 98000102

PACK_POST = """# Varek
✅ One person
**Accounts: 3 | Packs: 2**
**Pack list:**
- Alpha01: 2 accounts, Example Corp One, peak 16–22 EVE time
## Pack Alpha01 (2 accounts)
Example Corp One | peak 16–22 EVE time | <https://zkillboard.com/corporation/98000101/>
- **Scorpion Navy Issue** (2), also **Raven**: Alpha01, Alpha02
## Pack Delta D11 (1 accounts)
Delta Works | <https://zkillboard.com/corporation/98000102/>
- **Raven** (1): Delta D13
"""


ENEMY = (5000, 777, 587)  # the victim: somebody outside the packs' corporations
FLEET = ((1, CORP_ONE, 17918), (2, CORP_ONE, 17918))  # the Alpha01 pack attacking together


def kill(when, *people):
    stamp = datetime.fromtimestamp(when, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    victim, *attackers = [
        {"character_id": c, "corporation_id": corp, "ship_type_id": ship}
        for c, corp, ship in people
    ]
    return {"killmail_time": stamp, "victim": victim, "attackers": attackers}


class FakeApi:
    def __init__(self, world):
        self.world = world

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def ids(self, names):
        return {n.casefold(): i for n, i in {"Alpha01": 1, "Alpha02": 2, "Delta D13": 3}.items()}

    async def affiliation(self, ids):
        return {i: (self.world["corps"].get(i), None) for i in ids}

    async def corp_kills(self, corp, page=1):
        if page > 1:  # older pages: {corp: {page: [kill ids]}}
            self.world.setdefault("pages_asked", []).append((corp, page))
            return [(k, "h") for k in self.world.get("pages", {}).get(corp, {}).get(page, [])]
        return [(k, "h") for k in sorted(self.world["kills"].get(corp, []), reverse=True)]

    async def char_kills(self, char):
        self.world.setdefault("char_asked", []).append(char)
        return [(k, "h") for k in self.world.get("char_kills", {}).get(char, [])]

    async def killmail(self, kill_id, hash_):
        return self.world["mails"][kill_id]

    async def names(self, ids):
        return {i: self.world["names"].get(i, f"#{i}") for i in ids}

    async def place(self, system):
        self.world.setdefault("place_asked", []).append(system)
        return self.world["places"][system]


class FakeAlerts:
    enabled = True
    list_channel_id = "88"

    def __init__(self):
        self.sent = []
        self.channels = []

    async def send(self, key, text, *, prefix="", channel_id=None):
        self.sent.append((key, prefix, text))
        # The 7.62 list alerts go to their own channel (2.3.0).
        self.channels.append(channel_id)


def setup(tmp_path):
    folder = tmp_path / "panel"
    folder.mkdir()
    (folder / "roster-forum.json").write_text(
        json.dumps({"fetched_at": NOW, "threads": [{"title": "Varek", "text": PACK_POST}]})
    )
    world = {
        "corps": {1: CORP_ONE, 2: CORP_ONE, 3: DELTA},
        "kills": {CORP_ONE: [100]},
        "mails": {100: kill(NOW - 2 * DAY, ENEMY, *FLEET, (999, CORP_ONE, 17918))},
        "names": {
            CORP_ONE: "Example Corp One",
            DELTA: "Delta Works",
            555: "Elsewhere",
            999: "Newbie",
        },
    }
    clock = [float(NOW)]
    alerts = FakeAlerts()
    watch = RosterWatch(
        folder, api_factory=lambda: FakeApi(world), alerts=alerts, clock=lambda: clock[0]
    )
    return folder, world, clock, alerts, watch


async def test_daily_check_tracks_pilots_new_characters_and_packs(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    assert watch.due()  # after 12:00 UTC, never checked
    state = await watch.check()
    assert not watch.due()
    assert state["pilots"]["1"]["last_seen"] == NOW - 2 * DAY
    assert state["pilots"]["1"]["ship"] == 17918 and state["pilots"]["1"]["kill"] == 100
    assert state["new"]["999"]["name"] == "Newbie"
    assert state["new"]["999"]["guess"] == "Alpha01 (Varek)"
    assert state["packs"]["Varek|Alpha01"]["status"] == "active"
    assert state["packs"]["Varek|Delta D11"]["status"] is None  # not watched long enough
    # The first check only sets the starting point.
    assert state["changes"] == []
    assert len(alerts.sent) == 1 and alerts.sent[0][1] == "📋 **7.62 list** —"
    assert alerts.channels == ["88"]
    assert "First check done: 3 pilots" in alerts.sent[0][2]

    # Asking on the panel runs it again before tomorrow.
    clock[0] += 3600
    (folder / REVIEW_FILE).write_text(json.dumps({"check_at": int(clock[0])}))
    assert watch.due()

    # Next day: a pilot changed corp and a second unknown character flies with the pack.
    clock[0] = NOW + DAY
    world["corps"][3] = 555
    world["kills"][CORP_ONE] = [100, 101]
    world["mails"][101] = kill(NOW + DAY - 3600, ENEMY, *FLEET, (998, CORP_ONE, 670))
    world["names"][998] = "Second"
    state = await watch.check()
    kinds = sorted(c["kind"] for c in state["changes"])
    assert kinds == ["moved", "new"]
    moved = next(c for c in state["changes"] if c["kind"] == "moved")
    assert moved["text"] == "Delta D13 (Varek · Delta D11) left Delta Works → Elsewhere"
    assert all(c["at"] == NOW + DAY for c in state["changes"])
    assert state["last_run"]["kills"] == 1  # killmail 100 is not read twice
    assert "1 new, 1 left their corp" in alerts.sent[-1][2]

    # An admin added one and ignored the other: both leave the "new" list.
    review = {
        "added": {"999": {"name": "Newbie", "owner": "Varek", "pack": "Alpha01"}},
        "ignored": ["998"],
    }
    (folder / REVIEW_FILE).write_text(json.dumps(review))
    clock[0] = NOW + 2 * DAY
    state = await watch.check()
    assert state["new"] == {} and "999" in state["pilots"]

    # A month without killmails: the pack turns inactive.
    clock[0] = NOW + 33 * DAY
    state = await watch.check()
    assert state["packs"]["Varek|Alpha01"]["status"] == "inactive"
    assert state["packs"]["Varek|Delta D11"]["status"] == "inactive"
    assert any("Alpha01 (Varek) is now inactive" in c["text"] for c in state["changes"])


async def test_failed_check_is_written_and_retried_later(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)

    class Broken(FakeApi):
        async def affiliation(self, ids):
            watch.stop()  # leave the loop after this pass
            raise RuntimeError("HTTP 502 from esi.evetech.net")

    watch.api_factory = lambda: Broken(world)
    await watch.run()
    state = json.loads((folder / WATCH_FILE).read_text())
    assert state["checked_at"] == NOW and "502" in state["error"]
    assert not watch.due()  # not again in a tight loop
    clock[0] += DAY
    assert watch.due()


def test_summary_lists_at_most_fifteen_lines():
    changes = [{"kind": "new", "text": f"New: c{i}"} for i in range(20)]
    text = summary(changes)
    assert text.startswith("20 new.")
    assert "… and 5 more on the site." in text
    assert text.count("•") == 15


async def test_panel_shows_check_and_takes_decisions(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", "long enough password", admin=False)
    set_user(store_at(tmp_path / "auth.json"), "helper", "long enough password", admin=False)
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    clock[0] = NOW + DAY
    world["corps"][3] = 555
    await watch.check()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        body = {"role": "editor762", "on": True, "users": ["helper"]}
        role = await client.put("/api/users-roles", json=body, headers=HEADERS)
        assert role.status == 200
        client.session.cookie_jar.clear()
        body = {"username": "viewer", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        data = await (await client.get("/api/list762")).json()
        assert data["checked_at"] == NOW + DAY
        rows = {p["name"]: p for p in data["pilots"]}
        assert rows["Alpha01"]["last_seen"] == NOW - 2 * DAY and rows["Alpha01"]["kill"] == 100
        assert rows["Delta D13"]["corp_now"] == "Elsewhere" and rows["Delta D13"]["left"] is True
        assert rows["Alpha02"]["left"] is False
        assert [c["kind"] for c in data["changes"]] == ["moved"]
        # A normal account cannot see or decide the new characters...
        assert (await client.get("/api/roster-new")).status == 403
        # ...a role with the "roster" right can, without being an admin.
        body = {"username": "helper", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        me = await (await client.get("/api/me")).json()
        assert me["admin"] is False and "roster" in me["tabs"]
        assert (await client.get("/api/roster-new")).status == 200
        assert (await client.get("/api/settings")).status == 403  # editor: accounts, not the bot
        ignore = {"action": "ignore", "id": "12345"}
        assert (await client.post("/api/roster-new", json=ignore, headers=HEADERS)).status == 404

        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        new = await (await client.get("/api/roster-new")).json()
        assert [(c["id"], c["name"], c["corp"]) for c in new["new"]] == [
            ("999", "Newbie", "Example Corp One")
        ]
        assert {"owner": "Varek", "pack": "Alpha01", "corp_id": CORP_ONE} in new["packs"]
        url = "/api/roster-new"
        bad = {"action": "add", "id": "999", "owner": "Varek", "pack": "Nope"}
        assert (await client.post(url, json=bad, headers=HEADERS)).status == 400
        missing = {"action": "ignore", "id": "12345"}
        assert (await client.post(url, json=missing, headers=HEADERS)).status == 404
        add = {"action": "add", "id": "999", "owner": "Varek", "pack": "Alpha01"}
        after = await (await client.post(url, json=add, headers=HEADERS)).json()
        assert after["new"] == []
        rows = {p["name"]: p for p in (await (await client.get("/api/list762")).json())["pilots"]}
        assert rows["Newbie"]["pack"] == "Alpha01" and rows["Newbie"]["added"] == "hand"
        # It takes the description the forum has for its pack.
        assert rows["Newbie"]["peak"] == "16–22" and rows["Newbie"]["corp"] == "Example Corp One"
        assert rows["Newbie"]["note"] == "One person · Added from the daily check"
        # "Check now" asks the bot for a run.
        clock[0] += 60
        checked = await (await client.post(url, json={"action": "check"}, headers=HEADERS)).json()
        assert checked["requested_at"] == NOW + DAY + 60
        assert watch.due() is True
        review = json.loads((folder / REVIEW_FILE).read_text())
        assert review["added"]["999"]["owner"] == "Varek"
    finally:
        await client.close()


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status, self.body, self.headers = status, body, headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def json(self, content_type=None):
        return self.body


class FakeSession:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def request(self, method, url, json=None):
        self.calls.append((url, json))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def close(self):
        return None


async def test_api_retries_server_errors_and_splits_affiliation():
    import aiohttp

    from wabot.roster_watch import AFFILIATION_CHUNK, WatchApi

    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    ok = [{"character_id": 1, "corporation_id": 5}]
    session = FakeSession(
        [
            FakeResponse(504),
            aiohttp.ClientConnectionError(),
            FakeResponse(200, ok),  # first batch after two retries
            *[FakeResponse(503)] * 4,  # second batch gives up, the check goes on
        ]
    )
    async with WatchApi(lambda: session, sleep=sleep) as api:
        found = await api.affiliation(list(range(1, AFFILIATION_CHUNK + 2)))
    assert found == {1: (5, None)}
    assert len(session.calls[0][1]) == AFFILIATION_CHUNK and len(session.calls[-1][1]) == 1
    assert waits == [3, 10, 3, 10, 30]

    # A plain "no" (404) is not retried.
    session = FakeSession([FakeResponse(404)])
    async with WatchApi(lambda: session, sleep=sleep) as api:
        try:
            await api.killmail(1, "h")
        except RuntimeError as exc:
            assert "HTTP 404" in str(exc)
    assert len(session.calls) == 1

    # A 429 waits as long as ESI asks (Retry-After), not only the usual 3 s.
    waits.clear()
    session = FakeSession([FakeResponse(429, headers={"Retry-After": "17"}), FakeResponse(200, {})])
    async with WatchApi(lambda: session, sleep=sleep) as api:
        assert await api.killmail(1, "h") == {}
    assert waits[0] == 17 and len(session.calls) == 2


async def test_ids_come_from_the_panel_cache_and_small_batches(tmp_path):
    from wabot.roster_watch import IDS_CHUNK, WatchApi, _where

    folder, world, clock, alerts, watch = setup(tmp_path)
    (folder / "names.json").write_text(
        json.dumps({"1": "Alpha01", "2": "alpha02", "3": "Delta D13"})
    )
    asked = []

    class Counting(FakeApi):
        async def ids(self, names):
            asked.append(names)
            return {}

    watch.api_factory = lambda: Counting(world)
    state = await watch.check()
    assert asked == [] and set(state["pilots"]) == {"1", "2", "3"}

    async def sleep(seconds):
        return None

    names = [f"Pilot {i}" for i in range(IDS_CHUNK + 1)]
    body = {"characters": [{"name": "Pilot 100", "id": 9}]}
    session = FakeSession([*[FakeResponse(504)] * 4, FakeResponse(200, body)])
    async with WatchApi(lambda: session, sleep=sleep) as api:
        assert await api.ids(names) == {"pilot 100": 9}  # a failed batch is skipped
    assert [len(call[1]) for call in session.calls] == [IDS_CHUNK] * 4 + [1]
    url = "https://esi.evetech.net/latest/killmails/123/" + "a" * 40 + "/"
    assert _where(url) == "esi.evetech.net /killmails/"


async def test_panel_shows_a_running_check(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    seen = []

    class Peek(FakeApi):
        async def affiliation(self, ids):
            seen.append(json.loads((folder / WATCH_FILE).read_text()).get("running_since"))
            return await super().affiliation(ids)

    watch.api_factory = lambda: Peek(world)
    state = await watch.check()
    assert seen == [NOW] and state["running_since"] is None


async def test_sure_characters_are_added_automatically(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()  # 999 flew once with the pack: a guess, nothing more
    clock[0] = NOW + DAY
    # 999 keeps flying the pack's ship with it; 998 is there too, in another ship;
    # 997 is in the corporation but never flies with the pack.
    for n in range(4):
        kill_id = 200 + n
        world["kills"][CORP_ONE].append(kill_id)
        world["mails"][kill_id] = kill(
            NOW + n * 600, ENEMY, *FLEET, (999, CORP_ONE, 17918), (998, CORP_ONE, 670)
        )
    world["kills"][CORP_ONE].append(300)
    world["mails"][300] = kill(NOW + 5000, ENEMY, (997, CORP_ONE, 670))
    world["names"].update({998: "Second", 997: "Loner"})
    state = await watch.check()
    assert state["auto"]["999"]["pack"] == "Alpha01" and state["auto"]["999"]["kills"] == 5
    assert "999" not in state["new"]
    assert (
        state["new"]["998"]["with"] == {"Alpha01 (Varek)": 4} and "same" not in state["new"]["998"]
    )
    assert "guess" not in state["new"]["997"]
    auto = [c["text"] for c in state["changes"] if c["kind"] == "auto"]
    assert auto == [
        "Added automatically: Newbie to Alpha01 (Varek), 5 killmails together in the same ship"
    ]
    assert "1 added automatically" in alerts.sent[-1][2]
    # From the next check on it is a listed pilot.
    clock[0] = NOW + 2 * DAY
    state = await watch.check()
    assert state["pilots"]["999"]["pack"] == "Alpha01"

    # An admin takes it off again: it leaves the list and is never proposed again.
    (folder / REVIEW_FILE).write_text(json.dumps({"ignored": ["999"]}))
    clock[0] = NOW + 3 * DAY
    state = await watch.check()
    assert state["auto"] == {} and "999" not in state["pilots"] and "999" not in state["new"]


async def test_automatic_adding_can_be_switched_off(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    (folder / REVIEW_FILE).write_text(json.dumps({"auto": False}))
    for n in range(6):
        world["kills"][CORP_ONE].append(200 + n)
        world["mails"][200 + n] = kill(NOW - 3600 + n, ENEMY, *FLEET, (999, CORP_ONE, 17918))
    state = await watch.check()
    assert state["auto"] == {} and state["new"]["999"]["same"] == {"Alpha01 (Varek)": 7}


async def test_old_results_are_scored_again_once(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    old = json.loads((folder / WATCH_FILE).read_text())
    old.pop("scoring")
    old["new"] = {"555": {"name": "Stale", "kills": 1, "corp": CORP_ONE}}
    (folder / WATCH_FILE).write_text(json.dumps(old))
    clock[0] = NOW + DAY
    state = await watch.check()
    # The killmails are read again with the new rules; no "new" flood in the changes.
    assert set(state["new"]) == {"999"} and state["last_run"]["kills"] == 1
    assert state["changes"] == [] and state["scoring"] == SCORING


async def test_panel_sorts_candidates_and_decides_many_at_once(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    folder, world, clock, alerts, watch = setup(tmp_path)
    # 999: twice with the pack in its ship (likely), 998: with it in another ship,
    # 997: only in the corporation, 996: sure enough to be added by the bot.
    world["kills"][CORP_ONE] += [200, 201, 202, 203, 300]
    for kill_id in (200, 201, 202, 203):
        extra = [(999, CORP_ONE, 17918)] if kill_id == 200 else []
        world["mails"][kill_id] = kill(
            NOW - 3600, ENEMY, *FLEET, (998, CORP_ONE, 670), (996, CORP_ONE, 17918), *extra
        )
    world["mails"][100] = kill(
        NOW - 2 * DAY, ENEMY, *FLEET, (999, CORP_ONE, 17918), (996, CORP_ONE, 17918)
    )
    world["mails"][300] = kill(NOW - 3000, ENEMY, (997, CORP_ONE, 670))
    world["names"].update({998: "Second", 997: "Loner", 996: "Sure"})
    await watch.check()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    url = "/api/roster-new"
    try:
        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        data = await (await client.get(url)).json()
        assert [(c["name"], c["same"], c["together"], c["likely"]) for c in data["new"]] == [
            ("Newbie", 2, 2, True),
            ("Second", 0, 4, False),
            ("Loner", 0, 0, False),
        ]
        assert [(c["name"], c["pack"], c["kills"]) for c in data["auto"]] == [
            ("Sure", "Alpha01", 5)
        ]
        assert data["auto_on"] is True and data["auto_kills"] == 5
        rows = {p["name"]: p for p in (await (await client.get("/api/list762")).json())["pilots"]}
        assert rows["Sure"]["note"] == (
            "One person · Added automatically (5 killmails with the pack)"
        )
        # Five killmails of the pack are too few for its own peak: the forum's, no share.
        assert rows["Sure"]["added"] == "auto" and rows["Sure"]["peak"] == "16–22"
        assert rows["Sure"]["peak_share"] is None and rows["Sure"]["peak_from"] == "forum"

        # Remove takes an automatic one off the list.
        gone = await (
            await client.post(url, json={"action": "ignore", "id": "996"}, headers=HEADERS)
        ).json()
        assert gone["auto"] == []
        rows = {p["name"] for p in (await (await client.get("/api/list762")).json())["pilots"]}
        assert "Sure" not in rows

        # The likely ones go to their suggested packs in one click, the rest is ignored in one.
        bad = await client.post(url, json={"action": "add_many", "ids": []}, headers=HEADERS)
        assert bad.status == 400
        added = await (
            await client.post(
                url, json={"action": "add_many", "ids": ["999", "997"]}, headers=HEADERS
            )
        ).json()
        assert [c["name"] for c in added["new"]] == ["Second", "Loner"]  # 997 has no suggestion
        left = await (
            await client.post(
                url, json={"action": "ignore_many", "ids": ["998", "997", "1"]}, headers=HEADERS
            )
        ).json()
        assert left["new"] == []
        review = json.loads((folder / REVIEW_FILE).read_text())
        assert review["added"]["999"]["pack"] == "Alpha01"
        assert review["ignored"] == ["996", "998", "997"]

        off = await (
            await client.post(url, json={"action": "auto", "on": False}, headers=HEADERS)
        ).json()
        assert off["auto_on"] is False
        assert json.loads((folder / REVIEW_FILE).read_text())["auto"] is False
    finally:
        await client.close()


async def test_pilots_are_moved_between_packs_of_one_owner(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", "long enough password", admin=False)
    folder, world, clock, alerts, watch = setup(tmp_path)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    url = "/api/roster-new"

    async def pilots():
        data = await (await client.get("/api/list762")).json()
        return {p["name"]: p for p in data["pilots"]}

    try:
        body = {"username": "viewer", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        move = {"action": "move", "name": "Alpha02", "pack": "Delta D11"}
        assert (await client.post(url, json=move, headers=HEADERS)).status == 403

        client.session.cookie_jar.clear()
        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        bad = {"action": "move", "name": "Alpha02", "pack": "Somebody else's"}
        assert (await client.post(url, json=bad, headers=HEADERS)).status == 400
        bad = {"action": "move", "name": "Nobody", "pack": "Delta D11"}
        assert (await client.post(url, json=bad, headers=HEADERS)).status == 404
        assert (await client.post(url, json=move, headers=HEADERS)).status == 200
        row = (await pilots())["Alpha02"]
        # The pack's corporation comes with it; the ship is the pilot's own.
        assert (row["pack"], row["corp"], row["corp_id"]) == ("Delta D11", "Delta Works", DELTA)
        assert row["moved_from"] == "Alpha01" and row["ship"] == "Scorpion Navy Issue"
        # The bot's daily check counts the pilot with the new pack.
        state = await watch.check()
        assert state["pilots"]["2"]["pack"] == "Delta D11"
        assert state["packs"]["Varek|Delta D11"]["status"] == "active"  # Alpha02's killmail

        # Dragging it back removes the note; the forum was never touched.
        back = {"action": "move", "name": "alpha02", "pack": "Alpha01"}
        assert (await client.post(url, json=back, headers=HEADERS)).status == 200
        row = (await pilots())["Alpha02"]
        assert row["pack"] == "Alpha01" and "moved_from" not in row
        assert json.loads((folder / REVIEW_FILE).read_text())["moved"] == {}
    finally:
        await client.close()


def hours_at(**counts):
    hours = [0.0] * 24
    for hour, count in counts.items():
        hours[int(hour.removeprefix("h"))] = count
    return hours


def test_peak_is_the_shortest_window_with_most_killmails():
    from wabot.roster_watch import peak_window

    # A regular player: a short window.
    assert peak_window(hours_at(h20=5, h21=6, h22=4, h3=1)) == ("20–23", 94)
    # A spread player: a longer one (70% of 20 = 14 killmails need 7 hours).
    spread = hours_at(**{f"h{h}": 2 for h in range(10, 20)})
    assert peak_window(spread) == ("10–17", 70)
    # Over midnight.
    assert peak_window(hours_at(h22=5, h23=4, h1=6, h12=1)) == ("22–02", 94)
    # One hour is enough: still two, the better pair, the earlier on a tie.
    assert peak_window(hours_at(h5=12)) == ("04–06", 100)
    # More than 12 hours for 70%: all day.
    assert peak_window([1.0] * 24) == ("all day", None)
    # Too few killmails: the count decides, not the weight.
    assert peak_window(hours_at(h5=9)) == ("", None)
    assert peak_window(hours_at(h5=3.0), kills=12) == ("04–06", 100)
    assert peak_window(hours_at(h5=30.0), kills=9) == ("", None)
    # Ties between windows of one length: more weight, then the earlier start.
    assert peak_window(hours_at(h5=10, h6=2, h4=1)) == ("05–07", 92)
    assert peak_window(hours_at(h5=10, h6=1, h4=1)) == ("04–06", 92)


def test_peaks_fit_and_profile_of_a_character():
    from wabot.roster_watch import _hours_of, peaks_fit, profile_of, profile_peak

    assert peaks_fit("20–02", "00–06") and not peaks_fit("08–14", "16–22")
    assert peaks_fit("", "16–22") and peaks_fit("16-22", "")
    assert peaks_fit("all day", "16–22") and peaks_fit("03–05", "all day")
    assert _hours_of("22–01") == {22, 23, 0} and _hours_of("all day") == set()
    mails = [kill(NOW + 5 * 3600 + n, ENEMY, (999, CORP_ONE, 17918)) for n in range(8)]
    mails += [kill(NOW + 6 * 3600 + n, (999, CORP_ONE, 670), ENEMY) for n in range(4)]
    mails.append(kill(NOW, ENEMY, (1, CORP_ONE, 17918)))  # not on this one
    profile = profile_of(999, mails, NOW)
    assert profile["kills"] == 12 and profile["ships"] == [[17918, 8], [670, 4]]
    assert (profile["peak"], profile["peak_share"]) == ("17–19", 100)
    assert profile["hours"][17] == 8
    # A profile saved with the old six-hour rule is worked out again from its hours.
    old = {"kills": 12, "hours": hours_at(h17=8, h18=4), "peak": "13–19"}
    assert profile_peak(old) == ("17–19", 100)


def test_older_killmails_count_less():
    from wabot.roster_watch import profile_of

    # 12 killmails at 03:00 half a year ago, 8 at 20:00 this month.
    mails = [kill(NOW - 180 * DAY - 9 * 3600 + n, ENEMY, (999, CORP_ONE, 1)) for n in range(12)]
    mails += [kill(NOW - 5 * DAY + 8 * 3600 + n, ENEMY, (999, CORP_ONE, 1)) for n in range(8)]
    profile = profile_of(999, mails, NOW)
    assert profile["kills"] == 20 and profile["hours"][3] < 2 and profile["hours"][20] > 7.5
    assert profile["peak"] == "19–21" and profile["peak_share"] == 84


async def test_daily_check_builds_peak_hours_of_listed_pilots_and_packs(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    # 12 killmails of the Alpha01 pack yesterday at 20:00 and 21:00; Delta D13 is on the
    # first one, so it is in Delta's zKillboard list as well: read and counted once.
    ids = list(range(400, 412))
    world["kills"] = {CORP_ONE: ids, DELTA: [400]}
    for n, kill_id in enumerate(ids):
        delta = [(3, DELTA, 587)] if kill_id == 400 else []
        world["mails"][kill_id] = kill(NOW - DAY + (8 + n % 2) * 3600, ENEMY, *FLEET, *delta)
    state = await watch.check()
    assert "char_asked" not in world  # nothing asked about single characters
    one = state["pilots"]["1"]
    assert one["hours_n"] == 12 and round(one["hours"][20] + one["hours"][21]) == 12
    assert (one["peak"], one["peak_share"], one["peak_kills"]) == ("20–22", 100, 12)
    delta = state["pilots"]["3"]
    assert delta["hours_n"] == 1 and delta["peak"] == ""  # too few to say
    # Both pilots are on every killmail: each counts once for the pack.
    pack = state["packs"]["Varek|Alpha01"]
    assert (pack["peak"], pack["peak_share"], pack["peak_kills"]) == ("20–22", 100, 12)
    assert state["packs"]["Varek|Delta D11"]["peak_kills"] == 1

    # Next day: older hours fade, six new killmails at 05:00, the old ones not again.
    clock[0] = NOW + DAY
    world["kills"][CORP_ONE] = ids + list(range(412, 418))
    for kill_id in range(412, 418):
        world["mails"][kill_id] = kill(NOW + DAY - 7 * 3600, ENEMY, *FLEET)
    state = await watch.check()
    one = state["pilots"]["1"]
    assert one["hours_n"] == 18 and one["hours_at"] == NOW + DAY
    assert 5.8 < one["hours"][20] < 6 and 5.9 < one["hours"][5] < 6
    assert (one["peak"], one["peak_share"]) == ("20–06", 100)
    assert state["pilots"]["3"]["hours_n"] == 1
    pack = state["packs"]["Varek|Alpha01"]
    assert pack["hours_n"] == 18 and 5.8 < pack["hours"][20] < 6 and pack["peak"] == "20–06"


async def test_history_pages_add_hours_only(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    stranger = (777, CORP_ONE, 670)  # not listed: no candidate from history
    world["pages"] = {CORP_ONE: {2: [100, *range(90, 79, -1)], 3: [70, 60, 50]}}
    for kill_id in range(80, 91):
        world["mails"][kill_id] = kill(NOW - 30 * DAY + 8 * 3600, ENEMY, *FLEET, stranger)
    world["mails"][85] = kill(NOW - DAY, ENEMY, *FLEET)  # newer than kill 100's time
    world["mails"][70] = kill(NOW - 40 * DAY + 8 * 3600, ENEMY, *FLEET)
    world["mails"][60] = kill(NOW - 100 * DAY, ENEMY, *FLEET)  # past 90 days: stop
    world["mails"][50] = kill(NOW - 120 * DAY, ENEMY, *FLEET)
    state = await watch.check()
    one = state["pilots"]["1"]
    # Kill 100 once (page one, and again on the shifted page 2), 80-90 and 70.
    assert one["hours_n"] == 13 and one["last_seen"] == NOW - 2 * DAY and one["kill"] == 100
    assert state["packs"]["Varek|Alpha01"]["hours_n"] == 13
    assert set(state["new"]) == {"999"} and state["changes"] == []
    assert "hunts" not in state["packs"]["Varek|Alpha01"]
    assert world["pages_asked"] == [(CORP_ONE, 2), (CORP_ONE, 3)]
    assert state["history_progress"] == {"corps": 2, "done": 2, "kills": 12}
    assert not watch.history_due()
    # Done: the next check asks for no older page.
    clock[0] = NOW + DAY
    await watch.check()
    assert len(world["pages_asked"]) == 2


async def test_history_keeps_to_its_budget_and_goes_on_between_checks(tmp_path, monkeypatch):
    from wabot import roster_watch

    monkeypatch.setattr(roster_watch, "HISTORY_KILLS_PER_RUN", 5)
    folder, world, clock, alerts, watch = setup(tmp_path)
    world["pages"] = {CORP_ONE: {2: list(range(90, 80, -1))}}
    for kill_id in range(81, 91):
        world["mails"][kill_id] = kill(NOW - 10 * DAY, ENEMY, *FLEET)
    state = await watch.check()
    assert state["pilots"]["1"]["hours_n"] == 1 + 5
    assert state["history_progress"] == {"corps": 2, "done": 0, "kills": 5}
    assert not watch.history_due()  # not before three hours
    clock[0] = NOW + 3 * 3600
    assert watch.history_due() and not watch.due()
    await watch._round()
    state = json.loads((folder / WATCH_FILE).read_text())
    assert state["pilots"]["1"]["hours_n"] == 11 and state["history_at"] == NOW + 3 * 3600
    assert state["history_progress"]["kills"] == 10 and watch.history_due() is False
    clock[0] = NOW + 6 * 3600
    await watch._round()  # page 3 is empty: done
    state = json.loads((folder / WATCH_FILE).read_text())
    assert state["history_progress"] == {"corps": 2, "done": 2, "kills": 10}
    assert state["pilots"]["1"]["hours_n"] == 11 and state["checked_at"] == NOW
    clock[0] = NOW + 9 * 3600
    assert not watch.history_due()


async def test_history_of_a_corporation_added_later_and_after_new_scoring(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    gamma = 98000103
    await watch.check()
    world["corps"][3] = gamma  # Delta D13's pack becomes a whole corporation on the site
    (folder / REVIEW_FILE).write_text(
        json.dumps({"corps": {str(gamma): {"owner": "Varek", "pack": "Delta D11"}}})
    )
    world["kills"][gamma] = [120]
    world["mails"][120] = kill(NOW, ENEMY, (3, gamma, 587))
    world["pages"] = {gamma: {2: [110]}}
    world["mails"][110] = kill(NOW - 5 * DAY, ENEMY, (3, gamma, 587), *FLEET)
    clock[0] = NOW + DAY
    state = await watch.check()
    assert state["history"][str(gamma)]["before"] == 120
    # Delta D13 gets 110 from the history; Alpha's pilots are not counted there twice.
    assert state["pilots"]["3"]["hours_n"] == 2 and state["pilots"]["1"]["hours_n"] == 1
    assert state["history_progress"]["done"] == state["history_progress"]["corps"]
    # New scoring rules read everything again: the history starts over.
    old = json.loads((folder / WATCH_FILE).read_text())
    old["scoring"] = SCORING - 1
    (folder / WATCH_FILE).write_text(json.dumps(old))
    clock[0] = NOW + 2 * DAY
    state = await watch.check()
    assert state["history"][str(gamma)]["kills"] == 1
    assert state["pilots"]["3"]["hours_n"] == 2


async def test_auto_add_checks_the_packs_own_peak(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    # The pack's own killmails say 20–22 (the forum still says 16–22); 999 flies with it
    # on six of them in its ship, but its own history is at 17:00-19:00.
    ids = list(range(400, 412))
    world["kills"] = {CORP_ONE: ids}
    for n, kill_id in enumerate(ids):
        extra = [(999, CORP_ONE, 17918)] if n < 6 else []
        world["mails"][kill_id] = kill(NOW - DAY + (8 + n % 2) * 3600, ENEMY, *FLEET, *extra)
    history(world, 999, 18, 17918)
    state = await watch.check()
    assert state["packs"]["Varek|Alpha01"]["peak"] == "20–22"
    assert state["profiles"]["999"]["peak"] == "17–19"
    assert state["auto"] == {} and state["new"]["999"]["same"] == {"Alpha01 (Varek)": 6}


async def test_list_rows_take_the_best_known_peak(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    state = json.loads((folder / WATCH_FILE).read_text())
    state["pilots"]["1"].update(peak="20–22", peak_share=80, peak_kills=12)
    state["pilots"]["2"].update(peak="03–05", peak_share=90, peak_kills=5)  # too few
    state["packs"]["Varek|Alpha01"].update(peak="19–23", peak_share=75, peak_kills=30)
    state["packs"]["Varek|Delta D11"].update(peak="01–03", peak_share=100, peak_kills=4)
    state["history_progress"] = {"corps": 2, "done": 1, "kills": 40}
    (folder / WATCH_FILE).write_text(json.dumps(state))
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        data = await (await client.get("/api/list762")).json()
        assert data["history"] == {"corps": 2, "done": 1, "kills": 40}
        rows = {p["name"]: p for p in data["pilots"]}
        got = {
            name: (r["peak"], r["peak_share"], r["peak_kills"], r["pack_peak"], r["peak_from"])
            for name, r in rows.items()
        }
        assert got == {
            "Alpha01": ("20–22", 80, 12, "19–23", "pilot"),  # its own killmails
            "Alpha02": ("19–23", 75, 30, "19–23", "pack"),  # too few of its own: the pack's
            "Delta D13": ("", None, None, "", "forum"),  # nothing known, no forum peak either
        }
        # Too few for the pack too: the forum's peak, without a share.
        state["packs"]["Varek|Alpha01"]["peak_kills"] = 9
        (folder / WATCH_FILE).write_text(json.dumps(state))
        rows = {p["name"]: p for p in (await (await client.get("/api/list762")).json())["pilots"]}
        assert (rows["Alpha02"]["peak"], rows["Alpha02"]["peak_share"]) == ("16–22", None)
        assert rows["Alpha02"]["peak_kills"] is None and rows["Alpha02"]["pack_peak"] == "16–22"
    finally:
        await client.close()


def history(world, char, hour, ship, count=12, first_id=5000):
    """Killmails of one character at one hour of the day (NOW is 12:00 UTC)."""
    ids = list(range(first_id, first_id + count))
    for n, kill_id in enumerate(ids):
        world["mails"][kill_id] = kill(
            NOW - DAY + (hour - 12) * 3600 + n, ENEMY, (char, CORP_ONE, ship)
        )
    world.setdefault("char_kills", {})[char] = ids


async def test_character_history_decides_and_describes(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    world["names"].update({998: "Second"})
    # Both fly with the Alpha01 pack (peak 16–22) in its ship on six killmails.
    for n in range(6):
        world["kills"][CORP_ONE].append(200 + n)
        world["mails"][200 + n] = kill(
            NOW - 3600 + n, ENEMY, *FLEET, (999, CORP_ONE, 17918), (998, CORP_ONE, 17918)
        )
    history(world, 999, 18, 17918)  # plays in the pack's hours
    history(world, 998, 4, 17918, first_id=6000)  # plays while the pack sleeps
    state = await watch.check()
    assert (
        state["profiles"]["999"]["peak"] == "17–19" and state["profiles"]["998"]["peak"] == "03–05"
    )
    # Seven killmails of the pack: too few for its own peak, the forum's 16–22 decides.
    assert state["packs"]["Varek|Alpha01"]["peak_kills"] == 7
    assert set(state["auto"]) == {"999"}  # the other one stays a suggestion
    assert state["new"]["998"]["same"] == {"Alpha01 (Varek)": 6}
    assert state["last_run"]["profiles"] == 2 and state["last_run"]["profiles_waiting"] == 0
    # Not read again before a week has passed.
    world["char_kills"] = {}
    clock[0] = NOW + DAY
    state = await watch.check()
    assert state["profiles"]["999"]["kills"] == 12 and state["last_run"]["profiles"] == 0

    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.link_folder = folder
    panel._type_names = lambda ids: {i: f"Ship {i}" for i in ids if i}
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        rows = {p["name"]: p for p in (await (await client.get("/api/list762")).json())["pilots"]}
        # The added character is described from its own killmails; the pack's hours stay known.
        newbie = rows["Newbie"]
        assert (newbie["ship"], newbie["peak"], newbie["pack_peak"]) == (
            "Ship 17918",
            "17–19",
            "16–22",
        )
        assert newbie["analysed"] == 12 and newbie["corp"] == "Example Corp One"
        new = (await (await client.get("/api/roster-new")).json())["new"]
        assert [(c["name"], c["ship"], c["peak"], c["pack_peak"], c["peak_fits"]) for c in new] == [
            ("Second", "Ship 17918", "03–05", "16–22", False)
        ]
    finally:
        await client.close()


async def test_pack_gets_its_usual_part_of_pochven_and_system(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    world["places"] = {
        30000001: ("Senda", "Veles"),
        30000002: ("Wirashoda", "Veles"),
        30000003: ("Kino", "Perun"),
    }
    where = {100: 30000001, 101: 30000001, 102: 30000002, 103: 30000003}
    world["kills"][CORP_ONE] = [100, 101, 102, 103, 104]
    for kill_id, system in where.items():
        world["mails"][kill_id] = {**kill(NOW - DAY, ENEMY, *FLEET), "solar_system_id": system}
    # One listed pilot alone is not the pack hunting.
    world["mails"][104] = {**kill(NOW - DAY, ENEMY, FLEET[0]), "solar_system_id": 30000003}
    state = await watch.check()
    pack = state["packs"]["Varek|Alpha01"]
    assert pack["area"] == "Veles" and pack["area_kills"] == 3 and pack["hunt_kills"] == 4
    assert pack["system"] == "Senda" and pack["system_kills"] == 2
    assert sorted(world["place_asked"]) == [30000001, 30000002, 30000003]
    # Next check: places are remembered, new killmails are added to the old ones.
    clock[0] = NOW + DAY
    world["kills"][CORP_ONE] = [100, 101, 102, 103, 104, 105, 106, 107]
    for kill_id in (105, 106, 107):
        world["mails"][kill_id] = {**kill(NOW, ENEMY, *FLEET), "solar_system_id": 30000003}
    state = await watch.check()
    pack = state["packs"]["Varek|Alpha01"]
    assert pack["area"] == "Perun" and pack["area_kills"] == 4 and pack["hunt_kills"] == 7
    assert pack["system"] == "Kino" and len(world["place_asked"]) == 3

    # The panel puts it on every pilot of the pack.
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "boss", "password": "long enough password"}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        data = await (await client.get("/api/list762")).json()
        golem = next(p for p in data["pilots"] if p["name"] == "Alpha01")
        assert golem["hunt_area"] == "Perun" and golem["hunt_system"] == "Kino"
        assert golem["hunt_kills"] == 7 and golem["hunt_area_kills"] == 4
        other = next(p for p in data["pilots"] if p["name"] == "Delta D13")
        assert "hunt_area" not in other
    finally:
        await client.close()


async def test_a_failed_check_is_tried_again_the_same_day(tmp_path):
    """Fix plan, package 5: after 30 min, 1 h and 2 h, then the next day."""
    folder, world, clock, alerts, watch = setup(tmp_path)

    class Broken(FakeApi):
        async def affiliation(self, ids):
            watch.stop()
            raise RuntimeError("HTTP 502 from esi.evetech.net")

    watch.api_factory = lambda: Broken(world)
    await watch.run()
    clock[0] += 29 * 60
    assert not watch.due()
    clock[0] += 2 * 60
    assert watch.due()


async def test_a_damaged_state_file_falls_back_to_its_last_good_copy(tmp_path):
    """Audit 2: one bad write does not wipe the automatically added characters."""
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    clock[0] += 60
    await watch.check()  # the second write keeps the first as .bak
    good = json.loads((folder / WATCH_FILE).read_text())
    (folder / WATCH_FILE).write_text('{"pilots": {"1": ')  # cut off
    clock[0] += 60
    state = await watch.check()
    assert state["pilots"].keys() == good["pilots"].keys()
    assert (folder / (WATCH_FILE + ".broken")).exists()


async def test_a_killmail_esi_did_not_return_is_read_next_time(tmp_path):
    # Audit 3 (M9): it is asked for again by ID; the cursor does not go back, so the
    # killmails that were read are not counted a second time.
    folder, world, clock, alerts, watch = setup(tmp_path)
    world["kills"][CORP_ONE] = [100, 101, 102]
    world["mails"][101] = kill(NOW - DAY, ENEMY, *FLEET, (998, CORP_ONE, 17918))
    world["mails"][102] = kill(NOW - DAY + 60, ENEMY, *FLEET, (997, CORP_ONE, 17918))
    real = FakeApi.killmail

    class Flaky(FakeApi):
        async def killmail(self, kill_id, hash_):
            if kill_id == 101:
                raise RuntimeError("HTTP 502")
            return await real(self, kill_id, hash_)

    watch.api_factory = lambda: Flaky(world)
    state = await watch.check()
    assert state["cursor"][str(CORP_ONE)] == 102
    assert state["kill_retry"][str(CORP_ONE)] == [[101, "h", 1]]
    assert "998" not in state["new"] and state["new"]["997"]["kills"] == 1
    watch.api_factory = lambda: FakeApi(world)
    clock[0] += 60
    state = await watch.check()
    assert state["cursor"][str(CORP_ONE)] == 102
    assert "998" in state["new"]
    assert state["new"]["997"]["kills"] == 1  # read once, not twice
    assert not state["kill_retry"]


async def test_a_killmail_that_keeps_failing_is_given_up(tmp_path):
    from wabot.roster_watch import KILL_RETRIES

    folder, world, clock, alerts, watch = setup(tmp_path)
    world["kills"][CORP_ONE] = [100, 101]

    class Broken(FakeApi):
        async def killmail(self, kill_id, hash_):
            if kill_id == 101:
                raise RuntimeError("HTTP 502")
            return await FakeApi.killmail(self, kill_id, hash_)

    watch.api_factory = lambda: Broken(world)
    for _ in range(KILL_RETRIES):
        state = await watch.check()
        clock[0] += 60
    assert not state["kill_retry"]


@needs_node
def test_peak_is_shown_with_its_share():
    code = _function("peakText") + (
        ";console.log(JSON.stringify([peakText('20–23', 72), peakText('16–22', null),"
        " peakText('all day', null), peakText('', null), peakText('04–06', 0)]));"
    )
    assert _node(code) == ["20–23 · 72%", "16–22", "all day", "", "04–06 · 0%"]


@needs_node
def test_peak_texts_are_translated():
    texts = [
        "all day",
        "From 12 killmails",
        "From the forum",
        "From the pack's 30 killmails",
        "TZ all day · fits pack 20–23 · 72%",
        "Peak history: 12 of 40 corporations read (last 90 days) · 3000 killmails",
    ]
    assert _translate("ru", texts) == [
        "весь день",
        "По 12 киллмейлам",
        "С форума",
        "По 30 киллмейлам пачки",
        "ТЗ весь день · совпадает с пачкой (20–23 · 72%)",
        "История пиков: прочитано 12 из 40 корп (последние 90 дней) · 3000 киллмейлов",
    ]
    assert _translate("zh", texts[:4]) == ["全天", "根据 12 条 KM", "来自论坛", "根据该组 30 条 KM"]


async def test_unreadable_killmails_are_read_again_next_check(tmp_path):
    """A history whose killmails ESI did not give is not kept as read for a week."""
    folder, world, clock, alerts, watch = setup(tmp_path)
    for n in range(6):
        world["kills"][CORP_ONE].append(200 + n)
        world["mails"][200 + n] = kill(NOW - 3600 + n, ENEMY, *FLEET, (998, CORP_ONE, 17918))
    world["char_kills"] = {998: [9100, 9101]}  # ids ESI does not know (KeyError below)
    state = await watch.check()
    assert "998" not in state["profiles"] and state["last_run"]["profiles"] == 2
    history(world, 998, 4, 17918, first_id=6000)
    clock[0] = NOW + DAY
    state = await watch.check()
    assert state["profiles"]["998"]["kills"] == 12
