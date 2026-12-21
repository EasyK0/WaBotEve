import asyncio
import json

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel_core, panel_routes_auth
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, allowed_address, create_app
from wabot.panel_core import (
    REMEMBER_SECONDS,
    check_password,
    hash_password,
    load_users,
    save_password,
    set_user,
)
from wabot.panel_routes_auth import LOCKOUT_SECONDS, LOGIN_FAILURES, SESSION_SECONDS
from wabot.panel_routes_bot import apply_admin, apply_server, read_log, settings_view
from wabot.panel_store import STORE_NAME, PanelStore

GUILD = "111111111111111111"
OTHER = "222222222222222222"
BOARD = "333333333333333333"
HEADERS = {"X-Wabot-Panel": "1"}


def config():
    return {
        "guild_ids": [GUILD, OTHER],
        "servers": [
            {
                "id": GUILD,
                "name": "Main",
                "features": {"timers": True, "market": False, "pvp": False},
                "market": {"channel_id": None},
                "site_board": {
                    "channel_id": BOARD,
                    "timer_channel_id": None,
                    "roles": {"kino": "441", "niarja": "442", "archee": "443"},
                },
            },
            {"id": OTHER, "name": "Second", "features": {"timers": False}},
        ],
        "alerts": {"admin_user_id": "555"},
    }


@pytest.fixture
def files(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes(config()))
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "wabot.log").write_text("line one\nline two\n", encoding="utf-8")
    save_password(store_at(tmp_path / "panel-auth.json"), "correct horse battery")
    return tmp_path


@pytest_asyncio.fixture
async def client(files):
    clock = [1000.0]

    async def show(service):
        assert service == "wabot"
        return {
            "ActiveState": "active",
            "SubState": "running",
            "ActiveEnterTimestamp": "Thu 2026-11-12 18:02:09 CET",
            "NRestarts": "0",
        }

    panel = Panel(
        config_path=files / "config.json",
        log_path=files / "logs" / "wabot.log",
        auth_path=files / "panel-auth.json",
        control_path=files / "panel" / "request",
        audit_path=files / "panel" / "audit.log",
        show_status=show,
        clock=lambda: clock[0],
    )
    test_client = TestClient(TestServer(create_app(panel)))
    await test_client.start_server()
    test_client.panel = panel
    test_client.clock = clock
    yield test_client
    await test_client.close()


async def login(client, password="correct horse battery", username="admin"):
    body = {"username": username, "password": password}
    return await client.post("/api/login", json=body, headers=HEADERS)


def test_password_hash_round_trip_and_minimum_length():
    stored = hash_password("long enough password")
    assert check_password(stored, "long enough password")
    assert not check_password(stored, "long enough passwore")
    assert "long enough" not in json.dumps(stored)
    assert not check_password({"scrypt": {"salt": "zz"}}, "x")
    with pytest.raises(ValueError, match="at least"):
        hash_password("short")


def test_only_tailscale_and_local_addresses_are_allowed():
    for address in ("100.101.102.103", "100.64.0.1", "fd7a:115c:a1e0::1", "127.0.0.1", "::1"):
        assert allowed_address(address), address
    assert allowed_address("::ffff:100.70.1.2")
    for address in ("203.0.113.7", "8.8.8.8", "192.168.1.5", "2a03:4000::1", "", None, "x"):
        assert not allowed_address(address), address


async def test_everything_needs_a_login(client):
    assert (await client.get("/api/status")).status == 401
    assert (await client.get("/api/settings")).status == 401
    assert (await client.get("/api/logs")).status == 401
    response = await client.post("/api/control", json={"action": "stop"}, headers=HEADERS)
    assert response.status == 401
    assert not client.panel.control_path.exists()
    page = await client.get("/")
    assert page.status == 200 and "Cartel Pochven" in await page.text()
    assert page.headers["X-Frame-Options"] == "DENY"


async def test_login_sets_a_strict_session_cookie(client):
    response = await login(client)
    assert response.status == 200
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    status = await (await client.get("/api/status")).json()
    assert status["state"] == "active" and status["version"]
    await client.post("/api/logout", headers=HEADERS)
    assert (await client.get("/api/status")).status == 401


async def test_session_without_remember_me_expires_with_the_browser(client):
    body = {"username": "admin", "password": "correct horse battery", "remember": False}
    response = await client.post("/api/login", json=body, headers=HEADERS)
    assert "Max-Age" not in response.headers["Set-Cookie"]
    client.clock[0] += SESSION_SECONDS + 1
    assert (await client.get("/api/status")).status == 401


async def test_remember_me_survives_a_restart_and_renews(files):
    clock = [1000.0]
    store = files / "panel" / "sessions.json"  # where 1.29 kept them: no longer written

    def make():
        return Panel(
            config_path=files / "config.json",
            log_path=files / "logs" / "wabot.log",
            auth_path=files / "panel-auth.json",
            control_path=files / "panel" / "request",
            sessions_path=store,
            show_status=lambda service: None,
            clock=lambda: clock[0],
        )

    first = TestClient(TestServer(create_app(make())))
    await first.start_server()
    response = await login(first)
    assert f"Max-Age={REMEMBER_SECONDS}" in response.headers["Set-Cookie"]
    token = response.cookies["wabot_session"].value
    await first.close()
    # Only a hash of the token is stored.
    saved = PanelStore(files / STORE_NAME).sessions()
    assert saved and all(token not in key for key in saved)
    assert not store.exists()

    # A new panel process, three weeks later: still logged in, and renewed.
    clock[0] += 21 * 24 * 3600
    second = TestClient(TestServer(create_app(make())))
    await second.start_server()
    second.session.cookie_jar.update_cookies({"wabot_session": token})
    response = await second.get("/api/me")
    assert response.status == 200
    assert f"Max-Age={REMEMBER_SECONDS}" in response.headers["Set-Cookie"]
    clock[0] += 20 * 24 * 3600
    assert (await second.get("/api/me")).status == 200
    await second.post("/api/logout", headers=HEADERS)
    assert (await second.get("/api/me")).status == 401
    assert PanelStore(files / STORE_NAME).sessions() == {}
    await second.close()


async def test_remembered_login_ends_after_thirty_idle_days(client):
    await login(client)
    client.clock[0] += REMEMBER_SECONDS + 1
    assert (await client.get("/api/status")).status == 401


async def test_wrong_passwords_lock_the_address_out(client, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    for _ in range(LOGIN_FAILURES):
        assert (await login(client, "wrong password!")).status == 401
    locked = await login(client)
    assert locked.status == 429
    client.clock[0] += LOCKOUT_SECONDS + 1
    assert (await login(client)).status == 200


async def test_post_without_the_panel_header_is_refused(client):
    await login(client)
    response = await client.post("/api/control", json={"action": "stop"})
    assert response.status == 403
    assert not client.panel.control_path.exists()
    login_form = await client.post("/api/login", data={"password": "x"})
    assert login_form.status == 403


async def test_control_writes_only_known_requests(client):
    await login(client)
    response = await client.post("/api/control", json={"action": "restart"}, headers=HEADERS)
    assert response.status == 200
    assert client.panel.control_path.read_text() == "restart\n"
    status = await (await client.get("/api/status")).json()
    assert status["pending"] == "restart"
    bad = await client.post("/api/control", json={"action": "rm -rf /"}, headers=HEADERS)
    assert bad.status == 400
    assert client.panel.control_path.read_text() == "restart\n"


async def test_a_stale_control_request_stops_blocking_and_is_shown(client):
    # Audit 3: a request the root helper never took blocked every new one with 429 forever.
    import os
    import time

    await login(client)
    assert (
        await client.post("/api/control", json={"action": "stop"}, headers=HEADERS)
    ).status == 200
    client.clock[0] += 30  # past the 10 s pause, but the request is still fresh
    busy = await client.post("/api/control", json={"action": "start"}, headers=HEADERS)
    assert busy.status == 429
    status = await (await client.get("/api/status")).json()
    assert status["pending"] == "stop" and status["pending_stale"] is False
    old = time.time() - 120
    os.utime(client.panel.control_path, (old, old))
    status = await (await client.get("/api/status")).json()
    assert status["pending"] == "stop" and status["pending_stale"] is True
    again = await client.post("/api/control", json={"action": "start"}, headers=HEADERS)
    assert again.status == 200
    assert client.panel.control_path.read_text() == "start\n"
    audit = client.panel.audit_path.read_text(encoding="utf-8")
    assert "dropped a stale bot stop request" in audit


async def test_logs_follow_the_file_and_survive_rotation(client, files):
    # Bytes, not text mode: Windows would write CRLF, and read_log returns the file as it is.
    log_file = files / "logs" / "wabot.log"
    log_file.write_bytes(b"line one\nline two\n")
    await login(client)
    first = await (await client.get("/api/logs")).json()
    assert first["text"] == "line one\nline two\n" and first["reset"]
    with log_file.open("ab") as log:
        log.write(b"line three\n")
    more = await (await client.get(f"/api/logs?offset={first['offset']}")).json()
    assert more["text"] == "line three\n" and not more["reset"]
    log_file.write_bytes(b"new\n")
    rotated = await (await client.get(f"/api/logs?offset={more['offset']}")).json()
    assert rotated["reset"] and rotated["text"] == "new\n"
    assert (await client.get("/api/logs?offset=-1")).status == 400


def test_log_tail_starts_at_a_whole_line(tmp_path):
    path = tmp_path / "wabot.log"
    path.write_bytes(b"x" * 70000 + b"\nlast line\n")  # no CRLF on Windows
    assert read_log(path, None)["text"] == "last line\n"
    assert read_log(tmp_path / "missing.log", None) == {"text": "", "offset": 0, "reset": True}


async def test_settings_show_no_token_and_one_channel_as_empty(client, files):
    await login(client)
    view = await (await client.get("/api/settings")).json()
    assert view["admin_user_id"] == "555"
    main = view["servers"][0]
    assert main["site_board"]["channel_id"] == BOARD
    assert main["site_board"]["timer_channel_id"] == ""
    assert "token" not in json.dumps(view).lower()


async def test_saving_a_server_keeps_other_settings(client, files):
    await login(client)
    body = {
        "name": " Renamed ",
        "features": {"market": True},
        "site_board": {
            "channel_id": BOARD,
            "timer_channel_id": "444444444444444444",
            "kino_role_id": "441",
            "niarja_role_id": "442",
            "archee_role_id": "443",
            "keep_timer_command": True,
        },
    }
    response = await client.put(f"/api/servers/{GUILD}", json=body, headers=HEADERS)
    assert response.status == 200
    saved = json.loads((files / "config.json").read_text())
    server = saved["servers"][0]
    assert server["name"] == "Renamed"
    assert server["features"] == {"timers": True, "market": True, "pvp": False}
    assert server["site_board"]["timer_channel_id"] == "444444444444444444"
    assert server["site_board"]["keep_timer_command"] is True
    assert saved["alerts"] == {"admin_user_id": "555"}
    assert saved["servers"][1]["id"] == OTHER


async def test_invalid_settings_are_refused_and_nothing_is_written(client, files):
    await login(client)
    before = (files / "config.json").read_bytes()
    bad_board = {"site_board": {"channel_id": BOARD, "kino_role_id": "441"}}
    response = await client.put(f"/api/servers/{GUILD}", json=bad_board, headers=HEADERS)
    assert response.status == 400 and "role IDs" in (await response.json())["error"]
    unknown = await client.put("/api/servers/999", json={"name": "x"}, headers=HEADERS)
    assert unknown.status == 400
    feature = await client.put(
        f"/api/servers/{GUILD}", json={"features": {"timers": "yes"}}, headers=HEADERS
    )
    assert feature.status == 400
    admin = await client.put("/api/admin", json={"admin_user_id": "abc"}, headers=HEADERS)
    assert admin.status == 400
    assert (files / "config.json").read_bytes() == before


async def test_admin_id_can_be_changed_and_cleared(client, files):
    await login(client)
    response = await client.put("/api/admin", json={"admin_user_id": " 777 "}, headers=HEADERS)
    assert (await response.json())["settings"]["admin_user_id"] == "777"
    await client.put("/api/admin", json={"admin_user_id": ""}, headers=HEADERS)
    assert json.loads((files / "config.json").read_text())["alerts"] == {"admin_user_id": None}


def test_apply_helpers_validate_like_the_launcher():
    shared = apply_server(config(), GUILD, {"site_board": {"channel_id": None}})
    assert settings_view(shared)["servers"][0]["site_board"]["channel_id"] == ""
    with pytest.raises(ValueError):
        apply_server(config(), GUILD, "nonsense")
    assert apply_admin(config(), None)["alerts"] == {"admin_user_id": None}


def test_old_single_password_file_becomes_the_admin_account(tmp_path):
    path = tmp_path / "panel-auth.json"
    path.write_bytes(json_bytes(hash_password("the old password")))
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=path,
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    store = panel.store  # 2.0.0: the file is read into the panel database once
    assert path.exists() and not (tmp_path / "panel-auth.json.migrated").exists()
    users = load_users(store)
    assert list(users) == ["admin"] and users["admin"]["admin"] is True
    assert check_password(users["admin"], "the old password")
    set_user(store, "kolega", "a long password")
    assert load_users(store)["kolega"]["admin"] is False
    assert check_password(load_users(store)["admin"], "the old password")
    with pytest.raises(ValueError, match="login name"):
        set_user(store, "Bad Name!", "a long password")
    with pytest.raises(ValueError, match="admin"):
        set_user(store, "admin", "a long password", admin=False)


async def test_each_person_logs_in_with_their_own_account(client, files):
    set_user(store_at(files / "panel-auth.json"), "kolega", "kolega password 1")
    assert (await login(client, "kolega password 1", "admin")).status == 401
    assert (await login(client, "kolega password 1", "Kolega")).status == 200
    me = await (await client.get("/api/me")).json()
    assert me["username"] == "kolega" and me["admin"] is False and me["role"] == "trusted"
    # A normal account only looks: no accounts, activity log or bot control.
    assert (await client.get("/api/users")).status == 403
    assert (await client.get("/api/audit")).status == 403
    new = {"username": "x1", "password": "pochven 0123", "admin": True}
    assert (await client.post("/api/users", json=new, headers=HEADERS)).status == 403
    control = await client.post("/api/control", json={"action": "restart"}, headers=HEADERS)
    assert control.status == 403 and not client.panel.control_path.exists()
    audit = (files / "panel" / "audit.log").read_text()
    assert "kolega  127.0.0.1  login" in audit and "kolega password" not in audit


async def test_admin_adds_and_removes_accounts_and_removed_logins_end(client, files):
    other = TestClient(TestServer(create_app(client.panel)))
    await other.start_server()
    try:
        await login(client)
        new = {"username": "kolega", "password": "kolega password 1", "admin": False}
        added = await client.post("/api/users", json=new, headers=HEADERS)
        assert [u["username"] for u in (await added.json())["users"]] == ["admin", "kolega"]
        assert (await login(other, "kolega password 1", "kolega")).status == 200
        assert (await other.get("/api/status")).status == 200
        removed = await client.delete("/api/users/kolega", headers=HEADERS)
        assert removed.status == 200
        assert (await other.get("/api/status")).status == 401
        self_delete = await client.delete("/api/users/admin", headers=HEADERS)
        assert self_delete.status == 400
        demote = {"username": "admin", "password": "another password", "admin": False}
        assert (await client.post("/api/users", json=demote, headers=HEADERS)).status == 400
        lines = (await (await client.get("/api/audit")).json())["lines"]
        assert "removed account kolega" in lines[0] and "added account kolega" in lines[2]
    finally:
        await other.close()


async def test_own_password_change_needs_the_old_one(client, files):
    await login(client)
    wrong = {"old_password": "nope nope nope", "new_password": "brand new password"}
    assert (await client.put("/api/me/password", json=wrong, headers=HEADERS)).status == 400
    short = {"old_password": "correct horse battery", "new_password": "short"}
    assert (await client.put("/api/me/password", json=short, headers=HEADERS)).status == 400
    good = {"old_password": "correct horse battery", "new_password": "brand new password"}
    assert (await client.put("/api/me/password", json=good, headers=HEADERS)).status == 200
    assert (await client.get("/api/status")).status == 200
    await client.post("/api/logout", headers=HEADERS)
    assert (await login(client)).status == 401
    assert (await login(client, "brand new password")).status == 200


async def test_wrong_passwords_lock_one_account_from_many_addresses(client, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    client.panel.public = True
    for number in range(panel_routes_auth.USER_LOGIN_FAILURES):
        headers = {**HEADERS, "X-Forwarded-For": f"203.0.113.{number}"}
        body = {"username": "admin", "password": "wrong password!"}
        assert (await client.post("/api/login", json=body, headers=headers)).status == 401
    fresh = {**HEADERS, "X-Forwarded-For": "198.51.100.7"}
    body = {"username": "admin", "password": "correct horse battery"}
    locked = await client.post("/api/login", json=body, headers=fresh)
    assert locked.status == 429


async def test_public_mode_accepts_any_address_with_a_secure_cookie(client):
    client.panel.public = True
    response = await login(client)
    assert response.status == 200
    assert "Secure" in response.headers["Set-Cookie"]
    assert "Strict-Transport-Security" in response.headers


@pytest.mark.real_scrypt
def test_passwords_use_the_owasp_scrypt_settings():
    from wabot.panel_core import SCRYPT, check_password, hash_password, needs_rehash

    stored = hash_password("long enough password")
    assert stored["scrypt"]["n"] * stored["scrypt"]["p"] >= 2**17 and SCRYPT["r"] == 8
    assert check_password(stored, "long enough password")
    assert not needs_rehash(stored)
    old = {"scrypt": {**stored["scrypt"], "n": 2**14, "p": 1}}
    assert needs_rehash(old)


async def test_an_old_hash_is_replaced_at_the_next_good_login(tmp_path, monkeypatch):
    auth = tmp_path / "auth.json"
    monkeypatch.setattr(panel_core, "SCRYPT", {"n": 2**8, "r": 8, "p": 1})
    set_user(store_at(auth), "boss", "long enough password", admin=True)
    monkeypatch.setattr(panel_core, "SCRYPT", {"n": 2**10, "r": 8, "p": 1})
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=auth,
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    async with TestClient(TestServer(create_app(panel))) as client:
        response = await client.post(
            "/api/login",
            json={"username": "boss", "password": "long enough password"},
            headers={"X-Wabot-Panel": "1"},
        )
        assert response.status == 200
    assert load_users(store_at(auth))["boss"]["scrypt"]["n"] == 2**10


async def test_a_stranger_cannot_set_the_site_address(tmp_path, monkeypatch):
    monkeypatch.setenv("PANEL_ORIGIN", "")
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        public=True,
    )
    async with TestClient(TestServer(create_app(panel))) as client:
        await client.get("/api/me", headers={"Host": "evil.example"})
    assert panel.public_base is None
    monkeypatch.setenv("PANEL_ORIGIN", "https://site.example")
    async with TestClient(TestServer(create_app(panel))) as client:
        await client.get("/api/me", headers={"Host": "evil.example"})
    assert panel.public_base == "https://site.example"


async def test_the_app_keeps_its_panel_under_a_typed_key(tmp_path):
    """The middlewares and the background work find the panel through an AppKey."""
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    app = create_app(panel)
    assert app[panel_core.PANEL] is panel
    assert all(isinstance(key, web.AppKey) for key in app)  # no string keys
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/api/me")
        assert response.status == 401
        assert response.headers["X-Frame-Options"] == "DENY"


def test_panel_saves_alert_channels_and_keeps_them_when_not_sent():
    from wabot.panel_routes_bot import apply_admin, settings_view

    config = {"guild_ids": ["1"], "alerts": {"admin_user_id": "5"}}
    saved = apply_admin(config, "5", {"log_channel_id": "6", "list_channel_id": " 7 "})
    assert saved["alerts"] == {"admin_user_id": "5", "log_channel_id": "6", "list_channel_id": "7"}
    view = settings_view(saved)
    assert (view["log_channel_id"], view["list_channel_id"]) == ("6", "7")
    # An older page sends only the admin: the channels stay.
    assert apply_admin(saved, "9")["alerts"]["log_channel_id"] == "6"
    # Empty fields turn a channel off.
    assert apply_admin(saved, "5", {"log_channel_id": ""})["alerts"] == {
        "admin_user_id": "5",
        "list_channel_id": "7",
    }


def test_panel_saves_the_7_62_in_pochven_switch():
    import pytest

    from wabot.panel_routes_bot import apply_admin, settings_view

    config = {"guild_ids": ["1"], "alerts": {"admin_user_id": "5", "list_channel_id": "7"}}
    saved = apply_admin(config, "5", {"list_pochven": True})
    assert saved["alerts"]["list_pochven"] is True
    assert settings_view(saved)["list_pochven"] is True
    assert settings_view(config)["list_pochven"] is False
    # Off is saved as no key, like before 2.4.0.
    assert "list_pochven" not in apply_admin(saved, "5", {"list_pochven": False})["alerts"]
    with pytest.raises(ValueError):
        apply_admin(config, "5", {"list_pochven": "yes"})
