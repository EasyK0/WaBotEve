"""Wrong passwords: growing waits, then a block only an admin lifts (2026-12-01)."""

import asyncio
import json
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import panel_core, panel_routes_auth
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_bridge import PanelBridge
from wabot.panel_core import set_user
from wabot.panel_link import ALERTS_DIR
from wabot.panel_routes_auth import LOGIN_FAILURES, LOGIN_STEPS

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    set_user(store_at(tmp_path / "auth.json"), "pilot", PASSWORD, admin=False)
    (tmp_path / "panel").mkdir()
    clock = [1000.0]
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock, client.panel = clock, panel
    return client


async def login(client, name="pilot", password=PASSWORD):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": password}
    return await client.post("/api/login", json=body, headers=HEADERS)


async def test_waits_grow_then_the_address_is_blocked_and_the_admin_told(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        for _ in range(LOGIN_FAILURES - 1):  # typos are free
            assert (await login(client, password="wrong password!")).status == 401
        assert (await login(client)).status == 200  # and a good login starts over
        for _ in range(LOGIN_FAILURES - 1):
            assert (await login(client, password="wrong password!")).status == 401
        messages = []
        for wait in LOGIN_STEPS:
            assert (await login(client, password="wrong password!")).status == 401
            refused = await login(client)  # even the right password waits
            assert refused.status == 429
            messages.append((await refused.json())["error"])
            client.clock[0] += wait + 1
        assert messages[0].endswith("in 30 seconds.") and messages[-1].endswith("in 15 minutes.")
        assert messages[2].endswith("in 3 minutes.")
        # One more wrong password after the 15 minutes: the address is blocked for a day.
        assert (await login(client, password="wrong password!")).status == 401
        client.clock[0] += 23 * 3600
        blocked = await login(client)
        assert blocked.status == 403 and "blocked" in (await blocked.json())["error"]
        saved = store_at(tmp_path / "auth.json").document("login-blocks")
        assert list(saved) == ["ip:127.0.0.1"]
        alerts = list((tmp_path / "panel" / ALERTS_DIR).glob("*.json"))
        assert len(alerts) == 1 and "127.0.0.1" in json.loads(alerts[0].read_text())["text"]

        # The admin lifts it (here from a new panel, as after a restart: the block stays).
        panel = client.panel
        panel.__dict__.pop("_blocks", None)
        assert "ip:127.0.0.1" in panel.login_blocks()
        panel._blocks.clear()  # stand-in for the admin's login from elsewhere
        assert (await login(client, "boss")).status == 200
        panel._blocks["ip:127.0.0.1"] = {"at": 1, "wrong": 11}
        listing = await (await client.get("/api/users-blocks")).json()
        assert [b["key"] for b in listing["blocks"]] == ["ip:127.0.0.1"]
        gone = await client.delete("/api/users-blocks/ip:127.0.0.1", headers=HEADERS)
        assert gone.status == 200 and (await gone.json())["blocks"] == []
        assert (await login(client)).status == 200
        # A block that was never lifted ends by itself after a day.
        panel._blocks["ip:127.0.0.1"] = {"at": int(client.clock[0]), "wrong": 11}
        assert (await login(client)).status == 403
        client.clock[0] += panel_routes_auth.ADDRESS_BLOCK_SECONDS
        assert (await login(client)).status == 200
    finally:
        await client.close()


async def test_nobody_can_lock_an_account_from_many_addresses(tmp_path, monkeypatch):
    """Fix plan 2026-12-01: an account only ever waits, and a browser that logged in to
    it before is not stopped by someone else guessing its password."""
    client = await start(tmp_path, monkeypatch)
    client.panel.public = True
    try:
        home = {**HEADERS, "X-Forwarded-For": "198.51.100.7"}
        body = {"username": "boss", "password": PASSWORD}
        first = await client.post("/api/login", json=body, headers=home)
        assert first.status == 200
        device = first.cookies["wabot_device"]  # Secure, so the test jar does not keep it
        wrong = {"username": "boss", "password": "wrong password!"}
        for number in range(60):  # each try from another IPv6 /64
            attacker = {**HEADERS, "X-Forwarded-For": f"2001:db8:{number:x}::1"}
            client.session.cookie_jar.clear()
            status = (await client.post("/api/login", json=wrong, headers=attacker)).status
            assert status in (401, 429)
            client.clock[0] += 60
        assert client.panel.login_blocks() == {}  # nothing blocked for good
        client.session.cookie_jar.clear()
        stranger = {**HEADERS, "X-Forwarded-For": "192.0.2.50"}
        assert (await client.post("/api/login", json=body, headers=stranger)).status == 429
        client.session.cookie_jar.update_cookies({"wabot_device": device.value})
        assert (await client.post("/api/login", json=body, headers=home)).status == 200
        # Addresses in one IPv6 /64 count as one.
        assert panel_routes_auth.address_group("2001:db8:1:2:aaaa::1") == "2001:db8:1:2::/64"
        assert panel_routes_auth.address_group("::ffff:203.0.113.9") == "203.0.113.9"
    finally:
        await client.close()


async def test_only_admins_see_and_lift_blocks(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        assert (await login(client)).status == 200
        assert (await client.get("/api/users-blocks")).status == 403
        response = await client.delete("/api/users-blocks/ip:127.0.0.1", headers=HEADERS)
        assert response.status == 403
    finally:
        await client.close()


def test_the_bot_forwards_panel_alerts_to_the_admin(tmp_path):
    sent = []
    bot = SimpleNamespace(alerts=SimpleNamespace(notify=lambda key, text: sent.append(text)))
    bridge = PanelBridge(bot, None, tmp_path, clock=lambda: 100_000.0)
    inbox = tmp_path / ALERTS_DIR
    inbox.mkdir()
    (inbox / "a1.json").write_text(json.dumps({"text": "🔒 blocked", "created_at": 99_990}))
    (inbox / "old.json").write_text(json.dumps({"text": "stale", "created_at": 1}))
    (inbox / "bad.json").write_text("not json")
    bridge.forward_alerts()
    assert sent == ["🔒 blocked"] and not list(inbox.iterdir())


async def test_a_burst_of_parallel_logins_is_counted(tmp_path, monkeypatch):
    """Audit 2, H1: tries sent at the same moment cannot slip past the counter."""
    import asyncio

    client = await start(tmp_path, monkeypatch)
    try:
        client.session.cookie_jar.clear()
        wrong = {"username": "pilot", "password": "wrong password!"}
        tries = [client.post("/api/login", json=wrong, headers=HEADERS) for _ in range(40)]
        statuses = [r.status for r in await asyncio.gather(*tries)]
        assert statuses.count(401) <= LOGIN_FAILURES + 1
        assert set(statuses) <= {401, 429, 503}
    finally:
        await client.close()


async def test_home_address_skips_the_account_wait_and_alerts_are_grouped(tmp_path, monkeypatch):
    """Audit 2, M2 and M21: a stranger keeps guessing; the owner at home (a new browser)
    still gets in, admins can end the wait, and they get one message an hour."""
    client = await start(tmp_path, monkeypatch)
    client.panel.public = True
    try:
        home = {**HEADERS, "X-Forwarded-For": "198.51.100.7"}
        body = {"username": "pilot", "password": PASSWORD}
        assert (await client.post("/api/login", json=body, headers=home)).status == 200
        wrong = {"username": "pilot", "password": "wrong password!"}
        for number in range(40):
            attacker = {**HEADERS, "X-Forwarded-For": f"2001:db8:{number:x}::1"}
            client.session.cookie_jar.clear()
            client.clock[0] += 15 * 60 + 1 if number >= 10 else 1
            await client.post("/api/login", json=wrong, headers=attacker)
        client.session.cookie_jar.clear()
        other = {**HEADERS, "X-Forwarded-For": "192.0.2.50"}
        assert (await client.post("/api/login", json=body, headers=other)).status == 429
        alerts = list((tmp_path / "panel" / ALERTS_DIR).glob("*.json"))
        assert len(alerts) == 1
        # The admin sees the wait.
        admin = {"username": "boss", "password": PASSWORD}
        signed = await client.post("/api/login", json=admin, headers=home)
        assert signed.status == 200
        session = {k: v.value for k, v in signed.cookies.items()}  # Secure: not in the jar
        client.session.cookie_jar.update_cookies(session)
        listing = await client.get("/api/users-blocks", headers=home)
        rows = (await listing.json())["blocks"]
        assert any(row["key"] == "user:pilot" and row.get("until") for row in rows)
        # The owner at home, in a new browser, still gets in, and that ends the wait.
        client.session.cookie_jar.clear()
        assert (await client.post("/api/login", json=body, headers=home)).status == 200
        client.session.cookie_jar.clear()
        assert (await client.post("/api/login", json=body, headers=other)).status == 200
        # An admin can end such a wait too.
        client.panel.login_tries["user:pilot"] = (20, client.clock[0] + 900, client.clock[0])
        client.session.cookie_jar.update_cookies(session)
        ended = await client.delete("/api/users-blocks/user:pilot", headers=home)
        assert ended.status == 200 and "user:pilot" not in client.panel.login_tries
    finally:
        await client.close()


async def test_a_good_login_does_not_clear_guesses_at_another_account(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        for _ in range(4):
            for _ in range(LOGIN_FAILURES - 1):
                await login(client, name="boss", password="wrong password!")
            assert (await login(client)).status in (200, 429)
        assert (await login(client, name="boss", password="wrong password!")).status == 429
    finally:
        await client.close()


async def test_sign_ups_count_per_ipv6_block(tmp_path, monkeypatch):
    """Audit 2, M3/M4."""
    client = await start(tmp_path, monkeypatch)
    client.panel.public = True
    options = store_at(tmp_path / "auth.json")
    options.save_document("options", {"signup": "open"})
    try:
        statuses = []
        for number in range(6):
            headers = {**HEADERS, "X-Forwarded-For": f"2001:db8:1:1::{number + 1}"}
            body = {"username": f"new{number}", "password": PASSWORD}
            client.session.cookie_jar.clear()
            statuses.append((await client.post("/api/register", json=body, headers=headers)).status)
        assert statuses[:3] == [200, 200, 200] and set(statuses[3:]) == {429}
        # Wrong codes from many addresses: after 50 an hour codes stop working.
        options.save_document("options", {"signup": "code", "signup_code": "right-code-123"})
        for number in range(panel_routes_auth.WRONG_CODES_PER_HOUR):
            headers = {**HEADERS, "X-Forwarded-For": f"2001:db8:{number + 10:x}::1"}
            body = {"username": "guess", "password": PASSWORD, "code": f"guess{number}"}
            await client.post("/api/register", json=body, headers=headers)
        headers = {**HEADERS, "X-Forwarded-For": "2001:db8:ffff::1"}
        body = {"username": "late", "password": PASSWORD, "code": "right-code-123"}
        assert (await client.post("/api/register", json=body, headers=headers)).status == 429
    finally:
        await client.close()


async def test_changing_the_password_checks_one_at_a_time(tmp_path, monkeypatch):
    """Audit 2, M20: parallel guesses at the current password are counted; the address
    is not blocked for everyone else."""
    import asyncio

    client = await start(tmp_path, monkeypatch)
    try:
        assert (await login(client)).status == 200
        body = {"old_password": "wrong password!", "new_password": "another long password"}
        tries = [client.put("/api/me/password", json=body, headers=HEADERS) for _ in range(30)]
        statuses = [r.status for r in await asyncio.gather(*tries)]
        assert statuses.count(400) <= LOGIN_FAILURES + 1
        assert client.panel.login_blocks() == {}
    finally:
        await client.close()


async def test_one_browser_stays_known_for_two_accounts(tmp_path, monkeypatch):
    """Audit 2: the device cookie is shared by the accounts used in a browser; a new
    password forgets the browsers that knew the old one."""
    client = await start(tmp_path, monkeypatch)
    try:
        body = {"username": "pilot", "password": PASSWORD}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        await client.post("/api/logout", headers=HEADERS)
        body = {"username": "boss", "password": PASSWORD}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        users = panel_core.load_users(store_at(tmp_path / "auth.json"))
        assert users["pilot"]["devices"] == users["boss"]["devices"]
        change = {"old_password": PASSWORD, "new_password": "another long password"}
        assert (await client.put("/api/me/password", json=change, headers=HEADERS)).status == 200
        assert "devices" not in panel_core.load_users(store_at(tmp_path / "auth.json"))["boss"]
    finally:
        await client.close()
