"""Audit 3, package 12: accounts that change while a request waits for scrypt, look-alike
names and the moderator's rights."""

import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel as panel_module
from wabot.desktop_support import json_bytes
from wabot.panel import (
    Panel,
    create_app,
    load_users,
    name_in_use,
    save_users,
    set_user,
    squash_name,
)

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path, monkeypatch, signup="open"):
    async def no_wait(_):
        return None

    monkeypatch.setattr(panel_module.asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    for name in ("bob", "mod"):
        set_user(store_at(auth), name, PASSWORD, admin=False)
    users = load_users(store_at(auth))
    users["mod"]["role"] = "editor"
    save_users(store_at(auth), users)
    (tmp_path / "panel").mkdir()
    (tmp_path / "panel" / "options.json").write_text(json.dumps({"signup": signup}))
    clock = [1000.0]
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=auth,
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        chat_path=tmp_path / "panel" / "chat.json",
        map_chat_path=tmp_path / "panel" / "map-chat.json",
        map_path=tmp_path / "panel" / "map-notes.json",
        audit_path=tmp_path / "panel" / "audit.log",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock, client.panel, client.auth = clock, panel, auth
    return client


async def login(client, name, password=PASSWORD):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": password}
    return await client.post("/api/login", json=body, headers=HEADERS)


def remove(auth, name):
    users = load_users(store_at(auth))
    users.pop(name, None)
    save_users(store_at(auth), users)


def test_set_user_create_flags(tmp_path):
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    with pytest.raises(ValueError, match="No such account"):
        set_user(store_at(auth), "ghost", PASSWORD, create=False)
    assert "ghost" not in load_users(store_at(auth))
    with pytest.raises(ValueError, match="taken"):
        set_user(store_at(auth), "boss", PASSWORD, create=True)
    with pytest.raises(ValueError, match="taken"):
        set_user(store_at(auth), "BOSS", PASSWORD, create=True)
    set_user(store_at(auth), "pilot", PASSWORD, create=True)
    set_user(store_at(auth), "pilot", "another long password", create=False)
    set_user(store_at(auth), "pilot", PASSWORD)  # the command line still does either


async def test_a_password_change_never_brings_back_a_removed_account(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        assert (await login(client, "bob")).status == 200
        real = panel_module.hash_password

        def slow_hash(password):  # the admin removes bob while scrypt runs
            remove(client.auth, "bob")
            return real(password)

        monkeypatch.setattr(panel_module, "hash_password", slow_hash)
        body = {"old_password": PASSWORD, "new_password": "a brand new password"}
        response = await client.put("/api/me/password", json=body, headers=HEADERS)
        assert response.status == 400
        assert "bob" not in load_users(store_at(client.auth))
    finally:
        await client.close()


async def test_a_login_during_removal_or_password_change_gets_no_session(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        real = Panel.password_ok

        async def removed_meanwhile(self, stored, password):
            ok = await real(self, stored, password)
            remove(client.auth, "bob")
            return ok

        monkeypatch.setattr(Panel, "password_ok", removed_meanwhile)
        assert (await login(client, "bob")).status == 401
        assert (await client.get("/api/me")).status == 401
        assert not [s for s in client.panel.sessions.values() if s[0] == "bob"]

        async def changed_meanwhile(self, stored, password):
            ok = await real(self, stored, password)
            set_user(store_at(client.auth), "mod", "the new password here")
            return ok

        monkeypatch.setattr(Panel, "password_ok", changed_meanwhile)
        assert (await login(client, "mod")).status == 401
    finally:
        await client.close()


async def test_two_sign_ups_with_one_login_make_one_account(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        real = panel_module.hash_password

        def other_sign_up_first(password):
            first = real("the first person's password")
            set_user(store_at(client.auth), "newbie", "", admin=False, hashed=first)
            return real(password)

        monkeypatch.setattr(panel_module, "hash_password", other_sign_up_first)
        body = {"username": "newbie", "password": PASSWORD}
        response = await client.post("/api/register", json=body, headers=HEADERS)
        assert response.status == 409
        monkeypatch.setattr(panel_module, "hash_password", real)
        # The first person keeps their password.
        assert (await login(client, "newbie", "the first person's password")).status == 200
    finally:
        await client.close()


async def test_a_sign_up_is_logged_in_at_once(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        client.session.cookie_jar.clear()
        # A session left from an older account of this name must not come back to life.
        client.panel._sessions()["stale"] = ("fresh1", client.clock[0] + 9999, True)
        body = {"username": "fresh1", "password": PASSWORD}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 200
        me = await client.get("/api/me")
        assert me.status == 200 and (await me.json())["username"] == "fresh1"
        assert "stale" not in client.panel.sessions
    finally:
        await client.close()


def test_look_alike_names_count_as_one():
    assert squash_name("Big.Boss") == squash_name("big boss") == squash_name("BIG_BOSS")
    assert squash_name("O'Neil") == squash_name("o-neil") == "oneil"
    assert squash_name(None) == ""
    users = {"bob": {"board_name": "Big Boss"}, "x": {}}
    assert name_in_use(users, "big.boss")
    assert name_in_use(users, "BigBoss")
    assert not name_in_use(users, "big.boss", by="bob")
    assert not name_in_use(users, "x2")


async def test_a_board_name_cannot_imitate_another_one(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        ok = await client.put(
            "/api/me/board-name", json={"board_name": "Big Boss"}, headers=HEADERS
        )
        assert ok.status == 200
        await login(client, "mod")
        for copy in ("big_boss", "Big.Boss", "BIG-BOSS", "b o b"):
            response = await client.put(
                "/api/me/board-name", json={"board_name": copy}, headers=HEADERS
            )
            assert response.status == 409, copy
        # Nor can a new login take someone's board name.
        client.session.cookie_jar.clear()
        body = {"username": "big.boss", "password": PASSWORD}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 409
    finally:
        await client.close()


async def test_only_an_admin_gives_or_takes_the_accounts_right(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "mod")
        roles = (await (await client.get("/api/roles")).json())["roles"]
        assert "users" in roles["editor"]["tabs"]
        more = json.loads(json.dumps(roles))
        more["user+"]["tabs"].append("users")
        response = await client.put("/api/roles", json={"roles": more}, headers=HEADERS)
        assert response.status == 403
        less = json.loads(json.dumps(roles))
        less["editor"]["tabs"].remove("users")
        response = await client.put("/api/roles", json={"roles": less}, headers=HEADERS)
        assert response.status == 403
        new_role = json.loads(json.dumps(roles))
        new_role["mods2"] = {"tabs": ["live", "users"]}
        response = await client.put("/api/roles", json={"roles": new_role}, headers=HEADERS)
        assert response.status == 403
        # Other changes still work for a moderator.
        fine = json.loads(json.dumps(roles))
        fine["user+"]["tabs"] = [t for t in fine["user+"]["tabs"] if t != "market"]
        response = await client.put("/api/roles", json={"roles": fine}, headers=HEADERS)
        assert response.status == 200
        # An admin may.
        await login(client, "boss")
        response = await client.put("/api/roles", json={"roles": more}, headers=HEADERS)
        assert response.status == 200
    finally:
        await client.close()
