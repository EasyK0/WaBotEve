"""Audit 2, package 10: files that cannot be read do not wipe data; payouts merge."""

import asyncio
import base64
import hashlib
import json
import re

import pytest
from aiohttp.test_utils import TestClient, TestServer
from page_source import script_names
from panel_accounts import store_at

from wabot import panel_routes_page
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, set_user
from wabot.panel_link import read_json, write_json
from wabot.panel_routes_stats import parse_amount
from wabot.panel_store import STORE_NAME, PanelStore

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


def test_read_json_uses_the_last_good_copy(tmp_path):
    path = tmp_path / "x.json"
    write_json(path, {"a": 1})
    write_json(path, {"a": 2})
    path.write_text("{broken")
    assert read_json(path) == {"a": 1}
    write_json(path, {"a": 3})  # the broken one is kept aside, not lost
    assert (tmp_path / "x.json.broken").read_text() == "{broken"
    assert read_json(tmp_path / "missing.json") == {}


def test_amounts_with_a_dot_for_thousands():
    assert parse_amount("1.500") == 1500
    assert parse_amount("1.5") == 1.5
    assert parse_amount("1,608,750,000") == 1608750000


async def start(tmp_path, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    if not load_users(store_at(tmp_path / "auth.json")):
        set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    (tmp_path / "panel").mkdir(exist_ok=True)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        map_path=tmp_path / "panel" / "map-notes.json",
        map_chat_path=tmp_path / "panel" / "map-chat.json",
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    body = {"username": "boss", "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
    return client


@pytest.mark.parametrize("damage", ["{cut", '{"notes": [{"id": 1, "until": "x"}]}'])
async def test_map_notes_survive_a_damaged_old_file(tmp_path, monkeypatch, damage):
    """1.30.0: the notes are in the panel database. A damaged map-notes.json left from
    before gives no error, and one that cannot be read stays where it is."""
    (tmp_path / "panel").mkdir()
    path = tmp_path / "panel" / "map-notes.json"
    path.write_text(damage)
    client = await start(tmp_path, monkeypatch)
    try:
        response = await client.get("/api/map")
        assert response.status == 200 and (await response.json())["notes"] == []
        assert path.exists() == damage.startswith("{cut")
        for text in ("one", "two"):
            note = {"system": "Kino", "text": text, "kind": "info", "hours": 0}
            assert (await client.post("/api/map/notes", json=note, headers=HEADERS)).status == 200
        await client.close()
        client = await start(tmp_path, monkeypatch)
        response = await client.get("/api/map")
        assert sorted(n["text"] for n in (await response.json())["notes"]) == ["one", "two"]
    finally:
        await client.close()


async def test_saving_isk_keeps_lp(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        both = {"isk": {"kino": "1,000"}, "lp": {"kino": "500"}}
        assert (await client.put("/api/isk", json=both, headers=HEADERS)).status == 200
        only = {"isk": {"kino": "2,000"}}
        assert (await client.put("/api/isk", json=only, headers=HEADERS)).status == 200
        options = store_at(tmp_path / "auth.json").document("options")
        assert options["isk_per_site"]["kino"] == 2000 and options["lp_per_site"]["kino"] == 500
    finally:
        await client.close()


async def test_bot_control_takes_one_request_at_a_time(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        body = {"action": "restart"}
        assert (await client.post("/api/control", json=body, headers=HEADERS)).status == 200
        assert (await client.post("/api/control", json=body, headers=HEADERS)).status == 429
    finally:
        await client.close()


def test_two_watchlists_saved_at_once_are_both_kept(tmp_path):
    """Audit B7."""
    import threading
    from types import SimpleNamespace

    from wabot import panel_market

    watch = panel_market.MarketWatch.__new__(panel_market.MarketWatch)
    watch.store_path = tmp_path / "watch.json"
    watch._store = None
    item = SimpleNamespace(marketable=True, name="Tritanium")
    watch._catalog = lambda: SimpleNamespace(by_id={34: item})
    watch.name = lambda type_id: "Tritanium"
    watch.settings = SimpleNamespace(enabled_items=[])
    threads = [threading.Thread(target=watch.save, args=(f"user{n}", [34], 30)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(PanelStore(tmp_path / STORE_NAME).document("watchlists")) == 20


async def test_every_answer_has_the_safety_headers(tmp_path, monkeypatch):
    """Audit 2, package 6: errors from the framework too; odd input gives no 500."""
    client = await start(tmp_path, monkeypatch)
    try:
        for response in (
            await client.get("/nothing-here"),
            await client.put("/api/login", headers=HEADERS),
            await client.get("/avatars/%C2%B2.png"),
            await client.get("/api/chat?since=%C2%B2"),
        ):
            assert response.status < 500, response.url
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert (
                "unsafe-inline"
                not in response.headers["Content-Security-Policy"].split("style-src")[0]
            )
            assert response.headers["Server"] == "Wabot"
        deep = "[" * 30000 + "]" * 30000
        login = await client.post("/api/login", data=deep, headers=HEADERS)
        assert login.status in (400, 401)
        page = await (await client.get("/")).text()
        build = panel_routes_page.page_build()
        assert "<script>" not in page and f'<script type="module" src="/main.js?v={build}"' in page
        assert f'<link rel="stylesheet" href="/core/base.css?v={build}">' in page
        for name in ("main.js", "core/dom.js", "tabs/map/map.css"):
            script = await client.get(f"/{name}?v={build}")
            assert script.status == 200 and "immutable" in script.headers["Cache-Control"]
        for bad in ("/core/../panel.py", "/tabs/map/x.py", "/core/BASE.css", "/tabs/a/b/c.js"):
            assert (await client.get(bad)).status == 404
    finally:
        await client.close()


async def test_the_import_map_gives_every_module_the_build(tmp_path, monkeypatch):
    """ADR 0004: the modules import each other by their plain address; the import map the
    server writes into the page adds the build, so every module is kept until the next update."""
    client = await start(tmp_path, monkeypatch)
    try:
        response = await client.get("/")
        page = await response.text()
        build = panel_routes_page.page_build()
        found = re.findall(r'<script type="importmap">(.*?)</script>', page)
        assert len(found) == 1
        assert page.index('<script type="importmap">') < page.index('<script type="module"')
        imports = json.loads(found[0])["imports"]
        assert imports == {f"/{name}": f"/{name}?v={build}" for name in script_names()}
        for address in imports.values():
            module = await client.get(address)
            assert module.status == 200 and "immutable" in module.headers["Cache-Control"]
        # The CSP allows this one inline script by its hash, and no other.
        digest = base64.b64encode(hashlib.sha256(found[0].encode()).digest()).decode()
        policy = response.headers["Content-Security-Policy"]
        assert f"script-src 'self' 'sha256-{digest}';" in policy
        assert "unsafe-inline" not in policy.split("style-src")[0]
    finally:
        await client.close()


async def test_a_crash_in_a_handler_is_a_plain_500(tmp_path, monkeypatch):
    async def broken(self, request):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(Panel, "guilds", broken)
    client = await start(tmp_path, monkeypatch)
    try:
        response = await client.get("/api/guilds")
        assert response.status == 500 and "secret" not in await response.text()
        assert response.headers["X-Frame-Options"] == "DENY"
    finally:
        await client.close()


def test_a_rotated_log_starts_over_even_when_the_new_one_is_bigger(tmp_path):
    from wabot.panel_routes_bot import read_log

    log = tmp_path / "wabot.log"
    log.write_text("old line\n")
    first = read_log(log, None)
    log.rename(tmp_path / "wabot.log.1")
    log.write_text("a much longer new line after rotation\n")
    again = read_log(log, first["offset"], first["file"])
    assert again["reset"] and again["text"].startswith("a much longer")
    same = read_log(log, again["offset"], again["file"])
    assert not same["reset"] and same["text"] == ""
