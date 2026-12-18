"""Audit 5, package 24: the page after a session ends while it is in use (5C-1, 5C-2), a
logout the server did not take (5C-3), words left in English (5C-4) and answers that arrive
after the view changed (5C-5)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from page_source import page_script

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
SCRIPT = page_script()
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _function(name: str) -> str:
    """The source of one top-level function of the page script (it ends at the first "}" in column 0)."""
    match = re.search(rf"^(?:async )?function {name}\(.*?^\}}$", SCRIPT, re.S | re.M)
    assert match, name
    return match.group(0)


def _node(code: str):
    done = subprocess.run([NODE], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# 5C-1: a session that ends while the page is in use -----------------------------------------


def test_a_401_reloads_the_page_when_someone_was_logged_in():
    assert "showLogin(true); throw new Error('Please log in.')" in _function("api")
    show = _function("showLogin")
    assert "const wasIn = me !== null;" in show
    assert show.index("const wasIn") < show.index("setMe(null)")
    assert "if (wasIn && expired === true && reloadAfterExpiry()) return;" in show
    # The first check at start-up (nobody logged in yet) and its catch never reload.
    assert "api('/api/me').then(showApp).catch(() => showLogin());" in SCRIPT


def test_the_login_screen_empties_what_the_account_left_in_the_page():
    show = _function("showLogin")
    assert "dropPhoto();" in show
    assert "code.classList.add('hidden')" in show and "$('#discordCode')" in show
    for name in ("#oldPassword", "#newPassword", "#rosterText", "#inviteNew", "#servers"):
        assert f"'{name}'" in show, name
        assert f'id="{name[1:]}"' in HTML, name


def test_an_old_link_code_is_hidden_when_not_linked():
    load = _function("loadDiscord")
    unlinked = load[load.index("} else {") : load.index("$('#discordGet').classList.toggle")]
    assert "$('#discordCode').classList.add('hidden')" in unlinked


@needs_node
def test_the_reload_after_an_expired_session_happens_at_most_once_a_minute():
    code = (
        "let reloads = 0, clock = 1000000; const store = {};"
        "const sessionStorage = {getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }};"
        "const location = {reload: () => { reloads++; }};"
        "Date.now = () => clock;"
        + _function("reloadAfterExpiry")
        + ";const a = reloadAfterExpiry(); clock += 5000; const b = reloadAfterExpiry();"
        "clock += 61000; const c = reloadAfterExpiry();"
        "console.log(JSON.stringify({a, b, c, reloads}));"
    )
    assert _node(code) == {"a": True, "b": False, "c": True, "reloads": 2}


# 5C-2: the /link check stops with the session -----------------------------------------------


def test_the_link_check_stops_on_the_login_screen():
    assert "clearInterval(discordTimer); setDiscordTimer(null);" in _function("showLogin")
    get = SCRIPT[SCRIPT.index("$('#discordGet').onclick") :]
    get = get[: get.index("\n};")]
    assert "if (!me || tab !== 'account'" in get


# 5C-3: logout ---------------------------------------------------------------------------------


def test_logout_reloads_only_after_the_server_ended_the_session():
    line = next(x for x in SCRIPT.splitlines() if x.startswith("$('#logout').onclick"))
    assert ".catch(() => {})" not in line
    caught = line[line.index("catch (e)") : line.index("location.reload()")]
    assert "notice(tr('Could not log out: {0} Try again.')" in caught and "return;" in caught
    for lang in ("ru", "zh"):
        words = json.loads((STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        assert "Could not log out: {0} Try again." in words, lang


# 5C-4: words that stayed in English -----------------------------------------------------------

SAMPLES = [
    "since 12:00 · found by bob",
    "(edited)",
    "TZ 18-22",
    "TZ 18-22 · fits pack 18-22",
    "TZ 18-22 · pack plays 20-23",
    "was bob",
    "Active",
    "Inactive",
    "Banned",
    "Usually in Perun (40% of 10 killmails with the pack) · most kills in Kino (20%)",
    "Usually in Perun (40% of 10 killmails with the pack)",
    "Remove the picture bob uploaded? They get their Discord avatar or the default one.",
    " · admin",
    " · viewing as bob",
    "Could not log out: {0} Try again.",
]


def test_the_status_and_the_account_name_are_drawn_for_translating():
    assert "text: p.status}" not in SCRIPT
    assert "text: STATUS_TEXT[p.status] || p.status" in SCRIPT
    assert "const STATUS_TEXT = {active: 'Active', inactive: 'Inactive', banned: 'Banned'};" in SCRIPT
    access = _function("applyAccess")
    assert "el('span', {text: me.username, translate: 'no'})" in access
    assert "me.username +" not in access


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_the_left_over_english_words_are_translated(lang):
    i18n = SCRIPT[SCRIPT.index("const LANGS") : SCRIPT.index("function i18nSkip")]
    i18n = re.sub(r"const I18N_BUILD[^\n]*", "", i18n)
    words = (STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8")
    code = (
        i18n
        + f";compileI18n({words});I18N.lang = '{lang}';"
        + f"console.log(JSON.stringify({json.dumps(SAMPLES)}.map(tr)));"
    )
    out = _node(code)
    left = [re.sub(r"Discord|Perun|Kino|bob|KM", "", done) for done in out]
    untranslated = [text for text, done in zip(SAMPLES, left, strict=True) if re.search(r"[A-Za-z]{2}", done)]
    assert not untranslated, untranslated
    # The placeholders and names put in come out again ("KM" is the Chinese players' word).
    assert "bob" in out[0] and "12:00" in out[0]
    assert "Kino" in out[9] and "20%" in out[9]


# 5C-5: answers from before the view changed ---------------------------------------------------


def test_view_reads_go_through_the_view_generation():
    for read in ("viewApi('/api/overview'", "viewApi('/api/ranking' + qp('period=week'))", "viewApi('/api/ranking' + qp('period=' + period))",
                 "viewApi('/api/history'", "viewApi('/api/kills'", "viewApi('/api/list762')", "viewApi('/api/intel'",
                 "viewApi('/api/market')", "viewApi('/api/map?'", "viewApi(roomApi(room)"):
        assert read in SCRIPT, read
    assert "$('#guild').onchange = () => { setGuild($('#guild').value); viewChanged();" in SCRIPT
    assert "killView = b.dataset.view; killOpen = null; viewChanged();" in SCRIPT
    assert "function viewChanged() { viewGen++; }" in SCRIPT
    preview = _function("setPreview")
    assert preview.count("viewChanged()") == 2  # the role asked for, and the fall-back to admin
    assert "viewChanged();" in _function("showLogin")
    assert "if (!isStale(e)) tabFailed(e, which);" in _function("refreshTab")
    assert "isStale(e)" in _function("tabFailed")


@needs_node
def test_an_answer_from_before_the_view_changed_is_dropped():
    start = SCRIPT.index("let viewGen = 0;")
    helpers = SCRIPT[start : SCRIPT.index("const isStale", start)]
    helpers += SCRIPT[SCRIPT.index("const isStale", start) :].split("\n", 1)[0]
    code = (
        "let answer; const api = () => new Promise(r => { answer = r; });"
        + helpers
        + ";(async () => {"
        "const first = viewApi('/api/kills').then(() => 'drawn', e => isStale(e) ? 'stale' : 'error');"
        "viewChanged(); answer({}); const a = await first;"
        "const second = viewApi('/api/kills').then(() => 'drawn', e => isStale(e) ? 'stale' : 'error');"
        "answer({}); const b = await second;"
        "console.log(JSON.stringify({a, b}));"
        "})();"
    )
    assert _node(code) == {"a": "stale", "b": "drawn"}
