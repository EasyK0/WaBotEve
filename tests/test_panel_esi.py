"""EVE characters, who sees whom on the map, statuses and the Activity window (2.13.0)."""

import asyncio
import base64
import json
import random
import time

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from fake_eve import CLIENT, HELIOS, JITA, KINO, LESHAK, NAMES, NIARJA, SECRET, FakeEve, key
from panel_accounts import roles_of, set_user, store_at

from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users
from wabot.panel_esi import FEATURES, scopes_of
from wabot.panel_names import NameCache, Names

HEADERS = {"X-Wabot-Panel": "1"}
DAY = 86400
NOW = 1_797_950_000.0  # 2026-12-22, afternoon in EVE
PASSWORD = "correct horse battery"
ACCOUNTS = {"boss": None, "mira": "trusted", "plus": "trusted+", "mod": "editor", "low": "user"}
MAP_SCOPES = scopes_of(["map"])


class Site:
    """The panel with EVE replaced, and one browser per account."""

    def __init__(self, panel, server, clock):
        self.panel, self.server, self.clock = panel, server, clock
        self.eve = FakeEve(panel.clock)
        panel.esi.http = self.eve.http
        self.browsers = {}

    async def as_(self, name) -> TestClient:
        if name not in self.browsers:
            browser = TestClient(self.server)
            body = {"username": name, "password": PASSWORD}
            answer = await browser.post("/api/login", json=body, headers=HEADERS)
            assert answer.status == 200
            self.browsers[name] = browser
        return self.browsers[name]

    async def get(self, name, path, status=200, **headers):
        answer = await (await self.as_(name)).get(path, headers=headers)
        assert answer.status == status, await answer.text()
        return await answer.json()

    async def send(self, name, method, path, body=None, status=200, **headers):
        browser = await self.as_(name)
        answer = await browser.request(method, path, json=body, headers={**HEADERS, **headers})
        assert answer.status == status, await answer.text()
        return await answer.json()

    async def connect(self, name, number, character=None, status=200, **known):
        if character:
            self.eve.pilot(number, character, **known)
        url = (await self.send(name, "POST", "/api/esi/login", {"features": ["map"]}))["url"]
        back = self.eve.opened(url, number)
        return await self.send(name, "POST", "/api/esi/finish", back, status)

    async def approve(self, *names, **rights):
        """Fleet map (approved=) and FC (fc=) given or taken by the admin."""
        for right, on in (rights or {"approved": True}).items():
            role = {"approved": "fleet", "fc": "fc"}[right]
            await self.give("boss", role, *names, on=on)

    async def give(self, who, role, *names, on=True, status=200):
        body = {"role": role, "on": on, "users": list(names)}
        return await self.send(who, "PUT", "/api/users-roles", body, status)

    async def pass_time(self, seconds, step=60):
        """Time goes on with a round of questions every `step` seconds."""
        for _ in range(int(seconds // step)):
            self.clock[0] += step
            await self.panel.esi.round()

    async def seen(self, name) -> dict:
        """{character: row} on the map of `name`."""
        return {r["character"]: r for r in (await self.get(name, "/api/players"))["players"]}

    def entry(self, name) -> dict:
        return self.panel.store.account(name)


@pytest_asyncio.fixture
async def site(tmp_path):
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "esi.key").write_text(base64.b64encode(b"k" * 32).decode(), encoding="ascii")
    store = store_at(tmp_path / "panel-auth.json")
    for name in ACCOUNTS:
        set_user(store, name, PASSWORD, admin=name == "boss")
    users = load_users(store)
    for name, role in ACCOUNTS.items():
        if role not in (None, "trusted"):
            users[name]["roles"] = roles_of(role)
    save_users(store, users)
    clock = [NOW]

    async def names(ids):
        return Names({i: NAMES.get(i, f"#{i}") for i in ids})

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "panel-auth.json",
        control_path=tmp_path / "request",
        audit_path=tmp_path / "audit.log",
        options_path=tmp_path / "options.json",
        link_folder=tmp_path / "panel",
        esi_key_path=tmp_path / "esi.key",
        names=NameCache(None, fetch=names),
        clock=lambda: clock[0],
    )
    server = TestServer(create_app(panel))
    await server.start_server()
    found = Site(panel, server, clock)
    body = {"client_id": CLIENT, "secret": SECRET, "groups": []}
    await found.send("boss", "PUT", "/api/admin-esi", body)
    yield found
    for browser in found.browsers.values():
        await browser.close()
    await server.close()


# Who sees whom -------------------------------------------------------------------------


async def test_without_a_shared_position_nobody_is_sent(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.approve("mira", "plus")
    for name in ("plus", "mod", "low"):
        answer = await site.get(name, "/api/players")
        assert answer["you"] == "none" and answer["players"] == []
        assert "Mira" not in json.dumps(answer)


async def test_an_unapproved_player_gets_only_their_own_character(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira")
    answer = await site.get("plus", "/api/players")
    assert answer["you"] == "waiting"
    assert [(p["character"], p["system"]) for p in answer["players"]] == [("Orin Vask", "Kino")]
    assert list(await site.seen("mira")) == ["Mira Vexx"]  # and nobody sees them


async def test_approved_players_see_each_other(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask", system=NIARJA, ship=HELIOS)
    await site.approve("mira", "plus")
    row = (await site.seen("mira"))["Orin Vask"]
    assert (row["system"], row["ship"], row["status"]) == ("Niarja", "Helios", "online")
    assert row["at"] == NOW and row["pochven"] is True
    assert "player" not in row  # whose login it is stays with the admin and FCs


@pytest.mark.parametrize("viewer", ["mira", "plus", "mod"])
async def test_the_normal_view_has_no_invisible_and_no_offline_player(site, viewer):
    others = [n for n in ("mira", "plus", "mod", "low") if n != viewer]
    await site.connect(viewer, 1, "Viewer")
    for number, name in enumerate(others, 2):
        await site.connect(name, number, f"Pilot {name}", online=number != 2)
    await site.approve(*others, viewer)
    await site.send(others[1], "PUT", "/api/me/status", {"status": "invisible"})
    answer = await site.get(viewer, "/api/players")
    assert {p["character"] for p in answer["players"]} == {"Viewer", f"Pilot {others[2]}"}
    assert f"Pilot {others[0]}" not in json.dumps(answer)
    assert f"Pilot {others[1]}" not in json.dumps(answer)
    assert set(answer) == {"you", "full", "outage", "players", "version"}  # and no counts


async def test_invisible_works_at_once_and_looks_like_logging_out(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    assert "Orin Vask" in await site.seen("mira")
    await site.send("plus", "PUT", "/api/me/status", {"status": "invisible"})
    invisible = await site.get("mira", "/api/players")
    await site.send("plus", "PUT", "/api/me/status", {"status": "online"})
    site.eve.pilots[2]["online"] = False
    site.panel.esi.live[2].online_due = 0
    await site.panel.esi.round()
    assert await site.get("mira", "/api/players") == invisible


async def test_movement_of_an_invisible_player_changes_nothing_for_others(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    await site.send("plus", "PUT", "/api/me/status", {"status": "invisible"})
    before = await site.get("mira", "/api/players")
    c = site.panel.esi.characters[2]
    c.system_id, c.place_at = NIARJA, NOW + 30
    path = f"/api/players?since={before['version']}"
    assert await site.get("mira", path) == {"version": before["version"], "same": True}


async def test_the_online_list_of_the_chat_leaves_invisible_out(site):
    await site.get("mira", "/api/chat")
    assert (await site.get("plus", "/api/chat"))["online"] == ["mira", "plus"]
    await site.send("mira", "PUT", "/api/me/status", {"status": "invisible"})
    for name in ("plus", "mira"):
        answer = await site.get(name, "/api/chat")
        assert answer["online"] == ["plus"] and list(answer["online_avatars"]) == ["plus"]
    assert "invisible" not in json.dumps(await site.get("plus", "/api/chat"))


async def test_offline_and_invisible_viewers_still_see_the_others(site):
    await site.connect("mira", 1, "Mira Vexx", online=False)
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    await site.send("mira", "PUT", "/api/me/status", {"status": "invisible"})
    seen = await site.seen("mira")
    assert "Orin Vask" in seen and seen["Mira Vexx"]["status"] == "offline"


async def test_a_player_sees_all_their_own_characters_and_others_only_one(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("mira", 11, "Mira Hauler", online=False, system=JITA, ship=HELIOS)
    await site.connect("mira", 12, "Mira Scout", system=NIARJA)
    await site.connect("plus", 2, "Orin Vask")
    await site.connect("plus", 21, "Orin Alt", online=False)
    await site.approve("plus")
    own = {"Mira Vexx", "Mira Hauler", "Mira Scout"}
    assert set(await site.seen("mira")) == own  # not approved yet: only their own
    await site.approve("mira")
    seen = await site.seen("mira")
    assert set(seen) == own | {"Orin Vask"}
    hauler = seen["Mira Hauler"]
    assert (hauler["status"], hauler["system"], hauler["ship"]) == ("offline", "Jita", "Helios")
    assert {name for name, row in seen.items() if row.get("you")} == own
    others = await site.seen("plus")
    assert len(others) == 3 and "Mira Hauler" not in others  # one of mira's, and in game
    await site.send("mira", "PUT", "/api/me/status", {"status": "invisible"})
    assert (await site.seen("mira"))["Mira Scout"]["status"] == "invisible"
    assert set(await site.seen("plus")) == {"Orin Vask", "Orin Alt"}


async def test_an_own_character_without_a_login_stays_on_the_own_map(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("mira", 11, "Mira Hauler")
    site.panel.esi.characters[11].needs_login = 1
    seen = await site.seen("mira")
    assert (seen["Mira Vexx"]["status"], seen["Mira Hauler"]["status"]) == ("online", "nodata")


async def test_admin_and_fc_see_every_character(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("mira", 11, "Mira Hauler", online=False, system=JITA)
    await site.connect("plus", 2, "Orin Vask", system=NIARJA)  # not approved
    await site.send("mira", "PUT", "/api/me/status", {"status": "invisible"})
    await site.approve("low", fc=True)
    for name in ("boss", "low"):  # neither has a character
        answer = await site.get(name, "/api/players")
        assert answer["full"] is True and answer["you"] == "none"
        rows = {p["character"]: p for p in answer["players"]}
        assert rows["Mira Vexx"]["status"] == "invisible"
        assert rows["Mira Vexx"]["system"] == "Kino" and rows["Mira Vexx"]["at"] == NOW
        assert rows["Mira Hauler"]["status"] == "offline"
        assert rows["Mira Hauler"]["system"] == "Jita"  # the last one
        assert rows["Orin Vask"]["approved"] is False
        assert rows["Orin Vask"]["player"] == "plus"


async def test_fc_is_only_about_the_map(site):
    before = await site.get("low", "/api/me")
    await site.approve("low", fc=True)
    after = await site.get("low", "/api/me")
    assert after.pop("sees_everyone") is True and before.pop("sees_everyone") is False
    assert [r["id"] for r in after.pop("roles")] == ["fc"] and before.pop("roles") == []
    assert set(after.pop("tabs")) - set(before.pop("tabs")) == {"fc"}
    assert after == before
    await site.get("low", "/api/users", 403)
    assert "fleet" not in site.entry("low")["roles"]


async def test_view_as_shows_what_the_role_would_see(site):
    await site.connect("mira", 1, "Mira Vexx")
    answer = await site.get("boss", "/api/players", **{"X-Wabot-View-As": "fleet"})
    assert answer["full"] is False and answer["players"] == []
    await site.get("boss", "/api/activity", 403, **{"X-Wabot-View-As": "fleet"})
    # The admin's own character does not open the map for a role that does not (2.16.0).
    await site.connect("boss", 9, "Boss Man")
    await site.approve("mira")
    for role, you, seen in (("-", "waiting", 1), ("live", "waiting", 1), ("fleet", "ok", 2)):
        answer = await site.get("boss", "/api/players", **{"X-Wabot-View-As": role})
        assert (answer["you"], len(answer["players"])) == (you, seen), role


async def test_a_role_that_opens_the_map_later_counts_from_that_day(site):
    body = {"name": "Scout", "tabs": ["market"]}
    roles = (await site.send("boss", "POST", "/api/roles", body))["roles"]
    key = next(key for key, role in roles.items() if role["name"] == "Scout")
    await site.give("boss", key, "low")
    site.clock[0] += 100
    await site.connect("low", 3, "Low Man")
    site.clock[0] += 100
    body = {"name": "Scout", "tabs": ["market", "approved"]}
    await site.send("boss", "PUT", f"/api/roles/{key}", body)
    row = (await site.get("boss", "/api/activity"))["rows"][0]
    assert row["reasons"] == [] and site.entry("low")["roles"][key] == NOW + 200
    # A second role with the map does not start the time again, a gap does.
    site.clock[0] += 100
    await site.approve("low")
    assert site.entry("low")["roles"]["fleet"] == NOW + 200
    await site.give("boss", key, "low", on=False)
    await site.approve("low", approved=False)
    await site.approve("low")
    assert site.entry("low")["roles"] == {"fleet": NOW + 300}


async def test_the_shown_character_stays_while_it_is_in_game(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Outside", system=JITA, last_login="2026-12-22T15:00:00Z")
    await site.connect("plus", 3, "Inside", system=KINO, last_login="2026-12-22T09:00:00Z")
    await site.approve("mira", "plus")
    assert set(await site.seen("mira")) == {"Mira Vexx", "Inside"}  # Pochven first
    site.panel.esi.characters[3].system_id = JITA
    assert set(await site.seen("mira")) == {"Mira Vexx", "Inside"}  # kept
    site.panel.esi.characters[3].online = False
    assert set(await site.seen("mira")) == {"Mira Vexx", "Outside"}


# Rights --------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["mira", "plus", "mod", "low"])
async def test_nobody_gives_themselves_a_map_role_and_only_an_admin_gives_fc(site, name):
    await site.approve("low", fc=True)
    before = site.entry(name)["roles"]
    for role in ("fleet", "fc"):
        await site.give(name, role, name, status=403)
    await site.give(name, "fc", "mira", status=403)
    assert site.entry(name)["roles"] == before and "fc" not in site.entry("mira")["roles"]
    await site.get(name, "/api/admin-esi", 403)


async def test_a_moderator_gives_and_takes_the_fleet_map_and_it_is_logged(site):
    for name in ("plus", "low"):
        await site.give(name, "fleet", "mira", status=403)
    await site.give("mod", "fleet", "mira")
    assert site.entry("mira")["roles"]["fleet"] == NOW
    await site.give("mod", "fleet", "mira", on=False)
    assert "fleet" not in site.entry("mira")["roles"]
    log = (await site.get("boss", "/api/users"))["map_rights_log"]
    assert [(e["admin"], e["account"], e["what"], e["given"]) for e in log] == [
        ("mod", "mira", "approved", False),
        ("mod", "mira", "approved", True),
    ]


async def test_taking_a_right_away_works_on_an_open_map(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    assert len(await site.seen("mira")) == 2
    await site.approve("mira", approved=False)
    assert list(await site.seen("mira")) == ["Mira Vexx"]
    assert list(await site.seen("plus")) == ["Orin Vask"]
    await site.approve("low", fc=True)
    assert len(await site.seen("low")) == 2
    await site.get("low", "/api/activity")
    await site.approve("low", fc=False)
    assert await site.seen("low") == {}
    await site.get("low", "/api/activity", 403)


async def test_rights_are_off_at_first_and_changes_are_logged_for_admins(site):
    rows = {u["username"]: u for u in (await site.get("boss", "/api/users"))["users"]}
    assert not any({"fleet", "fc"} & set(u["roles"]) for u in rows.values())
    await site.approve("mira", approved=True, fc=True)
    await site.approve("mira", fc=False)
    log = (await site.get("boss", "/api/users"))["map_rights_log"]
    assert [(e["account"], e["what"], e["given"]) for e in log] == [
        ("mira", "fc", False),
        ("mira", "fc", True),
        ("mira", "approved", True),
    ]
    assert log[0]["admin"] == "boss" and log[0]["at"] == NOW
    seen_by_moderator = await site.get("mod", "/api/users")
    assert seen_by_moderator["map_rights_log"] == []
    assert not any("characters" in u for u in seen_by_moderator["users"])


async def test_a_wrong_right_is_refused(site):
    good = {"role": "fc", "on": True, "users": ["mira"]}
    for wrong in ({"on": "yes"}, {"on": 1}, {"users": []}, {"users": "mira"}, {"users": [1]}):
        await site.send("boss", "PUT", "/api/users-roles", {**good, **wrong}, 400)
    for wrong in ({"role": "admin"}, {"role": ["fc"]}, {"role": None}):
        await site.send("boss", "PUT", "/api/users-roles", {**good, **wrong}, 400)
    nobody = {**good, "users": ["mira", "nobody"]}  # all of them or none
    await site.send("boss", "PUT", "/api/users-roles", nobody, 404)
    assert "fc" not in site.entry("mira")["roles"]


async def test_approved_stays_when_the_character_changes(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.approve("mira", approved=True, fc=True)
    site.clock[0] += 60
    await site.send("mira", "DELETE", "/api/esi/1")
    await site.connect("mira", 2, "Mira Two")
    assert {"fleet", "fc"} <= set(site.entry("mira")["roles"])
    row = (await site.get("boss", "/api/activity"))["rows"][0]
    assert {"key": "changed", "who": "Mira Two"} in row["reasons"]


# Connecting ----------------------------------------------------------------------------


async def test_map_asks_for_its_three_scopes_and_nothing_else(site):
    assert set(FEATURES) == {"map"}
    answer = await site.send("mira", "POST", "/api/esi/login", {"features": ["map"]})
    asked = answer["url"].split("scope=")[1].split("&")[0].split("+")
    assert asked == [
        "esi-location.read_location.v1",
        "esi-location.read_online.v1",
        "esi-location.read_ship_type.v1",
    ]
    for features in ([], ["skills"], "map", None):
        await site.send("mira", "POST", "/api/esi/login", {"features": features}, 400)


@pytest.mark.parametrize("missing", MAP_SCOPES)
async def test_all_three_permissions_are_needed(site, missing):
    site.eve.pilot(1, "Mira Vexx")
    site.eve.scopes = [scope for scope in MAP_SCOPES if scope != missing]
    answer = await site.connect("mira", 1, status=400)
    assert "all the permissions" in answer["error"]
    assert not site.panel.esi.characters and len(site.eve.revoked) == 1


async def test_the_login_state_works_once_and_for_one_account(site):
    site.eve.pilot(1, "Mira Vexx")

    async def start():
        url = (await site.send("mira", "POST", "/api/esi/login", {"features": ["map"]}))["url"]
        return site.eve.opened(url, 1)

    back = await start()
    await site.send("plus", "POST", "/api/esi/finish", back, 400)
    await site.send("mira", "POST", "/api/esi/finish", back, 400)  # used up by that try
    back = await start()
    site.clock[0] += 16 * 60
    await site.send("mira", "POST", "/api/esi/finish", back, 400)
    back = await start()
    await site.send("mira", "POST", "/api/esi/finish", back)
    await site.send("mira", "POST", "/api/esi/finish", back, 400)


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://evil.example"},
        {"aud": ["another-app", "EVE Online"]},
        {"aud": CLIENT},
        {"exp": NOW - 1},
        {"sub": "CORPORATION:EVE:1"},
    ],
)
async def test_a_token_that_is_not_for_this_panel_is_refused(site, claims):
    site.eve.pilot(1, "Mira Vexx")
    site.eve.claims = claims
    await site.connect("mira", 1, status=400)
    assert not site.panel.esi.characters


async def test_a_token_signed_by_someone_else_is_refused(site):
    site.eve.pilot(1, "Mira Vexx")
    site.eve.private = key(1)
    await site.connect("mira", 1, status=400)
    assert not site.panel.esi.characters


async def test_the_way_back_from_eve(site):
    browser = await site.as_("mira")
    answer = await browser.get("/esi/callback?code=abc.d&state=xy-z", allow_redirects=False)
    assert (answer.status, answer.headers["Location"]) == (302, "/#esi=abc.d&xy-z")
    for query in ("error=access_denied", "code=%3Cscript%3E&state=x", ""):
        answer = await browser.get("/esi/callback?" + query, allow_redirects=False)
        assert answer.headers["Location"] == "/#esi=none"


async def test_five_characters_and_one_account_each(site):
    for number in range(1, 6):
        await site.connect("mira", number, f"Mira {number}")
    assert "At most 5" in (await site.connect("mira", 6, "Mira 6", status=400))["error"]
    assert "another account" in (await site.connect("plus", 1, status=400))["error"]
    assert site.panel.esi.characters[1].account == "mira"


async def test_disconnecting_deletes_the_login_position_and_ship(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.send("plus", "DELETE", "/api/esi/1", status=404)
    answer = await site.send("mira", "DELETE", "/api/esi/1")
    assert answer["characters"] == [] and len(site.eve.revoked) == 1
    rows = site.panel.store.db.execute("SELECT count(*) FROM esi_characters").fetchone()
    assert rows == (0,)
    await site.panel.esi.round()
    assert not site.panel.esi.characters


async def test_logins_are_encrypted_and_never_shown(site):
    await site.connect("mira", 1, "Mira Vexx")
    token = f"refresh-1-{'+'.join(MAP_SCOPES)}"
    stored = site.panel.store.db.execute("SELECT token FROM esi_characters").fetchone()[0]
    assert b"refresh" not in stored
    assert site.panel.esi.decrypt(stored, "token:1") == token
    assert site.panel.esi.decrypt(stored, "token:2") is None  # not another character's
    options = json.dumps(site.panel.options())
    assert SECRET not in options
    shown = []
    for path in ("/api/users", "/api/admin-esi", "/api/players", "/api/activity", "/api/audit"):
        shown.append(json.dumps(await site.get("boss", path)))
    shown.append(json.dumps(await site.get("mira", "/api/esi")))
    sealed = site.panel.options()["esi"]["secret"]
    for secret in ("refresh-1", SECRET, sealed, site.panel.esi.live[1].access):
        assert not any(secret in text for text in shown)
    assert "refresh-1" not in repr(site.panel.esi.characters[1])


async def test_without_a_key_file_nothing_can_be_connected(site):
    site.panel.esi_key_path.unlink()
    assert (await site.get("mira", "/api/esi"))["ready"] is False
    await site.send("mira", "POST", "/api/esi/login", {"features": ["map"]}, 503)


async def test_the_admin_hears_about_a_player_who_waits(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.approve("mira")
    await site.connect("mira", 2, "Mira Two")
    alerts = list((site.panel.link_folder / "admin-alerts").glob("*.json"))
    assert len(alerts) == 1
    assert "mira connected the character Mira Vexx" in alerts[0].read_text(encoding="utf-8")
    await site.approve("low", fc=True)  # an FC sees everybody already
    await site.connect("low", 3, "Low Man")
    assert len(list((site.panel.link_folder / "admin-alerts").glob("*.json"))) == 1


# What EVE answers ------------------------------------------------------------------------


async def test_changes_come_without_a_new_page(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    version = (await site.get("mira", "/api/players"))["version"]
    site.eve.pilots[2].update(system=NIARJA, ship=HELIOS)
    await site.pass_time(10, 10)
    await site.send("plus", "PUT", "/api/me/status", {"status": "idle"})
    answer = await site.get("mira", f"/api/players?since={version}")
    row = next(p for p in answer["players"] if p["character"] == "Orin Vask")
    assert (row["system"], row["ship"], row["status"]) == ("Niarja", "Helios", "idle")
    site.eve.pilots[2]["online"] = False
    await site.pass_time(60)
    assert "Orin Vask" not in await site.seen("mira")
    assert (await site.seen("boss"))["Orin Vask"]["system"] == "Niarja"


@pytest.mark.parametrize("status", [500, 502, 504, 420, 429])
async def test_an_outage_is_said_and_nobody_goes_offline(site, status):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    await site.pass_time(60)
    good = site.clock[0]
    site.eve.status, site.eve.headers = status, {"Retry-After": "30"}
    await site.pass_time(8 * DAY, 6 * 3600)
    answer = await site.get("mira", "/api/players")
    assert answer["outage"] == good
    assert {p["character"]: p["status"] for p in answer["players"]} == {
        "Mira Vexx": "online",
        "Orin Vask": "online",
    }
    activity = await site.get("boss", "/api/activity")
    assert activity["outage"] == good
    for row in activity["rows"]:
        assert row["known"] is False and row["playing"] is None
        assert not {"no_login", "watching"} & {r["key"] for r in row["reasons"]}
    site.eve.status = None
    await site.pass_time(1000, 500)
    assert (await site.get("mira", "/api/players"))["outage"] is None


async def test_esi_is_left_alone_as_long_as_it_asks(site):
    await site.connect("mira", 1, "Mira Vexx")
    site.eve.status, site.eve.headers = 429, {"Retry-After": "300"}
    await site.pass_time(60)
    asked = len(site.eve.asked)
    await site.pass_time(240)
    assert len(site.eve.asked) == asked
    await site.pass_time(120)
    assert len(site.eve.asked) > asked


async def test_the_place_is_only_asked_for_in_game(site):
    await site.connect("mira", 1, "Mira Vexx", online=False)
    assert site.panel.esi.characters[1].system_id == KINO  # once, for the last place
    site.eve.asked.clear()
    await site.pass_time(300, 10)
    assert {path.split("/")[-2] for path in site.eve.asked} == {"online"}
    assert len(site.eve.asked) == 5


async def test_a_login_taken_back_in_eve_is_no_data_not_offline(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    site.eve.refused.add(2)
    await site.pass_time(60)
    assert "Orin Vask" not in await site.seen("mira")
    row = (await site.seen("boss"))["Orin Vask"]
    assert row["status"] == "nodata" and row["system"] == "Kino"
    answer = await site.get("plus", "/api/players")  # no shared position: sees nobody
    assert answer["you"] == "login" and answer["players"] == []
    assert (await site.get("plus", "/api/esi"))["characters"][0]["needs_login"] is True
    site.eve.refused.clear()
    connected = site.panel.esi.characters[2].connected_at
    await site.connect("plus", 2)
    assert "Orin Vask" in await site.seen("mira")
    assert site.panel.esi.characters[2].connected_at == connected


async def test_a_sold_character_needs_a_new_login(site):
    await site.connect("mira", 1, "Mira Vexx")
    site.eve.pilots[1]["owner"] = "somebody-else"
    await site.pass_time(1300)
    assert site.panel.esi.characters[1].needs_login is True


async def test_a_restart_keeps_the_characters(site):
    await site.connect("mira", 1, "Mira Vexx")
    esi = site.panel.esi
    before = esi.characters[1]
    esi._chars = None
    assert esi.characters[1] == before and before.ship_type_id == LESHAK


# Statuses --------------------------------------------------------------------------------


async def test_the_status_is_kept_with_the_account(site):
    assert (await site.get("mira", "/api/me"))["status"] == "online"
    for status in ("idle", "dnd", "invisible", "online", "dnd"):
        await site.send("mira", "PUT", "/api/me/status", {"status": status})
        assert (await site.get("mira", "/api/me"))["status"] == status
    await site.send("mira", "POST", "/api/logout")
    del site.browsers["mira"]
    assert (await site.get("mira", "/api/me"))["status"] == "dnd"
    await site.send("mira", "PUT", "/api/me/status", {"status": "offline"}, 400)


async def test_do_not_disturb_gets_no_push(site, monkeypatch):
    sent = []

    class Center:
        enabled = True

        def subscribed(self):
            return {"mira", "plus"}

        def notify(self, users, item):
            sent.append(sorted(users))

    monkeypatch.setattr(site.panel, "push_center", Center)
    await site.send("mira", "PUT", "/api/me/status", {"status": "dnd"})
    ping = {"kind": "fight", "system": "Kino"}
    message = {"id": 1, "user": "boss", "name": "boss", "text": "", "ping": ping, "at": NOW}
    site.panel._push_message(message, "map")
    assert sent == [["plus"]]
    for number, owner in enumerate(("mira", "plus")):
        site.panel._push_answer({**message, "id": number, "user": owner}, "boss", "omw")
    assert sent == [["plus"], ["plus"]]
    await site.send("mira", "POST", "/api/push/test", {}, 409)


# Activity --------------------------------------------------------------------------------


async def activity_row(site, name="mira"):
    answer = await site.get("boss", "/api/activity")
    return next(r for r in answer["rows"] if r["account"] == name)


@pytest.mark.parametrize("name", ["mira", "plus", "mod", "low"])
async def test_activity_is_for_admins_and_fcs(site, name):
    await site.approve(name)
    await site.get(name, "/api/activity", 403)
    await site.approve(name, fc=True)
    await site.get(name, "/api/activity")


async def test_time_in_game_is_counted_once_per_player(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("mira", 2, "Mira Two")
    await site.pass_time(3600)
    row = await activity_row(site)
    assert row["online7"] == row["online30"] == 3600
    site.eve.status = 502
    await site.pass_time(3600)
    site.eve.status = None
    await site.pass_time(600)
    assert 3600 <= (await activity_row(site))["online7"] <= 4200  # the hole is not counted


async def test_old_numbers_go_after_thirty_days(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.pass_time(3600)
    site.eve.pilots[1]["online"] = False
    await site.pass_time(60)
    site.clock[0] += 8 * DAY
    row = await activity_row(site)
    assert (row["online7"], row["online30"]) == (0, 3600)
    site.clock[0] += 22 * DAY
    await site.panel.esi.round()
    left = site.panel.store.db.execute("SELECT count(*) FROM esi_days").fetchone()
    assert left == (0,)


async def test_numbers_stay_when_a_character_is_disconnected(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.pass_time(3600)
    await site.send("mira", "DELETE", "/api/esi/1")
    await site.connect("mira", 1)
    assert (await activity_row(site))["online30"] == 3600


async def test_map_opens_are_counted_by_looks_not_by_refreshes(site):
    await site.connect("mira", 1, "Mira Vexx")
    for _ in range(20):
        site.clock[0] += 5
        await site.get("mira", "/api/players")
    assert (await activity_row(site))["opens"] == 1
    site.clock[0] += 700
    await site.get("mira", "/api/players")
    row = await activity_row(site)
    assert row["opens"] == 2 and row["opened"] == site.clock[0]


async def reasons(site, name="mira"):
    return {r["key"]: r for r in (await activity_row(site, name))["reasons"]}


async def test_someone_who_watches_but_does_not_play(site):
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 6 * DAY))
    await site.connect("mira", 1, "Mira Vexx", online=False, last_login=old)
    for _ in range(3):
        site.clock[0] += DAY
        await site.get("mira", "/api/players")
        await site.panel.esi.round()
    found = await reasons(site)
    assert found["watching"]["n"] == 3 and found["no_login"]["n"] == 9
    site.eve.pilots[1]["online"] = True
    await site.pass_time(120)
    assert not {"watching", "no_login"} & (await reasons(site)).keys()


async def test_same_system_since_connecting(site):
    await site.connect("mira", 1, "Mira Vexx", system=JITA)
    await site.connect("plus", 2, "Orin Vask", system=JITA)
    await site.pass_time(3 * 3600)
    site.eve.pilots[2]["system"] = KINO
    await site.pass_time(3 * 3600)
    site.clock[0] += 7 * DAY
    await site.panel.esi.round()
    found = (await reasons(site))["same_system"]
    assert (found["system"], found["n"], found["who"]) == ("Jita", 7, "Mira Vexx")
    assert "same_system" not in await reasons(site, "plus")


async def test_young_and_foreign_characters(site):
    young = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 41 * DAY))
    await site.connect("mira", 1, "Mira Vexx", birthday=young, corporation=5, alliance=None)
    await site.connect("plus", 2, "Orin Vask")
    found = await reasons(site)
    assert found["young"]["n"] == 41 and "foreign" not in found  # no list yet
    body = {"client_id": CLIENT, "secret": "", "groups": ["Night Shift"]}
    assert (await site.send("boss", "PUT", "/api/admin-esi", body))["has_secret"] is True
    assert "foreign" in await reasons(site)
    assert "foreign" not in await reasons(site, "plus")
    body["groups"] = ["No Such Corp"]
    answer = await site.send("boss", "PUT", "/api/admin-esi", body, 400)
    assert "No Such Corp" in answer["error"]


# Accounts --------------------------------------------------------------------------------


async def test_a_renamed_account_keeps_its_characters(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.approve("mira")
    await site.pass_time(3600)
    await site.send("boss", "PUT", "/api/users/mira/name", {"username": "Mirka"})
    site.browsers["Mirka"] = site.browsers.pop("mira")
    assert list(await site.seen("Mirka")) == ["Mira Vexx"]
    row = await activity_row(site, "Mirka")
    assert row["online7"] == 3600 and row["approved"] is True


async def test_removing_an_account_deletes_its_logins(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("mira", 2, "Mira Two")
    await site.pass_time(600)
    await site.send("boss", "DELETE", "/api/users/mira")
    assert len(site.eve.revoked) == 2 and not site.panel.esi.characters
    for table in ("esi_characters", "esi_days"):
        rows = site.panel.store.db.execute(f"SELECT count(*) FROM {table}").fetchone()
        assert rows == (0,)


# The bug hunt before the first deploy (2.14.5) -------------------------------------------


def hold(site, path):
    """The next answer of EVE for `path` waits: (it was asked, let it go)."""
    real, asked, go = site.eve.http, asyncio.Event(), asyncio.Event()

    async def http(method, url, **options):
        answer = await real(method, url, **options)
        if path in url and not asked.is_set():
            asked.set()
            await go.wait()
        return answer

    site.panel.esi.http = http
    return asked, go


async def start_login(site, name, number, character):
    site.eve.pilot(number, character)
    url = (await site.send(name, "POST", "/api/esi/login", {"features": ["map"]}))["url"]
    return site.eve.opened(url, number)


async def test_an_admin_is_on_the_map_without_an_approval(site):
    await site.connect("boss", 1, "Boss Vexx")
    await site.connect("mira", 2, "Mira Vexx")
    await site.approve("mira")
    assert "Boss Vexx" in await site.seen("mira")
    activity = await site.get("boss", "/api/activity")
    assert activity["counts"]["waiting"] == 0 and all(r["approved"] for r in activity["rows"])
    alerts = [p.read_text("utf-8") for p in (site.panel.link_folder / "admin-alerts").iterdir()]
    assert not any("Boss Vexx" in text for text in alerts)


async def test_an_account_removed_during_the_login_gets_no_character(site):
    back = await start_login(site, "mira", 1, "Mira Vexx")
    asked, go = hold(site, "/v2/oauth/token")
    await site.as_("boss")
    login = asyncio.create_task(site.send("mira", "POST", "/api/esi/finish", back, 400))
    await asked.wait()
    await site.send("boss", "DELETE", "/api/users/mira")
    go.set()
    await login
    assert not site.panel.esi.characters and len(site.eve.revoked) == 1
    with site.panel.store.lock:
        assert site.panel.store.db.execute("SELECT * FROM esi_characters").fetchall() == []


async def test_an_account_renamed_during_the_login_keeps_the_character(site):
    back = await start_login(site, "mira", 1, "Mira Vexx")
    asked, go = hold(site, "/v2/oauth/token")
    await site.as_("boss")
    login = asyncio.create_task(site.send("mira", "POST", "/api/esi/finish", back))
    await asked.wait()
    await site.send("boss", "PUT", "/api/users/mira/name", {"username": "mirka"})
    go.set()
    assert [c["name"] for c in (await login)["characters"]] == ["Mira Vexx"]
    assert [c.name for c in site.panel.esi.of("mirka")] == ["Mira Vexx"]


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_character_eve_says_nothing_about_is_no_data(site, status):
    for name, number in (("mira", 1), ("plus", 2)):
        await site.connect(name, number, f"Pilot {number}")
    await site.approve("mira", "plus")
    site.eve.broken[2] = status
    await site.pass_time(240)
    assert "Pilot 2" in await site.seen("mira")  # not at once: it may be a short trouble
    await site.pass_time(300)
    assert "Pilot 2" not in await site.seen("mira")
    assert (await site.seen("boss"))["Pilot 2"]["status"] == "nodata"
    assert (await site.seen("plus"))["Pilot 2"]["status"] == "nodata"
    assert site.panel.esi.characters[2].needs_login is False
    site.eve.broken.clear()
    await site.pass_time(120)
    assert (await site.seen("mira"))["Pilot 2"]["status"] == "online"


async def test_a_new_signing_key_of_eve_is_read(site):
    await site.connect("mira", 1, "Mira Vexx")
    site.eve.private, site.eve.published = key(1), 1  # under the same name
    await site.pass_time(1500)
    assert site.clock[0] - site.panel.esi.characters[1].fetched_at < 120


async def test_an_old_answer_does_not_undo_a_new_login(site):
    await site.connect("mira", 1, "Mira Vexx")
    site.clock[0] += 1300
    site.eve.refused.add(1)
    asked, go = hold(site, "/v2/oauth/token")
    old = asyncio.create_task(site.panel.esi.round())
    await asked.wait()
    site.eve.refused.clear()
    await site.connect("mira", 1)
    go.set()
    await old
    assert site.panel.esi.characters[1].needs_login is False


async def test_errors_stay_under_the_limit_of_esi(site):
    for number in range(1, 26):
        name = list(ACCOUNTS)[(number - 1) // 5]
        site.panel.action_times.clear()
        await site.connect(name, number, f"Pilot {number}")
    site.eve.status = 502
    for _ in range(3):
        site.eve.asked.clear()
        await site.pass_time(60, 5)
        assert 0 < sum("/characters/" in path for path in site.eve.asked) < 60
    site.eve.status = None
    await site.pass_time(120, 5)
    assert not site.panel.esi.outage(site.panel.esi.characters.values())
    assert not site.panel.esi.silent()


async def test_few_errors_left_is_a_reason_to_wait(site):
    await site.connect("mira", 1, "Mira Vexx")
    site.eve.status = 404
    site.eve.headers = {"X-Esi-Error-Limit-Remain": "5", "X-Esi-Error-Limit-Reset": "40"}
    await site.pass_time(60)
    assert site.panel.esi.pause_until == site.clock[0] + 40


async def test_the_corporation_is_not_asked_for_at_every_question(site):
    real = site.eve.http

    async def http(method, url, **options):
        if url.endswith("/characters/1/"):
            site.eve.asked.append("public")
            return 404, {}, None
        return await real(method, url, **options)

    site.panel.esi.http = http
    await site.connect("mira", 1, "Mira Vexx")
    await site.pass_time(240, 10)
    assert site.eve.asked.count("public") == 1


async def test_the_outage_time_tells_nothing_of_an_invisible_player(site):
    await site.connect("mira", 1, "Mira Vexx", online=False)
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")
    await site.send("plus", "PUT", "/api/me/status", {"status": "invisible"})
    await site.pass_time(60, 10)
    last = site.panel.esi.characters[1].fetched_at
    await site.pass_time(30, 10)
    assert site.panel.esi.characters[2].fetched_at > last
    site.eve.status = 502
    await site.pass_time(200, 10)
    assert (await site.get("mira", "/api/players"))["outage"] == last


async def test_a_bought_character_goes_to_its_new_owner(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 1, status=400)  # the same person, another account
    site.eve.pilots[1]["owner"] = "somebody-else"
    await site.connect("plus", 1)
    assert [c.name for c in site.panel.esi.of("plus")] == ["Mira Vexx"]
    assert site.panel.esi.of("mira") == []


async def test_one_slow_character_does_not_hold_up_the_others(site, monkeypatch):
    monkeypatch.setattr("wabot.panel_esi.ROUND_SECONDS", 0.05)
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    asked, go = hold(site, "/characters/1/online")
    site.eve.pilots[2]["system"] = NIARJA
    site.clock[0] += 60
    await site.panel.esi.round()
    assert asked.is_set() and site.panel.esi.characters[2].system_id == NIARJA
    await site.send("mira", "DELETE", "/api/esi/1")  # while EVE is still being asked
    go.set()
    await site.pass_time(60)
    assert list(site.panel.esi.characters) == [2] and not site.panel.esi._asking


async def test_time_in_game_is_not_lost_when_it_cannot_be_written(site, monkeypatch):
    await site.connect("mira", 1, "Mira Vexx")
    await site.pass_time(120)
    write = site.panel.store.write
    monkeypatch.setattr(site.panel.store, "write", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        await site.pass_time(60)
    monkeypatch.setattr(site.panel.store, "write", write)
    await site.pass_time(60)
    assert sum(day[1] for day in site.panel.esi.days()["mira"]) == 240


async def test_a_new_refresh_token_is_kept_at_once(site):
    await site.connect("mira", 1, "Mira Vexx")
    real = site.eve.http

    async def http(method, url, **options):
        if url.endswith("/v2/oauth/token"):
            _, _, body = await real(method, url, **options)
            return 200, {}, {**body, "refresh_token": "refresh-1-new", "access_token": "a.b.c"}
        return await real(method, url, **options)

    site.panel.esi.http = http
    await site.pass_time(1300)
    esi = site.panel.esi
    esi._chars = None  # as after a restart
    assert esi.decrypt(esi.characters[1].token, "token:1") == "refresh-1-new"


async def test_a_restart_is_not_a_new_look_at_the_map(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.get("mira", "/api/players")
    esi = site.panel.esi
    for _ in range(3):
        site.clock[0] += 30
        esi.started = site.clock[0]
        esi.polled.clear()
        await site.get("mira", "/api/players")
    assert esi.days()["mira"][0][2] == 1


async def test_a_renamed_admin_is_renamed_in_the_log_too(site):
    body = {"username": "plus", "password": PASSWORD, "admin": True}
    await site.send("boss", "POST", "/api/users", body)
    await site.give("plus", "fc", "mira")
    await site.send("boss", "PUT", "/api/users/plus/name", {"username": "Orin"})
    assert site.panel.map_rights_log()[0]["admin"] == "Orin"


async def test_the_other_windows_of_a_person_learn_their_status_and_fc(site):
    await site.send("mira", "PUT", "/api/me/status", {"status": "dnd"})
    for path in ("/api/status", "/api/map-chat", "/api/map-chat?since=0"):
        mine = (await site.get("mira", path))["mine"]
        assert (mine["status"], mine["sees_everyone"]) == ("dnd", False)
        me = await site.get("mira", "/api/me")
        assert (mine["roles"], mine["tabs"]) == (me["roles"], me["tabs"])
    await site.give("boss", "fc", "mira")
    assert (await site.get("mira", "/api/status"))["mine"]["sees_everyone"] is True


# The second round of the hunt (2.14.6) ---------------------------------------------------


async def two_players(site):
    await site.connect("mira", 1, "Mira Vexx")
    await site.connect("plus", 2, "Orin Vask")
    await site.approve("mira", "plus")


async def test_nobody_vanishes_when_an_outage_ends(site):
    await two_players(site)
    await site.pass_time(60, 10)
    site.eve.status = 502
    await site.pass_time(900, 10)
    site.eve.status = None
    for _ in range(12):
        await site.pass_time(5, 5)
        assert len(await site.seen("mira")) == 2


async def test_nobody_vanishes_while_only_the_eve_login_is_down(site):
    await two_players(site)
    real, down = site.eve.http, []

    async def http(method, url, **options):
        if down and "/v2/oauth/token" in url:
            return 502, {}, None
        return await real(method, url, **options)

    site.panel.esi.http = http
    await site.pass_time(60)
    site.panel.esi.live[2].expires -= 600  # tokens of different age, as in real life
    down.append(1)
    for _ in range(2):
        await site.pass_time(1000, 20)
        assert len(await site.seen("mira")) == 2


async def test_a_short_wait_does_not_cut_a_long_one(site):
    esi = site.panel.esi
    esi._wait({"retry-after": "300"})
    esi._wait({"x-esi-error-limit-reset": "5"})
    assert esi.pause_until == site.clock[0] + 300


async def test_a_character_that_could_not_be_deleted_stays_and_can_be_deleted_again(
    site, monkeypatch
):
    await site.connect("mira", 1, "Mira Vexx")
    esi, write = site.panel.esi, site.panel.store.write
    monkeypatch.setattr(site.panel.store, "write", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        await esi.disconnect(esi.of("mira"))
    assert [c.name for c in esi.of("mira")] == ["Mira Vexx"]
    monkeypatch.setattr(site.panel.store, "write", write)
    await site.send("mira", "DELETE", "/api/esi/1")
    esi._chars = None  # as after a restart
    assert esi.of("mira") == []


async def test_a_character_disconnected_while_it_waited_is_not_asked_about(site):
    await site.connect("mira", 1, "Mira Vexx")
    esi = site.panel.esi
    c = esi.characters[1]
    await site.send("mira", "DELETE", "/api/esi/1")
    site.eve.asked.clear()
    site.clock[0] += 1300
    assert await esi.update(c) is False
    assert site.eve.asked == [] and 1 not in esi.live


async def test_a_deleted_account_takes_its_eve_login_and_its_place_in_the_chat(site, monkeypatch):
    await two_players(site)
    await site.send("plus", "PUT", "/api/me/status", {"status": "invisible"})
    await site.get("plus", "/api/chat")
    monkeypatch.setattr(site.panel, "_forget_links", lambda name: 1 / 0)
    # The rest of the deletion fails: the EVE login is gone all the same.
    await (await site.as_("boss")).delete("/api/users/plus", headers=HEADERS)
    assert site.panel.esi.of("plus") == []
    assert (await site.get("mira", "/api/chat"))["online"] == ["mira"]


# The third round of the hunt (2.14.7) ----------------------------------------------------


def answers(site, status, *paths):
    """These addresses of EVE answer with this error from now on."""
    real = site.eve.http

    async def http(method, url, **options):
        if any(path in url for path in paths):
            return status, {}, {"error": "test"}
        return await real(method, url, **options)

    site.panel.esi.http = http


@pytest.mark.parametrize("path", ["/location/", "/ship/", "/online/"])
async def test_nobody_vanishes_when_one_address_of_esi_is_down(site, path):
    await two_players(site)
    await site.pass_time(60, 10)
    answers(site, 502, path)
    for _ in range(12):
        await site.pass_time(60, 10)
        assert len(await site.seen("mira")) == 2


@pytest.mark.parametrize("status", [401, 403, 429])
async def test_nobody_vanishes_when_the_eve_login_refuses_the_panel(site, status):
    await two_players(site)
    await site.pass_time(60)
    site.panel.esi.live[2].expires -= 600
    answers(site, status, "/v2/oauth/token")
    for _ in range(30):
        await site.pass_time(60, 20)
        assert len(await site.seen("mira")) == 2


@pytest.mark.parametrize("general", [429, 502])
async def test_a_refused_character_does_not_come_back_with_its_old_place(site, general):
    await two_players(site)
    site.eve.broken[2] = 403
    await site.pass_time(900, 10)
    assert set(await site.seen("mira")) == {"Mira Vexx"}
    if general == 429:
        site.eve.broken[2] = 429
    else:
        site.eve.status = general
    await site.pass_time(120, 10)
    site.eve.status, site.eve.broken[2] = None, 403
    for _ in range(6):
        await site.pass_time(60, 10)
        assert set(await site.seen("mira")) == {"Mira Vexx"}


# The fourth round of the hunt (2.14.8) ---------------------------------------------------


async def test_nobody_vanishes_while_esi_answers_only_now_and_then(site):
    for number, name in enumerate(ACCOUNTS, 1):
        await site.connect(name, number, f"Pilot {number}")
    await site.approve("mira", "plus", "mod", "low")
    await site.pass_time(60, 10)
    everybody, chance = len(await site.seen("mira")), random.Random(1)
    real = site.eve.http

    async def http(method, url, **options):
        if "/characters/" in url and chance.random() < 0.6:
            return 502, {}, None
        return await real(method, url, **options)

    site.panel.esi.http = http
    for _ in range(90):
        await site.pass_time(60, 10)
        assert len(await site.seen("mira")) == everybody


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_nobody_vanishes_after_esi_refused_everybody(site, status):
    await two_players(site)
    await site.pass_time(60, 5)
    site.eve.broken[1] = status  # it reaches the two some seconds apart, as in real life
    await site.pass_time(30, 5)
    site.eve.status = status
    await site.pass_time(900, 5)
    site.eve.status = None
    site.eve.broken.clear()
    for _ in range(24):
        await site.pass_time(5, 5)
        assert len(await site.seen("mira")) == len(await site.seen("plus")) == 2


async def test_view_as_says_nothing_about_the_own_role(site):
    client = await site.as_("boss")
    answer = await client.get("/api/status", headers={"X-Wabot-View-As": "-"})
    assert (await answer.json())["mine"] is None
    assert (await site.get("boss", "/api/status"))["mine"]["roles"] == []


# The fifth round of the hunt (2.14.9) ----------------------------------------------------


@pytest.mark.parametrize("trouble", [(400, "/v2/oauth/token"), (502, "/characters/2/")])
async def test_an_error_of_eve_makes_nobody_vanish(site, trouble):
    await two_players(site)
    await site.pass_time(60)
    site.panel.esi.live[2].expires -= 900  # the others still have a good access token
    answers(site, *trouble)
    for _ in range(20):
        await site.pass_time(60, 10)
        assert len(await site.seen("mira")) == 2


async def test_a_newcomer_is_not_told_of_an_old_outage(site):
    site.clock[0] += 5 * DAY
    await site.connect("plus", 2, "Orin Vask")
    site.panel.esi.pause_until = site.clock[0] + 200
    await site.connect("mira", 1, "Mira Vexx")
    assert (await site.get("mira", "/api/players"))["outage"] is None
    connected = site.clock[0]
    site.clock[0] += 150
    assert (await site.get("mira", "/api/players"))["outage"] == connected


async def test_two_admins_saving_at_once_do_not_undo_each_other(site):
    asked, go = hold(site, "/universe/ids/")
    path = "/api/admin-esi"
    slow = asyncio.create_task(
        site.send("boss", "PUT", path, {"client_id": CLIENT, "groups": ["Night Shift"]}, 409)
    )
    await asked.wait()
    other = {"client_id": "new-app", "secret": "new-secret", "groups": []}
    await site.send("boss", "PUT", path, other)
    go.set()
    await slow
    assert site.panel.esi.client() == ("new-app", "new-secret")


# The sixth round of the hunt (2.14.10) ---------------------------------------------------


@pytest.mark.parametrize("trouble", ["login taken back", "outage"])
async def test_days_without_an_answer_are_not_days_in_the_same_system(site, trouble):
    await site.connect("mira", 1, "Mira Vexx", system=JITA)
    await site.pass_time(3 * 3600)
    if trouble == "outage":
        site.eve.status = 502
    else:
        site.eve.refused.add(1)
    for _ in range(8):
        site.clock[0] += DAY
        await site.panel.esi.round()
    assert "same_system" not in await reasons(site)
