"""An admin renames a panel account: the shown name changes, the login stays (2.17.0)."""

import json

from panel_accounts import store_at
from test_panel_chat import give_role
from test_panel_link import HEADERS, login, panel_client

from wabot import panel_link
from wabot.panel_core import load_users, save_users


async def rename(client, login, name):
    return await client.put(f"/api/users/{login}/name", json={"name": name}, headers=HEADERS)


async def shown(client):
    users = (await (await client.get("/api/users")).json())["users"]
    return {user["username"]: user["name"] for user in users}


async def test_a_rename_changes_the_shown_name_and_never_the_login(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        give_role(tmp_path, "mira", "trusted+")
        links = {"kowal": {"discord_id": "7", "name": "Kowal", "guild_id": "1"}}
        panel_link.write_json(folder / panel_link.LINKS_FILE, links)
        await login(client, "mira")
        await client.post("/api/chat", json={"text": "o7"}, headers=HEADERS)
        assert (await rename(client, "mira", "Mira Vex")).status == 403  # not an admin

        await login(client, "boss")
        assert (await shown(client))["mira"] == "mira"
        before = load_users(store_at(tmp_path / "auth.json"))["mira"]
        answer = await rename(client, "mira", "  Mira   Vex ")
        row = next(u for u in (await answer.json())["users"] if u["username"] == "mira")
        assert row["name"] == "Mira Vex"
        after = load_users(store_at(tmp_path / "auth.json"))["mira"]
        assert after == {**before, "board_name": "Mira Vex"}
        assert set(panel_link.read_json(folder / panel_link.LINKS_FILE)) == {"kowal"}

        # The old login and password work, and the new name is on the page and in the old chat.
        await login(client, "mira")
        me = await (await client.get("/api/me")).json()
        assert (me["username"], me["name"]) == ("mira", "Mira Vex")
        assert (await (await client.get("/api/status")).json())["mine"]["name"] == "Mira Vex"
        (message,) = (await (await client.get("/api/chat")).json())["messages"]
        assert message["name"] == "Mira Vex" and message["can_edit"] is True
        body = {"action": "report", "system": "niarja"}
        await client.post("/api/site", json=body, headers=HEADERS)
        (queued,) = (folder / panel_link.ACTIONS_DIR).iterdir()
        action = json.loads(queued.read_text())
        assert (action["user"], action["as_id"], action["as_name"]) == ("mira", "mira", "Mira Vex")

        # An empty name is the login again.
        await login(client, "boss")
        assert (await rename(client, "mira", "")).status == 200
        assert (await shown(client))["mira"] == "mira"
        assert "board_name" not in load_users(store_at(tmp_path / "auth.json"))["mira"]
    finally:
        await client.close()


async def test_a_name_somebody_else_has_is_refused(tmp_path):
    client, _, _ = await panel_client(tmp_path)
    try:
        await login(client, "boss")
        assert (await rename(client, "kowal", "Old Smith")).status == 200
        for name, status in (("Bad Name!", 400), ("x", 400), ("K.o.w.a.l", 409), ("oldsmith", 409)):
            assert (await rename(client, "mira", name)).status == status, name
        assert (await rename(client, "nobody", "Somebody")).status == 404
        # A page from before the update still sends a new login: nothing changes.
        old_page = {"username": "mira2"}
        answer = await client.put("/api/users/mira/name", json=old_page, headers=HEADERS)
        assert answer.status == 400
        assert await shown(client) == {"boss": "boss", "kowal": "Old Smith", "mira": "mira"}
        # Nobody gets a login that somebody shows as their name.
        body = {"username": "Old.Smith", "password": "long enough password", "admin": False}
        assert (await client.post("/api/users", json=body, headers=HEADERS)).status == 400
    finally:
        await client.close()


async def test_a_person_renamed_before_keeps_the_login_and_the_board_id(tmp_path):
    client, _, _ = await panel_client(tmp_path)
    try:
        users = load_users(store_at(tmp_path / "auth.json"))
        users["mirav"] = {**users.pop("mira"), "web_id": "mira"}
        save_users(store_at(tmp_path / "auth.json"), users)
        await login(client, "boss")
        assert (await rename(client, "mirav", "Mira")).status == 200  # their own first name
        kept = load_users(store_at(tmp_path / "auth.json"))["mirav"]
        assert kept["web_id"] == "mira" and kept["board_name"] == "Mira"
        # The first login stays reserved for the board ID.
        body = {"username": "mira", "password": "long enough password", "admin": False}
        assert (await client.post("/api/users", json=body, headers=HEADERS)).status == 400
    finally:
        await client.close()


async def test_bridge_keeps_the_first_login_as_the_board_id(tmp_path):
    from test_panel_link import GUILD, make_bridge

    from wabot.panel_bridge import WebMember

    clock = [1000.0]
    bridge, board = make_bridge(tmp_path, clock)
    for request_id, as_id in (("a" * 16, "mira"), ("b" * 16, "<@1>")):
        panel_link.write_json(
            tmp_path / panel_link.ACTIONS_DIR / f"{request_id}.json",
            {
                "user": "mirav",
                "guild_id": GUILD,
                "created_at": clock[0],
                "action": "report",
                "system": "kino",
                "as_name": "Mira Vex",
                "as_id": as_id,
            },
        )
    await bridge.process()
    members = sorted(call.args[1].id for call in board.web_action.await_args_list)
    assert members == ["web:mira", "web:mirav"]
    assert WebMember(id="web:mira", display_name="Mira Vex") in [
        call.args[1] for call in board.web_action.await_args_list
    ]


async def test_skill_plans_tab_is_gone_and_eve_apps_link_instead(tmp_path):
    # 2.6.0: the Remap Planner is on the public EVE apps page, no longer framed in a tab.
    client, _, _ = await panel_client(tmp_path)
    try:
        page = await client.get("/")
        html = await page.text()
        assert 'data-tab="skillplans"' not in html and ">Statistics<" in html
        assert 'href="/apps"' in html
        policy = page.headers["Content-Security-Policy"]
        assert "frame-src" not in policy
        assert "frame-ancestors 'none'" in policy
    finally:
        await client.close()
