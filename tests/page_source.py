"""The panel page's own scripts and styles, read as the tests need them (1.28.0).

Since 1.28.0 the page is split into files: shared code in core/, one folder per tab in
tabs/, and main.js last. Since the ES modules (ADR 0004) index.html loads main.js only and
the browser loads the others in the order their imports give; the helpers here read them in
that order, so a check on "the page's script" sees all of it. What each module does at
start-up, main.js calls in its own order (ADR 0007). The tabs' own modules main.js loads
afterwards with import(), each on its own (core/tabs.js).
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"


def html() -> str:
    return (STATIC / "index.html").read_text(encoding="utf-8")


IMPORT = re.compile(r"^import\b[^;]*?'/([^']+)'", re.M)
TAB_MODULE = re.compile(r"^  (\w+): '/(tabs/[^']+\.js)',$", re.M)


def imports(name: str) -> list[str]:
    """What one module imports, as addresses without the leading "/", in its order."""
    return IMPORT.findall((STATIC / name).read_text(encoding="utf-8"))


def tab_modules() -> dict[str, str]:
    """The modules main.js loads with import() (core/tabs.js): name in `tabs` -> address."""
    return dict(TAB_MODULE.findall((STATIC / "core" / "tabs.js").read_text(encoding="utf-8")))


def script_names() -> list[str]:
    """The page's modules in the order the browser loads them: a module loads after the ones
    it imports, taken depth first in the order of its imports (one already started is skipped);
    then the tabs' own modules that main.js loads with import()."""
    order: list[str] = []
    started: set[str] = set()

    def visit(name: str) -> None:
        if name in started:
            return
        started.add(name)
        for wanted in imports(name):
            visit(wanted)
        order.append(name)

    for name in re.findall(r'<script type="module" src="/([^"]+)"', html()):
        visit(name)
    for name in tab_modules().values():
        visit(name)
    return order


def style_names() -> list[str]:
    return re.findall(r'<link rel="stylesheet" href="/([^"]+)"', html())


def page_script() -> str:
    return "\n".join((STATIC / name).read_text(encoding="utf-8") for name in script_names())


def page_styles() -> str:
    return "\n".join((STATIC / name).read_text(encoding="utf-8") for name in style_names())


def function_source(script: str, name: str) -> str:
    """One function of the page script: a top-level function (it ends at the first "}" in
    column 0) or a method of a class (it ends at the first "}" in its own indentation)."""
    match = re.search(rf"^(?:async )?function {name}\(.*?^\}}$", script, re.S | re.M)
    match = match or re.search(rf"^  (?:async )?{name}\([^\n]*\{{\n.*?^  \}}$", script, re.S | re.M)
    assert match, name
    return match.group(0)


HTML = html()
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


def _translate(lang: str, texts: list[str]) -> list[str]:
    i18n = SCRIPT[SCRIPT.index("const LANGS") : SCRIPT.index("function i18nSkip")]
    i18n = re.sub(r"const I18N_BUILD[^\n]*", "", i18n)
    words = (STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8")
    code = (
        i18n
        + f";compileI18n({words});I18N.lang = '{lang}';console.log(JSON.stringify({json.dumps(texts)}.map(tr)));"
    )
    return _node(code)
