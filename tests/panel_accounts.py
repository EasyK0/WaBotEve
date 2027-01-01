"""Panel accounts in tests (2.0.0: they are read from panel-auth.json into panel.sqlite3)."""

import asyncio
import json
from functools import lru_cache
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from wabot import panel_core
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users
from wabot.panel_store import STORE_NAME, PanelStore

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"

# The one role per account of 2.15.0 and older in today's roles (docs/adr/0010). Most tests
# are about somebody who had one of these.
MEMBER = ("mapintel", "live", "stats")
OLD = {
    "user": (),
    "user+": ("mapintel",),
    "trusted": MEMBER,
    "trusted+": (*MEMBER, "runner"),
    "editor": (*MEMBER, "runner", "editor762", "moderator"),
}


def roles_of(name: str) -> dict:
    return dict.fromkeys(OLD[name], 1.0)


def set_user(store: PanelStore, name: str, password: str, **options) -> None:
    """panel_core.set_user, but a new account that is no admin gets the MEMBER roles."""
    new = name not in load_users(store)
    panel_core.set_user(store, name, password, **options)
    users = load_users(store)
    if new and not users[name].get("admin"):
        users[name]["roles"] = roles_of("trusted")
        save_users(store, users)


@lru_cache(maxsize=4)
def store_at(auth: Path) -> PanelStore:
    """The database a Panel(auth_path=auth) without a store_path uses: panel.sqlite3 next
    to `auth`. A connection of its own, like the command line's."""
    return PanelStore(auth.parent / STORE_NAME)


async def start(tmp_path, monkeypatch, signup="open"):
    """A running panel with the admin boss, the member bob and the moderator mod."""

    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    for name in ("bob", "mod"):
        set_user(store_at(auth), name, PASSWORD, admin=False)
    users = load_users(store_at(auth))
    users["mod"]["roles"] = roles_of("editor")
    save_users(store_at(auth), users)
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
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock, client.panel, client.auth = clock, panel, auth
    return client


async def login(client, name, password=PASSWORD):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": password}
    return await client.post("/api/login", json=body, headers=HEADERS)
