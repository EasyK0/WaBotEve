"""Audit 5, package 23 (5A-1..5A-6): the chat view reads the accounts once, map notes
have limits, the audit log keeps the admin's entries, a moderator cannot bring the
Moderator right back by leaving a role out, a global limit on taken logins, and a
login is not overwritten by the old remembered session."""

import asyncio
import json
import sys

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel as panel_module
from wabot import panel_core, panel_map, panel_routes_auth, panel_routes_chat, panel_routes_map
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import hash_password, load_users, save_users, set_user

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path, monkeypatch, signup="open", options=None):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    for name in ("bob", "mod"):
        set_user(store_at(auth), name, PASSWORD, admin=False)
    users = load_users(store_at(auth))
    users["mod"]["role"] = "editor"
    save_users(store_at(auth), users)
    (tmp_path / "panel").mkdir()
    (tmp_path / "panel" / "options.json").write_text(
        json.dumps({"signup": signup, **(options or {})})
    )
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


async def put_board_name(client, value):
    return await client.put("/api/me/board-name", json={"board_name": value}, headers=HEADERS)


# 5A-4: a moderator leaving "editor" out does not bring the Moderator right back to it
async def test_moderator_cannot_rearm_editor_by_leaving_it_out(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        roles = (await (await client.get("/api/roles")).json())["roles"]
        roles.pop("trusted")
        roles["editor"]["tabs"] = [t for t in roles["editor"]["tabs"] if t != "users"]
        roles["mods"] = {"tabs": ["live", "users"]}
        r = await client.put("/api/roles", json={"roles": roles}, headers=HEADERS)
        assert r.status == 200
        users = load_users(store_at(client.auth))
        users["mod"]["role"] = "mods"
        save_users(store_at(client.auth), users)
        assert "users" not in client.panel.roles()["editor"]["tabs"]

        await login(client, "mod")
        roles = (await (await client.get("/api/roles")).json())["roles"]
        roles.pop("trusted")
        roles.pop("editor")  # left out: it would come back with its default tabs
        r = await client.put("/api/roles", json={"roles": roles}, headers=HEADERS)
        assert r.status == 403
        assert "users" not in client.panel.roles()["editor"]["tabs"]
        # Sending every role unchanged still works for a moderator.
        roles = (await (await client.get("/api/roles")).json())["roles"]
        roles.pop("trusted")
        r = await client.put("/api/roles", json={"roles": roles}, headers=HEADERS)
        assert r.status == 200, await r.text()
    finally:
        await client.close()


# 5A-1: one GET /api/chat reads the accounts file a few times, not once per reaction
async def test_chat_view_reads_accounts_once(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        users = load_users(store_at(client.auth))
        h = hash_password(PASSWORD)
        for i in range(30):
            users[f"pilot{i}"] = {**h, "admin": False}
        users["bob"]["board_name"] = "Bobby Tables"
        save_users(store_at(client.auth), users)
        await login(client, "boss")
        for i in range(40):
            r = await client.post("/api/chat", json={"text": f"m{i}"}, headers=HEADERS)
            assert r.status == 200
            client.clock[0] += 4
        chat = client.panel.chat("live")
        for m in chat["messages"]:
            m["reactions"] = {e: ["bob", "pilot1"] for e in panel_routes_chat.CHAT_REACTIONS}
        chat["version"] += 1
        calls = [0]
        real = panel_core.load_users

        def counting(path):
            calls[0] += 1
            return real(path)

        # Every panel module that reads the accounts has its own name for the function.
        for name, module in list(sys.modules.items()):
            if name.startswith("wabot.panel") and getattr(module, "load_users", None) is real:
                monkeypatch.setattr(module, "load_users", counting)
        body = await (await client.get("/api/chat")).json()
        assert calls[0] <= 8, calls[0]
        names = body["messages"][0]["reactions"][0]["names"]
        assert names == ["Bobby Tables", "pilot1"]
    finally:
        await client.close()


# 5A-2: one account cannot fill the map and push other people's notes out
async def test_map_notes_capped_per_person_and_rate(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        note = {"system": "Kino", "text": "legit", "hours": 6}
        r = await client.post("/api/map/notes", json=note, headers=HEADERS)
        assert r.status == 200
        await login(client, "bob")
        systems = [s[1] for s in panel_map.SYSTEMS]
        statuses = []
        for i in range(panel_map.NOTES_PER_USER + 5):
            body = {"system": systems[i % len(systems)], "text": "x", "hours": 0}
            r = await client.post("/api/map/notes", json=body, headers=HEADERS)
            statuses.append(r.status)
            if r.status == 429:
                client.clock[0] += 61
                r = await client.post("/api/map/notes", json=body, headers=HEADERS)
                statuses[-1] = r.status
        assert statuses.count(200) == panel_map.NOTES_PER_USER
        assert statuses[-1] == 400
        notes = client.panel.map_notes()["notes"]
        assert sum(n["user"] == "boss" for n in notes) == 1
        audit = (tmp_path / "panel" / "audit.log").read_text()
        assert "added a map note in Kino" in audit
    finally:
        await client.close()


async def test_map_notes_rate_limit(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        statuses = []
        for _ in range(panel_routes_map.NOTES_PER_MINUTE + 1):
            body = {"system": "Kino", "text": "x", "hours": 6}
            r = await client.post("/api/map/notes", json=body, headers=HEADERS)
            statuses.append(r.status)
        assert statuses[:-1] == [200] * panel_routes_map.NOTES_PER_MINUTE
        assert statuses[-1] == 429
    finally:
        await client.close()


async def test_full_map_refuses_instead_of_cutting_others(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_map, "NOTE_KEEP", 3)
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        for system in ("Kino", "Nalvula", "Arvasaras"):
            body = {"system": system, "text": "keep", "hours": 6}
            r = await client.post("/api/map/notes", json=body, headers=HEADERS)
            assert r.status == 200, await r.text()
        await login(client, "bob")
        r = await client.post(
            "/api/map/notes", json={"system": "Kino", "text": "x", "hours": 0}, headers=HEADERS
        )
        assert r.status == 400
        notes = client.panel.map_notes()["notes"]
        assert [n["user"] for n in notes] == ["boss"] * 3
    finally:
        await client.close()


# 5A-3: no audit entry for nothing changed, a limit on changes, more rotated files
async def test_board_name_and_lang_spam_limited(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        audit = tmp_path / "panel" / "audit.log"
        before = audit.read_text().count("board name")
        for _ in range(5):
            r = await put_board_name(client, "bob")  # the login: nothing changes
            assert r.status == 200
        assert audit.read_text().count("board name") == before
        statuses = [
            (await put_board_name(client, f"Name {i}")).status
            for i in range(panel_core.PROFILE_CHANGES_PER_HOUR + 5)
        ]
        assert statuses.count(200) == panel_core.PROFILE_CHANGES_PER_HOUR
        assert statuses[-1] == 429
        assert audit.read_text().count("board name") == panel_core.PROFILE_CHANGES_PER_HOUR
        # The same name again is not a change, even while the limit is spent.
        current = load_users(store_at(client.auth))["bob"]["board_name"]
        assert (await put_board_name(client, current)).status == 200
        lang = load_users(store_at(client.auth))["bob"].get("lang", panel_core.DEFAULT_LANG)
        r = await client.put("/api/me/lang", json={"lang": lang}, headers=HEADERS)
        assert r.status == 200
        assert "page language" not in audit.read_text()
        other = next(x for x in panel_core.LANGUAGES if x != lang)
        r = await client.put("/api/me/lang", json={"lang": other}, headers=HEADERS)
        assert r.status == 429  # the same budget as the board name
        client.clock[0] += 3601
        r = await client.put("/api/me/lang", json={"lang": other}, headers=HEADERS)
        assert r.status == 200
        assert "page language" in audit.read_text()
    finally:
        await client.close()


async def test_audit_keeps_five_old_files(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_module, "AUDIT_MAX_BYTES", 10)
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        for i in range(8):
            r = await put_board_name(client, f"Boss {i % 2}")
            assert r.status == 200
        folder = tmp_path / "panel"
        for number in range(1, panel_module.AUDIT_FILES + 1):
            assert (folder / f"audit.log.{number}").exists(), number
        assert not (folder / f"audit.log.{panel_module.AUDIT_FILES + 1}").exists()
        # The newest old file holds the newer entry.
        assert "Boss" in (folder / "audit.log.1").read_text()
    finally:
        await client.close()


# 5A-6: a new login is not replaced by the old remembered session the browser sent
async def test_login_not_overwritten_by_old_session(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        client.clock[0] += 16 * 86400  # past half of the 30 days: the old one would renew
        r = await client.post(
            "/api/login", json={"username": "boss", "password": PASSWORD}, headers=HEADERS
        )
        assert r.status == 200
        sessions = [c for c in r.headers.getall("Set-Cookie") if c.startswith("wabot_session=")]
        assert len(sessions) == 1
        me = await (await client.get("/api/me")).json()
        assert me.get("username") == "boss"
    finally:
        await client.close()


# 5A-5: a limit on taken logins from all addresses together
async def test_taken_logins_limited_globally(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_routes_auth, "TAKEN_NAMES_PER_HOUR", 30)
    client = await start(tmp_path, monkeypatch, signup="approval")
    client.panel.public = True  # behind the proxy: the test client connects from 127.0.0.1
    try:
        statuses = []
        for net in range(3):
            xff = {"X-Forwarded-For": f"2001:db8:0:{net:x}::1", **HEADERS}
            for _ in range(15):
                r = await client.post(
                    "/api/register", json={"username": "bob", "password": PASSWORD}, headers=xff
                )
                statuses.append(r.status)
        assert statuses.count(409) == 30
        assert statuses[-1] == 429
        # A fresh network is refused too: the limit is for everyone.
        xff = {"X-Forwarded-For": "2001:db8:0:ff::1", **HEADERS}
        r = await client.post(
            "/api/register", json={"username": "bob", "password": PASSWORD}, headers=xff
        )
        assert r.status == 429
    finally:
        await client.close()
