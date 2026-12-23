"""Audit 6, the page (6B-1..6B-7): one site action at a time with the "Site bugged" question,
the page language loading race, the system-name hook that was never defined, unknown answer
and note kinds from a newer server, words left in English, and item search answers out of
order. Plus guards for the page's XSS rules (no HTML from data, rel=noopener, no inline code)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from page_source import function_source, page_script

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
SCRIPT = page_script()
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
WORKER = (STATIC / "sw.js").read_text(encoding="utf-8")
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


def _translate(lang: str, texts: list[str]) -> list[str]:
    i18n = SCRIPT[SCRIPT.index("const LANGS") : SCRIPT.index("function i18nSkip")]
    i18n = re.sub(r"const I18N_BUILD[^\n]*", "", i18n)
    words = (STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8")
    code = (
        i18n
        + f";compileI18n({words});I18N.lang = '{lang}';console.log(JSON.stringify({json.dumps(texts)}.map(tr)));"
    )
    return _node(code)


# 6B-1: one site action at a time --------------------------------------------------------------


def test_a_site_action_is_not_sent_while_another_is_on_its_way():
    action = _function("siteAction")
    assert "if (siteBusy) return;" in action
    assert (
        action.index("if (siteBusy) return;")
        < action.index("siteBusy = true;")
        < action.index("await api(")
    )
    assert "finally { siteBusy = false; }" in action
    assert "let siteBusy = false;" in SCRIPT
    # The bugged question closes by itself after 15 s and draws its button again: not usable
    # while another action is on its way; buttons drawn again by a refresh neither.
    zone = _function("bugZone")
    assert "open.disabled = siteBusy;" in zone and "yes.disabled = siteBusy;" in zone
    assert "if (siteBusy) $$('#siteActions button').forEach(b => b.disabled = true);" in _function(
        "renderSiteActions"
    )


@needs_node
def test_two_clicks_send_one_site_action():
    start = SCRIPT.index("let siteBusy = false;")
    code = (
        "const sent = []; let answer;"
        "const $$ = () => []; const q = () => ''; const notice = () => {}; let actionKey = 'x', payoutValue = '';"
        "const refreshLive = async () => {};"
        "const setTimeout = f => f();"
        "const api = (path, options) => { if (options) { sent.push(options.body.action); return Promise.resolve({id: 'a'}); }"
        "  return Promise.resolve({done: true, ok: true, message: 'ok'}); };"
        + SCRIPT[start : SCRIPT.index("function tick()", start)]
        + ";(async () => {"
        "const one = siteAction({action: 'gone', site_id: 1}); const two = siteAction({action: 'bugged', site_id: 1});"
        "await Promise.all([one, two]);"
        "await siteAction({action: 'claim', site_id: 2});"  # free again afterwards
        "console.log(JSON.stringify(sent));"
        "})();"
    )
    assert _node(code) == ["gone", "claim"]


# 6B-2: the page language and the account's language ----------------------------------------


def test_the_account_language_waits_for_the_page_dictionary():
    show = _function("showApp")
    assert "await i18nReady;" in show
    assert (
        show.index("setMe(await api('/api/me'))")
        < show.index("await i18nReady;")
        < show.index("useLang(me.lang)")
    )
    assert "if (!me) return;" in show[show.index("await i18nReady;") :]


def test_a_second_dictionary_is_not_loaded_while_the_first_is_on_its_way():
    load = _function("loadLang")
    assert "I18N.loading = true;" in load and "finally { I18N.loading = false; }" in load
    assert load.index("I18N.loading = true;") < load.index("await fetch(")
    use = _function("useLang")
    assert "if (I18N.lang === 'en' && !I18N.loading) loadLang(lang)" in use
    assert "loading: false" in SCRIPT[: SCRIPT.index("const I18N_ATTRS")]


# 6B-3: the system names that arrive after the map ------------------------------------------


def test_system_names_that_arrive_late_draw_the_map_again():
    loaded = SCRIPT[SCRIPT.index("fetch('/i18n/systems.json'") :]
    assert "SYSNAMES.re = " in loaded[: loaded.index("map.onSystemNames();")]
    hook = _function("onSystemNames")
    assert "this.build(); this.drawNotes();" in hook
    assert "fillPingSystems()" in hook and "renderChat(chat.data)" in hook


# 6B-4: kinds a newer server sends -------------------------------------------------------------


def test_unknown_answers_and_note_kinds_do_not_stop_the_page():
    answers = _function("answersView")
    assert "m.answers.filter(a => PING_ANSWERS[a.key]).map(" in answers
    assert "PING_ANSWERS[a.key] ? a.names : []" in _function("noticeAnswers")
    # Every note kind goes through mapKind, which falls back to Info.
    assert "const mapKind = kind => MAP_KINDS[kind] || MAP_KINDS.info;" in SCRIPT
    assert not re.search(r"MAP_KINDS\[(n\.kind|worst)\]", SCRIPT)


@needs_node
def test_map_kind_falls_back_to_info():
    start = SCRIPT.index("const MAP_KINDS")
    code = SCRIPT[start : SCRIPT.index("const KRAI_COLOURS", start)] + (
        ";console.log(JSON.stringify([mapKind('hostile')[0], mapKind('newkind')[0], mapKind(undefined)[0]]));"
    )
    assert _node(code) == ["Hostiles", "Info", "Info"]


# 6B-5 and 6B-6: words left in English ---------------------------------------------------------


def test_blocked_addresses_and_accounts_are_translated_in_the_page():
    blocks = _function("renderBlocks")
    assert "'address {0}'.replace" not in blocks and "'account {0}'.replace" not in blocks
    assert "tr(b.key.startsWith('ip:') ? 'address {0}'" in blocks
    assert ".replace('{0}', () => who)" in blocks  # a "$" in the name stays as written
    assert "el('td', {text: what, translate: 'no'})" in blocks


def test_pilot_and_owner_tooltips_are_translated_part_by_part():
    assert ".filter(Boolean).map(tr).join(' · ')" in _function("pilotChip")
    assert "tr('Open the forum post')" in _function("ownerCell")


LEFT_OVER = [
    "address 10.0.0.1",
    "account bob",
    "solo",
    "5 · solo",
    "Also: Rifter, Merlin",
    "From its last 100 killmails",
    "From its last 100 killmails · also Rifter, Merlin",
    "From its own last 100 killmails",
    "From its own last 100 killmails · the pack: 18-22",
    "Open the forum post",
    "drag to another pack",
]


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_the_left_over_words_are_translated(lang):
    out = _translate(lang, LEFT_OVER)
    left = [re.sub(r"Rifter|Merlin|bob|zKillboard|KM", "", done) for done in out]
    untranslated = [
        text for text, done in zip(LEFT_OVER, left, strict=True) if re.search(r"[A-Za-z]{2}", done)
    ]
    assert not untranslated, untranslated
    assert "10.0.0.1" in out[0] and "Rifter, Merlin" in out[4] and "18-22" in out[8]


# 6B-7: item search answers out of order --------------------------------------------------------


def test_an_older_item_search_answer_does_not_replace_a_newer_one():
    start = SCRIPT.index("$('#itemSearch').addEventListener('input'")
    search = SCRIPT[start : SCRIPT.index("\n  });", start)]
    assert "const asked = ++searchGen;" in search
    assert (
        search.index("await api('/api/items")
        < search.index("if (asked !== searchGen) return;")
        < search.index("box.textContent = ''")
    )
    assert "searchGen = 0" in SCRIPT


# Guards: the page's rules against XSS and inline code -------------------------------------------


def test_data_is_never_put_in_as_html():
    # The only HTML parsing is the translation template of i18nMixed, which keeps the old
    # elements and only takes text nodes from the trusted dictionary.
    for source in (SCRIPT, WORKER):
        assert len(re.findall(r"\.innerHTML\s*=", source)) == (1 if source is SCRIPT else 0)
        assert not re.search(
            r"insertAdjacentHTML|outerHTML\s*=|document\.write|\beval\(|new Function", source
        )
    assert "tpl.innerHTML = out;" in _function("i18nMixed")
    assert "n.replaceWith(o);" in _function("i18nMixed")


def test_every_new_tab_link_has_noopener_and_no_inline_code():
    for source in (SCRIPT, HTML):
        for match in re.finditer(r"target[=:]\s*['\"]_blank['\"]", source):
            around = source[max(0, match.start() - 300) : match.end() + 200]
            assert "noopener" in around, around
    # The CSP allows scripts only from the page's own files (and the import map the server
    # writes, by its hash): no inline handlers or scripts.
    assert not re.search(r"\son[a-z]+\s*=", HTML)
    assert re.findall(r"<script[^>]*>", HTML) == ['<script type="module" src="/main.js">']
    assert "javascript:" not in SCRIPT and "javascript:" not in HTML


def test_the_bugged_notice_shows_the_discord_name_as_text():
    # bug.by is a raw Discord display name (site-bugs.json): only ever text, never HTML.
    # It goes into the site status sub line (siteView), which renderSystems sets as text.
    view = _function("siteView")
    line = next(x for x in view.splitlines() if "bug.by" in x)
    assert line.strip().startswith("sub: ") and "innerHTML" not in view
    systems = _function("renderSystems")
    assert "el('div', {class: 'sub', text: view.sub})" in systems and "innerHTML" not in systems
    assert "active.system" in _function("bugZone") and "innerHTML" not in _function("bugZone")


def test_links_made_from_forum_text_are_web_addresses_only():
    md = _function("inlineMd")
    assert r"<(https?:\/\/[^>\s]+)>" in md and r"(https?:\/\/[^\s<>]+)" in md
    assert "rel: 'noopener noreferrer'" in md


# The pilots' table of Statistics (2.18.0) ------------------------------------------------------


@needs_node
def test_pilots_show_their_share_of_all_sites_done():
    system = {"done": 0, "isk_per_site": None, "lp_per_site": None}
    data = {
        "period": "all",
        "systems": {"kino": system, "all": {**system, "done": 40}},
        "daily": [],
        "hours": [],
        # The list is cut at the top pilots: the share is of all 40 sites, not of these 31.
        "pilots": [
            {"pilot": "Kowal", "done": 30, "reported": 1, "per_day": 1},
            {"pilot": "Mira", "done": 1, "reported": 0, "per_day": 0.1},
            {"pilot": "Ranger", "done": 0, "reported": 5, "per_day": 0},
        ],
    }
    code = (
        """
const el = (tag, props = {}, ...kids) => ({tag, text: props.text, kids,
  append(...more) { this.kids.push(...more); }, classList: {toggle() {}}});
const nodes = {}, $ = id => nodes[id] ||= el('div');
const SYSTEMS = ['kino'], NAMES = {kino: 'Kino'}, dateLang = () => 'en', qp = q => q;
const isk = String, duration = () => '–', kpi = () => null, bars = () => null;
const perDay = v => v === undefined ? '–' : v.toFixed(v < 10 ? 1 : 0);
const eveMonth = () => '2026-12';
let intelPeriod = 'all', intelMonth = '';
"""
        + f"const viewApi = async () => ({{data: {json.dumps(data)}}});\n"
        + _function("refreshIntel")
        + """
refreshIntel().then(() => console.log(JSON.stringify(
  nodes['#intelPilots'].kids[0].kids.map(row => row.kids.map(cell => cell.text)))));
"""
    )
    head, *rows = _node(code)
    assert "Fastest" not in head
    share = head.index("% of sites")
    assert [row[share] for row in rows] == ["75%", "2.5%", "–"]
