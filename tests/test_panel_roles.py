"""Roles that add up, as on Discord (2.16.0, docs/adr/0010)."""

import re
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from page_source import function_source, page_script
from panel_accounts import OLD, roles_of, set_user, store_at

from wabot import __version__, panel_old_roles, panel_store
from wabot.desktop_support import json_bytes
from wabot.panel import TAB_PATHS, Panel, create_app
from wabot.panel_core import BASE_TABS, BUILT_IN_ROLES, ROLE_CHOICES, ROLE_TABS, load_users
from wabot.panel_core import save_users as save
from wabot.panel_store import PanelStore

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"
NOW = 1_800_000_000.0


class Site:
    def __init__(self, folder, client):
        self.folder, self.client = folder, client
        self.panel = None

    async def login(self, name):
        self.client.session.cookie_jar.clear()
        body = {"username": name, "password": PASSWORD}
        assert (await self.client.post("/api/login", json=body, headers=HEADERS)).status == 200

    async def ask(self, method, path, body=None, status=200, view=None):
        headers = {**HEADERS, **({"X-Wabot-View-As": view} if view else {})}
        answer = await self.client.request(method, path, json=body, headers=headers)
        assert answer.status == status, (method, path, answer.status, await answer.text())
        return await answer.json()

    async def give(self, role, *names, on=True, status=200):
        body = {"role": role, "on": on, "users": list(names)}
        return await self.ask("PUT", "/api/users-roles", body, status)

    def held(self, name):
        return set(load_users(store_at(self.folder / "auth.json"))[name]["roles"])


@pytest_asyncio.fixture
async def site(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = store_at(tmp_path / "auth.json")
    set_user(auth, "boss", PASSWORD, admin=True)
    for name in ("pilot", "wing"):
        set_user(auth, name, PASSWORD, admin=False)
    users = load_users(auth)
    users["pilot"]["roles"] = users["wing"]["roles"] = {}
    save(auth, users)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        audit_path=tmp_path / "audit.log",
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    found = Site(tmp_path, client)
    found.panel = panel
    yield found
    await client.close()


# What the roles open ---------------------------------------------------------------------


async def test_without_a_role_only_the_base_is_open(site):
    await site.login("pilot")
    me = await site.ask("GET", "/api/me")
    assert me["roles"] == [] and me["tabs"] == list(BASE_TABS)
    for tab, paths in TAB_PATHS.items():
        for path in paths:
            if tab not in BASE_TABS:
                await site.ask("GET", path + ("1" if path.endswith("/") else ""), status=403)
    for path in ("/api/kills", "/api/list762", "/api/map"):
        await site.ask("GET", path)
    await site.ask("GET", "/api/roles", status=403)
    await site.ask("GET", "/api/activity", status=403)


async def test_roles_add_up_and_taking_one_leaves_the_rest(site):
    await site.login("boss")
    await site.give("stats", "pilot")
    await site.give("mapintel", "pilot")
    await site.login("pilot")
    me = await site.ask("GET", "/api/me")
    assert [role["name"] for role in me["roles"]] == ["Map intel", "Statistics"]
    assert me["roles"][0]["text"] == "Notes, pings and the chat on the map."
    both = {*BASE_TABS, "ranking", "history", "intel", "market", "mapnotes"}
    assert set(me["tabs"]) == both
    await site.login("boss")
    await site.give("stats", "pilot", on=False)
    await site.login("pilot")
    assert set((await site.ask("GET", "/api/me"))["tabs"]) == {*BASE_TABS, "mapnotes"}
    await site.ask("GET", "/api/intel", status=403)


async def test_an_open_page_learns_of_a_role_taken_away(site):
    await site.login("boss")
    await site.give("stats", "pilot")
    await site.login("pilot")
    assert "intel" in (await site.ask("GET", "/api/status"))["mine"]["tabs"]
    users = load_users(store_at(site.folder / "auth.json"))
    del users["pilot"]["roles"]["stats"]
    save(store_at(site.folder / "auth.json"), users)
    mine = (await site.ask("GET", "/api/status"))["mine"]
    assert mine["roles"] == [] and mine["tabs"] == list(BASE_TABS)
    await site.ask("GET", "/api/intel", status=403)


async def test_a_role_that_is_gone_opens_nothing(site):
    users = load_users(store_at(site.folder / "auth.json"))
    users["pilot"]["roles"] = {"vanished": 1.0}
    save(store_at(site.folder / "auth.json"), users)
    await site.login("pilot")
    me = await site.ask("GET", "/api/me")
    assert me["roles"] == [] and me["tabs"] == list(BASE_TABS)


async def test_an_admin_previews_one_role_or_none(site):
    await site.login("boss")
    me = await site.ask("GET", "/api/me", view="stats")
    assert me == {
        "username": "boss",
        "name": "boss",
        "admin": False,
        "moderator": False,
        "roles": [
            {
                "id": "stats",
                **BUILT_IN_ROLES["stats"],
                "tabs": me["roles"][0]["tabs"],
                "built_in": True,  # the page translates these names, never the admin's own
            }
        ],
        "tabs": ["map", "ranking", "history", "kills", "list762", "intel", "market"],
        "preview": "Statistics",
        "lang": "en",
        "languages": {"en": "English", "zh": "中文", "ru": "Русский"},
        "version": __version__,
        "avatar": "/avatars/0.png",
        "avatar_mode": "",
        "discord_avatar": False,
        "linked": False,
        "status": "online",
        "sees_everyone": False,
    }
    await site.ask("GET", "/api/discord", status=403, view="stats")
    refused = await site.ask("GET", "/api/users", status=403, view="stats")
    assert "Preview" in refused["error"]
    nobody = await site.ask("GET", "/api/me", view="-")
    assert nobody["preview"] == "no roles" and nobody["tabs"] == list(BASE_TABS)
    unknown = await site.ask("GET", "/api/me", view="x")
    assert unknown["admin"] is True and unknown["preview"] is None
    # A normal account cannot borrow a role with the header.
    await site.login("pilot")
    me = await site.ask("GET", "/api/me", view="stats")
    assert me["tabs"] == list(BASE_TABS) and me["preview"] is None


async def test_an_emoji_in_a_role_name_is_fine_and_an_old_page_makes_no_code(site):
    await site.login("boss")
    body = {"name": "👨\u200d🚀 Pilots", "text": "👨\u200d🚀", "tabs": ["market"]}
    roles = (await site.ask("POST", "/api/roles", body))["roles"]
    assert body["name"] in [role["name"] for role in roles.values()]
    await site.ask("POST", "/api/roles", {**body, "name": "a\u0007b"}, 400)
    # What the page of 2.15.0 sent: one role by its old name.
    await site.ask("POST", "/api/users-invites", {"role": "trusted", "uses": 1, "days": 7}, 400)
    shared = {"mode": "open", "code": "sharedcode", "code_role": "trusted", "code_lang": "en"}
    await site.ask("PUT", "/api/users-signup", shared, 400)


# Giving ------------------------------------------------------------------------------------


async def test_a_role_is_given_to_all_the_named_people_or_to_none(site):
    await site.login("boss")
    await site.give("live", "pilot", "nobody", status=404)
    assert site.held("pilot") == set()
    await site.give("live", "pilot", "wing", "pilot")
    assert site.held("pilot") == site.held("wing") == {"live"}
    since = load_users(store_at(site.folder / "auth.json"))["pilot"]["roles"]
    await site.give("live", "pilot")  # again: they keep the day they got it
    assert load_users(store_at(site.folder / "auth.json"))["pilot"]["roles"] == since
    log = (site.folder / "audit.log").read_text(encoding="utf-8")
    assert log.count("gave pilot the role Live") == log.count("gave wing the role Live") == 1
    for body in (
        {"role": "live", "users": ["pilot"]},
        {"role": "live", "on": True, "users": []},
        {"role": "nope", "on": True, "users": ["pilot"]},
    ):
        await site.ask("PUT", "/api/users-roles", body, 400)


# The admin's own roles -----------------------------------------------------------------------


async def test_an_admin_makes_changes_and_deletes_a_role(site):
    await site.login("boss")
    body = {"name": "  Scout ", "text": "Looks around.", "tabs": ["bug", "kills", "intel"]}
    roles = (await site.ask("POST", "/api/roles", body))["roles"]
    key = next(k for k, r in roles.items() if r["name"] == "Scout")
    assert roles[key] == {
        "name": "Scout",
        "text": "Looks around.",
        "tabs": ["live", "intel", "bug"],  # the button needs Live; everybody has the kills
        "built_in": False,
        "admin_only": False,
    }
    assert list(roles)[: len(BUILT_IN_ROLES)] == list(BUILT_IN_ROLES)
    await site.give(key, "pilot")
    invite = {"roles": [key, "stats"], "lang": "en", "days": 7}
    await site.ask("POST", "/api/users-invites", invite)
    change = {"name": "Scout", "text": "", "tabs": ["market"]}
    await site.ask("PUT", f"/api/roles/{key}", change)
    await site.login("pilot")
    assert set((await site.ask("GET", "/api/me"))["tabs"]) == {*BASE_TABS, "market"}

    await site.login("boss")
    roles = (await site.ask("DELETE", f"/api/roles/{key}"))["roles"]
    assert key not in roles and site.held("pilot") == set()
    assert (await site.ask("GET", "/api/users"))["invites"][0]["roles"] == ["stats"]
    await site.ask("DELETE", f"/api/roles/{key}", status=404)


async def test_a_wrong_role_is_refused(site):
    await site.login("boss")
    good = {"name": "Scout", "text": "", "tabs": ["live"]}
    for wrong in (
        {"name": ""},
        {"name": "x" * 33},
        {"name": 5},
        {"name": "a\u0007b"},
        {"name": "sTATistics"},  # there is one
        {"text": "x" * 121},
        {"tabs": []},
        {"tabs": ["kills"]},  # opens nothing: everybody has it
        {"tabs": ["bot"]},
        {"tabs": "live"},
        {"tabs": [["live"]]},
    ):
        await site.ask("POST", "/api/roles", {**good, **wrong}, 400)
    for method in ("PUT", "DELETE"):
        await site.ask(method, "/api/roles/live", good, 400)  # built-in ones never change
        await site.ask(method, "/api/roles/nope", good, 404)
    assert list((await site.ask("GET", "/api/roles"))["roles"]) == list(BUILT_IN_ROLES)


async def test_there_are_at_most_250_roles(site):
    options = site.panel.options()
    for number in range(250 - len(BUILT_IN_ROLES)):
        options["roles"][f"r{number}"] = {"name": f"Role {number}", "text": "", "tabs": ["live"]}
    site.panel.store.save_document("options", options)
    await site.login("boss")
    refused = await site.ask(
        "POST", "/api/roles", {"name": "One more", "text": "", "tabs": ["live"]}, 400
    )
    assert "250" in refused["error"]
    await site.ask("PUT", "/api/roles/r1", {"name": "Role 1", "text": "x", "tabs": ["live"]})


async def test_a_change_to_a_role_with_a_map_right_is_logged(site):
    await site.login("boss")
    body = {"name": "Command", "text": "", "tabs": ["fc", "approved"]}
    roles = (await site.ask("POST", "/api/roles", body))["roles"]
    key = next(k for k, r in roles.items() if r["name"] == "Command")
    assert roles[key]["admin_only"] is True
    await site.give(key, "pilot")
    await site.ask("PUT", f"/api/roles/{key}", {**body, "tabs": ["approved"]})
    await site.ask("DELETE", f"/api/roles/{key}")
    log = (await site.ask("GET", "/api/users"))["map_rights_log"]
    assert sorted((e["account"], e["what"], e["given"]) for e in log) == [
        ("pilot", "approved", False),
        ("pilot", "approved", True),
        ("pilot", "fc", False),
        ("pilot", "fc", True),
    ]


# From the one role of 2.15.0 ------------------------------------------------------------------


def database_of_2_15(path, users, options, monkeypatch):
    """A panel database as 2.15.0 left it."""
    four = panel_store._migrations()[:4]
    with monkeypatch.context() as old:
        old.setattr(panel_store, "_migrations", lambda: four)
        store = PanelStore(path)
        save(store, users)
        if options is not None:
            store.save_document("options", options)
        store.close()


def converted(path, now=NOW):
    store = PanelStore(path)
    panel_old_roles.convert(store, path.parent / "options.json", now)
    return store


def rights(store, name):
    """What the account opens now, by the panel's own rule."""
    options = store.document("options", None)
    roles = {**BUILT_IN_ROLES, **options["roles"]}
    return set(Panel.rights(load_users(store)[name], roles))


@pytest.mark.parametrize("role", panel_old_roles.OLD_ROLES)
def test_every_old_role_opens_the_same_as_before(tmp_path, monkeypatch, role):
    path = tmp_path / "panel.sqlite3"
    database_of_2_15(path, {"ann": {"hash": "x", "role": role}}, {"roles_version": 4}, monkeypatch)
    store = converted(path)
    assert load_users(store)["ann"]["roles"] == dict.fromkeys(OLD[role], NOW)
    # "bug" was no right of its own: whoever saw every tab had the button.
    before = set(panel_old_roles.OLD_ROLES[role])
    assert rights(store, "ann") == before | ({"bug"} if set(ROLE_TABS) <= before else set())
    assert store.document("options", None)["roles"] == {}
    store.close()


def test_people_codes_and_rights_move_over_once(tmp_path, monkeypatch):
    path = tmp_path / "panel.sqlite3"
    users = {
        "boss": {"hash": "x", "admin": True},
        "plain": {"hash": "x"},  # no role written down: that was "trusted"
        "ann": {"hash": "x", "role": "user+", "map_approved": 5.0, "fc": 6.0},
        "newbie": {"hash": "x", "role": "trusted", "pending": True},
        "lost": {"hash": "x", "role": "gone"},
        "scout": {"hash": "x", "role": "scout"},
    }
    options = {
        "roles": {"scout": {"tabs": ["live", "kills", "intel", "map", "mapnotes"]}},
        "roles_version": 4,
        "signup_code": "shared",
        "signup_code_role": "user+",
        "invites": {"a": {"role": "trusted+"}, "b": {}, "c": {"role": "user"}},
    }
    database_of_2_15(path, users, options, monkeypatch)
    store = converted(path)
    after = load_users(store)
    own = next(iter(store.document("options", None)["roles"]))
    assert {name: list(entry["roles"].items()) for name, entry in after.items()} == {
        "boss": [],
        "plain": [(key, NOW) for key in OLD["trusted"]],
        "ann": [("mapintel", NOW), ("fleet", 5.0), ("fc", 6.0)],
        "newbie": [],
        "lost": [],
        "scout": [("mapintel", NOW), (own, NOW)],
    }
    assert not any({"role", "map_approved", "fc"} & entry.keys() for entry in after.values())
    assert rights(store, "scout") == {"live", "kills", "list762", "intel", "map", "mapnotes"}
    saved = store.document("options", None)
    assert saved["roles"][own]["name"] == "scout" and "signup_code_role" not in saved
    assert saved["signup_code_roles"] == ["mapintel"]
    invites = {key: invite["roles"] for key, invite in saved["invites"].items()}
    assert invites == {"a": list(OLD["trusted+"]), "b": list(OLD["trusted"]), "c": []}
    # What was is still there to read.
    kept = store.db.execute(
        "SELECT account, admin, pending, role, map_approved, fc FROM roles_before"
    ).fetchall()
    assert sorted(kept) == [
        ("ann", 0, 0, "user+", 5.0, 6.0),
        ("boss", 1, 0, "trusted", None, None),
        ("lost", 0, 0, "gone", None, None),
        ("newbie", 0, 1, "trusted", None, None),
        ("plain", 0, 0, "trusted", None, None),
        ("scout", 0, 0, "scout", None, None),
    ]
    assert store.document("roles-before", None)["roles"] == options["roles"]
    # The next start changes nothing, also for a role taken away meanwhile.
    after["ann"]["roles"] = {}
    save(store, after)
    store.close()
    store = converted(path, NOW + 5)
    assert load_users(store) == after and store.document("options", None) == saved
    store.close()


def test_a_move_that_was_cut_off_goes_on_at_the_next_start(tmp_path, monkeypatch):
    path = tmp_path / "panel.sqlite3"
    users = {"ann": {"hash": "x", "role": "user+"}, "ben": {"hash": "x", "role": "scout"}}
    options = {"roles": {"scout": {"tabs": ["live"]}}, "roles_version": 4}
    database_of_2_15(path, users, options, monkeypatch)
    store = PanelStore(path)
    with monkeypatch.context() as cut:

        def power_cut(name, data):
            raise KeyboardInterrupt

        cut.setattr(store, "save_document", power_cut)
        with pytest.raises(KeyboardInterrupt):
            panel_old_roles.convert(store, tmp_path / "options.json", NOW)
    store.close()
    store = converted(path, NOW + 9)
    assert load_users(store)["ann"]["roles"] == {"mapintel": NOW}
    assert "live" in rights(store, "ben")
    store.close()


def test_an_old_role_named_like_a_new_one_gets_another_name(tmp_path, monkeypatch):
    path = tmp_path / "panel.sqlite3"
    options = {"roles": {"live": {"tabs": ["live", "market"]}}, "roles_version": 4}
    database_of_2_15(path, {"ann": {"hash": "x", "role": "live"}}, options, monkeypatch)
    store = converted(path)
    own = store.document("options", None)["roles"].values()
    assert [role["name"] for role in own] == ["live (old)"]
    assert {"live", "market"} <= rights(store, "ann")
    store.close()


def test_accounts_of_a_file_repaired_later_keep_their_roles(tmp_path):
    """From before 2.0.0: install.sh stops on a broken panel-auth.json and is run again."""
    auth = tmp_path / "panel-auth.json"
    good = json_bytes({"users": {"ann": {"scrypt": {}, "role": "user+"}}})

    def held():
        panel = Panel(
            config_path=tmp_path / "config.json",
            log_path=tmp_path / "wabot.log",
            auth_path=auth,
            control_path=tmp_path / "request",
            audit_path=tmp_path / "audit.log",
            options_path=tmp_path / "options.json",
        )
        users = load_users(panel.store)
        panel.store.close()
        return {name: set(entry["roles"]) for name, entry in users.items()}

    auth.write_bytes(good[:-5])
    assert held() == {}
    auth.write_bytes(good)
    assert held() == {"ann": {"mapintel"}}


# The page ---------------------------------------------------------------------------------------


def test_every_right_is_in_a_built_in_role_and_every_role_says_what_it_does():
    given = set().union(*(role["tabs"] for role in BUILT_IN_ROLES.values()))
    assert given | set(BASE_TABS) == set(ROLE_CHOICES)
    assert all(0 < len(role["text"]) <= 120 for role in BUILT_IN_ROLES.values())
    assert roles_of("user") == {}


def test_account_is_in_the_sidebar_for_every_role():
    static = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
    html = (static / "index.html").read_text(encoding="utf-8")
    nav = re.search(r'<nav id="topnav".*?</nav>', html, re.S).group()
    tags = re.findall(r'<button[^>]*data-tab="account"[^>]*>', nav)
    # No admin-only, hidden or data-needs: nothing takes it away from a role.
    assert tags == ['<button type="button" data-tab="account">']
    assert "account" not in ROLE_TABS


def test_the_page_keeps_up_when_somebody_else_changed_roles_or_accounts():
    script = page_script()
    # A role somebody deleted must not stay, unseen, in the next invite code.
    assert "if (!roles[id]) ids.delete(id);" in function_source(script, "loadUsers")
    # A refused change reads the list again, without the sign-up form being typed in.
    assert "loadUsers(false)" in function_source(script, "refused")
    # Half a double click must not press what the first half has just drawn.
    assert "if (e.detail > 1) { e.preventDefault();" in function_source(script, "initAccounts")


def test_the_admins_own_role_names_are_not_translated():
    script = page_script()
    assert "!role.built_in) ? me.preview : tr(me.preview)" in function_source(script, "applyAccess")
    assert "confirm(tr('Delete the role {0}?" in function_source(script, "roleDetails")
