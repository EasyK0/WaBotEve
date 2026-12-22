"""Who sees which player on the map, and what the Activity window says about them.

The only place these rules are written: the routes hand over the accounts and characters
and send back exactly what comes out. A viewer who is not an admin or FC gets the rows of
`_normal` only, so anything they may not know is never in the answer, not even as a count.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

from wabot import panel_map
from wabot.panel_core import DEFAULT_ROLE, shown_name

STATUSES = ("online", "idle", "dnd", "invisible")
POCHVEN = {sid for sid, *_ in panel_map.SYSTEMS}
DAY = 86400
# Reasons to check (the group's decisions, 2026-12-22).
WATCH_DAYS = 3  # opened the map on this many days...
QUIET_SECONDS = 7 * DAY  # ...without playing for this long; also "no login"
SAME_SYSTEM_SECONDS = 7 * DAY  # never left the system since connecting...
SAME_SYSTEM_ONLINE = 2 * 3600  # ...although in game this long
YOUNG_SECONDS = 90 * DAY
FRESH_SECONDS = 10 * 60  # older answers say nothing about what someone does now


def status_of(entry: dict) -> str:
    found = entry.get("status")
    return found if found in STATUSES else "online"


def sees_everyone(entry: dict) -> bool:
    return bool(entry.get("admin") or entry.get("fc"))


def approved(entry: dict) -> bool:
    """An admin needs nobody's approval."""
    return bool(entry.get("admin") or entry.get("map_approved"))


def pick(characters: list, kept: int | None):
    """The one character other players see: the same as before while it is in game, else
    another one in game, first in Pochven, then the last to log in. None: nobody in game."""
    playing = [c for c in characters if c.online]
    for c in playing:
        if c.character_id == kept:
            return c
    return max(playing, key=lambda c: (c.system_id in POCHVEN, c.last_login or 0), default=None)


def _row(c, status: str, names: dict) -> dict:
    return {
        "id": c.character_id,
        "character": c.name,
        "status": status,
        "system": names.get(c.system_id) or "",
        "pochven": c.system_id in POCHVEN,
        "ship": names.get(c.ship_type_id) or "",
        "at": int(c.place_at or c.fetched_at or 0),
    }


def _state(c, entry: dict, silent: set) -> str:
    if c.online is None or c.needs_login or c.character_id in silent:
        return "nodata"
    return status_of(entry) if c.online else "offline"


def view(viewer: str, full: bool, accounts: dict, esi, names: dict) -> dict:
    """The answer of /api/players for one viewer."""
    sharing: dict[str, list] = {}
    for c in esi.characters.values():
        if c.account in accounts and "map" in c.features.split():
            sharing.setdefault(c.account, []).append(c)
    mine = sharing.get(viewer, [])
    own = accounts.get(viewer) or {}
    if not mine:
        you = "none"
    elif all(c.needs_login for c in mine):
        you = "login"
    else:
        you = "ok" if approved(own) else "waiting"
    if full:
        rows, shown = _full(sharing, accounts, esi, names, viewer), esi.characters.values()
    elif you in ("none", "login"):
        rows, shown = [], []
    else:
        rows = _normal(viewer, sharing if you == "ok" else {}, mine, accounts, esi, names)
        # Only from what this viewer sees: the time must not tell of anybody else.
        shown = mine + [esi.characters[r["id"]] for r in rows]
    answer = {
        "you": you,
        "full": full,
        "outage": esi.outage(shown),
        "players": sorted(rows, key=lambda r: (r["character"].casefold(), r["id"])),
    }
    text = json.dumps(answer, sort_keys=True)
    answer["version"] = hashlib.sha256(text.encode()).hexdigest()[:16]
    return answer


def _normal(viewer: str, sharing: dict, mine: list, accounts: dict, esi, names: dict) -> list:
    """The viewer's own character, and one of each approved player who is in game and not
    Invisible. An offline and an Invisible player are left out by the same line."""
    silent = esi.silent()
    good = [c for c in mine if not c.needs_login]
    heard = [c for c in good if c.character_id not in silent]
    own = pick(heard, esi.shown.get(viewer)) or max(heard or good, key=lambda c: c.last_login or 0)
    rows = [{**_row(own, _state(own, accounts[viewer], silent), names), "you": True}]
    for account, characters in sharing.items():
        entry = accounts[account]
        if account == viewer or not approved(entry):
            continue
        heard = [c for c in characters if not c.needs_login and c.character_id not in silent]
        c = pick(heard, esi.shown.get(account))
        if c is None or status_of(entry) == "invisible":
            continue
        esi.shown[account] = c.character_id
        rows.append(_row(c, status_of(entry), names))
    return rows


def _full(sharing: dict, accounts: dict, esi, names: dict, viewer: str) -> list:
    silent = esi.silent()
    return [
        {
            **_row(c, _state(c, accounts[account], silent), names),
            "player": shown_name(accounts, account),
            "approved": approved(accounts[account]),
            **({"you": True} if account == viewer else {}),
        }
        for account, characters in sharing.items()
        for c in characters
    ]


# Activity ------------------------------------------------------------------------------


def _reasons(entry: dict, characters: list, days: list, groups: dict, now: float, known: bool):
    """[{"key", ...values}]: hints for the admin, each with what it is based on."""
    out = []
    if known:
        last = max((c.last_login or 0 for c in characters), default=0)
        week = [d for d in days if d["ago"] < 7]
        looked = sum(1 for d in week if d["opens"])
        away = now - last >= QUIET_SECONDS and not any(c.online for c in characters)
        if looked >= WATCH_DAYS and away and not any(d["online"] for d in week):
            out.append({"key": "watching", "n": looked})
        if away:
            out.append({"key": "no_login", "n": int((now - last) // DAY) if last else 0})
    for c in characters:
        # Up to the last answer: nobody knows where the character has been since then.
        watched = (c.fetched_at or c.connected_at) - c.connected_at
        if (
            c.system_since == c.connected_at
            and watched >= SAME_SYSTEM_SECONDS
            and c.system_online >= SAME_SYSTEM_ONLINE
        ):
            out.append(
                {
                    "key": "same_system",
                    "id": c.system_id,
                    "who": c.name,
                    "n": int(watched // DAY),
                    "h": int(c.system_online // 3600),
                }
            )
        if c.birthday and now - c.birthday < YOUNG_SECONDS:
            out.append({"key": "young", "who": c.name, "n": int((now - c.birthday) // DAY)})
        since = entry.get("map_approved")
        if since and c.connected_at > since:
            out.append({"key": "changed", "who": c.name})
        if groups and c.public_at and not {c.corporation_id, c.alliance_id} & groups.keys():
            out.append({"key": "foreign", "who": c.name})
    return out


def activity(accounts: dict, esi, names: dict, now: float) -> dict:
    days, groups = esi.days(), esi.groups()
    today = int(now // DAY)
    outage = esi.outage(esi.characters.values())
    owned: dict[str, list] = {}
    for c in esi.characters.values():
        if c.account in accounts:
            owned.setdefault(c.account, []).append(c)
    rows = []
    for account, characters in owned.items():
        entry = accounts[account]
        broken = [c for c in characters if c.needs_login]
        # A login EVE refused or an outage is "no data", never "does not play".
        known = not broken and all(now - (c.fetched_at or 0) < FRESH_SECONDS for c in characters)
        kept = [
            {"ago": today - _day_number(day), "online": online, "opens": opens, "at": at}
            for day, online, opens, at in days.get(account, [])
        ]
        c = pick(characters, esi.shown.get(account)) or max(
            characters, key=lambda c: c.last_login or 0
        )
        reasons = _reasons(entry, characters, kept, groups, now, known)
        for reason in reasons:
            if "id" in reason:
                reason["system"] = names.get(reason.pop("id")) or "?"
        rows.append(
            {
                "account": account,
                "player": shown_name(accounts, account),
                "role": "admin" if entry.get("admin") else entry.get("role") or DEFAULT_ROLE,
                "approved": approved(entry),
                "character": c.name,
                "others": sorted(o.name for o in characters if o is not c),
                "corporation": names.get(c.corporation_id) or "",
                "alliance": names.get(c.alliance_id) or "",
                "born": c.birthday,
                "connected": min(o.connected_at for o in characters),
                "playing": any(o.online for o in characters) if known else None,
                "known": known,
                "needs_login": bool(broken),
                "data_at": min((o.fetched_at or 0 for o in characters), default=0) or None,
                "last_login": max((o.last_login or 0 for o in characters), default=0) or None,
                "online7": round(sum(d["online"] for d in kept if d["ago"] < 7)),
                "online30": round(sum(d["online"] for d in kept)),
                "system": names.get(c.system_id) or "",
                "ship": names.get(c.ship_type_id) or "",
                "place_at": c.place_at,
                "opens": sum(d["opens"] for d in kept),
                "opened": max((d["at"] or 0 for d in kept), default=0) or None,
                "reasons": reasons,
            }
        )
    recent = [r for r in rows if r["online7"] or now - (r["last_login"] or 0) < QUIET_SECONDS]
    return {
        "now": now,
        "outage": outage,
        "counts": {
            "connected": len(rows),
            "playing": sum(1 for r in rows if r["playing"]),
            "active": len(recent),
            "quiet": sum(1 for r in rows if r["known"] and r not in recent),
            "waiting": sum(1 for r in rows if not r["approved"]),
        },
        "rows": sorted(rows, key=lambda r: (-len(r["reasons"]), r["character"].casefold())),
    }


def _day_number(day: str) -> int:
    return (date.fromisoformat(day) - date(1970, 1, 1)).days
