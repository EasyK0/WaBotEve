"""The map, the notices and the chat: typing, refreshing, limits and links."""

import json

from page_source import STATIC
from test_panel_account_fixes import HEADERS, login, start
from test_panel_link import login as link_login
from test_panel_link import panel_client

from wabot import panel_link, panel_map


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def _method(source: str, head: str) -> str:
    begin = source.index(head)
    return source[begin : source.index("\n  }\n", begin)]


def test_a_refresh_keeps_the_note_being_typed_and_keys_in_fields_never_move_the_map():
    side = _method(read("tabs/map/map.js"), "  renderSide() {")
    assert "this.drawSide();" in side
    assert "f.value = t.value;" in side and "f.setSelectionRange(t.at[0], t.at[1])" in side
    assert "if (!same) return;" in side  # another system starts empty
    assert "id: 'mkShareNote'" in read("tabs/map/kills.js")  # the Share note is kept too
    page = read("core/page.js")
    assert (
        "closest('input,textarea,select,[contenteditable]') || e.target.isContentEditable" in page
    )


def test_a_notice_floats_when_its_spot_is_out_of_sight_and_info_goes_away():
    dom = read("core/dom.js")
    assert "const float = spot.top < 0 || spot.bottom > window.innerHeight ||" in dom
    assert "window.scrollY > 120" not in dom
    assert "withRestart ? (float ? 7000 : 0) : 8000" in dom


def test_refreshes_never_run_twice_at_once():
    refresh = read("core/refresh.js")
    assert "if (running[which]) { if (fromTimer !== true) again[which] = true;" in refresh
    chat = read("tabs/chat/chat.js")
    assert "if (st.busy && !force) return;" in chat
    assert "finally { st.busy = false; }" in chat


def test_chat_counts_its_500_characters_instead_of_cutting_them():
    page = read("index.html")
    assert '<input id="chatText" type="text" autocomplete="off"' in page
    assert 'id="chatCount"' in page
    view = read("tabs/chat/chat-view.js")
    assert "slice(0, 500)" not in view
    assert "if (text.length > CHAT_MAX)" in view
    # The edit bar closes when the message being edited is gone; photos keep the bottom in sight.
    assert "!data.messages.some(m => m.id === chat.mode.message.id)" in view
    assert "img.onload = img.onerror = " in view


def test_map_search_says_when_nothing_matches_and_tabs_start_at_the_top():
    assert "notice(tr('No system or player called {0}.')" in read("core/page.js")
    for lang in ("zh", "ru"):
        words = json.loads(read(f"i18n/{lang}.json"))
        assert "No system or player called {0}." in words
        assert "You sent this ping a moment ago: it is still in the map chat." in words
    assert "if (name !== tab) window.scrollTo(0, 0);" in read("core/roles.js")
    # Fit leaves room for the buttons and the legend; the windows start where no system is.
    assert "(r.height - top - bottom) / (y1 - y0)" in read("tabs/map/map.js")


async def test_the_same_quiet_ping_twice_within_two_minutes_is_refused(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")

        async def post(body):
            return await client.post("/api/map-chat", json=body, headers=HEADERS)

        scout = {"ping": {"kind": "scout", "system": "Ala"}}
        assert (await post(scout)).status == 200
        again = await post(scout)
        assert again.status == 429
        assert "a moment ago" in (await again.json())["error"]
        # Another system or another kind is another ping.
        assert (await post({"ping": {"kind": "scout", "system": "Kino"}})).status == 200
        assert (await post({"ping": {"kind": "fleet", "system": "Ala"}})).status == 200
        client.clock[0] += panel_map.QUIET_PING_SECONDS
        assert (await post(scout)).status == 200
    finally:
        await client.close()


async def test_no_link_code_while_the_bot_is_off(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        await link_login(client, "kowal")
        (folder / panel_link.HEARTBEAT_FILE).write_text(json.dumps({"at": 0}))
        response = await client.post("/api/discord/code", headers=HEADERS)
        assert response.status == 503
        assert "not running" in (await response.json())["error"]
        assert not (folder / panel_link.CODES_FILE).exists()
        status = await client.get("/api/discord", headers=HEADERS)
        assert (await status.json())["bot"] is False
    finally:
        await client.close()
    js = read("tabs/account/discord.js")
    assert "data.bot === false" in js


def test_a_klipy_gif_without_a_copy_here_is_drawn_from_its_address():
    view = read("tabs/chat/chat-view.js")
    assert "const src = m.image || m.gif;" in view
    assert "el('img', {src, alt: 'Photo from ' + m.name, loading: 'lazy'})" in view
    assert "openPhoto(src)" in view
    # An older GIF whose copy went after 30 days shows from Klipy, without "Photo removed".
    assert "else if (m.image_gone && !m.gif)" in view
