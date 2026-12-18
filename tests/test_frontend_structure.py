"""Structure checks for the panel page's own code (panel_static, not the Ops build).

A second top-level function with the same name silently replaces the first in a classic
script (the second spark() did, 1.21.0), and an #id the script asks for but the page never
has fails only when that code runs.
"""

import re
from collections import Counter
from itertools import pairwise
from pathlib import Path

from page_source import imports, script_names

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"
TOP_LEVEL = re.compile(
    r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)|^(?:export\s+)?(?:let|const|var|class)\s+([A-Za-z_$][\w$]*)",
    re.M,
)


def page_scripts() -> list[Path]:
    """Every script of the page itself: no service worker, no Ops dashboard build."""
    return sorted(
        path
        for path in STATIC.rglob("*.js")
        if path.name != "sw.js" and "ops" not in path.relative_to(STATIC).parts
    )


def top_level_names(text: str) -> list[str]:
    return [a or b for a, b in TOP_LEVEL.findall(text)]


def test_no_top_level_name_is_defined_twice():
    names = Counter()
    for path in page_scripts():
        names.update(top_level_names(path.read_text(encoding="utf-8")))
    assert [name for name, count in names.items() if count > 1] == []


def test_every_id_the_script_asks_for_exists():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    scripts = "\n".join(path.read_text(encoding="utf-8") for path in page_scripts())
    wanted = set(re.findall(r"""\$\(\s*'#([\w-]+)'\s*\)""", scripts))
    wanted |= set(re.findall(r"""getElementById\(\s*'([\w-]+)'\s*\)""", scripts))
    known = set(re.findall(r'\bid="([\w-]+)"', html))
    known |= set(re.findall(r"""\bid:\s*'([\w-]+)'""", scripts))  # made by el(...)
    known |= set(re.findall(r"""\.id\s*=\s*'([\w-]+)'""", scripts))
    assert sorted(wanted - known) == []


def test_every_script_is_a_module_the_page_runs():
    # index.html loads main.js only (ADR 0004): a file no module imports would never run.
    names = script_names()
    assert sorted(names) == sorted(path.relative_to(STATIC).as_posix() for path in page_scripts())
    assert len(names) == len(set(names)) and names[-1] == "main.js"


def test_the_modules_run_in_the_order_of_the_load_chain():
    # The files still do work when they load (wire buttons, read settings), in the order they
    # had as classic scripts: each module first imports the one that runs before it.
    names = script_names()
    assert names[0] == "core/i18n.js"
    for before, name in pairwise(names):
        assert imports(name)[0] == before, name
        first = re.search(r"^import\b.*", (STATIC / name).read_text(encoding="utf-8"), re.M)
        # The first import is one of nothing but the order.
        assert first[0].startswith(f"import '/{before}';"), name
