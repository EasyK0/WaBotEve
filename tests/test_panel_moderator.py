"""The editor role as a moderator (2026-12-01): accounts and roles, never admins."""

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users, set_user

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    set_user(store_at(auth), "boss2", PASSWORD, admin=True)
    for name in ("mod", "pilot", "newbie"):
        set_user(store_at(auth), name, PASSWORD, admin=False)
    users = load_users(store_at(auth))
    users["mod"]["role"] = "editor"
    users["pilot"]["role"] = "user"
    users["newbie"]["pending"] = True
    save_users(store_at(auth), users)
    (tmp_path / "panel").mkdir()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=auth,
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def test_an_editor_manages_accounts_and_roles_but_not_admins(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "mod")
        me = await (await client.get("/api/me")).json()
        assert me["moderator"] and not me["admin"]
        data = await (await client.get("/api/users")).json()
        assert data["signup_code"] == "" and data["invites"] == []  # codes stay with admins

        ok = lambda r: r.status == 200  # noqa: E731
        assert ok(await client.post("/api/users/newbie/approve", headers=HEADERS))
        assert "pending" not in load_users(store_at(tmp_path / "auth.json"))["newbie"]
        assert ok(
            await client.put("/api/users/pilot/role", json={"role": "user+"}, headers=HEADERS)
        )
        assert ok(await client.put("/api/users/pilot/lang", json={"lang": "ru"}, headers=HEADERS))
        body = {"username": "Pilot2"}
        assert ok(await client.put("/api/users/pilot/name", json=body, headers=HEADERS))
        assert load_users(store_at(tmp_path / "auth.json"))["Pilot2"]["role"] == "user+"
        assert ok(await client.delete("/api/users/newbie", headers=HEADERS))

        roles = (await (await client.get("/api/roles")).json())["roles"]
        roles.pop("trusted")
        roles["scout"] = {"tabs": ["map", "mapnotes"]}
        assert ok(await client.put("/api/roles", json={"roles": roles}, headers=HEADERS))

        # Admin accounts and admin-only parts stay closed.
        for call in (
            client.put("/api/users/boss/role", json={"role": "user"}, headers=HEADERS),
            client.put("/api/users/boss/name", json={"username": "x_boss"}, headers=HEADERS),
            client.put("/api/users/boss/lang", json={"lang": "zh"}, headers=HEADERS),
            client.delete("/api/users/boss", headers=HEADERS),
        ):
            response = await call
            assert response.status == 403, response.status
        for call in (
            client.post(
                "/api/users",
                json={"username": "x1", "password": PASSWORD, "admin": True},
                headers=HEADERS,
            ),
            client.put("/api/users-signup", json={"mode": "open", "code": ""}, headers=HEADERS),
            client.post("/api/users-invites", json={}, headers=HEADERS),
            client.get("/api/audit"),
            client.get("/api/settings"),
        ):
            assert (await call).status == 403
        assert load_users(store_at(tmp_path / "auth.json"))["boss"]["admin"] is True

        # Without the right, a role gets none of it.
        await login(client, "Pilot2")
        assert not (await (await client.get("/api/me")).json())["moderator"]
        assert (await client.get("/api/users")).status == 403
    finally:
        await client.close()


async def test_a_saved_editor_role_gets_the_moderator_right_once(tmp_path):
    client = await start(tmp_path)
    try:
        options = tmp_path / "panel" / "options.json"
        old = {
            "roles": {"editor": {"tabs": ["live", "roster", "map", "mapnotes"]}},
            "roles_version": 2,
        }
        options.write_bytes(json_bytes(old))
        await login(client, "boss")
        roles = (await (await client.get("/api/roles")).json())["roles"]
        assert "users" in roles["editor"]["tabs"] and "users" not in roles["user"]["tabs"]
        roles.pop("trusted")
        roles["editor"]["tabs"].remove("users")  # an admin can take it away again
        await client.put("/api/roles", json={"roles": roles}, headers=HEADERS)
        roles = (await (await client.get("/api/roles")).json())["roles"]
        assert "users" not in roles["editor"]["tabs"]
    finally:
        await client.close()


async def test_a_moderator_cannot_hand_out_the_admin_only_rights(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "mod")
        roles = (await (await client.get("/api/roles")).json())["roles"]
        for right in ("nolink", "roster"):
            changed = {**roles, "user": {"tabs": roles["user"]["tabs"] + [right]}}
            response = await client.put("/api/roles", json={"roles": changed}, headers=HEADERS)
            assert response.status == 403
        await login(client, "boss")
        changed = {**roles, "user": {"tabs": roles["user"]["tabs"] + ["nolink"]}}
        response = await client.put("/api/roles", json={"roles": changed}, headers=HEADERS)
        assert response.status == 200
    finally:
        await client.close()
