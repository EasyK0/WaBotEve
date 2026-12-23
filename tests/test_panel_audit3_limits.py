"""Audit 3, package 14: sign-up limits, the bot status cache, wrong-password counters and
alerts, and the Discord link code limit."""

import asyncio
import json

import pytest
from panel_accounts import store_at
from test_panel_audit3_accounts import PASSWORD, login, start
from test_panel_link import login as link_login
from test_panel_link import panel_client

from wabot import panel_routes_bot
from wabot.panel_core import load_users
from wabot.panel_link import ALERTS_DIR
from wabot.panel_routes_auth import (
    LOGIN_FAILURES,
    LOGIN_STEPS,
    MAX_LIMIT_ENTRIES,
    SIGNUPS_PER_HOUR,
    WRONG_CODES_PER_HOUR,
)
from wabot.panel_routes_site import LINK_CODES_PER_MINUTE

HEADERS = {"X-Wabot-Panel": "1"}


def alerts(tmp_path):
    folder = tmp_path / "panel" / ALERTS_DIR
    if not folder.is_dir():
        return []
    return [json.loads(p.read_text())["text"] for p in sorted(folder.iterdir())]


async def test_a_one_time_invite_works_while_wrong_codes_pause_the_shared_one(
    tmp_path, monkeypatch
):
    client = await start(tmp_path, monkeypatch, signup="code")
    try:
        await login(client, "boss")
        await client.put(
            "/api/users-signup",
            json={"mode": "code", "code": "shared-secret", "code_roles": []},
            headers=HEADERS,
        )
        made = await client.post(
            "/api/users-invites", json={"roles": [], "uses": 1, "days": 7}, headers=HEADERS
        )
        invite = (await made.json())["code"]
        client.session.cookie_jar.clear()
        client.panel.failures["badcode:*"] = (WRONG_CODES_PER_HOUR, client.clock[0])
        body = {"username": "guesser", "password": PASSWORD, "code": "WRONG-CODE"}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 429
        body = {"username": "sharer", "password": PASSWORD, "code": "shared-secret"}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 429
        body = {"username": "invited1", "password": PASSWORD, "code": invite}
        response = await client.post("/api/register", json=body, headers=HEADERS)
        assert response.status == 200, await response.text()
        assert "invited1" in load_users(store_at(client.auth))
    finally:
        await client.close()


async def test_waiting_sign_ups_do_not_use_up_the_hourly_limit(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch, signup="approval")
    try:
        client.session.cookie_jar.clear()
        for n in range(3):
            body = {"username": f"waiting{n}", "password": PASSWORD}
            # Different addresses: the per-address limit is not what is tested here.
            client.panel.failures.pop("signup:127.0.0.1", None)
            response = await client.post("/api/register", json=body, headers=HEADERS)
            assert (await response.json()).get("pending")
        assert client.panel.failures.get("signup:*", (0, 0))[0] == 0
        assert SIGNUPS_PER_HOUR > 3
    finally:
        await client.close()


async def test_the_bot_status_is_asked_once_for_everyone(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    calls = []

    async def show(service):
        calls.append(service)
        await asyncio.sleep(0)
        return {"ActiveState": "active" if len(calls) == 1 else "failed"}

    client.panel.show_status = show
    try:
        await login(client, "boss")
        first = await asyncio.gather(*(client.get("/api/status") for _ in range(5)))
        assert {(await r.json())["state"] for r in first} == {"active"}
        assert len(calls) == 1
        client.clock[0] += 6
        assert (await (await client.get("/api/status")).json())["state"] == "failed"
        assert len(calls) == 2
        # Others get the last known state at once; a fresh one is fetched behind it.
        await login(client, "bob")
        client.clock[0] += 6
        state = (await (await client.get("/api/status")).json())["state"]
        assert state == "failed"
    finally:
        await client.close()


async def test_a_hung_systemctl_is_killed(monkeypatch):
    killed = []

    class Hung:
        async def communicate(self):
            raise TimeoutError

        def kill(self):
            killed.append(True)

        async def wait(self):
            return -9

    async def spawn(*args, **kwargs):
        return Hung()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(TimeoutError):
        await panel_routes_bot.systemctl_show("wabot")
    assert killed == [True]


async def test_wrong_current_passwords_have_their_own_text_and_show_in_blocks(
    tmp_path, monkeypatch
):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        body = {"old_password": "not the password", "new_password": "a brand new password"}
        for _ in range(LOGIN_FAILURES + len(LOGIN_STEPS)):
            client.clock[0] += 1000
            response = await client.put("/api/me/password", json=body, headers=HEADERS)
            assert response.status == 400
        texts = alerts(tmp_path)
        assert any("logged-in account bob" in t for t in texts), texts
        assert not any("guessing the password of b" in t for t in texts)  # not "of b" cut short
        await login(client, "boss")
        blocks = (await (await client.get("/api/users-blocks")).json())["blocks"]
        assert [b["key"] for b in blocks] == ["pw:bob"]
    finally:
        await client.close()


async def test_alerts_are_held_back_per_kind_and_account(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        panel = client.panel
        panel._login_alert("about alice", kind="user", who="alice")
        panel._login_alert("about alice again", kind="user", who="alice")
        panel._login_alert("about bob", kind="user", who="bob")
        panel._login_alert("an address", kind="ip", who="ip:1.2.3.4")
        assert alerts(tmp_path).__len__() == 3
    finally:
        await client.close()


async def test_old_counters_are_swept_and_capped(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        panel = client.panel
        now = client.clock[0]
        for n in range(MAX_LIMIT_ENTRIES + 500):
            panel.login_tries[f"ip:10.0.{n // 250}.{n % 250}"] = (1, 0.0, now)
            panel.failures[f"signup:10.1.{n // 250}.{n % 250}"] = (1, now)
        panel.login_tries["ip:old"] = (3, 0.0, now - 10 * 24 * 3600)
        panel.login_targets["ip:old"] = {"x"}
        panel.failures["signup:*"] = (1, now - 10)
        panel._sweep_limits(force=True)
        assert len(panel.login_tries) <= MAX_LIMIT_ENTRIES
        assert len(panel.failures) <= MAX_LIMIT_ENTRIES
        assert "ip:old" not in panel.login_tries and "ip:old" not in panel.login_targets
        assert "signup:*" in panel.failures
    finally:
        await client.close()


async def test_discord_link_codes_are_limited_per_minute(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        await link_login(client, "kowal")
        for _ in range(LINK_CODES_PER_MINUTE):
            assert (await client.post("/api/discord/code", headers=HEADERS)).status == 200
        assert (await client.post("/api/discord/code", headers=HEADERS)).status == 429
    finally:
        await client.close()
