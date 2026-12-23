"""Fix plan 2026-12-01, package 1: removed accounts, broken sign-ups, View as."""

import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import roles_of, set_user, store_at

from wabot import panel_core, panel_routes_chat, panel_routes_page, panel_routes_users
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users
from wabot.panel_link import CODES_FILE, LINKS_FILE

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    set_user(store_at(tmp_path / "auth.json"), "bob", PASSWORD, admin=False)
    (tmp_path / "panel").mkdir()
    (tmp_path / "panel" / "options.json").write_text('{"signup": "open"}')
    clock = [1000.0]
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
        clock=lambda: clock[0],
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock, client.panel = clock, panel
    return client


async def login(client, name, password=PASSWORD):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": password}
    return await client.post("/api/login", json=body, headers=HEADERS)


async def test_a_removed_account_leaves_nothing_to_a_new_one(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    folder = tmp_path / "panel"
    try:
        (folder / LINKS_FILE).write_text(json.dumps({"bob": {"discord_id": "42", "name": "Real"}}))
        (folder / CODES_FILE).write_text(json.dumps({"h": {"user": "bob"}, "k": {"user": "x"}}))
        await login(client, "bob")
        await client.post("/api/chat", json={"text": "hi from bob"}, headers=HEADERS)
        await login(client, "boss")
        assert (await client.delete("/api/users/bob", headers=HEADERS)).status == 200
        assert json.loads((folder / LINKS_FILE).read_text()) == {}
        assert list(json.loads((folder / CODES_FILE).read_text())) == ["k"]

        # Nobody signs up as bob for 30 days.
        client.session.cookie_jar.clear()
        body = {"username": "Bob", "password": PASSWORD}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 409

        # An admin may give the login to someone new: a fresh board ID, not bob's messages.
        await login(client, "boss")
        add = {"username": "bob", "password": PASSWORD, "admin": False}
        assert (await client.post("/api/users", json=add, headers=HEADERS)).status == 200
        fresh = load_users(store_at(tmp_path / "auth.json"))["bob"]
        assert fresh["web_id"] == "bob.2" and fresh["roles"] == {}
        give = {"role": "live", "on": True, "users": ["bob"]}
        assert (await client.put("/api/users-roles", json=give, headers=HEADERS)).status == 200
        await login(client, "bob")
        chat = await (await client.get("/api/chat")).json()
        old = [m for m in chat["messages"] if m["text"] == "hi from bob"]
        assert old and not old[0]["mine"] and old[0]["name"] == "bob"
        assert (await client.get("/api/discord")).status in (200, 403)
        if (await client.get("/api/discord")).status == 200:
            assert not (await (await client.get("/api/discord")).json()).get("linked")

        # After 30 days the login is free again for sign-ups.
        await login(client, "boss")
        await client.delete("/api/users/bob", headers=HEADERS)
        client.clock[0] += panel_routes_users.RETIRED_NAME_SECONDS + 1
        client.session.cookie_jar.clear()
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 200
    finally:
        await client.close()


async def test_a_broken_sign_up_makes_no_account(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        for bad in ({"lang": []}, {"lang": {"x": 1}}, {"username": ["a"]}):
            body = {"username": "newbie", "password": PASSWORD, **bad}
            response = await client.post("/api/register", json=body, headers=HEADERS)
            assert response.status in (200, 400, 409), bad  # never 500
            client.session.cookie_jar.clear()
        users = load_users(store_at(tmp_path / "auth.json"))
        assert list(users) == ["boss", "bob", "newbie"]  # the bad lang was just ignored
        # Each try counts, so one address cannot fill the panel with accounts.
        statuses = []
        for number in range(6):
            body = {"username": f"spam{number}", "password": PASSWORD}
            statuses.append((await client.post("/api/register", json=body, headers=HEADERS)).status)
            client.session.cookie_jar.clear()
        assert 429 in statuses
        await login(client, "bob")
        for body in ({"lang": []}, {"lang": {"a": 1}}):
            assert (await client.put("/api/me/lang", json=body, headers=HEADERS)).status == 400
    finally:
        await client.close()


async def test_view_as_and_the_audit_log(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        # A login name with a line break cannot write a fake line in the audit log.
        fake = {"username": "x\n2026-01-01  boss  1.2.3.4  removed account bob", "password": "x"}
        await client.post("/api/login", json=fake, headers=HEADERS)
        log = (tmp_path / "panel" / "audit.log").read_text()
        assert len(log.splitlines()) == 1 and "removed account" not in log
        await login(client, "boss")
        view = {**HEADERS, "X-Wabot-View-As": "live"}
        refused = await client.put("/api/me/lang", json={"lang": "ru"}, headers=view)
        assert refused.status == 403
    finally:
        await client.close()


async def test_pings_on_one_gate_can_be_cleared(tmp_path, monkeypatch):
    """2026-12-01: the gate menu clears the camp on that gate, both ends, nothing else."""
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        for ping in (
            {"kind": "gatecamp", "system": "Kino", "gate": "Otela"},
            {"kind": "bubbles", "system": "Otela", "gate": "Kino"},
            {"kind": "gatecamp", "system": "Kino", "gate": "Nalvula"},
            {"kind": "fight", "system": "Kino"},
        ):
            assert (await client.post("/api/map-chat", json={"ping": ping}, headers=HEADERS)).ok
        body = {"system": "Kino", "gate": "Otela"}
        data = await (await client.post("/api/map-chat/clear", json=body, headers=HEADERS)).json()
        assert data["cleared"] == 2
        left = [m["ping"] for m in data["messages"] if m.get("ping")]
        assert [p.get("gate") for p in left] == ["Nalvula", None]
        bad = {"system": "Kino", "gate": "Archee"}
        assert (await client.post("/api/map-chat/clear", json=bad, headers=HEADERS)).status == 400
    finally:
        await client.close()


async def test_quick_answers_under_a_ping(tmp_path, monkeypatch):
    """2026-12-02: "On my way" and the like under a ping, one per person."""
    client = await start(tmp_path, monkeypatch)
    try:
        users = load_users(store_at(tmp_path / "auth.json"))
        users["bob"]["roles"] = roles_of("trusted")
        panel_core.save_users(store_at(tmp_path / "auth.json"), users)
        await login(client, "boss")
        ping = {"ping": {"kind": "hostiles", "system": "Kino", "count": 3}}
        data = await (await client.post("/api/map-chat", json=ping, headers=HEADERS)).json()
        ping_id = data["messages"][-1]["id"]
        await client.post("/api/map-chat", json={"text": "plain"}, headers=HEADERS)
        plain_id = ping_id + 1
        answer = lambda m, a: client.post(  # noqa: E731
            f"/api/map-chat/{m}/answer", json={"answer": a}, headers=HEADERS
        )
        data = await (await answer(ping_id, "omw")).json()  # the one who pinged can answer too
        assert next(m for m in data["messages"] if m["id"] == ping_id)["answers"][0]["mine"]
        await answer(ping_id, "omw")  # and take it back
        site = {"ping": {"kind": "site", "system": "Ala"}}
        data = await (await client.post("/api/map-chat", json=site, headers=HEADERS)).json()
        site_id = data["messages"][-1]["id"]
        assert (await answer(site_id, "omw")).status == 400  # a site has only its own two
        assert (await answer(site_id, "taking")).status == 200
        assert (await answer(ping_id, "helping")).status == 400
        scout = {"ping": {"kind": "scout", "system": "Ala"}}
        data = await (await client.post("/api/map-chat", json=scout, headers=HEADERS)).json()
        assert data["messages"][-1]["answer_keys"] == ["scouting", "cant"]

        await login(client, "bob")
        assert (await answer(plain_id, "omw")).status == 404  # not a ping
        assert (await answer(ping_id, "dance")).status == 400
        data = await (await answer(ping_id, "omw")).json()
        mine = next(m for m in data["messages"] if m["id"] == ping_id)
        assert mine["answers"] == [{"key": "omw", "mine": True, "count": 1, "names": ["bob"]}]
        data = await (await answer(ping_id, "cant")).json()  # changing it: one per person
        mine = next(m for m in data["messages"] if m["id"] == ping_id)
        assert [a["key"] for a in mine["answers"]] == ["cant"]
        data = await (await answer(ping_id, "cant")).json()  # the same again takes it back
        assert next(m for m in data["messages"] if m["id"] == ping_id)["answers"] == []
        await answer(ping_id, "checking")

        await login(client, "boss")
        data = await (await client.get("/api/map-chat")).json()
        seen = next(m for m in data["messages"] if m["id"] == ping_id)["answers"]
        assert seen == [{"key": "checking", "mine": False, "count": 1, "names": ["bob"]}]
    finally:
        await client.close()


async def test_open_pages_learn_about_an_update(tmp_path, monkeypatch):
    """2026-12-02: the status carries a fingerprint of the page; a new one after an
    update makes every open page reload itself."""
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        status = await (await client.get("/api/status")).json()
        assert len(status["page"]) == 12 and status["page"] == panel_routes_page.page_build()
    finally:
        await client.close()


async def test_chat_limits_and_mute_cover_every_action(tmp_path, monkeypatch):
    """Audit 2 + package 4: answers, photos, clears and red pings have limits; a muted
    account cannot clear pings or pin notes; answer pushes are not urgent and come once
    a minute; board names are unique; mentions are kept as sent."""
    client = await start(tmp_path, monkeypatch)
    sent = []
    try:
        users = load_users(store_at(tmp_path / "auth.json"))
        users["bob"]["roles"] = roles_of("trusted")
        panel_core.save_users(store_at(tmp_path / "auth.json"), users)
        center = client.panel.push_center()
        monkeypatch.setattr(type(center), "enabled", property(lambda self: True))
        monkeypatch.setattr(type(center), "subscribed", lambda self: {"boss", "bob"})
        monkeypatch.setattr(type(center), "notify", lambda self, users, item: sent.append(item))
        monkeypatch.setattr(client.panel, "_sees_room", lambda name, room: True)

        await login(client, "boss")
        ping = {"ping": {"kind": "hostiles", "system": "Kino", "count": 3}}
        data = await (await client.post("/api/map-chat", json=ping, headers=HEADERS)).json()
        ping_id = data["messages"][-1]["id"]

        await login(client, "bob")
        answer = lambda a: client.post(  # noqa: E731
            f"/api/map-chat/{ping_id}/answer", json={"answer": a}, headers=HEADERS
        )
        statuses = [(await answer(a)).status for a in ["omw", "checking"] * 8]
        assert statuses.count(200) == panel_routes_chat.ANSWERS_PER_MINUTE and 429 in statuses
        assert len([i for i in sent if i.get("answer")]) == 1  # one a minute per answerer
        bad = await client.post(f"/api/map-chat/{ping_id}/answer", data="[]", headers=HEADERS)
        assert bad.status == 400

        # Photos count with messages.
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02"
            b"\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00"
            b"\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        codes = []
        for _ in range(panel_routes_chat.CHAT_PER_MINUTE + 2):
            response = await client.post("/api/chat/image", data=png, headers=HEADERS)
            codes.append(response.status)
        assert 429 in codes
        assert (await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS)).status == 429

        # Board names: one person each.
        taken = await client.put("/api/me/board-name", json={"board_name": "Boss"}, headers=HEADERS)
        assert taken.status == 409

        # Muted: no clears, no notes.
        await login(client, "boss")
        await client.put("/api/chat-mute/bob", json={"muted": True}, headers=HEADERS)
        await login(client, "bob")
        clear = {"system": "Kino"}
        assert (await client.post("/api/map-chat/clear", json=clear, headers=HEADERS)).status == 403
        note = {"system": "Kino", "text": "hi", "kind": "info", "hours": 1}
        assert (await client.post("/api/map/notes", json=note, headers=HEADERS)).status == 403
        removed = await client.delete(f"/api/map-chat/{ping_id}", headers=HEADERS)
        assert removed.status == 403

        # Mentions are kept as they were sent.
        await login(client, "boss")
        await client.post("/api/chat", json={"text": "@bob look"}, headers=HEADERS)
        chat = client.panel.chat("live")["messages"]
        assert chat[-1]["mentions"] == ["bob"]
    finally:
        await client.close()
