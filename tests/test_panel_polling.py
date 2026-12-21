"""What an open page asks the server for, and how often (load test 2026-12-18): the site
board and both chats every 5 s, the tables beside the board only when they may have
changed, and a page in the background only the chats."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
LIVE = (STATIC / "tabs" / "live" / "live.js").read_text(encoding="utf-8")
REFRESH = (STATIC / "core" / "refresh.js").read_text(encoding="utf-8")
LOGIN = (STATIC / "core" / "login.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def test_the_page_polls_every_5_s_and_the_status_every_10_s_on_screen():
    assert "setInterval(() => refreshTab(true), 5000)" in LOGIN
    assert "setInterval(() => { if (!document.hidden) refreshStatus(); }, 10000)" in LOGIN


def test_a_page_in_the_background_asks_only_for_the_chats():
    stop = "if (document.hidden && tabLoaded[which] !== undefined) return;"
    hidden = REFRESH[REFRESH.index("async function refreshTab") : REFRESH.index(stop)]
    assert "chat.refresh()" in hidden
    assert "viewApi" not in hidden and "refreshLive" not in hidden


def _run_live(steps: str):
    """Runs refreshLive with the server answers stubbed; prints what it asked for."""
    code = LIVE[LIVE.index("const SIDE_SECONDS") : LIVE.index("// Kino, Niarja")]
    stubs = (
        "let clock = 0, guild = '', today = 1, asked = [];"
        "Date.now = () => clock;"
        "const SYSTEMS = ['kino', 'niarja', 'archee'];"
        "const me = {username: 'kowal'}, previewRole = null;"
        "const q = () => guild, qp = x => guild + '?' + x;"
        "const canSee = () => true, setClockSkew = () => {}, setLive = () => {},"
        "  renderSystems = () => {}, $ = () => null;"
        "const answer = path => { asked.push(path.split('?')[0] + (path.includes('period=') ? '?' + path.split('period=')[1] : ''));"
        "  const systems = {kino: {today, last: {payout_at: 100 + today}}, niarja: {today: 0, last: null}, archee: {today: 0, last: null}};"
        "  return Promise.resolve({data: path.startsWith('/api/overview') ? {now: 0, systems} : []}); };"
        "const viewApi = answer;"
        "const tabs = {ranking: {renderRanking: () => {}, refreshHistory: () => answer('/api/history')},"
        "  kills: {refreshKills: () => answer('/api/kills')}};"
        "const count = () => { const c = {}; for (const p of asked) c[p] = (c[p] || 0) + 1; asked = []; return c; };"
        "const run = async seconds => { for (let t = 0; t < seconds; t += 5) { await refreshLive(); clock += 5000; } };"
    )
    return _node(stubs + code + ";(async () => { const out = [];" + steps + "})();")


def _node(code: str):
    done = subprocess.run(
        [NODE], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@needs_node
def test_the_live_tab_asks_for_the_side_tables_once_a_minute_and_the_kills_every_30_s():
    two_minutes = _run_live("await run(120); console.log(JSON.stringify(count()));")
    assert two_minutes == {
        "/api/overview": 24,  # the site board: every 5 s, as before
        "/api/ranking?week": 2,
        "/api/ranking?day": 2,
        "/api/history": 2,
        "/api/kills": 4,
    }


@needs_node
def test_a_finished_site_or_another_view_brings_the_side_tables_at_once():
    steps = (
        "await run(15); count();"
        # The overview shows one more finished site: ranking and history at once, and once
        # more 10 s later (the server shares those answers for 5 s).
        "today = 2; await run(5); out.push(count());"
        "await run(10); out.push(count());"
        "await run(30); out.push(count());"
        # Another server: everything at once.
        "guild = '?guild=2'; await run(5); out.push(count());"
        "console.log(JSON.stringify(out));"
    )
    side = {"/api/ranking?week": 1, "/api/ranking?day": 1, "/api/history": 1}
    assert _run_live(steps) == [
        {"/api/overview": 1, **side},
        {"/api/overview": 2, **side},
        {"/api/overview": 6, "/api/kills": 1},
        {"/api/overview": 1, **side, "/api/kills": 1},
    ]
