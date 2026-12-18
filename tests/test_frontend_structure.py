"""Structure checks for the panel page's own code (panel_static, not the Ops build).

A second top-level function with the same name silently replaces the first in a classic
script (the second spark() did, 1.21.0), and an #id the script asks for but the page never
has fails only when that code runs.
"""

import re
from collections import Counter
from pathlib import Path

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
