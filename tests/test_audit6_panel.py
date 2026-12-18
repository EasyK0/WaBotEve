"""Audit 6 (panel.py, 6A-1..6A-4): logging in does not tell which logins exist (by the
time of the answer or by the waits), a look-alike login cannot be signed up, and a
request with an unknown charset is a 400, not a server error."""

import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel_core, panel_routes_auth
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, name_in_use, save_users, set_user
from wabot.panel_link import ALERTS_DIR
from wabot.panel_routes_auth import USER_LOGIN_FAILURES

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"
WRONG = "wrong password!!"


async def start(tmp_path, monkeypatch, signup="open"):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    set_user(store_at(auth), "pilot", PASSWORD, admin=False)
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
    # Each request says which address it comes from (the test server is always 127.0.0.1).
    panel.client_address = lambda request: request.headers.get("X-Test-Address", "10.0.0.1")
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock, client.panel, client.auth = clock, panel, auth
    return client


async def login(client, name, password=PASSWORD, address="10.0.0.1"):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": password}
    headers = {**HEADERS, "X-Test-Address": address}
    return await client.post("/api/login", json=body, headers=headers)


async def test_an_unknown_login_runs_scrypt_like_a_known_one(tmp_path, monkeypatch):
    """6A-1: an unknown login answered without scrypt (~50 ms quicker), so the answer
    time told which logins exist."""
    client = await start(tmp_path, monkeypatch)
    checked = []
    real = panel_core.check_password

    def counting(stored, password):
        checked.append(stored)
        return real(stored, password)

    monkeypatch.setattr(panel_routes_auth, "check_password", counting)  # read there
    try:
        assert (await login(client, "pilot", WRONG)).status == 401
        assert (await login(client, "nobody", WRONG, "10.0.0.2")).status == 401
        assert len(checked) == 2
        assert "scrypt" in checked[1]  # a real hash, with the same scrypt parameters
        assert checked[1]["scrypt"]["n"] == checked[0]["scrypt"]["n"]
        # The hash nobody knows never logs anyone in, not even with an empty account list.
        assert (await login(client, "nobody", PASSWORD, "10.0.0.3")).status == 401
        assert (await login(client, "pilot", PASSWORD, "10.0.0.4")).status == 200
    finally:
        await client.close()


async def test_an_unknown_login_waits_like_a_known_one(tmp_path, monkeypatch):
    """6A-2: only existing accounts got the account's waits, so after 10 wrong passwords
    from a few addresses a new address saw "try again in 30 seconds" for a real login
    and "wrong login or password" for a made-up one."""
    client = await start(tmp_path, monkeypatch)
    try:
        for index, name in enumerate(("pilot", "ghost")):
            tries = 0
            for number in range(1, 5):  # 4 tries per address: no address wait yet
                for _ in range(4):
                    if tries < USER_LOGIN_FAILURES:
                        address = f"10.{index + 1}.{number}.1"
                        response = await login(client, name, WRONG, address)
                        assert response.status == 401
                        tries += 1
        real = await login(client, "pilot", WRONG, "10.9.9.9")
        made_up = await login(client, "ghost", WRONG, "10.9.9.8")
        assert real.status == made_up.status == 429
        assert (await real.json())["error"] == (await made_up.json())["error"]
    finally:
        await client.close()


def test_guesses_at_an_unknown_login_raise_no_alert(tmp_path):
    """6A-2: the waits of a made-up login are quiet: no audit line, no Discord alert."""
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        link_folder=tmp_path / "panel",
        audit_path=tmp_path / "audit.log",
        clock=lambda: 1000.0,
    )
    for _ in range(USER_LOGIN_FAILURES + 10):
        panel._login_wrong(None, "user:ghost", USER_LOGIN_FAILURES, quiet=True)
    assert panel.login_tries["user:ghost"][1] > 1000.0  # it waits like a real account
    assert not (tmp_path / "panel" / ALERTS_DIR).exists()
    assert not (tmp_path / "audit.log").exists()
    assert "user:ghost" not in panel.login_blocks()  # and is never blocked


def test_a_look_alike_login_is_taken():
    """6A-3: a board name could not imitate a login ("b o b"), but a new login could."""
    users = {"bob": {}, "boss": {"web_id": "Big.Boss"}}
    for copy in ("B.o.b", "b_o_b", "B-O-B", "bigboss", "big_boss"):
        assert name_in_use(users, copy), copy
    assert not name_in_use(users, "bob2")
    assert not name_in_use(users, "B.o.b", by="bob")  # an account may respell its own


async def test_a_look_alike_login_cannot_sign_up_or_be_renamed_to(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        for copy in ("P.i.l.o.t", "pi_lot"):
            body = {"username": copy, "password": PASSWORD}
            headers = {**HEADERS, "X-Test-Address": "10.5.5.5"}
            response = await client.post("/api/register", json=body, headers=headers)
            assert response.status == 409, copy
        assert "P.i.l.o.t" not in load_users(store_at(client.auth))
        assert (await login(client, "boss")).status == 200
        users = load_users(store_at(client.auth))
        users["mate"] = dict(users["pilot"], admin=False)
        save_users(store_at(client.auth), users)
        renamed = await client.put(
            "/api/users/mate/name", json={"username": "Pi.lot"}, headers=HEADERS
        )
        assert renamed.status == 400
    finally:
        await client.close()


async def test_an_unknown_charset_is_a_bad_request_not_a_server_error(tmp_path, monkeypatch):
    """6A-4: aiohttp decodes the body with the charset the request names; one Python does
    not know raised LookupError, a 500 with a stack trace in the log, before logging in."""
    client = await start(tmp_path, monkeypatch)
    bogus = {**HEADERS, "Content-Type": "application/json; charset=no-such-charset"}
    body = json.dumps({"username": "pilot", "password": PASSWORD}).encode()
    try:
        response = await client.post("/api/login", data=body, headers=bogus)
        assert response.status == 401
        assert (await login(client, "boss")).status == 200
        cleared = await client.post("/api/map-chat/clear", data=b"{}", headers=bogus)
        assert cleared.status == 400
        answered = await client.post("/api/map-chat/1/answer", data=b"{}", headers=bogus)
        assert answered.status == 400
        posted = await client.post("/api/chat", data=b"{}", headers=bogus)
        assert posted.status == 400  # an empty message, not a server error
    finally:
        await client.close()


async def test_the_762_list_is_read_off_the_event_loop(tmp_path, monkeypatch):
    """6A-5: list_rows() and roster_names() parse up to 2000 forum pilots (tens of ms);
    they ran on the event loop and held up every other request meanwhile."""
    import threading

    client = await start(tmp_path, monkeypatch)
    panel = client.panel
    seen = []
    rows, names = panel.list_rows, panel.roster_names

    def list_rows(*args, **kwargs):
        seen.append(("rows", threading.current_thread() is threading.main_thread()))
        return rows(*args, **kwargs)

    def roster_names():
        seen.append(("names", threading.current_thread() is threading.main_thread()))
        return names()

    panel.list_rows, panel.roster_names = list_rows, roster_names
    try:
        assert (await login(client, "boss")).status == 200
        for path in ("/api/list762", "/api/roster-new", "/api/roster", "/api/kills"):
            assert (await client.get(path)).status == 200, path
        assert {kind for kind, _ in seen} == {"rows", "names"}
        assert not any(on_loop for _, on_loop in seen), seen
    finally:
        await client.close()
