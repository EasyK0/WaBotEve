"""Page languages (EN/ZH/RU), the map chat with intel pings and logins with capitals (2026-12-01)."""

import json

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import roles_of, set_user, store_at

from wabot import panel_map
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users
from wabot.panel_routes_auth import LOCKOUT_SECONDS

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path, clock):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    (tmp_path / "panel").mkdir()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        chat_path=tmp_path / "panel" / "chat.json",
        map_chat_path=tmp_path / "panel" / "map-chat.json",
        map_path=tmp_path / "panel" / "map-notes.json",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock = clock
    return client


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def register(client, name, code="", lang=None):
    client.session.cookie_jar.clear()
    client.clock[0] += LOCKOUT_SECONDS  # sign-ups per address are limited
    body = {"username": name, "password": PASSWORD, "code": code}
    if lang:
        body["lang"] = lang
    return await client.post("/api/register", json=body, headers=HEADERS)


def lang_of(tmp_path, name):
    return load_users(store_at(tmp_path / "auth.json"))[name].get("lang", "en")


async def test_invite_codes_and_the_shared_code_set_the_page_language(tmp_path):
    client = await start(tmp_path, [1000.0])
    try:
        await login(client, "boss")
        bad = await client.post(
            "/api/users-invites", json={"roles": [], "lang": "pl"}, headers=HEADERS
        )
        assert bad.status == 400
        made = await (
            await client.post(
                "/api/users-invites", json={"roles": [], "lang": "zh"}, headers=HEADERS
            )
        ).json()
        assert made["invites"][0]["lang"] == "zh"
        body = {"mode": "code", "code": "PERUN-SHARED", "code_roles": [], "code_lang": "ru"}
        saved = await (await client.put("/api/users-signup", json=body, headers=HEADERS)).json()
        assert saved["signup_code_lang"] == "ru"
        bad = {**body, "code_lang": "de"}
        assert (await client.put("/api/users-signup", json=bad, headers=HEADERS)).status == 400

        assert (await register(client, "Li_Wei", made["code"], lang="ru")).status == 200
        assert lang_of(tmp_path, "Li_Wei") == "zh"  # the code wins over the sign-up page
        assert (await register(client, "Ivan77", "PERUN-SHARED")).status == 200
        assert lang_of(tmp_path, "Ivan77") == "ru"

        await login(client, "Li_Wei")
        me = await (await client.get("/api/me")).json()
        assert me["lang"] == "zh" and set(me["languages"]) == {"en", "zh", "ru"}
        # Everyone changes their own language under Account.
        assert (
            await client.put("/api/me/lang", json={"lang": "xx"}, headers=HEADERS)
        ).status == 400
        assert (
            await client.put("/api/me/lang", json={"lang": "en"}, headers=HEADERS)
        ).status == 200
        assert lang_of(tmp_path, "Li_Wei") == "en"
        # Only admins set someone else's.
        response = await client.put("/api/users/Ivan77/lang", json={"lang": "en"}, headers=HEADERS)
        assert response.status == 403
        await login(client, "boss")
        response = await client.put("/api/users/Ivan77/lang", json={"lang": "zh"}, headers=HEADERS)
        assert response.status == 200 and lang_of(tmp_path, "Ivan77") == "zh"
        users = (await (await client.get("/api/users")).json())["users"]
        assert {u["username"]: u["lang"] for u in users}["Ivan77"] == "zh"
    finally:
        await client.close()


async def test_dictionaries_are_served_without_login(tmp_path):
    client = await start(tmp_path, [1000.0])
    try:
        for lang in ("zh", "ru"):
            response = await client.get(f"/i18n/{lang}.json")
            assert response.status == 200
            words = await response.json()
            assert words["Fight"] and words["Fleet forming"] and words["{0} sees {1}"]
        assert (await client.get("/i18n/en.json")).status == 404
        names = await (await client.get("/i18n/systems.json")).json()
        every = {name for _, name, *_ in panel_map.SYSTEMS} | set(panel_map.KRAI.values())
        for lang in ("zh", "ru"):
            assert set(names[lang]) == every and all(names[lang].values())
        assert len(set(names["zh"].values())) == len(every)  # no two systems share a name
        assert (await client.get("/i18n/..%2Fpanel.json")).status == 404
    finally:
        await client.close()


def test_every_ping_has_a_translation_and_placeholders_match():
    from pathlib import Path

    folder = Path(__file__).parent.parent / "src" / "wabot" / "panel_static" / "i18n"
    zh = json.loads((folder / "zh.json").read_text(encoding="utf-8"))
    ru = json.loads((folder / "ru.json").read_text(encoding="utf-8"))
    assert zh.keys() == ru.keys()
    for key in [k for k in zh if not k.startswith("//")]:
        for words in (zh, ru):
            for n in range(4):
                assert (f"{{{n}}}" in key) == (f"{{{n}}}" in words[key]), (key, words[key])
    assert set(panel_map.GENERAL_PINGS) <= set(panel_map.PINGS)
    assert len(panel_map.PINGS) == 23


async def test_map_chat_carries_intel_pings_for_map_note_roles(tmp_path):
    client = await start(tmp_path, [1000.0])
    try:
        set_user(store_at(tmp_path / "auth.json"), "Scout1", PASSWORD, admin=False)
        set_user(store_at(tmp_path / "auth.json"), "viewer", PASSWORD, admin=False)
        set_user(store_at(tmp_path / "auth.json"), "Scout2", PASSWORD, admin=False)
        users = load_users(store_at(tmp_path / "auth.json"))
        users["Scout1"]["roles"] = roles_of("user+")
        users["Scout2"]["roles"] = roles_of("user+")
        users["viewer"]["roles"] = roles_of("user")  # sees the map, not its notes or chat
        save_users(store_at(tmp_path / "auth.json"), users)

        await login(client, "viewer")
        assert (await client.get("/api/map-chat")).status == 403

        await login(client, "Scout1")
        post = lambda body: client.post("/api/map-chat", json=body, headers=HEADERS)  # noqa: E731
        assert (
            await post({"text": "", "ping": {"kind": "fight", "system": "Kino", "count": 7}})
        ).status == 200
        assert (await post({"text": "", "ping": {"kind": "forming"}})).status == 200  # general ping
        assert (await post({"text": "x", "ping": {"kind": "nope"}})).status == 400
        assert (
            await post({"text": "x", "ping": {"kind": "fight", "system": "Jita"}})
        ).status == 400
        assert (await post({"text": "", "ping": None})).status == 400  # nothing to send
        chat = await (await client.get("/api/map-chat")).json()
        pings = [m["ping"] for m in chat["messages"]]
        assert pings == [{"kind": "fight", "system": "Kino", "count": 7}, {"kind": "forming"}]

        assert (await post({"text": "plain words"})).status == 200

        # Anyone on the map clears an intel ping, but not someone else's plain message.
        await login(client, "Scout2")
        chat = await (await client.get("/api/map-chat")).json()
        assert [m["can_delete"] for m in chat["messages"]] == [True, True, False]
        first, plain = chat["messages"][0]["id"], chat["messages"][2]["id"]
        assert (await client.delete(f"/api/map-chat/{first}", headers=HEADERS)).status == 200
        assert (await client.delete(f"/api/map-chat/{plain}", headers=HEADERS)).status == 403

        # Renaming an account moves its map chat messages too, and twice in a row keeps both rooms.
        await login(client, "boss")
        for old, new in (("Scout1", "Scout9"), ("Scout9", "Scout10")):
            body = {"username": new}
            assert (
                await client.put(f"/api/users/{old}/name", json=body, headers=HEADERS)
            ).status == 200
        saved = store_at(tmp_path / "auth.json").chat("map")
        assert {m["user"] for m in saved["messages"]} == {"Scout10"}

        # The Live chat is a different room and takes no pings.
        await login(client, "boss")
        live = await client.post(
            "/api/chat", json={"text": "o7", "ping": {"kind": "fight"}}, headers=HEADERS
        )
        assert live.status in (200, 400)
        live_chat = await (await client.get("/api/chat")).json()
        assert all(m.get("ping") is None for m in live_chat["messages"])
        assert store_at(tmp_path / "auth.json").chat("map")["messages"]
    finally:
        await client.close()


def test_clean_ping():
    assert panel_map.clean_ping({"kind": "scout", "system": "Archee"}) == {
        "kind": "scout",
        "system": "Archee",
    }
    assert panel_map.clean_ping({"kind": "fight", "count": 0}) == {"kind": "fight"}
    assert panel_map.clean_ping({"kind": "fight", "count": 5000}) is None
    assert panel_map.clean_ping({"kind": "fight", "count": "3"}) is None
    assert panel_map.clean_ping({"kind": "fight", "system": "kino"}) == {
        "kind": "fight",
        "system": "Kino",
    }
    assert panel_map.clean_ping("fight") is None


def test_gate_camp_sits_on_one_gate():
    """2026-12-01: a gate camp on the Kino gate to Otela, not on the whole system."""
    camp = {"kind": "gatecamp", "system": "kino", "gate": "otela", "count": 4}
    assert panel_map.clean_ping(camp) == {
        "kind": "gatecamp",
        "system": "Kino",
        "gate": "Otela",
        "count": 4,
    }
    assert (
        panel_map.clean_ping({"kind": "bubbles", "system": "Otela", "gate": "Kino"})["gate"]
        == "Kino"
    )
    assert panel_map.clean_ping({"kind": "gatecamp", "system": "Kino", "gate": ""}) == {
        "kind": "gatecamp",
        "system": "Kino",
    }
    for bad in (
        {"kind": "gatecamp", "system": "Kino", "gate": "Archee"},  # no such gate
        {"kind": "gatecamp", "system": "Kino", "gate": "Kino"},
        {"kind": "gatecamp", "gate": "Otela"},  # a gate needs its system
        {"kind": "fight", "system": "Kino", "gate": "Otela"},  # only camps and bubbles
        {"kind": "gatecamp", "system": "Kino", "gate": "Nowhere"},
    ):
        assert panel_map.clean_ping(bad) is None, bad
    # General pings are for the whole map: a system sent with them is dropped.
    assert panel_map.clean_ping({"kind": "forming", "system": "Kino"}) == {"kind": "forming"}


async def test_logins_keep_capitals_and_digits_but_are_unique_ignoring_case(tmp_path):
    client = await start(tmp_path, [1000.0])
    try:
        await login(client, "boss")
        await client.put(
            "/api/users-signup",
            json={"mode": "open", "code": "", "code_roles": []},
            headers=HEADERS,
        )
        assert (await register(client, "Kowal2")).status == 200
        assert "Kowal2" in load_users(store_at(tmp_path / "auth.json"))
        assert (await register(client, "kowal2")).status == 409  # same name, other case
        # Logging in works with any case and lands on the same account.
        client.session.cookie_jar.clear()
        body = {"username": "KOWAL2", "password": PASSWORD}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        assert (await (await client.get("/api/me")).json())["username"] == "Kowal2"
        assert (await register(client, "bad name!")).status == 400
    finally:
        await client.close()


async def test_anyone_on_the_map_clears_every_ping_about_one_system(tmp_path):
    client = await start(tmp_path, [1000.0])
    try:
        set_user(store_at(tmp_path / "auth.json"), "Scout1", PASSWORD, admin=False)
        set_user(store_at(tmp_path / "auth.json"), "Scout2", PASSWORD, admin=False)
        users = load_users(store_at(tmp_path / "auth.json"))
        users["Scout1"]["roles"] = users["Scout2"]["roles"] = roles_of("user+")
        save_users(store_at(tmp_path / "auth.json"), users)
        await login(client, "Scout1")
        for ping in (
            {"kind": "fight", "system": "Kino", "count": 7},
            {"kind": "hostiles", "system": "Kino"},
            {"kind": "fight", "system": "Niarja"},
            {"kind": "forming"},
        ):
            body = {"text": "", "ping": ping}
            assert (await client.post("/api/map-chat", json=body, headers=HEADERS)).status == 200
        assert (
            await client.post("/api/map-chat", json={"text": "Kino gf"}, headers=HEADERS)
        ).status == 200

        await login(client, "Scout2")  # not the one who pinged
        clear = lambda system: client.post(  # noqa: E731
            "/api/map-chat/clear", json={"system": system}, headers=HEADERS
        )
        assert (await clear("Jita")).status == 400
        response = await clear("kino")
        assert response.status == 200
        data = await response.json()
        assert data["cleared"] == 2
        left = [(m.get("ping") or {}).get("system") or m["text"] for m in data["messages"]]
        assert left == ["Niarja", "", "Kino gf"]  # the general ping and plain words stay
        assert (await (await clear("Kino")).json())["cleared"] == 0
    finally:
        await client.close()
