"""The map and role preview fixes of 2026-12-19, read from the page's files."""

from page_source import STATIC, html


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_the_map_window_never_writes_null_for_a_role_without_notes():
    # DOM append() writes a null child as the text "null"; the hidden line is left out instead.
    assert "this.hidden ? null : el(" not in read("tabs/map/map.js")


def test_the_home_map_card_fits_the_role():
    page = html()
    assert 'data-needs="mapnotes">Pochven map with notes, pings and the map chat' in page
    assert 'data-lacks="mapnotes">Pochven map with its gates and kills' in page
    assert "[data-lacks]" in read("core/roles.js")
    for lang in ("ru", "zh"):
        assert '"Pochven map with its gates and kills"' in read(f"i18n/{lang}.json")


def test_the_map_leaves_room_for_the_preview_bar_and_the_windows():
    windows = read("tabs/map/map-windows.js")
    assert "#previewBar" in windows and "- barH" in windows
    assert "sys: {x: 10, w: 360, h: 480}" in windows
    assert "#mapWrap.float .mw" in read("tabs/map/map.js")  # fit() keeps systems clear of them


def test_the_floating_windows_stay_dark_on_the_dark_map_in_the_light_theme():
    assert ".light .mapwrap.float .mw," in read("core/tokens.css")


def test_the_gif_picker_closes_on_a_click_outside_and_keeps_the_message_row():
    assert "closest('#chatGifs, #chatGifOpen')" in read("tabs/chat/gifs.js")
    assert "#mapChatSlot .chatform" in read("tabs/map/map.css")
    assert (
        "white-space: nowrap"
        not in read("tabs/chat/chat.css").split(".chatmsg .quote {")[1].split("}")[0]
    )
