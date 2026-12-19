"""Every time on the page is EVE time (UTC) with month names in the page language, never the
browser's zone or language (a Polish browser showed "18 gru" and local hours on the English page)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
DOM = (STATIC / "core" / "dom.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _frontend() -> dict[str, str]:
    return {
        str(p.relative_to(STATIC)): p.read_text(encoding="utf-8")
        for p in STATIC.rglob("*.js")
        if "ops" not in p.relative_to(STATIC).parts and p.name != "sw.js"
    }


def test_no_date_or_time_follows_the_browser():
    for name, text in _frontend().items():
        assert "toLocaleTimeString(" not in text, name
        assert not re.search(r"toLocale(Date)?String\(\)", text), name
        assert "getHours()" not in text and "getMinutes()" not in text, name
        for call in re.findall(r"toLocale(?:Date)?String\(([^)]*)\)", text):
            if call.startswith("'en-US'") or call == "":  # numbers with thousands separators
                continue
            assert call.startswith("dateLang("), (name, call)
    # Every date in a page language goes through UTC.
    for name, text in _frontend().items():
        for line in text.splitlines():
            if "toLocaleDateString(dateLang()" in line:
                assert "timeZone: 'UTC'" in line, (name, line)


@needs_node
@pytest.mark.parametrize(
    ("lang", "month"),
    [("en", "Dec"), ("ru", "дек"), ("zh", "12月")],
)
def test_times_are_eve_time_in_the_page_language(lang, month):
    helpers = DOM[DOM.index("const pad") : DOM.index("function countdown")]
    code = (
        f"const I18N = {{lang: '{lang}'}}; const NOW = Date.UTC(2026, 11, 19, 22, 30) / 1000;"
        "const now = () => NOW;" + helpers + ";"
        "const t = Date.UTC(2026, 11, 18, 20, 7) / 1000, today = Date.UTC(2026, 11, 19, 1, 5) / 1000;"
        "console.log(JSON.stringify([hm(t), when(t), when(today), stamp(t), dateOnly(t)]));"
    )
    done = subprocess.run(
        [NODE],
        input=code,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, "TZ": "Europe/Warsaw", "LANG": "pl_PL.UTF-8"},
    )
    assert done.returncode == 0, done.stderr
    hm, when_other, when_today, stamp, date_only = json.loads(done.stdout.strip().splitlines()[-1])
    assert hm == "20:07"  # not 21:07, the browser's (Warsaw) time
    assert when_today == "01:05"  # the same EVE day: time only
    assert month in when_other and when_other.endswith("20:07") and "gru" not in when_other
    assert "2026" in stamp and stamp.endswith("20:07") and month in stamp
    assert "2026" in date_only and month in date_only


def test_bot_running_since_is_asked_in_utc():
    source = (STATIC.parents[0] / "panel_routes_bot.py").read_text(encoding="utf-8")
    assert '"--timestamp=utc"' in source
