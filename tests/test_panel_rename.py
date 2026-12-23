"""An admin renames a panel account (2026-12-01)."""

import json

from panel_accounts import roles_of, store_at
from test_panel_chat import give_role
from test_panel_link import HEADERS, login, panel_client

from wabot import panel_link
from wabot.panel_core import load_users


async def test_admin_renames_an_account_and_everything_moves(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        give_role(tmp_path, "mira", "trusted+")
        links = {"kowal": {"discord_id": "7", "name": "Kowal", "guild_id": "1"}}
        panel_link.write_json(folder / panel_link.LINKS_FILE, links)
        await login(client, "mira")
        mira = client.session.cookie_jar.filter_cookies(client.make_url("/"))
        await client.post("/api/chat", json={"text": "o7"}, headers=HEADERS)

        await login(client, "kowal")
        kowal_cookies = client.session.cookie_jar.filter_cookies(client.make_url("/"))
        chat = await (await client.get("/api/chat")).json()
        first = chat["messages"][0]["id"]
        await client.post(f"/api/chat/{first}/react", json={"emoji": "o7"}, headers=HEADERS)
        rename = "/api/users/mira/name"
        assert (await client.put(rename, json={"username": "x"}, headers=HEADERS)).status == 403

        await login(client, "boss")
        for bad, status in (("Bad Name!", 400), ("kowal", 400), ("nobody", 404)):
            path = rename if bad != "nobody" else "/api/users/nobody/name"
            body = {"username": bad if bad != "nobody" else "fresh"}
            assert (await client.put(path, json=body, headers=HEADERS)).status == status
        response = await client.put(
            "/api/users/kowal/name", json={"username": " kowal2 "}, headers=HEADERS
        )
        names = [u["username"] for u in (await response.json())["users"]]
        assert "kowal2" in names and "kowal" not in names
        await client.put(rename, json={"username": "mirav"}, headers=HEADERS)
        users = load_users(store_at(tmp_path / "auth.json"))
        assert (
            users["mirav"]["roles"] == roles_of("trusted+") and users["mirav"]["web_id"] == "mira"
        )
        assert users["kowal2"]["web_id"] == "kowal"
        # The old names stay reserved for the board IDs.
        body = {"username": "mira", "password": "long enough password", "admin": False}
        assert (await client.post("/api/users", json=body, headers=HEADERS)).status == 400
        # Renaming back to its own first name is fine.
        back = await client.put(
            "/api/users/kowal2/name", json={"username": "kowal"}, headers=HEADERS
        )
        assert back.status == 200
        await client.put("/api/users/kowal/name", json={"username": "kowal2"}, headers=HEADERS)

        # The Discord link moved; the sessions follow the new name.
        assert set(panel_link.read_json(folder / panel_link.LINKS_FILE)) == {"kowal2"}
        client.session.cookie_jar.clear()
        client.session.cookie_jar.update_cookies(kowal_cookies)
        me = await (await client.get("/api/me")).json()
        assert me["username"] == "kowal2"
        assert (await (await client.get("/api/discord")).json())["linked"]["name"] == "Kowal"

        client.session.cookie_jar.clear()
        client.session.cookie_jar.update_cookies(mira)
        assert (await (await client.get("/api/me")).json())["username"] == "mirav"
        chat = await (await client.get("/api/chat")).json()
        message = chat["messages"][0]
        assert message["can_edit"] is True and message["name"] == "mirav"
        assert message["reactions"][0]["count"] == 1
        stored = json.dumps(load_users(store_at(tmp_path / "auth.json")))
        assert '"mira"' in stored  # only as web_id
        # The board still knows the pilot as web:mira.
        body = {"action": "report", "system": "niarja"}
        await client.post("/api/site", json=body, headers=HEADERS)
        (queued,) = (folder / panel_link.ACTIONS_DIR).iterdir()
        action = json.loads(queued.read_text())
        assert action["user"] == "mirav" and action["as_id"] == "mira"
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
