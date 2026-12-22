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
    assert (
        "y: Math.max(H * 0.475, Math.min(under, H - 236)), w: mid, h: mwClamp(230, H * 0.365, 460)};"
        in windows
    )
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
    assert [w for w in ("sys", "main", "out", "notes", "chat") if f'data-w="{w}"' in page] == [
        "sys",
        "main",
        "out",
    ]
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


# The bug hunt before the first deploy (2.14.5) ------------------------------------------


def test_the_languages_start_whatever_a_menu_button_holds():
    # "My characters" is a <span>, not a text: reading its .data stopped the whole start-up.
    assert "b.lastChild.textContent.trim()" in read("core/i18n.js")


def test_a_click_on_a_system_always_opens_its_window():
    windows = read("tabs/map/map-windows.js")
    assert "toggle('na', !map.sel);" in windows
    assert "sys: 'System'" not in windows  # no switch that keeps it closed
    assert "UI.windows = mwPlain(UI.windows)" in windows  # a broken stored layout too


def test_one_place_decides_about_the_window_outside_pochven():
    windows, players = read("tabs/map/map-windows.js"), read("tabs/map/players.js")
    assert windows.count("mwOf('out').classList") == 1
    assert "showOutside(out.length > 0);" in players and "data-w=out" not in players


def test_a_phone_shows_the_invitation_in_the_list():
    assert "(big ? ' onphone' : '')" in read("tabs/map/players.js")
    phone = read("tabs/map/players.css").split("@media (max-width: 860px) {")[1]
    assert ".invite.onphone {" in phone and "display: block;" in phone


def test_another_role_or_account_starts_with_an_empty_map():
    assert "map.forget();" in read("core/roles.js") and "map.forget();" in read("core/login.js")
    assert "forget() {\n    this.version = null; this.notes = [];" in read("tabs/map/map.js")


def test_escape_closes_only_the_topmost_thing():
    assert "if (e.defaultPrevented || tab !== 'map'" in read("core/page.js")
    assert "closePingMenu()) { opener.focus(); e.preventDefault(); }" in read("tabs/chat/pings.js")
    assert "$('#me').focus(); e.preventDefault(); return;" in read("core/player-status.js")
    assert "$(open[0]).focus(); e.preventDefault();" in read("tabs/map/map-windows.js")
    assert "document.addEventListener('keydown', esc, true);" in read("tabs/chat/chat-view.js")


def test_an_open_menu_scrolls_instead_of_zooming_the_map():
    wheel = read("tabs/map/map.js").split("addEventListener('wheel', e => {")[1]
    assert wheel.index("closest('.maptools, .mapinvite')) return;") < wheel.index("preventDefault")


def test_the_map_chat_is_read_only_when_it_can_be_seen():
    assert "return $('#chatList').offsetParent !== null;" in read("tabs/chat/chat.js")


def test_full_screen_holds_the_menus_and_notices_too():
    js = read("tabs/map/map.js")
    assert "document.documentElement.requestFullscreen" in js and "wrap.requestFullscreen" not in js


def test_players_that_cannot_be_loaded_are_said_on_the_map():
    players = read("tabs/map/players.js")
    assert "++failed >= FAILS_SHOWN" in players
    for lang in ("ru", "zh"):
        assert '"The players cannot be loaded right now."' in read(f"i18n/{lang}.json")


# The second round of the hunt (2.14.6) --------------------------------------------------


def test_the_login_form_comes_when_the_session_ends_on_the_map():
    # The invitation asks canSee() while nobody is logged in any more: that stopped showLogin.
    assert "!!me?.tabs.includes(name)" in read("core/roles.js")


def test_escape_closes_an_open_chat_panel_first():
    view = read("tabs/chat/chat-view.js")
    for panel in ("#chatEmoji", "#chatPings", "#chatGifs", "#chatSound"):
        assert f"'{panel}': '" in view
    main = read("main.js")
    assert main.index("start(initChatView)") < main.index("start(initPage)")


def test_a_chat_list_that_comes_back_stands_at_the_newest_message():
    view = read("tabs/chat/chat-view.js")
    assert "}).observe($('#chatList'));" in view
    assert "if (!list.clientHeight || !chat.follow || !chat.data) return;" in view


def test_my_characters_are_drawn_again_after_a_new_login():
    assert "!$('#esiCharacters').firstChild) renderEsi(data);" in read("tabs/esi/esi.js")


def test_the_system_window_keeps_room_for_its_buttons():
    css = read("tabs/map/map.css")
    assert "#mapSysBar .sn {\n    max-width: 40%;" in css.replace("\r\n", "\n")
    assert "w === 'sys' ? 340 : 240" in read("tabs/map/map-windows.js")


def test_a_pattern_does_not_swallow_the_sentence_around_an_icon_or_link():
    # "{0} days" took the whole of "<i>icon</i>Sites, last 7 days" and left it half English.
    i18n = read("core/i18n.js")
    guard = "/[A-Za-z]/.test(v.replace(/<(\\w+)[^>]*>[^<]*<\\/\\1>|<br>/g, ''))"
    assert guard in i18n and i18n.index(guard) < i18n.index("out = p.value.replace(")
    for lang in ("zh", "ru"):
        assert '"{0}: {1} sites":' in read(f"i18n/{lang}.json")


def test_escape_leaves_the_cursor_in_the_message_being_written():
    view = read("tabs/chat/chat-view.js")
    assert "const back = (menu || $(panel)).contains(document.activeElement);" in view
    assert "if (back) buttons.find(b => b.offsetParent)?.focus();" in view


def test_an_open_page_learns_its_new_role():
    learn = read("core/player-status.js").split("function learnMine(")[1]
    assert "if (!me || me.preview || previewRole || !mine) return;" in learn  # not while viewing as
    assert "String(mine.tabs) !== String(me.tabs))) reloadPage();" in learn
    # It waits for someone who is typing and keeps the unsent chat message, like after an update.
    assert "function reloadPage() { pageOutdated = true; reloadWhenFree(); }" in read("core/status.js")


def test_nothing_is_cut_off_on_an_enlarged_page():
    for table in ("activityTable", "users"):
        assert f'<div class="peoplewrap"><table id="{table}"' in read("index.html")
    assert ".peoplewrap {" in read("core/components.css")
    live = read("tabs/live/live.css")
    assert "[data-panel=live] .grid2 .card {" in live and "minmax(0, 1fr) min(460px, 45%)" in live
    # What is as high as the window counts in the page size: 100vh alone reaches below the window.
    for name in ("live/live", "kills/kills", "list762/list762", "chat/chat"):
        assert "calc(100vh - " not in read(f"tabs/{name}.css")


def test_the_systems_have_names_beside_the_docked_panel():
    code = read("tabs/map/map.js")
    assert "toggle('named', this.view.k >= NAMED_K);" in code
    assert ".tiny.named .sysg[data-low] b {" in read("tabs/map/map.css")


def test_two_windows_keep_each_others_settings():
    save = read("tabs/map/map.js").split("function saveUi() {")[1].split("\n}\n")[0]
    assert "const all = readUi();" in save and "if (now === uiSaved[key]) continue;" in save


def test_reset_layout_resets_the_side_panel_too():
    assert "setProperty('--side', UI.side ? UI.side + 'px' : '');" in read("tabs/map/map.js")


def test_a_half_filled_password_form_holds_the_reload():
    busy = read("core/status.js").split("function busyTyping() {")[1].split("\n}\n")[0]
    assert "$$('input[type=password]').some(i => i.value && i.offsetParent)" in busy


def test_offline_is_said_in_the_language_of_the_page():
    assert "e instanceof TypeError ? new Error('No connection.')" in read("core/dom.js")
    assert all('"No connection.":' in read(f"i18n/{lang}.json") for lang in ("zh", "ru"))


def test_the_legend_never_covers_the_systems():
    assert "room.observe($('#mapLegend'));" in read("tabs/map/map-windows.js")
    assert "legend ? legend + (mwPhone() ? 30 : 16) : 10;" in read("tabs/map/map.js")


def test_a_pinch_ends_without_an_error():
    assert "sys: null, moved: true, target: stage};" in read("tabs/map/map.js")


def test_a_new_account_is_among_those_who_wait():
    accounts = read("tabs/account/accounts.js")
    assert "const waits = user => user.pending ||" in accounts
    assert "const first = rows.filter(waits)" in accounts


def test_the_keyboard_stays_where_it_was_on_the_accounts_and_in_the_chat():
    switch = read("tabs/account/accounts.js").split("function mapSwitch(")[1].split("\n}\n")[0]
    assert "b.disabled =" not in switch and "if (busy) return;" in switch
    assert "again[heldAt])?.focus({preventScroll: true});" in read("tabs/chat/chat-view.js")


def test_uploads_say_no_connection_too():
    for name in ("chat/chat-view", "account/avatar"):
        assert "await fetch(" not in read(f"tabs/{name}.js")


def test_moving_players_leave_a_note_being_written_alone():
    players = read("tabs/map/players.js").split("async function refreshPlayers() {")[1]
    assert "map.sideChanged('pilots');" in players.split("\n}\n")[0]
    assert "renderSide" not in players.split("\n}\n")[0]


def test_what_is_typed_while_sending_stays():
    chat, pings = read("tabs/chat/chat-view.js"), read("tabs/chat/pings.js")
    assert "clearSent(sent); chatCount();" in chat and "input.value = '';" not in chat
    assert "if (!editing) clearSent(sent);" in pings


def test_a_ping_from_the_map_does_not_wait_for_a_photo():
    send = read("tabs/chat/pings.js").split("async function sendPing(")[1].split("\n}\n")[0]
    assert "(chat.sending && !quick)" in send and send.count("if (!quick) chat.sending = ") == 2


def test_the_notes_are_drawn_again_only_when_they_changed():
    code = read("tabs/map/map.js")
    assert "if (box.drawn === html && box.firstChild) return;" in code
    assert "for (const w of ['main', 'sys', 'out']) mwState(w);" in code


def test_the_russian_counts_and_headings_are_readable():
    assert "#mapSysBar .mwtab:lang(ru) {" in read("tabs/map/map.css")
    assert "#listTable th:lang(ru) {" in read("tabs/list762/list762.css")


def test_the_docked_map_keeps_its_room():
    assert "14px min(var(--side, 380px), 60%)" in read("tabs/map/map.css")
    invite = read("tabs/map/players.css").split(".mapinvite {")[1].split("}")[0]
    assert "max-width: calc(100% - 28px);" in invite


def test_the_russian_cards_leave_out_the_word_krai_too():
    assert "replace(/^Krai\\s+|\\s+Край$/, '')" in read("tabs/map/map.js")


def test_no_kill_was_now_ago():
    kills = read("tabs/map/kills.js")
    assert kills.count("mkAge(s.") == 3 and "mkAgo(s." not in kills


def test_the_windows_are_docked_until_someone_undocks_them():
    windows = read("tabs/map/map-windows.js")
    assert "const mwFloat = () => !mwPhone() && UI.float === true;" in windows
    assert "delete UI.float;" in windows  # Reset layout: docked again
