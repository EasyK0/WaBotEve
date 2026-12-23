"""Audit 4, package 19: the page after a room switch, a logout and a log reopened while it
loads (C-1..C-4), and words that were glued together before translating (F-3)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from page_source import function_source, page_script

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
SCRIPT = page_script()
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _function(name: str) -> str:
    """The source of one function or class method of the page script."""
    return function_source(SCRIPT, name)


def _node(code: str):
    done = subprocess.run(
        [NODE], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# C-1: a chat answer for the room it was asked from ----------------------------------------


def test_chat_answers_are_not_drawn_into_the_other_room():
    assert "renderChat(await api(" not in SCRIPT  # every answer goes through chatAnswer
    submit = SCRIPT[SCRIPT.index("$('#chatForm').addEventListener('submit'") :]
    submit = submit[: submit.index("\n  });")]
    assert "const room = chat.room;" in submit
    assert "roomApi()" not in submit
    # The input is cleared only in the room the message was sent from.
    assert re.search(r"if \(room === chat\.room\) \{[^}]*clearSent\(sent\)", submit)
    render = _function("renderChat")
    assert "const room = chat.room;" in render
    assert "roomApi()" not in render and render.count(", room)") >= 3


@needs_node
def test_chat_answer_keeps_the_other_rooms_data_without_drawing_it():
    code = (
        "const drawn = [];"
        "const chat = {room: 'live', rooms: {live: {version: null, data: null}, map: {version: null, data: null}}};"
        "function renderChat(d) { drawn.push(d.version); chat.rooms[chat.room].data = d; chat.rooms[chat.room].version = d.version; }"
        + _function("chatAnswer")
        + ";const a = chatAnswer('map', {version: 7});"  # sent in map, the person is on live now
        "const b = chatAnswer('live', {version: 3});"
        "console.log(JSON.stringify({a, b, drawn, map: chat.rooms.map.version, live: chat.rooms.live.version}));"
    )
    assert _node(code) == {"a": False, "b": True, "drawn": [3], "map": 7, "live": 3}


# C-2 / C-3: logout ---------------------------------------------------------------------------


def test_logout_reloads_the_page():
    line = next(x for x in SCRIPT.splitlines() if x.lstrip().startswith("$('#logout').onclick"))
    assert "location.reload()" in line and "showLogin()" not in line


def test_login_screen_clears_the_admin_views_of_the_last_account():
    show = _function("showLogin")
    for name in ("#log", "#audit", "#users", "#inviteList", "#blocks"):
        assert f"'{name}'" in show, name
        assert f'id="{name[1:]}"' in (STATIC / "index.html").read_text(encoding="utf-8"), name
    assert "$('#signupCode')" in show
    assert "setRoles(null)" in show and "tabs.log.resetLog?.();" in show
    for reset in ("logOffset = null", "logFile = null", "logGen++"):
        assert reset in _function("resetLog"), reset


def test_start_up_retries_stop_after_a_logout():
    show = _function("showApp")
    assert "const who = me;" in show
    retry = next(x for x in show.splitlines() if "const retry" in x)
    assert retry.count("me === who") == 2  # before planning the next try and before making it
    assert "if (me !== who) return;" in show


# C-4: the bot log ----------------------------------------------------------------------------


@needs_node
def test_a_log_answer_from_before_the_tab_was_reopened_is_dropped():
    code = (
        "let logOffset = null, logFile = null, logGen = 0, logBusy = false, calls = 0, answers = [];"
        "const log = {textContent: '', scrollTop: 0, scrollHeight: 0};"
        "const $ = s => s === '#follow' ? {checked: false} : log;"
        "const api = () => { calls++; return new Promise(r => answers.push(r)); };"
        + _function("resetLog")
        + _function("refreshLog")
        + ";(async () => {"
        "  const first = refreshLog();"
        "  await refreshLog();"  # still running: skipped, no second request
        "  const skipped = calls;"
        "  resetLog(); log.textContent = '';"  # openTab('bot')
        "  const second = refreshLog();"
        "  answers[0]({text: 'old\\n', offset: 999, file: 'a'});"
        "  answers[1]({text: 'new\\n', offset: 4, file: 'b'});"
        "  await first; await second;"
        "  console.log(JSON.stringify({skipped, calls, text: log.textContent, offset: logOffset, file: logFile, busy: logBusy}));"
        "})();"
    )
    assert _node(code) == {
        "skipped": 1,
        "calls": 2,
        "text": "new\n",
        "offset": 4,
        "file": "b",
        "busy": False,
    }


def test_opening_the_bot_tab_starts_a_new_log_generation():
    assert "if (name === 'bot') { tabs.log.resetLog?.();" in _function("openTab")


# F-3: translations of glued texts ------------------------------------------------------------

GLUED = [
    "Exit preview",
    "From the Discord forum, read 1.12.2026, 10:00:00. The bot reads it again every 15 minutes."
    " Killmails checked 1.12.2026, 11:00:00 (every day).",
    "The bot has not read the forum yet. An admin sets it under Settings. Killmails checked 1.12.2026 (every day).",
    "Every day the bot reads the killmails of the packs' corporations and counts how often a character that is"
    " not on the list attacks together with a pack, in the same ship as the pack. 5 or more such killmails:"
    " added to that pack automatically. 2 or more: a likely alt for you to confirm. For those characters and"
    " the ones already added it then reads their own last 100 killmails: the ships they fly and the hours they"
    " play. Nothing is written to the forum.",
    "Check asked, the bot starts it within 5 minutes. Before that: ",
    "Last check 1.12.2026, 10:00:00",
    " · 12 characters' killmails read this check",
    " · 12 characters' killmails read this check, 3 wait for the next check",
    "New characters · 3",
    "moved",
    "now: Foo Corp",
    "Not in the corporation the forum names any more",
    "From the Discord forum · 3 added or moved on the site (dotted)",
    "From the Discord forum · drag a pilot onto another pack to move it",
    "From the Discord forum · 3 added or moved on the site (dotted) · drag a pilot onto another pack to move it",
    "Delete the role bob, alice? People who have it: 3. They lose what it opens.",
]


def test_the_roster_state_is_drawn_in_parts_that_are_translated_one_by_one():
    assert "$('#rosterState').textContent" not in SCRIPT
    assert "$('#rosterState').replaceChildren(" in SCRIPT


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_glued_texts_are_translated(lang):
    i18n = SCRIPT[SCRIPT.index("const LANGS") : SCRIPT.index("function i18nSkip")]
    i18n = re.sub(r"const I18N_BUILD[^\n]*", "", i18n)
    words = (STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8")
    code = (
        i18n
        + f";compileI18n({words});I18N.lang = '{lang}';"
        + f"console.log(JSON.stringify({json.dumps(GLUED)}.map(tr)));"
    )
    out = _node(code)
    # Only the names and numbers that were put in stay in English letters.
    left = [re.sub(r"Discord|Foo Corp|bob, alice", "", done) for done in out]
    untranslated = [
        text for text, done in zip(GLUED, left, strict=True) if re.search(r"[A-Za-z]{3}", done)
    ]
    assert not untranslated, untranslated
