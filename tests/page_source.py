"""The panel page's own scripts and styles, read as the tests need them (1.28.0).

Since 1.28.0 the page is split into files: shared code in core/, one folder per tab in
tabs/, and main.js last. index.html loads them in a fixed order; the helpers here read
them in that order, so a check on "the page's script" sees all of it.
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static"


def html() -> str:
    return (STATIC / "index.html").read_text(encoding="utf-8")


def script_names() -> list[str]:
    """The page's scripts in the order index.html loads them."""
    return re.findall(r'<script src="/([^"]+)"', html())


def style_names() -> list[str]:
    return re.findall(r'<link rel="stylesheet" href="/([^"]+)"', html())


def page_script() -> str:
    return "\n".join((STATIC / name).read_text(encoding="utf-8") for name in script_names())


def page_styles() -> str:
    return "\n".join((STATIC / name).read_text(encoding="utf-8") for name in style_names())
