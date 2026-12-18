"""Panel accounts in tests (2.0.0: they are read from panel-auth.json into panel.sqlite3)."""

from functools import lru_cache
from pathlib import Path

from wabot.panel_store import STORE_NAME, PanelStore


@lru_cache(maxsize=4)
def store_at(auth: Path) -> PanelStore:
    """The database a Panel(auth_path=auth) without a store_path uses: panel.sqlite3 next
    to `auth`. A connection of its own, like the command line's."""
    return PanelStore(auth.parent / STORE_NAME)
