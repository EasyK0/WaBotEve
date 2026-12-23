"""Audit 4, package 17: moderators and other moderators, sign-up without listing
accounts, the lock on discord-links.json, request size and the API inventory."""

import base64
import contextlib
import re

from panel_accounts import roles_of, set_user, store_at
from test_panel_audit3_accounts import PASSWORD, login, start
from test_panel_link import GUILD, make_bridge, write_code
from test_panel_push import PHONE
from test_panel_push import login as push_login
from test_panel_push import start as push_start

from wabot import panel_bridge, panel_link
from wabot.panel import ADMIN_PATHS, TAB_PATHS, Panel, create_app
from wabot.panel_core import load_users, save_users
from wabot.panel_routes_auth import TAKEN_NAMES_PER_ADDRESS

HEADERS = {"X-Wabot-Panel": "1"}


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


# A-1: a moderator never makes, changes or removes moderators ----------------------


async def test_a_moderator_cannot_make_or_remove_moderators(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        set_user(store_at(client.auth), "mod2", PASSWORD, admin=False)
        set_user(store_at(client.auth), "newbie", PASSWORD, admin=False)
        users = load_users(store_at(client.auth))
        users["mod2"]["roles"] = roles_of("editor")
        users["newbie"]["pending"] = True
        save_users(store_at(client.auth), users)
        assert (await login(client, "mod")).status == 200

        # The way round: give a pending account the Moderator role, approve it, and let that
        # new moderator remove the others.
        make = {"role": "moderator", "on": True, "users": ["newbie"]}
        give = await client.put("/api/users-roles", json=make, headers=HEADERS)
        assert give.status == 403
        assert "moderator" not in load_users(store_at(client.auth))["newbie"]["roles"]
        assert (await client.post("/api/users/newbie/approve", headers=HEADERS)).status == 200
        for call in (
            client.delete("/api/users/mod2", headers=HEADERS),
            client.put(
                "/api/users-roles", json={**make, "users": ["mod2"], "on": False}, headers=HEADERS
            ),
            client.put("/api/users/mod2/name", json={"username": "mod3"}, headers=HEADERS),
            client.put("/api/users/mod2/lang", json={"lang": "ru"}, headers=HEADERS),
            client.delete("/api/users/mod2/avatar", headers=HEADERS),
        ):
            response = await call
            assert response.status == 403, response.status
            assert "change a moderator" in (await response.json())["error"]
        users = load_users(store_at(client.auth))
        assert users["mod2"]["roles"] == roles_of("editor") and "lang" not in users["mod2"]
        # Other accounts stay theirs to manage.
        body = {"role": "stats", "on": False, "users": ["bob"]}
        ok = await client.put("/api/users-roles", json=body, headers=HEADERS)
        assert ok.status == 200

        # An admin still makes and removes moderators.
        assert (await login(client, "boss")).status == 200
        response = await client.put("/api/users-roles", json=make, headers=HEADERS)
        assert response.status == 200
        assert (await client.delete("/api/users/mod2", headers=HEADERS)).status == 200
        assert "mod2" not in load_users(store_at(client.auth))
    finally:
        await client.close()


# A-2: sign-up does not tell which logins exist ------------------------------------


async def test_sign_up_with_a_code_does_not_list_accounts(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch, signup="code")
    try:
        await login(client, "boss")
        await client.put(
            "/api/users-signup", json={"mode": "code", "code": "shared-secret"}, headers=HEADERS
        )
        client.session.cookie_jar.clear()
        # Without the code a taken login gets the same answer as a free one.
        for name in ("bob", "nobody_here"):
            body = {"username": name, "password": PASSWORD, "code": "WRONG-CODE"}
            response = await client.post("/api/register", json=body, headers=HEADERS)
            assert response.status == 403, (name, response.status)
            client.panel.failures.clear()
        body = {"username": "bob", "password": PASSWORD}
        assert (await client.post("/api/register", json=body, headers=HEADERS)).status == 403
    finally:
        await client.close()


async def test_taken_logins_count_toward_a_limit(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch, signup="approval")
    try:
        body = {"username": "bob", "password": PASSWORD}
        for _ in range(TAKEN_NAMES_PER_ADDRESS):
            response = await client.post("/api/register", json=body, headers=HEADERS)
            assert response.status == 409
        response = await client.post("/api/register", json=body, headers=HEADERS)
        assert response.status == 429
        free = {"username": "fresh_one", "password": PASSWORD}
        assert (await client.post("/api/register", json=free, headers=HEADERS)).status == 429
        client.clock[0] += 3601  # the next hour
        assert (await client.post("/api/register", json=free, headers=HEADERS)).status == 200
    finally:
        await client.close()


# B-2: both sides change discord-links.json only under one lock --------------------


def _watch_links(monkeypatch):
    """Every write of discord-links.json must happen while links_lock is held."""
    held = []
    writes = []
    real_lock = panel_link.links_lock

    @contextlib.contextmanager
    def lock(folder):
        with real_lock(folder):
            held.append(True)
            try:
                yield
            finally:
                held.pop()

    real_write = panel_link.write_json

    def write(path, data):
        if path.name == panel_link.LINKS_FILE:
            writes.append(bool(held))
        real_write(path, data)

    monkeypatch.setattr(panel_link, "links_lock", lock)
    monkeypatch.setattr(panel_link, "write_json", write)
    monkeypatch.setattr(panel_bridge, "links_lock", lock)
    monkeypatch.setattr(panel_bridge, "write_json", write)
    return writes


def test_the_links_lock_is_a_file_lock_next_to_the_file(tmp_path):
    lock = panel_link.links_lock(tmp_path)
    assert lock.lock_file.endswith(panel_link.LINKS_FILE + ".lock")
    assert lock.timeout == 5


async def test_bot_and_panel_write_discord_links_under_the_lock(tmp_path, monkeypatch):
    writes = _watch_links(monkeypatch)
    clock = [1000.0]
    bridge, _ = make_bridge(tmp_path, clock)
    write_code(tmp_path, "ABCD-2345", "kowal", 1600)
    assert "Linked" in bridge.link(7, "Kowal", GUILD, "ABCD-2345")
    write_code(tmp_path, "WXYZ-6789", "mira", 1600)
    assert "Linked" in bridge.link(8, "Mira", GUILD, "WXYZ-6789")

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        link_folder=tmp_path,
        show_status=lambda service: None,
    )
    panel._rename_in_links("kowal", "kowal2")
    panel._forget_links("mira")
    ok, _ = await bridge.handle({"action": "unlink", "user": "kowal2", "guild_id": GUILD})
    assert ok
    assert writes and all(writes), writes
    assert panel_link.read_json(tmp_path / panel_link.LINKS_FILE) == {}


# F-4: request size and every API route behind a rule ------------------------------


async def test_a_large_request_body_is_refused(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        body = {"username": "boss", "password": "x" * 100_000}
        response = await client.post("/api/login", json=body, headers=HEADERS)
        assert response.status == 413
    finally:
        await client.close()


# Routes every logged-in account (or anyone, for logging in) may use: one's own account,
# notifications, pictures, the bot's status and the server list. A new route that is
# neither here nor under ADMIN_PATHS or TAB_PATHS fails the test below.
PERSONAL_ROUTES = {
    "/api/login",
    "/api/register",
    "/api/signup",
    "/api/logout",
    "/api/me",
    "/api/me/avatar",
    "/api/me/password",
    "/api/me/board-name",
    "/api/me/lang",
    "/api/me/status",
    "/api/activity",  # the handler lets only admins and FCs in (2.13.0)
    "/api/esi",
    "/api/esi/login",
    "/api/esi/finish",
    "/api/esi/{character}",  # only the own characters
    "/api/push",
    "/api/push/remove",
    "/api/push/test",
    "/api/push/pending",
    "/api/avatars/{kind}/{name}",
    "/api/status",
    "/api/guilds",
    "/api/apps",  # the same texts as the public page /apps (2.6.0)
}


def _guarded(path: str) -> bool:
    """The same checks as the middleware in create_app."""
    if path.startswith(ADMIN_PATHS):
        return True
    return any(
        path in prefixes or path.startswith(tuple(p for p in prefixes if p.endswith("/")))
        for prefixes in TAB_PATHS.values()
    )


def test_every_api_route_is_admin_tab_or_personal(tmp_path):
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    app = create_app(panel)
    found, loose = set(), []
    for route in app.router.routes():
        info = route.resource.get_info()
        template = info.get("path") or info.get("formatter") or info.get("prefix") or ""
        if not template.startswith("/api/"):
            continue
        found.add(template)
        if template in PERSONAL_ROUTES:
            continue
        if not _guarded(re.sub(r"\{[^}]+\}", "x", template)):
            loose.append(f"{route.method} {template}")
    assert not loose, loose
    assert PERSONAL_ROUTES <= found  # the list names no route that is gone


# B-1: notification keys that cannot be used are refused at once ------------------


async def test_push_subscription_with_bad_keys_is_refused(tmp_path):
    clock, sent = [1000.0], []
    client = await push_start(tmp_path, clock, sent)
    try:
        await push_login(client, "pilot")
        bad = {"p256dh": b64(b"\x04" + b"\x00" * 63), "auth": b64(b"\x01" * 16)}
        body = {"endpoint": PHONE, "keys": bad}
        response = await client.post("/api/push", json=body, headers=HEADERS)
        assert response.status == 400
        assert "not supported" in (await response.json())["error"]
        assert "pilot" not in client.panel.push.subscribed()
        # Without keys the browser still signs up (the ping then carries no text).
        response = await client.post("/api/push", json={"endpoint": PHONE}, headers=HEADERS)
        assert response.status == 200
    finally:
        await client.close()
