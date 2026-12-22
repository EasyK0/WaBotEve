"""Fixes of 2.12.1: what the 2.12.0 changes broke or left open."""

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from page_source import STATIC
from test_panel_account_fixes import HEADERS, login, start
from test_panel_polling import _node, needs_node

from wabot import panel_map
from wabot.repository import Repository


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def _part(source: str, begin: str, end: str) -> str:
    at = source.index(begin)
    return source[at : source.index(end, at)]


# Map: the note being typed ------------------------------------------------------


@needs_node
def test_a_typed_note_stays_in_its_system_and_never_moves_to_another():
    render = _part(read("tabs/map/map.js"), "  renderSide() {", "\n  drawSide() {")
    out = _node(
        "let field = null;"
        "const document = {activeElement: null, getElementById: () => field};"
        "const box = {querySelectorAll: () => field ? [field] : [], contains: () => true};"
        "const $ = () => box;"
        "class M { constructor() { this.sel = null; }"
        "  drawSide() { field = this.sel ? {id: 'mapNoteText', type: 'text', value: ''} : null; }"
        + render
        + "}"
        "const m = new M(), out = [];"
        "m.sel = 'Kino'; m.renderSide(); field.value = 'camp'; m.renderSide(); out.push(field.value);"
        "m.sel = 'Ala'; m.renderSide(); out.push(field.value);"
        "console.log(JSON.stringify(out));"
    )
    assert out == ["camp", ""]


def test_a_sent_note_leaves_the_field_drawn_while_it_was_being_sent():
    submit = _part(read("tabs/map/map.js"), "form.onsubmit = async e => {", "add.disabled = false;")
    assert "if (this.sel === s.name && $('#mapNoteText')) $('#mapNoteText').value = '';" in submit


# Killboard ----------------------------------------------------------------------


def test_a_redrawn_kill_row_takes_the_focus_without_scrolling():
    assert "?.focus({preventScroll: true})" in read("tabs/kills/kills.js")


# Map chat: a quiet ping again -----------------------------------------------------


async def _pings(tmp_path, monkeypatch, steps):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        for step, expected in steps:
            if step == "delete":
                data = await (await client.get("/api/map-chat", headers=HEADERS)).json()
                last = data["messages"][-1]["id"]
                answer = await client.delete(f"/api/map-chat/{last}", headers=HEADERS)
            else:
                body = {"ping": {"kind": step, "system": "Ala"}}
                answer = await client.post("/api/map-chat", json=body, headers=HEADERS)
            assert answer.status == expected, (step, await answer.text())
    finally:
        await client.close()


async def test_a_removed_quiet_ping_can_be_sent_again(tmp_path, monkeypatch):
    await _pings(tmp_path, monkeypatch, [("scout", 200), ("delete", 200), ("scout", 200)])


async def test_clear_again_after_new_hostiles_is_not_refused(tmp_path, monkeypatch):
    steps = [("clear", 200), ("clear", 429), ("hostiles", 200), ("clear", 200)]
    assert "clear" not in panel_map.LOUD_PINGS
    await _pings(tmp_path, monkeypatch, steps)


# One refresh at a time, per tab ---------------------------------------------------


def _refresh(steps: str):
    code = _part(read("core/refresh.js"), "const running", "async function refreshOnce")
    return _node(
        "let tab = 'intel', me = {}, asked = [], chats = 0, free = {};"
        "const document = {hidden: false}, tabLoaded = {};"
        "const chat = {refresh: async () => { chats++; }};"
        "const refreshOnce = which => { asked.push(which); return new Promise(done => { free[which] = done; }); };"
        + code
        + "const wait = () => new Promise(r => setTimeout(r, 0));"
        "(async () => {" + steps + "})();"
    )


@needs_node
def test_a_slow_tab_does_not_hold_the_next_tab_or_the_chat():
    out = _refresh(
        "refreshTab(true); refreshTab(true);"  # intel hangs: the timer does not pile up
        "tab = 'live'; refreshTab(); await wait();"
        "console.log(JSON.stringify([asked, chats]));"
    )
    assert out == [["intel", "live"], 3]


@needs_node
def test_a_refresh_asked_for_by_hand_runs_after_the_one_under_way():
    out = _refresh(
        "refreshTab(true); refreshTab(); refreshTab(); free.intel(); await wait();"
        "free.intel(); await wait(); console.log(JSON.stringify(asked));"
    )
    assert out == ["intel", "intel"]


@needs_node
def test_a_get_that_never_answers_ends_as_no_connection():
    code = _part(read("core/dom.js"), "const GET_TIMEOUT_MS", "// An answer asked for before")
    out = _node(
        "const previewRole = null, showLogin = () => {};"
        "const seen = []; AbortSignal.timeout = ms => { seen.push(ms); return 'signal'; };"
        "const late = () => Object.assign(new Error('signal timed out'), {name: 'TimeoutError'});"
        "let fetch = async (path, init) => { seen.push(init.signal || null); throw late(); };"
        + code
        + "(async () => {"
        "for (const o of [{}, {method: 'POST'}]) await api('/x', o).catch(e => seen.push(e.message));"
        "fetch = async () => ({ok: true, status: 200, json: async () => { throw late(); }});"
        "await api('/x').catch(e => seen.push(e.message));"
        "console.log(JSON.stringify(seen)); })();"
    )
    assert out == [30000, "signal", "No connection.", None, "No connection.", 30000, "No connection."]


# Watchlist and 7.62 list ----------------------------------------------------------


@needs_node
def test_a_card_removed_during_a_save_does_not_come_back():
    code = _part(read("tabs/watchlist/watchlist.js"), "let watch = null", "function spark(")
    card = _part(read("tabs/watchlist/watchlist.js"), "function card(item) {", "function fetchCard")
    render = _part(
        read("tabs/watchlist/watchlist.js"), "function renderWatch() {", "function card("
    )
    out = _node(
        "const node = () => { const n = {kids: [], cls: [], append(...k) { n.kids.push(...k); },"
        " querySelector: () => null, set textContent(_) { n.kids = []; } };"
        " n.classList = {add: c => n.cls.push(c)}; return n; };"
        "const root = node(), $ = () => root, el = () => node(), notice = () => {}, fetchCard = () => {};"
        "const wait = () => new Promise(r => setTimeout(r, 0));"
        "let server = [1, 2, 3], gates = [];"
        "const list = () => ({window: 7, windows: [], items: server.map(i => ({type_id: i, name: '' + i}))});"
        "const api = async (path, o) => { if (o) { server = o.body.items; const answer = list();"
        " await new Promise(r => gates.push(r)); return answer; } return list(); };"
        + code
        + render
        + card
        + "(async () => { await loadWatch();"
        "const [one, two] = root.kids.map(k => k.kids[0]);"
        "one.onclick(); await wait(); two.onclick();"  # the second while the first is saved
        "gates.shift()(); await wait(); await wait(); gates.shift()(); await wait(); await wait();"
        "console.log(JSON.stringify([server, root.kids.map(k => k.cls.includes('gone'))]));"
        "})();"
    )
    assert out == [[3], [True, True, False]]


def test_a_summary_post_does_not_show_the_word_null():
    js = read("tabs/list762/list762.js")
    assert "empty ? null : banner" not in js
    assert "...(empty ? [] : [banner]), packTables, forum);" in js


# Statistics: a duplicate the admin had already corrected ----------------------------

MIGRATIONS = Path(__file__).parents[1] / "src/wabot/migrations"


@pytest.mark.parametrize(
    "at_version, corrections, total",
    [
        (6, [], 1),  # nobody corrected it: the copy goes
        (6, [(2, 1)], 1),  # corrected by hand before the update
        (6, [(2, 0)], 0),
        (6, [(2, 5)], 5),  # any count set by hand is the truth
        (7, [(2, 1)], 1),  # 2.12.0 already ran and took one too many
        (7, [(2, 1), (0, 1)], 1),  # ...and an admin put it right again
    ],
)
def test_removing_a_duplicate_keeps_the_count_an_admin_set(
    tmp_path, at_version, corrections, total
):
    path = tmp_path / "bot.sqlite3"
    with sqlite3.connect(path) as db:
        for migration in sorted(MIGRATIONS.glob("00[1-6]_*.sql")):
            db.executescript(migration.read_text(encoding="utf-8"))
        for number, payout in enumerate((7200, 7230, 90000)):  # the third is newer
            db.execute(
                "INSERT INTO timers (interaction_id, guild_id, channel_id, author_id, author_name,"
                " system, payout_at, due_at, created_at, next_attempt_at, status)"
                " VALUES (?, 'g', 'c', 'a', 'A', 'niarja', ?, ?, ?, 0, 'sent')",
                (str(number), payout, payout + 1380, payout),
            )

        def correct(before, after, at):
            db.execute(
                "INSERT INTO statistics_adjustments (guild_id, author_id, author_name, system,"
                " before_count, after_count, delta, created_at)"
                " VALUES ('g', 'a', 'A', 'niarja', ?, ?, ?, ?)",
                (before, after, after - before, at),
            )

        if corrections:
            correct(*corrections[0], 8000)
        if at_version == 7:
            db.executescript((MIGRATIONS / "007_duplicate_payouts.sql").read_text("utf-8"))
        for before, after in corrections[1:]:
            correct(before, after, 8100)
        db.execute(f"PRAGMA user_version = {at_version}")

    async def count():
        for _ in range(2):  # a second start changes nothing
            repo = Repository(path, upgrade_copy=False)
            await repo.initialize()
            try:
                stats = await repo.stats("g")
            finally:
                await repo.close()
        return stats["niarja"]

    assert asyncio.run(count()) == total + 1


def test_json_texts_are_known():
    for lang in ("zh", "ru"):
        assert "No connection." in json.loads(read(f"i18n/{lang}.json"))
