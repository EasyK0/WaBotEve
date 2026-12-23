"""Reset password on the Accounts page, and what the activity log says about an unknown login."""

import json
import re

from page_source import STATIC
from panel_accounts import store_at
from test_panel_audit3_accounts import HEADERS, login, start

from wabot.panel_core import load_users, meant_accounts, save_users


async def reset(client, name):
    return await client.post(f"/api/users/{name}/password", headers=HEADERS)


async def test_an_admin_resets_a_password(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        bob = client.session.cookie_jar.filter_cookies(client.make_url("/"))
        for _ in range(10):  # new browsers wait now
            client.panel._login_wrong(None, "user:bob", 5, quiet=True)
        assert client.panel.login_wait("9.9.9.9", "bob")
        users = load_users(store_at(client.auth))
        users["bob"].update(pending=True, lang="ru", board_name="Bob Vex")
        save_users(store_at(client.auth), users)

        await login(client, "boss")
        answer = await reset(client, "bob")
        assert answer.status == 200 and answer.headers["Cache-Control"] == "no-store"
        first = (await answer.json())["password"]
        assert re.fullmatch(r"(?:[A-Z2-9]{4}-){3}[A-Z2-9]{4}", first)
        new = (await (await reset(client, "bob")).json())["password"]
        assert new != first
        assert (await client.get("/api/me")).status == 200  # the admin stays logged in
        after = load_users(store_at(client.auth))["bob"]
        assert (after["pending"], after["lang"], after["board_name"]) == (True, "ru", "Bob Vex")
        assert not after["admin"] and "devices" not in after and "places" not in after

        # The old session and the old password are over, and no wait is left.
        assert client.panel.login_wait("9.9.9.9", "bob") is None
        client.session.cookie_jar.clear()
        client.session.cookie_jar.update_cookies(bob)
        assert (await client.get("/api/me")).status == 401
        assert (await login(client, "bob")).status == 401
        assert (await login(client, "bob", new)).status == 403  # right, but still pending
        log = (tmp_path / "panel" / "audit.log").read_text("utf-8")
        assert "reset the password of bob" in log and new not in log
    finally:
        await client.close()


async def test_only_an_admin_resets_a_password(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        for name in ("mod", "bob"):
            await login(client, name)
            assert (await reset(client, "bob")).status == 403
        await login(client, "boss")
        assert (await reset(client, "nobody")).status == 404
        assert (await login(client, "bob")).status == 200
    finally:
        await client.close()


def test_which_account_an_unknown_login_meant():
    users = {
        "kowal99": {"board_name": "Kestrel Nyx"},
        "mirav": {"web_id": "mira"},
        "orin": {},
        "ab": {},
    }
    for typed, meant in (
        ("kowal9", ["kowal99"]),
        ("Kowla99", ["kowal99"]),
        ("kestrel nyx", ["kowal99"]),  # the name everybody sees
        ("Mira", ["mirav"]),  # the login before an old rename
        ("orni", ["orin"]),
        ("orim", ["orin"]),
        ("ax", ["ab"]),
        ("xy", []),  # both characters of a short login wrong
        ("", []),
        ("...", []),
        ("correct horse battery", []),
        ("k" * 100_000, []),
    ):
        assert meant_accounts(users, typed) == meant, typed[:30]


async def test_the_log_names_the_account_and_never_what_was_typed(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        for typed in ("bobb", "my secret password"):
            assert (await login(client, typed)).status == 401
        first, second = (tmp_path / "panel" / "audit.log").read_text("utf-8").splitlines()
        assert first.endswith("login failed (unknown login, close to bob)")
        assert second.endswith("login failed (unknown login)")
    finally:
        await client.close()


def test_the_new_words_are_translated():
    for lang in ("zh", "ru"):
        words = json.loads((STATIC / "i18n" / f"{lang}.json").read_text("utf-8"))
        for text in (
            "Reset password",
            "Reset the password of {0}? The old one stops working and they are logged out "
            "everywhere.",
            "New name for {0} (letters, digits, spaces, . - _). The login and the password "
            "stay the same.",
            "New password for {0}",
            "Login: {0}",
            "Password: {0}",
            "Copy login and password",
            "You see it only now. Send it to them; they can change it under Account.",
            "Enter a name.",
        ):
            assert text in words, (lang, text)
