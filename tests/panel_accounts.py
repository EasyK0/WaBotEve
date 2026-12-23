"""Panel accounts in tests (2.0.0: they are read from panel-auth.json into panel.sqlite3)."""

from functools import lru_cache
from pathlib import Path

from wabot import panel_core
from wabot.panel_core import load_users, save_users
from wabot.panel_store import STORE_NAME, PanelStore

# The one role per account of 2.15.0 and older in today's roles (docs/adr/0010). Most tests
# are about somebody who had one of these.
MEMBER = ("mapintel", "live", "stats")
OLD = {
    "user": (),
    "user+": ("mapintel",),
    "trusted": MEMBER,
    "trusted+": (*MEMBER, "runner"),
    "editor": (*MEMBER, "runner", "editor762", "moderator"),
}


def roles_of(name: str) -> dict:
    return dict.fromkeys(OLD[name], 1.0)


def set_user(store: PanelStore, name: str, password: str, **options) -> None:
    """panel_core.set_user, but a new account that is no admin gets the MEMBER roles."""
    new = name not in load_users(store)
    panel_core.set_user(store, name, password, **options)
    users = load_users(store)
    if new and not users[name].get("admin"):
        users[name]["roles"] = roles_of("trusted")
        save_users(store, users)


@lru_cache(maxsize=4)
def store_at(auth: Path) -> PanelStore:
    """The database a Panel(auth_path=auth) without a store_path uses: panel.sqlite3 next
    to `auth`. A connection of its own, like the command line's."""
    return PanelStore(auth.parent / STORE_NAME)
