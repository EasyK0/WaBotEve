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
    assert "return {x: (W - width) / 2, y: H * 0.475, w: width, h: mwClamp(230, H * 0.365, 460)};" in windows
    # The map fits the whole stage again: fitting it between the windows made it too small.
    assert "#mapWrap.float .mw" not in read("tabs/map/map.js")


def test_the_floating_windows_stay_dark_on_the_dark_map_in_the_light_theme():
    assert ".light .mapwrap .mw," in read("core/tokens.css")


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
    assert "box.dataset.placed = Math.round(width) + 'x' + height;" in windows
    assert "if (box.dataset.placed === size.w + 'x' + size.h) return;" in windows
    assert "!box.offsetHeight" in windows


def test_notes_chat_and_players_share_one_window():
    # Before 2.13.0 they were windows of their own and could cover each other.
    page = html()
    assert [w for w in ("sys", "main", "out", "notes", "chat") if f'data-w="{w}"' in page] == ["sys", "main", "out"]
    assert all(f'data-pane="{pane}"' in page for pane in ("players", "chat", "notes"))


def test_a_click_on_a_player_always_moves_the_map_and_the_system_tab_is_kept():
    players, js = read("tabs/map/players.js"), read("tabs/map/map.js")
    assert players.count("map.selectSystem(p.system, 'aim')") == 2  # the lists and the find box
    assert "if (aim || at[0] < 40" in js
    # The tab the person used last opens for the next system, unless a link asks for another one.
    assert "this.sysPane = this.sysTab = key; this.savePrefs();" in js
    assert "this.sysPane = [pane, this.sysTab].find(has) || 'pilots';" in js
    assert "sysTab: this.sysTab}" in js


def test_kills_have_their_own_colour_and_one_skull_everywhere():
    kills, css = read("tabs/map/kills.js"), read("tabs/map/kills.css")
    # The crossed swords are the Fight ping only, also on a card shared in the chat.
    assert "⚔" not in kills and "☠" not in kills
    assert "statusIcon('kill', 20), el('span', {class: 'pl'" in kills
    assert read("tabs/chat/pings.js").count("⚔️") == 1
    assert "statusIcon('kill', 17), String(s.kills.length)" in kills
    assert "kills[name] ? statusIcon('kill')" in read("tabs/map/map.js")
    assert "background: var(--kill);" in css.split(".mark.kill {")[1].split("}")[0]
    assert read("core/tokens.css").count("#ff7a1a") == 1
