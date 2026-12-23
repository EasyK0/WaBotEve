"""The one role per account of 2.15.0 and older, turned into roles that add up (2.16.0).

Runs once, when the panel first opens its database (Panel.store). Nobody loses a page: an
account gets the built-in roles that fit into its old role, and what is left over becomes a
role of its own under the old name. docs/adr/0010 has the old roles in words.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from wabot.panel_core import BASE_TABS, BUILT_IN_ROLES, ROLE_CHOICES, load_users, save_users
from wabot.panel_store import PanelStore

ROLES_VERSION = 5
OLD_TABS = ("live", "map", "ranking", "history", "kills", "list762", "intel", "market")
OLD_DEFAULT = "trusted"
OLD_ROLES = {
    "user": ("kills", "list762", "map"),
    "user+": ("kills", "list762", "map", "mapnotes"),
    "trusted": (*OLD_TABS, "mapnotes"),
    "trusted+": (*OLD_TABS, "nolink", "mapnotes"),
    "editor": (*OLD_TABS, "roster", "nolink", "mapnotes", "users"),
}


def old_roles(options: dict) -> dict[str, set]:
    """{old role: what it opened}, as 2.15.0 read it from the panel settings."""
    version = options.get("roles_version")
    version = version if type(version) is int else 1
    saved = options.get("roles")
    found = {name: set(tabs) for name, tabs in OLD_ROLES.items()}
    for name, entry in saved.items() if isinstance(saved, dict) else ():
        if name == OLD_DEFAULT or not isinstance(entry, dict):
            continue
        tabs = set(entry.get("tabs") or [])
        if version < 2:
            tabs |= {"map"} if name == "user" else {"map", "mapnotes"}
        if version < 3 and name == "editor":
            tabs.add("users")
        if version < 4 and name == "editor":
            tabs.add("nolink")
        found[name] = tabs
    for tabs in found.values():
        if set(OLD_TABS) <= tabs:
            tabs.add("bug")  # "Trusted or higher" was: sees every tab
        # These two did nothing without their page.
        if "live" not in tabs:
            tabs.discard("nolink")
        if "map" not in tabs:
            tabs.discard("mapnotes")
    return found


def convert(store: PanelStore, options_path: Path | None, now: float) -> None:
    """Accounts first, then the settings with the version: when it is cut off in between,
    the next start goes on (an account that has "roles" is left alone)."""
    options = store.document("options", options_path) if options_path is not None else None
    options = options if isinstance(options, dict) else {}
    if options.get("roles_version") == ROLES_VERSION:
        return
    own, new = {}, {}  # the leftover roles; old role -> ids of the new ones
    taken = {role["name"].casefold() for role in BUILT_IN_ROLES.values()}
    for name, tabs in old_roles(options).items():
        new[name] = [key for key, role in BUILT_IN_ROLES.items() if set(role["tabs"]) <= tabs]
        left = tabs.difference(BASE_TABS, *(BUILT_IN_ROLES[key]["tabs"] for key in new[name]))
        left = [tab for tab in ROLE_CHOICES if tab in left]
        if left:
            key = "r" + hashlib.sha256(name.encode()).hexdigest()[:8]
            shown = f"{name} (old)" if name.casefold() in taken else name
            own[key] = {"name": shown, "text": "", "tabs": left}
            new[name].append(key)

    users = load_users(store)
    for entry in users.values():
        if "roles" in entry:
            continue
        role = entry.pop("role", None) or (None if entry.get("admin") else OLD_DEFAULT)
        # Someone who still waits for approval had nothing yet: they start without roles.
        known = not entry.get("pending") and isinstance(role, str)
        entry["roles"] = dict.fromkeys(new.get(role, ()) if known else (), now)
        for key, right in (("fleet", "map_approved"), ("fc", "fc")):
            since = entry.pop(right, None)
            if since:
                entry["roles"][key] = float(since)
    save_users(store, users)

    if options_path is None:
        return
    for invite in (options.get("invites") or {}).values():
        if isinstance(invite, dict) and "roles" not in invite:
            invite["roles"] = new.get(invite.pop("role", None) or OLD_DEFAULT, [])
    shared = options.pop("signup_code_role", None) or OLD_DEFAULT
    options["signup_code_roles"] = new.get(shared, []) if options.get("signup_code") else []
    options["roles"] = own
    options["roles_version"] = ROLES_VERSION
    store.save_document("options", options)
