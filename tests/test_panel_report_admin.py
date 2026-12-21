"""Tester report 2026-12-21 (2.9.3): accounts, roles, login, admin settings, bot control."""

import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer
from page_source import STATIC, html
from panel_accounts import store_at

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, password_problem, set_user
from wabot.panel_routes_bot import apply_admin, apply_server
from wabot.panel_routes_translate import skipped_lines

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"
GUILD = "111111111111111111"


def config(timers=True):
    return {
        "guild_ids": [GUILD],
        "servers": [{"id": GUILD, "name": "Main", "features": {"timers": timers}}],
        "alerts": {"admin_user_id": "555"},
    }


async def start(tmp_path, monkeypatch, signup="open"):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes(config()))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    set_user(store_at(tmp_path / "auth.json"), "Easy", PASSWORD, admin=True)
    set_user(store_at(tmp_path / "auth.json"), "bob", PASSWORD, admin=False)
    (tmp_path / "panel").mkdir()
    (tmp_path / "panel" / "options.json").write_text(json.dumps({"signup": signup}))
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        chat_path=tmp_path / "panel" / "chat.json",
        map_chat_path=tmp_path / "panel" / "map-chat.json",
        map_path=tmp_path / "panel" / "map-notes.json",
        audit_path=tmp_path / "panel" / "audit.log",
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.panel = panel
    return client


async def login(client, name, password=PASSWORD):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": password}
    return await client.post("/api/login", json=body, headers=HEADERS)


def audit(tmp_path) -> str:
    path = tmp_path / "panel" / "audit.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def users(tmp_path) -> dict:
    return load_users(store_at(tmp_path / "auth.json"))


async def test_a_new_password_keeps_the_admin_right_and_the_waiting_state(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch, signup="approval")
    try:
        wait = {"username": "newbie", "password": PASSWORD}
        assert (await client.post("/api/register", json=wait, headers=HEADERS)).status == 200
        await login(client, "boss")
        for name in ("easy", "newbie"):
            body = {"username": name, "password": "a new long password"}
            assert (await client.post("/api/users", json=body, headers=HEADERS)).status == 200
        assert users(tmp_path)["Easy"]["admin"] is True
        assert users(tmp_path)["newbie"].get("pending") is True
        # Taking the right away needs "admin": false on purpose; never one's own.
        body = {"username": "Easy", "password": "a new long password", "admin": False}
        assert (await client.post("/api/users", json=body, headers=HEADERS)).status == 200
        assert users(tmp_path)["Easy"]["admin"] is False
        own = {"username": "boss", "password": "a new long password", "admin": False}
        assert (await client.post("/api/users", json=own, headers=HEADERS)).status == 400
        own.pop("admin")
        assert (await client.post("/api/users", json=own, headers=HEADERS)).status == 200
        assert users(tmp_path)["boss"]["admin"] is True
    finally:
        await client.close()


def test_password_rules_beyond_the_length():
    assert password_problem(PASSWORD, "bob") is None
    assert "spaces" in password_problem(" " * 10)
    assert "login" in password_problem("Testpilot77", "testpilot77")
    for simple in ("1234567890", "0987654321", "aaaaaaaaaa", "abcdefghijk", "qwertyuiop"):
        assert "too simple" in password_problem(simple), simple
    assert "cannot be used" in password_problem("long enough \ud800")
    assert password_problem("пароль-длинный") is None  # other letters are fine


async def test_a_bad_password_gets_a_clean_message(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        body = {"username": "x1", "password": "long enough \ud800"}
        answer = await client.post("/api/users", json=body, headers=HEADERS)
        assert answer.status == 400 and "cannot be used" in (await answer.json())["error"]
        client.session.cookie_jar.clear()
        same = {"username": "kowal77xyz", "password": "KOWAL77xyz"}
        answer = await client.post("/api/register", json=same, headers=HEADERS)
        assert answer.status == 400 and "login" in (await answer.json())["error"]
    finally:
        await client.close()


async def test_public_sign_up_starts_as_user(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        body = {"username": "newbie", "password": PASSWORD}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 200
        assert users(tmp_path)["newbie"]["role"] == "user"
    finally:
        await client.close()


async def test_requests_that_change_nothing_write_no_audit_line(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        before = audit(tmp_path)
        bad = await client.put(f"/api/servers/{GUILD}", data="nonsense", headers=HEADERS)
        assert bad.status == 400
        assert (await client.put(f"/api/servers/{GUILD}", json={}, headers=HEADERS)).status == 400
        assert (await client.post("/api/users/bob/approve", headers=HEADERS)).status == 409
        assert (await client.delete("/api/users/bob/avatar", headers=HEADERS)).status == 200
        assert (await client.put("/api/admin", json={}, headers=HEADERS)).status == 400
        assert audit(tmp_path) == before
        # A missing admin ID is kept; only an empty one clears it.
        saved = await client.put("/api/admin", json={"log_channel_id": "6"}, headers=HEADERS)
        assert (await saved.json())["settings"]["admin_user_id"] == "555"
    finally:
        await client.close()


def test_admin_id_is_kept_when_its_key_is_missing():
    assert apply_admin(config(), None, {"log_channel_id": "6"})["alerts"]["admin_user_id"] == "555"
    assert apply_admin(config(), "", {"admin_user_id": ""})["alerts"]["admin_user_id"] is None


def test_server_name_and_board_channel_checks():
    for name in ("Main\nx", "Main\x00", "Main\u202e"):
        try:
            apply_server(config(), GUILD, {"name": name})
        except ValueError as exc:
            assert "control characters" in str(exc)
        else:
            raise AssertionError(name)
    roles = {f"{n}_role_id": "44" + str(i) for i, n in enumerate(("kino", "niarja", "archee"))}
    board = {"site_board": {"channel_id": "333333333333333333", **roles}}
    try:
        apply_server(config(timers=False), GUILD, board)
    except ValueError as exc:
        assert "Respawn timers" in str(exc)
    else:
        raise AssertionError("board saved without timers")
    assert apply_server(config(), GUILD, board)["servers"][0]["site_board"]["channel_id"]


async def test_an_empty_key_field_keeps_the_saved_gif_key(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        await client.put("/api/admin-gifs", json={"key": "k" * 20}, headers=HEADERS)
        kept = await client.put("/api/admin-gifs", json={"key": ""}, headers=HEADERS)
        assert (await kept.json())["set"] is True
        gone = await client.put("/api/admin-gifs", json={"remove": True}, headers=HEADERS)
        assert (await gone.json())["set"] is False
    finally:
        await client.close()


def test_skipped_shortcut_lines_are_counted():
    text = "shortcut | English | Chinese | Russian\no7 | bye | 再见 | пока\nbroken line\n\nO7 | a | b | c"
    assert skipped_lines(text) == 2


async def test_too_large_a_request_gets_a_readable_error(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        body = {"glossary": "x" * 70_000}
        answer = await client.put("/api/admin-translate", json=body, headers=HEADERS)
        assert answer.status == 413 and "Too much text" in (await answer.json())["error"]
    finally:
        await client.close()


async def test_blocked_logins_mark_a_made_up_login(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        now = client.panel.clock()
        for name in ("bob", "nobody1"):  # as left by 10 wrong passwords each
            client.panel.login_tries["user:" + name] = (10, now + 30, now)
        rows = (await (await client.get("/api/users-blocks")).json())["blocks"]
        unknown = {row["key"]: row["unknown"] for row in rows if "unknown" in row}
        assert unknown == {"user:bob": False, "user:nobody1": True}
    finally:
        await client.close()


async def test_ops_sends_to_the_login_and_back(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        page = await client.get("/ops/", allow_redirects=False)
        assert page.headers["Location"] == "/?next=/ops/"
    finally:
        await client.close()
    login_js = (STATIC / "tabs" / "account" / "avatar.js").read_text(encoding="utf-8")
    assert "get('next')" in login_js and "(?![/\\\\])" in login_js  # never //other.site


def test_page_confirms_restarts_and_hides_keys():
    status = (STATIC / "core" / "status.js").read_text(encoding="utf-8")
    assert "action === 'restart' && !confirm(" in status
    assert "b.dataset.action === 'start'" in status and "controlBusy" in status
    page = html()
    for key in ("gifKey", "deeplKey"):
        assert f'id="{key}" type="password" autocomplete="off"' in page
    assert 'id="removeGifKey"' in page and 'id="removeDeeplKey"' in page
    assert "The 11th wrong password blocks the address" in page
    accounts = (STATIC / "tabs" / "account" / "accounts.js").read_text(encoding="utf-8")
    assert "confirm('Delete the invite code" in accounts and "shownCode" in accounts
    assert "select.value = user.role || 'trusted'; notice" in accounts
    roles = (STATIC / "core" / "roles.js").read_text(encoding="utf-8")
    assert "savedRoles.has(name)" in roles and "ROLE_NAME.test(name)" in roles
