"""The Translate button in the chats and its DeepL settings (2.5.0)."""

from unittest.mock import AsyncMock

from test_discord_chat import chat_client
from test_panel_link import HEADERS, login

from wabot import panel_translate
from wabot.panel_routes_translate import DEFAULT_SHORTCUTS

KEY = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0:fx"


def test_the_shortcut_list_becomes_one_dictionary_per_language_pair():
    rows = panel_translate.parse_glossary(DEFAULT_SHORTCUTS.read_text(encoding="utf-8"))
    assert len(rows) == 150 and rows[0] == ("gf", "good fight", "打得好", "хороший бой")
    text = (
        "shortcut | EN | ZH | RU\n\ngf | a | b | c\nGF | x | y | z\nbad | line\n o7 | o7 | o7 | o7 "
    )
    assert panel_translate.parse_glossary(text) == [("gf", "a", "b", "c"), ("o7", "o7", "o7", "o7")]

    pairs = {
        (d["source_lang"], d["target_lang"]): d["entries"]
        for d in panel_translate.dictionaries(rows)
    }
    assert len(pairs) == 6 and ("en", "en") not in pairs
    # A shortcut means the same in every chat, so a Russian message with "gf" gets it too.
    assert "gf\t打得好" in pairs[("en", "zh")].splitlines()
    assert "gf\t打得好" in pairs[("ru", "zh")].splitlines()
    assert "gf\tgood fight" in pairs[("ru", "en")].splitlines()
    assert "Kino\tKino" in pairs[("en", "ru")].splitlines()
    assert panel_translate.base_url(KEY) == panel_translate.DEEPL_FREE
    assert panel_translate.base_url(KEY[:-3]) == panel_translate.DEEPL_PRO


async def test_a_message_is_translated_once_per_language_on_request(tmp_path, monkeypatch):
    asked = AsyncMock(return_value="привет всем")
    monkeypatch.setattr(panel_translate, "translate", asked)
    made = AsyncMock(return_value="glossary-1")
    monkeypatch.setattr(panel_translate, "make_glossary", made)
    monkeypatch.setattr(panel_translate, "usage", AsyncMock(return_value={"used": 5, "limit": 10}))
    client, panel, _ = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"
    try:
        await login(client, "kowal")
        await client.post("/api/chat", json={"text": "hi all o7"}, headers=HEADERS)
        view = await (await client.get("/api/chat")).json()
        assert view["translate"] is False
        message = view["messages"][-1]["id"]
        off = await client.post(f"/api/chat/{message}/translate", headers=HEADERS)
        assert off.status == 404 and not asked.called
        refused = await client.put("/api/admin-translate", json={"key": KEY}, headers=HEADERS)
        assert refused.status == 403  # only an admin sets the key

        await login(client, "boss")
        bad = await client.put("/api/admin-translate", json={"key": "nope"}, headers=HEADERS)
        assert bad.status == 400
        saved = await (
            await client.put("/api/admin-translate", json={"key": KEY}, headers=HEADERS)
        ).json()
        assert saved["set"] and saved["glossary_on"] and saved["rows"] == 150
        assert saved["usage"] == {"used": 5, "limit": 10}
        assert KEY not in await (await client.get("/api/admin-translate")).text()
        assert made.call_args.args[0] == KEY and len(made.call_args.args[1]) == 150

        await login(client, "mira")
        await client.put("/api/me/lang", json={"lang": "ru"}, headers=HEADERS)
        assert (await (await client.get("/api/chat")).json())["translate"] is True
        first = await client.post(f"/api/chat/{message}/translate", headers=HEADERS)
        assert await first.json() == {"text": "привет всем"}
        assert asked.call_args.args == (KEY, "hi all o7", "ru", "glossary-1")
        again = await client.post(f"/api/chat/{message}/translate", headers=HEADERS)
        assert await again.json() == {"text": "привет всем"} and asked.call_count == 1
        # Kept in the database: a restarted panel does not ask DeepL again.
        panel._chats.clear()
        await client.post(f"/api/chat/{message}/translate", headers=HEADERS)
        assert asked.call_count == 1

        # An edit changes the text, so the next press asks again.
        await login(client, "kowal")
        await client.put(f"/api/chat/{message}", json={"text": "hello all"}, headers=HEADERS)
        await login(client, "mira")
        await client.post(f"/api/chat/{message}/translate", headers=HEADERS)
        assert asked.call_count == 2 and asked.call_args.args[1] == "hello all"

        asked.side_effect = panel_translate.TranslateError("The translation limit is reached.")
        await client.put("/api/me/lang", json={"lang": "zh"}, headers=HEADERS)
        out = await client.post(f"/api/chat/{message}/translate", headers=HEADERS)
        assert out.status == 502 and "limit" in (await out.json())["error"]
    finally:
        await client.close()


async def test_a_refused_glossary_leaves_translation_on_without_it(tmp_path, monkeypatch):
    monkeypatch.setattr(
        panel_translate,
        "make_glossary",
        AsyncMock(side_effect=panel_translate.TranslateError("DeepL answered 403.")),
    )
    monkeypatch.setattr(panel_translate, "usage", AsyncMock(side_effect=TimeoutError))
    client, panel, _ = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"
    try:
        await login(client, "boss")
        put = client.put(
            "/api/admin-translate", json={"key": KEY, "glossary": "a | b | c | d"}, headers=HEADERS
        )
        saved = await (await put).json()
        assert saved["set"] and not saved["glossary_on"]
        assert saved["glossary_error"] == "DeepL answered 403." and saved["usage"] is None
        assert saved["glossary"] == "a | b | c | d" and saved["rows"] == 1
    finally:
        await client.close()


async def test_saving_the_key_keeps_settings_changed_while_deepl_answers(tmp_path, monkeypatch):
    client, panel, _ = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"

    async def slow_glossary(*_args):
        meanwhile = panel.options()
        meanwhile["isk_per_site"] = 123  # another admin saves a setting during the call
        panel.store.save_document("options", meanwhile)
        return "g1"

    monkeypatch.setattr(panel_translate, "make_glossary", slow_glossary)
    monkeypatch.setattr(panel_translate, "usage", AsyncMock(side_effect=TimeoutError))
    try:
        await login(client, "boss")
        await client.put("/api/admin-translate", json={"key": KEY}, headers=HEADERS)
        options = panel.options()
        assert options["isk_per_site"] == 123
        assert options["deepl_key"] == KEY and options["deepl_glossary_id"] == "g1"
    finally:
        await client.close()


async def test_a_list_save_never_brings_back_a_key_replaced_meanwhile(tmp_path, monkeypatch):
    client, panel, _ = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"
    panel.store.save_document("options", panel.options() | {"deepl_key": KEY})

    async def slow_glossary(*_args):
        meanwhile = panel.options()
        meanwhile |= {"deepl_key": "new-key:fx", "deepl_glossary_id": "g-new"}
        panel.store.save_document("options", meanwhile)  # another admin saves a new key
        return "g-old"

    monkeypatch.setattr(panel_translate, "make_glossary", slow_glossary)
    monkeypatch.setattr(panel_translate, "usage", AsyncMock(side_effect=TimeoutError))
    try:
        await login(client, "boss")
        await client.put(
            "/api/admin-translate", json={"glossary": "a | b | c | d"}, headers=HEADERS
        )
        options = panel.options()
        assert options["deepl_key"] == "new-key:fx" and options["deepl_glossary_id"] == "g-new"
        assert options["deepl_glossary"] == "a | b | c | d"
    finally:
        await client.close()


async def test_the_settings_test_box_translates_without_posting(tmp_path, monkeypatch):
    asked = AsyncMock(return_value="good fight")
    monkeypatch.setattr(panel_translate, "translate", asked)
    monkeypatch.setattr(panel_translate, "make_glossary", AsyncMock(return_value="g1"))
    monkeypatch.setattr(panel_translate, "usage", AsyncMock(return_value={"used": 0, "limit": 1}))
    client, panel, _ = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"
    try:
        await login(client, "boss")
        await client.put("/api/admin-translate", json={"key": KEY}, headers=HEADERS)
        body = {"text": "гф", "lang": "en"}
        done = await client.post("/api/admin-translate/test", json=body, headers=HEADERS)
        assert await done.json() == {"text": "good fight"}
        assert asked.call_args.args == (KEY, "гф", "en", "g1")
        bad = await client.post(
            "/api/admin-translate/test", json={"text": "x", "lang": "pl"}, headers=HEADERS
        )
        assert bad.status == 400
        assert (await (await client.get("/api/chat")).json())["messages"] == []
        await login(client, "kowal")
        refused = await client.post("/api/admin-translate/test", json=body, headers=HEADERS)
        assert refused.status == 403
    finally:
        await client.close()


def test_the_source_language_comes_from_the_letters():
    assert panel_translate.source_lang("o7 gf all") == "en"
    assert panel_translate.source_lang("brb 5 min, afk") == "en"
    assert panel_translate.source_lang("о7 гф всем") == "ru"
    assert panel_translate.source_lang("o7 打得好") == "zh"


async def test_a_message_in_the_readers_language_needs_no_call(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("no call expected")

    monkeypatch.setattr(panel_translate.aiohttp, "ClientSession", refuse)
    assert await panel_translate.translate(KEY, "o7 gf all", "en", "g") == "o7 gf all"
