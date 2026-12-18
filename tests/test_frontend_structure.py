"""Structure checks for the panel page's own code (panel_static, not the Ops build).

A second top-level function with the same name silently replaces the first in a classic
script (the second spark() did, 1.21.0), and an #id the script asks for but the page never
has fails only when that code runs.
"""

import re
from collections import Counter
from itertools import accumulate, pairwise
from pathlib import Path

from page_source import imports, script_names, style_names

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


def test_every_style_file_is_linked_and_in_a_cascade_layer():
    # ADR 0005: the layer order is declared once, in the first file the page loads. A rule
    # outside any layer would win over all of them; !important is kept for hiding only.
    names = style_names()
    files = [p.relative_to(STATIC).as_posix() for p in STATIC.rglob("*.css")]
    assert sorted(names) == sorted(f for f in files if not f.startswith("ops/"))
    assert names[0] == "core/tokens.css"
    order = "@layer base, layout, components, tabs;"
    important = []
    for name in names:
        text = (STATIC / name).read_text(encoding="utf-8")
        important += [line.strip() for line in text.splitlines() if "!important" in line]
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S).strip()
        if name == names[0]:
            text = text.removeprefix(order).strip()
        assert order not in text, name
        # The whole file is one layer block: its brace closes at the end of the file.
        assert re.match(r"@layer (base|layout|components|tabs) \{", text), name
        depth = list(accumulate(1 if c == "{" else -1 for c in text if c in "{}"))
        assert depth[-1] == 0 and 0 not in depth[:-1], name
    assert sorted(important) == [*["display: none !important;"] * 3, "height: auto !important;"]
