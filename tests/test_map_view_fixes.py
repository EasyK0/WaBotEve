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
    # The map fits the whole stage again: fitting it between the windows made it too small.
    assert "#mapWrap.float .mw" not in read("tabs/map/map.js")


def test_a_saved_short_system_window_takes_the_new_size_once():
    windows = read("tabs/map/map-windows.js")
    # Once more (tall = 2): automatic heights were saved as if the person had chosen them.
    assert "if (sys.tall !== 2) { if (sys.h < MW_DEFAULT.sys.h) delete sys.h; sys.tall = 2; saveUi(); }" in windows
    # Short without map notes, and only as tall as leaves room for "What's happening" below it.
    assert "map.hidden ? 330 : Math.max(330, Math.min(d.h, H - y - MW_DEFAULT.notes.h - 130))" in windows


def test_the_floating_windows_stay_dark_on_the_dark_map_in_the_light_theme():
    assert ".light .mapwrap.float .mw," in read("core/tokens.css")


def test_the_gif_picker_closes_on_a_click_outside_and_keeps_the_message_row():
    assert "closest('#chatGifs, #chatGifOpen')" in read("tabs/chat/gifs.js")
    assert "#mapChatSlot .chatform" in read("tabs/map/map.css")
    assert (
        "white-space: nowrap"
        not in read("tabs/chat/chat.css").split(".chatmsg .quote {")[1].split("}")[0]
    )


def test_the_map_windows_keep_only_a_size_the_person_chose():
    windows = read("tabs/map/map-windows.js")
    # mwPlace remembers what it set; the observer skips that size (tab shown again, clamped height).
    assert "box.dataset.placed = Math.round(width) + 'x' + Math.round(height);" in windows
    assert "if (box.dataset.placed === size.w + 'x' + size.h) return;" in windows
    assert "!box.offsetHeight" in windows


def test_whats_happening_moves_below_the_system_window_when_they_overlap():
    windows = read("tabs/map/map-windows.js")
    assert "y = Math.min(sys.offsetTop + sys.offsetHeight + 6, H - 34)" in windows
