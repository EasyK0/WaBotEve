import re
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at

from wabot import __version__
from wabot.desktop_support import json_bytes
from wabot.panel import DEFAULT_TABS, Panel, create_app
from wabot.panel_core import ROLE_TABS, load_users, save_users, set_user

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    set_user(store_at(tmp_path / "auth.json"), "pilot", PASSWORD, admin=False)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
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


async def test_roles_limit_tabs_and_admins_preview_them(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "pilot")
        me = await (await client.get("/api/me")).json()
        assert me["role"] == "trusted" and me["tabs"] == list(DEFAULT_TABS)
        assert (await client.get("/api/roles")).status == 403

        await login(client, "boss")
        roles = await (await client.get("/api/roles")).json()
        # "user" is built in: the killboard, the 7.62 list and the bare map.
        assert roles["roles"] == {
            "trusted": {"tabs": list(DEFAULT_TABS)},
            "user": {"tabs": ["map", "kills", "list762"]},
            "user+": {"tabs": ["map", "kills", "list762", "mapnotes"]},
            "editor": {"tabs": [*ROLE_TABS, "roster", "nolink", "mapnotes", "users"]},
            "trusted+": {"tabs": [*ROLE_TABS, "nolink", "mapnotes"]},
        }
        for bad in ({"Bad Name!": {"tabs": []}}, {"scout": {"tabs": ["bot"]}}, {"x": "live"}):
            response = await client.put("/api/roles", json={"roles": bad}, headers=HEADERS)
            assert response.status == 400
        body = {"roles": {"scout": {"tabs": ["kills", "live"]}, "trusted": {"tabs": []}}}
        saved = await (await client.put("/api/roles", json=body, headers=HEADERS)).json()
        # "trusted" cannot be narrowed; tabs keep the page order.
        assert saved["roles"] == {
            "trusted": {"tabs": list(DEFAULT_TABS)},
            "scout": {"tabs": ["live", "kills"]},
            "user": {"tabs": ["map", "kills", "list762"]},
            "user+": {"tabs": ["map", "kills", "list762", "mapnotes"]},
            "editor": {"tabs": [*ROLE_TABS, "roster", "nolink", "mapnotes", "users"]},
            "trusted+": {"tabs": [*ROLE_TABS, "nolink", "mapnotes"]},
        }
        bad = await client.put("/api/users/pilot/role", json={"role": "nope"}, headers=HEADERS)
        assert bad.status == 400
        users = await (
            await client.put("/api/users/pilot/role", json={"role": "scout"}, headers=HEADERS)
        ).json()
        assert {
            "username": "pilot",
            "admin": False,
            "pending": False,
            "avatar": "/avatars/5.png",
            "own_avatar": False,
            "role": "scout",
            "lang": "en",
            "map_approved": False,
            "fc": False,
            "characters": [],
        } in users["users"]

        # Preview: the admin gets exactly the scout's rights.
        view = {"X-Wabot-View-As": "scout"}
        me = await (await client.get("/api/me", headers=view)).json()
        assert me == {
            "username": "boss",
            "admin": False,
            "moderator": False,
            "role": "scout",
            "tabs": ["live", "kills"],
            "preview": "scout",
            "lang": "en",
            "languages": {"en": "English", "zh": "中文", "ru": "Русский"},
            "version": __version__,
            "avatar": "/avatars/0.png",
            "avatar_mode": "",
            "discord_avatar": False,
            "linked": False,
            "status": "online",
            "sees_everyone": False,
        }
        assert (await client.get("/api/kills", headers=view)).status == 200
        assert (await client.get("/api/intel", headers=view)).status == 403
        assert (await client.get("/api/list762", headers=view)).status == 403
        user = {"X-Wabot-View-As": "user"}
        assert (await client.get("/api/discord", headers=user)).status == 403
        assert (await client.get("/api/list762", headers=user)).status == 200
        response = await client.get("/api/users", headers=view)
        assert response.status == 403 and "Preview" in (await response.json())["error"]
        assert (await client.get("/api/users")).status == 200
        unknown = await (await client.get("/api/me", headers={"X-Wabot-View-As": "x"})).json()
        assert unknown["admin"] is True and unknown["preview"] is None

        await login(client, "pilot")
        assert (await client.get("/api/kills")).status == 200
        for path in ("/api/intel", "/api/ranking", "/api/watch/123", "/api/watchlist"):
            assert (await client.get(path)).status == 403, path
        # A normal account cannot borrow another role with the header.
        me = await (await client.get("/api/me", headers={"X-Wabot-View-As": "trusted"})).json()
        assert me["role"] == "scout" and me["preview"] is None

        # A role someone has cannot be removed (fix plan 2026-12-01) ...
        await login(client, "boss")
        refused = await client.put("/api/roles", json={"roles": {}}, headers=HEADERS)
        assert refused.status == 400 and "pilot" in (await refused.json())["error"]
        # ... and a role that is gone anyway (file edited by hand) opens nothing, never Trusted.
        users = load_users(store_at(tmp_path / "auth.json"))
        users["pilot"]["role"] = "vanished"
        save_users(store_at(tmp_path / "auth.json"), users)
        await login(client, "pilot")
        me = await (await client.get("/api/me")).json()
        assert me["role"] == "vanished" and me["tabs"] == []
        assert (await client.get("/api/intel")).status == 403
        assert (await client.get("/api/kills")).status == 403
    finally:
        await client.close()


async def test_role_lists_go_from_lowest_to_highest(tmp_path):
    """View as, accounts and invites list the roles in one order, not as they were saved."""
    client = await start(tmp_path)
    try:
        await login(client, "boss")
        body = {"roles": {"scout": {"tabs": ["kills"]}, "editor": {"tabs": ["live"]}}}
        assert (await client.put("/api/roles", json=body, headers=HEADERS)).status == 200
        roles = (await (await client.get("/api/roles")).json())["roles"]
        assert list(roles) == ["user", "user+", "trusted", "trusted+", "editor", "scout"]
    finally:
        await client.close()


def test_account_is_in_the_sidebar_for_every_role():
    static = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
    html = (static / "index.html").read_text(encoding="utf-8")
    nav = re.search(r'<nav id="topnav".*?</nav>', html, re.S).group()
    tags = re.findall(r'<button[^>]*data-tab="account"[^>]*>', nav)
    # No admin-only, hidden or data-needs: nothing takes it away from a role.
    assert tags == ['<button type="button" data-tab="account">']
    assert "account" not in ROLE_TABS
