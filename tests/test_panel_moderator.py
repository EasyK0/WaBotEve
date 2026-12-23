"""The Moderator role: people and their roles, never admins or what a role does."""

import asyncio
import json
import threading

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import roles_of, set_user, store_at

from wabot import panel_core, panel_routes_users
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users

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
    users["mod"]["roles"] = roles_of("editor")
    users["pilot"]["roles"] = roles_of("user")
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


def held(tmp_path, name):
    return set(load_users(store_at(tmp_path / "auth.json"))[name]["roles"])


async def give(client, role, *names, on=True, headers=HEADERS):
    body = {"role": role, "on": on, "users": list(names)}
    return (await client.put("/api/users-roles", json=body, headers=headers)).status


async def test_a_moderator_manages_people_and_their_roles_but_not_admins(tmp_path):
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
        for role in ("mapintel", "live", "stats", "runner", "fleet"):
            assert await give(client, role, "pilot", "newbie") == 200
        assert await give(client, "live", "pilot", on=False) == 200
        assert held(tmp_path, "pilot") == {"mapintel", "stats", "runner", "fleet"}
        assert ok(await client.put("/api/users/pilot/lang", json={"lang": "ru"}, headers=HEADERS))
        body = {"username": "Pilot2"}
        assert ok(await client.put("/api/users/pilot/name", json=body, headers=HEADERS))
        assert held(tmp_path, "Pilot2") == {"mapintel", "stats", "runner", "fleet"}
        assert ok(await client.delete("/api/users/newbie", headers=HEADERS))
        assert ok(await client.get("/api/roles"))

        # Admin accounts and admin-only parts stay closed.
        role = {"name": "Scout", "text": "", "tabs": ["live"]}
        for call in (
            client.put("/api/users/boss/name", json={"username": "x_boss"}, headers=HEADERS),
            client.put("/api/users/boss/lang", json={"lang": "zh"}, headers=HEADERS),
            client.delete("/api/users/boss", headers=HEADERS),
            client.post(
                "/api/users",
                json={"username": "x1", "password": PASSWORD, "admin": True},
                headers=HEADERS,
            ),
            client.post("/api/roles", json=role, headers=HEADERS),
            client.put("/api/roles/live", json=role, headers=HEADERS),
            client.delete("/api/roles/live", headers=HEADERS),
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
        assert await give(client, "live", "Pilot2") == 403
    finally:
        await client.close()


async def test_a_moderator_gives_no_admin_only_role_and_none_to_staff(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "boss")
        for role in ("fc", "editor762"):
            assert await give(client, role, "pilot") == 200
        assert await give(client, "moderator", "newbie") == 200
        await login(client, "mod")
        before = {name: held(tmp_path, name) for name in ("boss", "mod", "pilot", "newbie")}
        for role in ("fc", "editor762", "moderator"):
            for on in (True, False):
                assert await give(client, role, "pilot", on=on) == 403
        for name in ("boss", "mod", "newbie"):  # an admin, themselves, another moderator
            assert await give(client, "fleet", name) == 403
            assert await give(client, "live", name, on=False) == 403
            assert await give(client, "fleet", "pilot", name) == 403  # all of them or none
        assert {name: held(tmp_path, name) for name in before} == before
    finally:
        await client.close()


async def test_a_role_of_the_admin_with_an_admin_only_right_is_admin_only(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "boss")
        for name, right in (("Lister", "roster"), ("Scout", "intel")):
            body = {"name": name, "text": "", "tabs": [right]}
            answer = await client.post("/api/roles", json=body, headers=HEADERS)
            roles = (await answer.json())["roles"]
        keys = {role["name"]: key for key, role in roles.items()}
        await login(client, "mod")
        assert await give(client, keys["Lister"], "pilot") == 403
        assert await give(client, keys["Scout"], "pilot") == 200
    finally:
        await client.close()


async def test_an_admin_previewing_a_moderator_reads_the_accounts_but_changes_nothing(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "boss")
        view = {**HEADERS, "X-Wabot-View-As": "moderator"}
        data = await (await client.get("/api/users", headers=view)).json()
        assert data["signup_code"] == "" and data["invites"] == []  # what a moderator sees
        assert any(u["username"] == "pilot" for u in data["users"])
        assert (await client.get("/api/audit", headers=view)).status == 403
        assert await give(client, "live", "pilot", headers=view) == 403
        assert held(tmp_path, "pilot") == set()
        view = {**HEADERS, "X-Wabot-View-As": "-"}
        assert (await client.get("/api/users", headers=view)).status == 403
    finally:
        await client.close()


async def half_sent(client, method, path, body):
    """A request of the logged-in account without its last byte; call the answer to send it."""
    data = json.dumps(body).encode()
    cookie = next(c for c in client.session.cookie_jar if "session" in c.key)
    reader, writer = await asyncio.open_connection(client.host, client.port)
    head = (
        f"{method} {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\nX-Wabot-Panel: 1\r\n"
        f"Content-Type: application/json\r\nCookie: {cookie.key}={cookie.value}\r\n"
        f"Content-Length: {len(data)}\r\n\r\n"
    )
    writer.write(head.encode() + data[:-1])
    await writer.drain()
    await asyncio.sleep(0.1)

    async def finish():
        writer.write(data[-1:])
        answer = await reader.read()
        writer.close()
        return int(answer.split()[1])

    return finish


async def test_a_half_sent_request_does_not_keep_rights_taken_meanwhile(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "mod")
        body = {"role": "live", "on": True, "users": ["pilot"]}
        gives = await half_sent(client, "PUT", "/api/users-roles", body)
        await login(client, "boss2")
        body = {"username": "sleeper", "password": PASSWORD, "admin": True}
        adds = await half_sent(client, "POST", "/api/users", body)
        await login(client, "boss")
        assert await give(client, "moderator", "mod", on=False) == 200
        assert (await client.delete("/api/users/boss2", headers=HEADERS)).status == 200
        assert (await gives(), await adds()) == (403, 401)
        assert "live" not in held(tmp_path, "pilot")
        assert "sleeper" not in load_users(store_at(tmp_path / "auth.json"))
    finally:
        await client.close()


async def test_nothing_is_saved_for_an_admin_removed_during_the_password_hash(
    tmp_path, monkeypatch
):
    started, removed = threading.Event(), threading.Event()
    real = panel_core.hash_password

    def slow_hash(password):
        started.set()
        removed.wait(10)
        return real(password)

    client = await start(tmp_path)
    try:
        await login(client, "boss")
        boss = {c.key: c.value for c in client.session.cookie_jar}
        await login(client, "boss2")
        monkeypatch.setattr(panel_core, "hash_password", slow_hash)
        body = {"username": "late", "password": PASSWORD, "admin": True}
        adding = asyncio.create_task(client.post("/api/users", json=body, headers=HEADERS))
        assert await asyncio.to_thread(started.wait, 10)
        client.session.cookie_jar.clear()
        assert (
            await client.delete("/api/users/boss2", headers=HEADERS, cookies=boss)
        ).status == 200
        removed.set()
        assert (await adding).status == 400
        assert "late" not in load_users(store_at(tmp_path / "auth.json"))
    finally:
        removed.set()
        await client.close()


async def test_the_codes_of_an_admin_go_with_the_admin_right(tmp_path):
    client = await start(tmp_path)

    async def codes():
        return {i["by"] for i in (await (await client.get("/api/users")).json())["invites"]}

    async def make():
        body = {"roles": ["moderator"], "uses": 0, "days": 90}
        assert (await client.post("/api/users-invites", json=body, headers=HEADERS)).status == 200

    try:
        await login(client, "boss2")
        await make()
        await login(client, "boss")
        await make()
        body = {"username": "second"}
        await client.put("/api/users/boss2/name", json=body, headers=HEADERS)
        assert await codes() == {"boss", "second"}
        body = {"username": "second", "password": PASSWORD}
        await client.post("/api/users", json=body, headers=HEADERS)  # only a new password
        assert await codes() == {"boss", "second"}
        await client.post("/api/users", json={**body, "admin": False}, headers=HEADERS)
        assert await codes() == {"boss"}
    finally:
        await client.close()


async def test_a_moderator_cannot_push_the_older_lines_out_of_the_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_routes_users, "MODERATOR_CHANGES_PER_HOUR", 3)
    client = await start(tmp_path)
    try:
        await login(client, "mod")
        assert await give(client, "live", *["pilot"] * 5000) == 200  # one person, one change
        assert await give(client, "live", "pilot", on=False) == 200
        assert await give(client, "live", "pilot", "newbie") == 429  # one is left, not two
        assert await give(client, "live", "newbie") == 200
        assert await give(client, "live", "pilot") == 429
        for path, body in (("name", {"username": "other"}), ("lang", {"lang": "ru"})):
            answer = await client.put(f"/api/users/pilot/{path}", json=body, headers=HEADERS)
            assert answer.status == 429
        await login(client, "boss")
        assert await give(client, "live", "pilot", "newbie", "mod") == 200
    finally:
        await client.close()
