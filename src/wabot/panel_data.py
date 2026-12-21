"""Read-only views of the bot's data for the web panel (1.13.0).

The panel never writes the bot database: it opens it read-only and turns sites,
timers, statistics and the killfeed into plain dictionaries. Market prices live
only in the bot's memory, so the bot writes the last report to `market.json`
next to the panel files (see `market_snapshot`).
"""

from __future__ import annotations

import bisect
import json
import math
import re
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from wabot.market_report import analyze_orders, group_orders, snapshot_state

SYSTEMS = ("kino", "niarja", "archee")
PERIODS = ("day", "week", "month", "all")
RANKING_LIMIT = 50
HISTORY_LIMIT = 30
HISTORY_MAX = 600  # History's Show more adds 30 rows at a time, up to this many
# A cancelled timer was spam or a mistake (migration 005): it is not a site anywhere on the
# panel, the same as in completion_events and /rank.
REAL = "AND status <> 'cancelled'"
RECENT_KILLS = 150
KILL_PARTY = 20
UNKNOWN_PILOT = "unknown pilot"  # a Discord user with no name on record (audit 3)


def connect(path: Path) -> sqlite3.Connection:
    """Read-only connection; the bot keeps writing through WAL meanwhile."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def period_start(period: str, now: float) -> int | None:
    """Start of today, this week (Monday) or this month in EVE time (UTC)."""
    if period not in PERIODS:
        raise ValueError("Unknown period.")
    if period == "all":
        return None
    day = datetime.fromtimestamp(now, UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        day -= timedelta(days=day.weekday())
    elif period == "month":
        day = day.replace(day=1)
    return int(day.timestamp())


def overview(db: sqlite3.Connection, guild_id: str, now: float) -> dict:
    """What the Discord board shows, per system: the site in progress and the respawn."""
    today = period_start("day", now)
    systems = {}
    for system in SYSTEMS:
        # "+": through the status index, to the few open sites, not every site this
        # system ever had (1700 per system in the load test: most of an overview's time).
        site = db.execute(
            "SELECT * FROM board_sites WHERE +guild_id = ? AND +system = ? "
            "AND status IN ('open', 'claimed') ORDER BY id DESC LIMIT 1",
            (guild_id, system),
        ).fetchone()
        timer = db.execute(
            "SELECT author_name, payout_at, due_at FROM timers WHERE guild_id = ? AND system = ? "
            f"{REAL} ORDER BY payout_at DESC, id DESC LIMIT 1",
            (guild_id, system),
        ).fetchone()
        done_today = db.execute(
            f"SELECT COUNT(*) FROM timers WHERE guild_id = ? AND system = ? AND payout_at >= ? {REAL}",
            (guild_id, system, today),
        ).fetchone()[0]
        systems[system] = {
            "site": None
            if site is None
            else {
                "id": site["id"],
                "status": site["status"],
                "claimer_id": site["claimer_id"],
                "finder_id": site["finder_id"],
                "finder": site["finder_name"],
                "found_at": site["found_at"],
                "runner": site["claimer_name"],
                "claimed_at": site["claimed_at"],
            },
            "last": None
            if timer is None
            else {
                "pilot": timer["author_name"],
                "payout_at": timer["payout_at"],
                "respawn_at": timer["due_at"],
            },
            "today": done_today,
        }
    return {"now": int(now), "systems": systems, "site": shared_site(systems)}


def shared_site(systems: dict) -> dict:
    """Kino, Niarja and Archee share one site: it is in one system at a time.

    The site being reported or run is the newest one; otherwise the last finished
    site in any of the three systems sets the respawn for all of them.
    """
    active = [{"system": name, **data["site"]} for name, data in systems.items() if data["site"]]
    active.sort(key=lambda site: site.get("found_at") or 0, reverse=True)
    finished = [{"system": name, **data["last"]} for name, data in systems.items() if data["last"]]
    finished.sort(key=lambda last: last["payout_at"], reverse=True)
    return {
        "active": active[0] if active else None,
        "last": finished[0] if finished else None,
        "today": sum(data["today"] for data in systems.values()),
    }


def top_crabs(db: sqlite3.Connection, guild_id: str, now: float) -> dict[str, int]:
    """The three pilots with the most sites this week: board ID -> place, as in Ranking."""
    rows = db.execute(
        f"""SELECT author_id, COUNT(*) AS count FROM timers
           WHERE guild_id = ? AND payout_at >= ? {REAL} GROUP BY author_id
           ORDER BY count DESC, author_id LIMIT 3""",
        (guild_id, period_start("week", now)),
    ).fetchall()
    places: dict[str, int] = {}
    place, previous = 0, None
    for number, row in enumerate(rows, start=1):
        if row["count"] != previous:
            place, previous = number, row["count"]
        places[row["author_id"]] = place
    return places


def ranking(db: sqlite3.Connection, guild_id: str, period: str, now: float) -> list[dict]:
    """Pilots by finished sites in the period, per system, like /rank."""
    start = period_start(period, now)
    if start is None:  # all time: the sites plus the admins' corrections, like /rank
        rows = db.execute(
            """SELECT author_id, system, SUM(delta) AS count FROM completion_events
               WHERE guild_id = ? GROUP BY author_id, system""",
            (guild_id,),
        ).fetchall()
    else:
        # A day, week or month counts the sites paid in it, like Live, History and Intel
        # (audit 2): a late Done click does not move a site to another day, and a
        # correction (dated when it was made) only changes the all-time total.
        rows = db.execute(
            f"""SELECT author_id, system, COUNT(*) AS count FROM timers
               WHERE guild_id = ? AND payout_at >= ? {REAL} GROUP BY author_id, system""",
            (guild_id, start),
        ).fetchall()
    pilots: dict[str, dict] = {}
    for row in rows:
        entry = pilots.setdefault(
            row["author_id"], {"pilot": "", **dict.fromkeys(SYSTEMS, 0), "total": 0}
        )
        entry[row["system"]] += row["count"]
        entry["total"] += row["count"]
    names = latest_names(db, guild_id)
    for author_id, entry in pilots.items():
        entry["pilot"] = names.get(author_id) or author_id
    ranked = sorted(
        (entry for entry in pilots.values() if entry["total"] > 0),
        key=lambda entry: (-entry["total"], entry["pilot"].casefold()),
    )[:RANKING_LIMIT]
    place = 0
    previous = None
    for number, entry in enumerate(ranked, start=1):
        if entry["total"] != previous:
            place, previous = number, entry["total"]
        entry["place"] = place
    return ranked


def latest_names(db: sqlite3.Connection, guild_id: str) -> dict[str, str]:
    """Each pilot's newest name, so Ranking and Intel show the same one (audit 2)."""
    # The newest named record per pilot (by time, then corrections after sites, then id),
    # picked by SQLite per table instead of sending the whole history to Python and
    # sorting it there (277 ms on 150,000 timers, load test 2026-12-16).
    newest: dict[str, tuple] = {}
    for source, table, status in ((0, "timers", REAL), (1, "statistics_adjustments", "")):
        for row in db.execute(
            f"SELECT author_id, author_name, created_at, id, MAX(created_at * 1000000000 + id) "
            f"FROM {table} WHERE guild_id = ? AND author_name <> '' {status} GROUP BY author_id",
            (guild_id,),
        ):
            key = (row["created_at"], source, row["id"])
            if row["author_id"] not in newest or key > newest[row["author_id"]][0]:
                newest[row["author_id"]] = (key, row["author_name"])
    return {author_id: name for author_id, (_, name) in newest.items()}


def history(
    db: sqlite3.Connection, guild_id: str, limit: int = HISTORY_LIMIT, payout: dict | None = None
) -> list[dict]:
    """The newest finished sites; with `payout` each row carries the fixed ISK and LP."""
    rows = db.execute(
        "SELECT system, author_id, author_name, payout_at, due_at FROM timers WHERE guild_id = ? "
        f"{REAL} ORDER BY payout_at DESC, id DESC LIMIT ?",
        (guild_id, limit),
    ).fetchall()
    # Each pilot under the newest name, as in Ranking: "deman" and "Deman" are one pilot.
    newest = latest_names(db, guild_id) if rows else {}
    return [
        {
            "system": row["system"],
            "pilot": newest.get(row["author_id"]) or row["author_name"],
            "payout_at": row["payout_at"],
            "respawn_at": row["due_at"],
            **({"isk": payout["isk_per_site"], "lp": payout["lp_per_site"]} if payout else {}),
        }
        for row in rows
    ]


def killfeed(db: sqlite3.Connection) -> list[dict]:
    row = db.execute("SELECT payload FROM pvp_state WHERE id = 1").fetchone()
    if row is None:
        return []
    try:
        recent = json.loads(row["payload"]).get("recent") or []
    except (ValueError, AttributeError):
        return []
    if not isinstance(recent, list):
        return []
    # Kills saved by bots before 1.14 lack the victim and attackers; the bot refetches them.
    # The bot keeps them in the order zKillboard sent them: newest killmail time first here.
    kills = [
        kill
        for kill in recent
        if isinstance(kill, dict) and "victim" in kill and not empty_pod(kill)
    ]
    kills.sort(
        key=lambda k: k.get("time") if isinstance(k.get("time"), (int, float)) else 0, reverse=True
    )
    return kills[:RECENT_KILLS]


DAY_SECONDS = 86400


def day_add(store: dict, kill: dict, now: float) -> dict:
    """Every Pochven killmail of the last 24 h, {id: [time, value]}: the board keeps only
    RECENT_KILLS, so its "24 h" cards are counted from this. Empty pods are left out."""
    kept = {
        key: entry
        for key, entry in (store if isinstance(store, dict) else {}).items()
        if isinstance(entry, list) and len(entry) == 2 and now - entry[0] < DAY_SECONDS
    }
    stamp, value = kill.get("time"), kill.get("value")
    if (
        type(kill.get("id")) is int
        and isinstance(stamp, (int, float))
        and now - stamp < DAY_SECONDS
    ):
        if not empty_pod(kill):
            kept[str(kill["id"])] = [stamp, value if isinstance(value, (int, float)) else 0]
    return kept


def day_totals(store: dict, now: float) -> dict:
    """Kills and ISK destroyed in Pochven over the last 24 h, from day_add's store, and the
    biggest of them (the board lists only the newest RECENT_KILLS, often half a day)."""
    entries = [
        (key, entry)
        for key, entry in (store if isinstance(store, dict) else {}).items()
        if isinstance(entry, list) and len(entry) == 2 and now - entry[0] < DAY_SECONDS
    ]
    totals = {"kills": len(entries), "value": sum(entry[1] or 0 for _, entry in entries)}
    if entries:
        key, (stamp, value) = max(entries, key=lambda item: item[1][1] or 0)
        totals["top"] = {"id": int(key) if key.isdigit() else key, "time": stamp, "value": value}
    return totals


def empty_pod(kill: dict) -> bool:
    """An empty capsule (worth about 10k ISK): left off the killboard and the map, as in the
    ISK stats (Dawid, 2026-12-18). A pod with implants in it still shows."""
    victim = kill.get("victim") if isinstance(kill.get("victim"), dict) else {}
    value = kill.get("value")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        value = 0
    return victim.get("ship") in POD_TYPES and value <= POD_MIN_VALUE


def _id(value) -> int | None:
    return value if type(value) is int and value > 0 else None


def _damage(value) -> int:
    return value if type(value) is int and value >= 0 else 0


def recent_kill(packet: dict, kill: dict, system_name: str | None) -> dict:
    """What the panel's killboard shows of one Pochven killmail; only IDs, no lookups.

    The panel turns the IDs into names. Up to KILL_PARTY attackers are kept,
    the most damage first, always with the final blow.
    """
    zkb = packet.get("zkb") if isinstance(packet.get("zkb"), dict) else {}
    data = packet.get("esi", packet)
    data = data if isinstance(data, dict) else {}
    victim = data.get("victim") if isinstance(data.get("victim"), dict) else {}
    attackers = [a for a in data.get("attackers") or [] if isinstance(a, dict)]

    def money(key):
        value = zkb.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        try:
            value = float(value)
        except OverflowError:
            return None
        # Audit 6 (6C-3): 1e400 from zKillboard is inf, which the panel sends as
        # "Infinity", and the browser cannot parse the whole killboard any more.
        return value if math.isfinite(value) else None

    def party(entry):
        return {
            "character": _id(entry.get("character_id")),
            "corporation": _id(entry.get("corporation_id")),
            "alliance": _id(entry.get("alliance_id")),
            "ship": _id(entry.get("ship_type_id")),
        }

    ranked = sorted(attackers, key=lambda a: _damage(a.get("damage_done")), reverse=True)
    kept = ranked[:KILL_PARTY]
    final = next((a for a in attackers if a.get("final_blow") is True), None)
    if final is not None and not any(a is final for a in kept):
        kept[-1:] = [final]
    alliances = sorted({a for a in (_id(x.get("alliance_id")) for x in attackers) if a})
    return {
        "id": kill["id"],
        "system": system_name,
        "system_id": _id(data.get("solar_system_id")),
        "time": int(kill["time"]),
        "value": money("totalValue"),
        "dropped": money("droppedValue"),
        "destroyed": money("destroyedValue"),
        "solo": zkb.get("solo") is True,
        "npc": zkb.get("npc") is True,
        "attackers": len(attackers) if isinstance(data.get("attackers"), list) else None,
        "attacker_alliances": alliances[:KILL_PARTY],
        "victim": {**party(victim), "damage": _damage(victim.get("damage_taken"))},
        "party": [
            {
                **party(a),
                "weapon": _id(a.get("weapon_type_id")),
                "damage": _damage(a.get("damage_done")),
                "final": a.get("final_blow") is True,
            }
            for a in kept
        ],
    }


# Kills on the Pochven map (1.29.0): a gang is 3+ kills within 10 minutes or 8+ pilots on one
# kill. The page uses the same rule for its marks; a shared card is counted here.
GANG_KILLS = 3
GANG_WINDOW = 10 * 60
GANG_PILOTS = 8
SHARE_MINUTES = (15, 30, 60)


def kill_share(kills: list[dict], system: str, minutes: int, now: float) -> dict | None:
    """What a "share in the map chat" card says about one system; IDs, no names yet."""
    here = sorted(
        (
            k
            for k in kills
            if k.get("system") == system
            and isinstance(k.get("time"), int)
            and 0 <= now - k["time"] < minutes * 60
        ),
        key=lambda k: k["time"],
        reverse=True,
    )
    if not here:
        return None
    seen, ships, groups = set(), {}, {}
    for kill in here:
        for index, attacker in enumerate(kill.get("party") or []):
            if not isinstance(attacker, dict):
                continue
            who = attacker.get("character") or (kill["id"], index)
            if who in seen:
                continue
            seen.add(who)
            if attacker.get("ship"):
                ships[attacker["ship"]] = ships.get(attacker["ship"], 0) + 1
            group = attacker.get("alliance") or attacker.get("corporation")
            if group:
                groups[group] = groups.get(group, 0) + 1
    pilots = max([len(seen)] + [k.get("attackers") or 0 for k in here])
    recent = [k for k in here if here[0]["time"] - k["time"] < GANG_WINDOW]
    top = max(here, key=lambda k: k.get("value") or 0)
    victim = top.get("victim") or {}

    def most(counts, n):
        return [[key, count] for key, count in sorted(counts.items(), key=lambda x: -x[1])[:n]]

    return {
        "system": system,
        "system_id": here[0].get("system_id"),
        "gang": len(recent) >= GANG_KILLS
        or max(k.get("attackers") or 0 for k in here) >= GANG_PILOTS,
        "kills": len(here),
        "pilots": pilots,
        "value": sum(k.get("value") or 0 for k in here),
        "first": here[-1]["time"],
        "last": here[0]["time"],
        "ships": most(ships, 6),
        "groups": most(groups, 3),
        "top": {
            "ship": victim.get("ship"),
            "victim": victim.get("character"),
            "group": victim.get("alliance") or victim.get("corporation"),
            "value": top.get("value"),
        },
    }


def kill_share_names(card: dict, names: dict) -> dict:
    """The card with names in place of IDs, as it is kept in the chat."""

    def name(value):
        return names.get(value) or (f"#{value}" if value else "")

    return {
        **card,
        "ships": [[name(i), n] for i, n in card["ships"]],
        "groups": [[name(i), n] for i, n in card["groups"]],
        "top": {**card["top"], **{k: name(card["top"][k]) for k in ("ship", "victim", "group")}},
    }


def kill_side(kill: dict, alliances: set, pilots: set = frozenset()) -> str | None:
    """ "loss" when a watched alliance or 7.62 pilot died, "kill" when one was on the killmail."""
    if not alliances and not pilots:
        return None
    victim = kill.get("victim") if isinstance(kill.get("victim"), dict) else {}
    if victim.get("alliance") in alliances or victim.get("character") in pilots:
        return "loss"
    if any(a in alliances for a in kill.get("attacker_alliances") or []):
        return "kill"
    party = kill.get("party") or []
    if any(isinstance(p, dict) and p.get("character") in pilots for p in party):
        return "kill"
    return None


# ISK killed and lost by the 7.62 alliances, anywhere in EVE (2.1.0): the bot sums every
# killmail into its EVE day (UTC), the panel adds the days up.
# Alliances with their own killboard button next to 7.62, the same stats (Dawid, 2026-12-18):
# view key -> (button label, alliance IDs). Their stats are kept under state["isk_<key>"].
ISK_GROUPS = {
    "iseeu": ("ISEEU", (99012403,)),  # Observatory Great Bear
    "ark": ("Texas", (99014628,)),  # Texas. [ARK]
}
# An empty pod is worth about 10k ISK; a pod counts only with implants in it, as Dawid asked.
POD_TYPES = {670, 33328}
POD_MIN_VALUE = 10_000


def isk_record(data: dict, zkb: dict, alliances: set, pochven: set) -> dict | None:
    """One killmail as {id, time, side, value, pochven}; None when no 7.62 alliance is on it.

    The value is zKillboard's totalValue (ship, fit and cargo at Jita prices), the whole
    killmail, as zKillboard counts it; a loss wins over a kill when we shot our own.
    """
    victim = data.get("victim") if isinstance(data.get("victim"), dict) else {}
    attackers = [a for a in data.get("attackers") or [] if isinstance(a, dict)]
    if victim.get("alliance_id") in alliances:
        side = "loss"
    elif any(a.get("alliance_id") in alliances for a in attackers):
        side = "kill"
    else:
        return None
    kill_id, system = data.get("killmail_id"), data.get("solar_system_id")
    if _id(kill_id) is None or _id(system) is None:
        return None
    value = zkb.get("totalValue") if isinstance(zkb, dict) else None
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        value = 0.0
    if victim.get("ship_type_id") in POD_TYPES and value <= POD_MIN_VALUE:
        return None
    stamp = datetime.fromisoformat(str(data["killmail_time"]).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        return None
    return {
        "id": kill_id,
        "time": int(stamp.timestamp()),
        "side": side,
        "value": round(max(0.0, float(value)), 2),
        "pochven": system in pochven,
    }


def isk_week_start(now: float) -> int:
    """Monday 00:00 EVE time (UTC) of the week holding `now`."""
    day = int(now // 86400) * 86400
    return day - datetime.fromtimestamp(day, UTC).weekday() * 86400


def _day_key(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")


# A day is kept for good as 8 numbers: Pochven killed ISK, kills, lost ISK, losses, then the
# same for the rest of EVE (about 60 bytes a day). Killmail IDs are kept ISK_SEEN_DAYS only,
# so the live feed and the zKillboard backfill never count a killmail twice.
ISK_SEEN_DAYS = 14


def isk_add(store: dict, record: dict, now: float, *, old: bool = False) -> bool:
    """Count one isk_record into `store` (the bot's state["isk762"]); False when already in.

    `old` is the history backfill, which keeps its own list of IDs per month.
    """
    seen = store.setdefault("seen", {})
    days = store.setdefault("days", {})
    key = str(record["id"])
    if key in seen:
        return False
    if record["time"] >= now - ISK_SEEN_DAYS * 86400:
        seen[key] = record["time"]
    elif not old:
        return False
    day = days.setdefault(_day_key(record["time"]), [0.0, 0, 0.0, 0, 0.0, 0, 0.0, 0])
    at = (0 if record["pochven"] else 4) + (0 if record["side"] == "kill" else 2)
    day[at] = round(day[at] + record["value"], 2)
    day[at + 1] += 1
    return True


def isk_prune(store: dict, now: float) -> None:
    cut = now - ISK_SEEN_DAYS * 86400
    store["seen"] = {k: t for k, t in (store.get("seen") or {}).items() if t >= cut}


def _isk_sums(days: dict, start: int, end: int) -> dict:
    sums = [0.0, 0, 0.0, 0, 0.0, 0, 0.0, 0]
    for stamp in range(start, end, 86400):
        day = days.get(_day_key(stamp))
        if isinstance(day, list) and len(day) == 8:
            sums = [
                x + (y if isinstance(y, (int, float)) else 0)
                for x, y in zip(sums, day, strict=True)
            ]
    return {
        "pochven": {"killed": sums[0], "kills": sums[1], "lost": sums[2], "losses": sums[3]},
        "other": {"killed": sums[4], "kills": sums[5], "lost": sums[6], "losses": sums[7]},
    }


def _isk_bars(days: dict, start: int, count: int) -> list[dict]:
    bars = []
    for n in range(count):
        sums = _isk_sums(days, start + n * 86400, start + (n + 1) * 86400)
        bars.append(
            {
                "start": start + n * 86400,
                "killed": sums["pochven"]["killed"] + sums["other"]["killed"],
                "lost": sums["pochven"]["lost"] + sums["other"]["lost"],
            }
        )
    return bars


ISK_MONTH = re.compile(r"(20\d\d)-(0[1-9]|1[0-2])")


def isk_summary(store, now: float, month: str | None = None) -> dict:
    """Today, this week and last week (EVE time, weeks Monday-Sunday) with this week day by
    day, and one month (`YYYY-MM`, default the current one) with its days."""
    days = (store.get("days") if isinstance(store, dict) else None) or {}
    days = days if isinstance(days, dict) else {}
    today = int(now // 86400) * 86400
    week = isk_week_start(now)
    current = datetime.fromtimestamp(today, UTC).replace(day=1)
    match = ISK_MONTH.fullmatch(month or "")
    first = current.replace(year=int(match[1]), month=int(match[2])) if match else current
    first = min(first, current)
    after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    start, end = int(first.timestamp()), int(after.timestamp())
    known = sorted(k for k in days if isinstance(k, str))
    return {
        "today": {"start": today, **_isk_sums(days, today, today + 86400)},
        "week": {"start": week, **_isk_sums(days, week, week + 7 * 86400)},
        "last": {
            "start": week - 7 * 86400,
            **_isk_sums(days, week - 7 * 86400, week),
            "days": _isk_bars(days, week - 7 * 86400, 7),
        },
        "days": _isk_bars(days, week, 7),
        "month": {
            "key": first.strftime("%Y-%m"),
            "start": start,
            **_isk_sums(days, start, end),
            "days": _isk_bars(days, start, (end - start) // 86400),
        },
        "first": known[0][:7] if known else None,
        # Months still to load from zKillboard after an update (one entry per alliance).
        "loading": sorted({m for _, m in ((store.get("backfill") or {}).get("todo") or [])})
        if isinstance(store, dict)
        else [],
        "now": int(now),
    }


def isk_store(db: sqlite3.Connection, key: str = "isk762") -> dict:
    row = db.execute("SELECT payload FROM pvp_state WHERE id = 1").fetchone()
    if row is None:
        return {}
    try:
        store = json.loads(row["payload"]).get(key) or {}
    except (ValueError, AttributeError):
        return {}
    return store if isinstance(store, dict) else {}


ROSTER_LIMIT = 2000
ROSTER_NAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 '-.")


# A pack line of the multibox forum: "- **Barghest** (10), also **Raven**: Name One, Name Two"
PACK_LINE = re.compile(r"^\s*[-•*]\s*\*\*[^*]+\*\*\s*\(\d+\)[^:]*:\s*(.+)$")


def pack_names(text: str) -> list[str]:
    """Character names from the pack lines of a multibox forum post (other lines are ignored)."""
    names = []
    for line in str(text).splitlines():
        match = PACK_LINE.match(line)
        if not match:
            continue
        for name in match.group(1).split(","):
            name = " ".join(name.split())
            if 3 <= len(name) <= 37 and set(name) <= ROSTER_NAME_CHARS:
                names.append(name)
    return names


# Audit 6 (6C-1): no lazy group next to `\s*` any more. `(.+?)\s*\(` and `([^|<]+?)\s*\|`
# backtracked quadratically on a long forum line (4000 characters: 27 ms, a forum full of
# them: seconds of the panel's event loop on every List 7.62 request).
PACK_START = re.compile(r"##\s*Pack\s")
PACK_COUNT = re.compile(r"\(\d+ accounts?\)")
PACK_CORP = re.compile(r"^([^|<]+)\|")
PACK_PEAK = re.compile(r"peak\s+([0-9]{1,2}\s*[-–]\s*[0-9]{1,2})")
PACK_CORP_ID = re.compile(r"zkillboard\.com/corporation/(\d+)")
PACK_SHIPS = re.compile(r"^\s*[-•*]\s*\*\*([^*]+)\*\*\s*\(\d+\)([^:]*):")
OWNER_TITLE = re.compile(r"\s*\(\d+ accounts?\)\s*$")


def pack_header(line: str) -> tuple[str, str] | None:
    """(pack name, rest of the line) of "## Pack NAME (N accounts) rest", in linear time."""
    start = PACK_START.match(line)
    if start is None:
        return None
    body = line[start.end() :].lstrip()
    count = PACK_COUNT.search(body, 1)
    if count is None:
        return None
    return body[: count.start()], body[count.end() :].strip()


def pack_rows(threads) -> list[dict]:
    """One row per character of the multibox forum: owner, pack, corporation, ship, status."""
    rows, seen = [], set()
    for thread in threads:
        if not isinstance(thread, dict):
            continue
        owner = OWNER_TITLE.sub("", str(thread.get("title") or "")).strip()
        owner_status, owner_note = "", ""
        pack = {"name": "", "corp": "", "corp_id": None, "peak": "", "inactive": False}
        for line in str(thread.get("text") or "").splitlines():
            line = line.strip()
            if line.startswith("# ") and not owner:
                owner = line[2:].strip()
            elif line[:1] in ("✅", "⚠", "🚫") and not owner_note and not pack["name"]:
                owner_note = re.sub(r"^[^A-Za-z0-9]+", "", line).strip()
                if line.startswith("🚫"):
                    owner_status = "banned"
            elif line.startswith("💤") and not pack["name"]:
                owner_status = owner_status or "inactive"
            elif header := pack_header(line):
                pack = {
                    "name": header[0].strip(),
                    "corp": "",
                    "corp_id": None,
                    "peak": "",
                    "inactive": "inactive" in header[1].lower(),
                }
            elif pack["name"] and not pack["corp"] and (match := PACK_CORP.match(line)):
                peak = PACK_PEAK.search(line)
                pack["corp"], pack["peak"] = match.group(1).strip(), peak.group(1) if peak else ""
                corp_id = PACK_CORP_ID.search(line)
                pack["corp_id"] = int(corp_id.group(1)) if corp_id else None
            elif (match := PACK_SHIPS.match(line)) and PACK_LINE.match(line):
                also = re.findall(r"\*\*([^*]+)\*\*", match.group(2))
                status = owner_status or ("inactive" if pack["inactive"] else "active")
                for name in pack_names(line):
                    if name.casefold() in seen:
                        continue
                    seen.add(name.casefold())
                    rows.append(
                        {
                            "name": name,
                            "owner": owner[:60],
                            "note": owner_note[:120],
                            "pack": pack["name"][:60],
                            "corp": pack["corp"][:60],
                            "corp_id": pack["corp_id"],
                            "peak": pack["peak"][:20],
                            "ship": match.group(1).strip()[:40],
                            "also": [ship.strip()[:40] for ship in also[:6]],
                            "status": status,
                        }
                    )
                    if len(rows) >= ROSTER_LIMIT:
                        return rows
    return rows


def apply_moves(rows: list[dict], moved) -> list[dict]:
    """Put pilots into another pack of the same owner, as an admin dragged them on the panel.

    `moved` is {name.casefold(): {"owner", "pack"}}. The forum stays as it is; the pack's
    corporation, peak hours and status come from a pilot the forum lists in the target pack.
    """
    if not isinstance(moved, dict) or not moved:
        return rows
    templates: dict[tuple[str, str], dict] = {}
    for row in rows:
        templates.setdefault((row["owner"], row["pack"]), dict(row))
    for row in rows:
        move = moved.get(row["name"].casefold())
        if not isinstance(move, dict) or move.get("owner") != row["owner"]:
            continue
        target = templates.get((row["owner"], move.get("pack")))
        if target is None or target["pack"] == row["pack"]:
            continue
        row["moved_from"] = row["pack"]
        for field in ("pack", "corp", "corp_id", "peak"):
            if field in target:
                row[field] = target[field]
        if row.get("status") != "banned" and target.get("status"):
            row["status"] = target["status"]
    return rows


def forum_names(texts) -> list[str]:
    """Names in the forum posts: pack lines when the forum has them, else one name per line."""
    texts = [str(text) for text in texts]
    packs = [pack_names(text) for text in texts]
    found = [name for names in packs for name in names]
    if not found:
        found = [name for text in texts for name in names_in_text(text)]
    names, seen = [], set()
    for name in found:
        if name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return names


def names_in_text(text: str) -> list[str]:
    """Character names in a free-form forum post: one per line, list marks and markup removed.

    Lines that cannot be an EVE name (sentences, links, headings) are skipped.
    """
    names, seen = [], set()
    for line in str(text).splitlines():
        line = line.strip().strip("*_`~>|").strip()
        while line[:1] in ("-", "•", "*", "+") or (
            line[:1].isdigit() and line[1:3] in (". ", ") ")
        ):
            line = line[1:].lstrip(".) ").strip() if line[:1] in "-•*+" else line[2:].strip()
        line = " ".join(line.split())
        if "http" in line.lower() or line.endswith(":") or len(line.split()) > 4:
            continue
        if 3 <= len(line) <= 37 and set(line) <= ROSTER_NAME_CHARS and line.casefold() not in seen:
            seen.add(line.casefold())
            names.append(line)
    return names


def parse_roster(text: str) -> list[str]:
    """EVE character names, one per line, without duplicates (first one wins)."""
    names, seen = [], set()
    for line in str(text).splitlines():
        name = " ".join(line.split())
        if not name:
            continue
        if not 3 <= len(name) <= 37 or not set(name) <= ROSTER_NAME_CHARS:
            raise ValueError(f"Not an EVE character name: {name[:40]}")
        if name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    if len(names) > ROSTER_LIMIT:
        raise ValueError(f"At most {ROSTER_LIMIT} names.")
    return names


def kill_ids(kills: list[dict]) -> tuple[set, set]:
    """Type IDs (ships, weapons) and other IDs (pilots, groups, systems) on these kills."""
    types, others = set(), set()
    for kill in kills:
        if type(kill.get("system_id")) is int:
            others.add(kill["system_id"])
        people = [kill.get("victim")] + list(kill.get("party") or [])
        for entry in people:
            if not isinstance(entry, dict):
                continue
            for key in ("ship", "weapon"):
                if type(entry.get(key)) is int:
                    types.add(entry[key])
            for key in ("character", "corporation", "alliance"):
                if type(entry.get(key)) is int:
                    others.add(entry[key])
        others.update(a for a in kill.get("attacker_alliances") or [] if type(a) is int)
    return types, others


# Market --------------------------------------------------------------------


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def market_snapshot(settings, snapshots: Sequence, names: dict[int, str], now: datetime) -> dict:
    """The last market report as JSON for the panel."""
    items = []
    for snapshot in snapshots:
        item = snapshot.item
        state = snapshot_state(snapshot, now)
        entry = {
            "name": item.display_name,
            "datacaster": item.is_datacaster,
            "state": state,
            "fetched_at": snapshot.fetched_at.timestamp() if snapshot.fetched_at else None,
        }
        if state != "Error":
            try:
                groups = group_orders(snapshot.orders, settings)
                threshold = settings.threshold_for(item)
                analysis = analyze_orders(
                    [order for orders in groups.values() for order in orders],
                    threshold,
                    settings.datacaster_low_depth_units,
                )
                locations = []
                for location_id, orders in groups.items():
                    if not orders:
                        continue
                    local = analyze_orders(orders)
                    locations.append(
                        {
                            "name": names.get(location_id, str(location_id)),
                            "best_buy": _number(local.best_buy),
                            "best_sell": _number(local.best_sell),
                        }
                    )
            except (ValueError, ArithmeticError):
                entry["state"] = "Error"
            else:
                entry.update(
                    {
                        "best_buy": _number(analysis.best_buy),
                        "buy_volume": analysis.best_buy_volume,
                        "best_sell": _number(analysis.best_sell),
                        "sell_volume": analysis.best_sell_volume,
                        "spread_percent": _number(analysis.spread_percent),
                        "threshold": _number(threshold),
                        "safe_units": analysis.safe_units if threshold is not None else None,
                        "status": analysis.status,
                        "locations": locations,
                    }
                )
        items.append(entry)
    return {"updated_at": now.timestamp(), "items": items}


def read_market(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# Intel ---------------------------------------------------------------------

INTEL_PERIODS = {"7d": 7, "30d": 30, "all": None}
# Or one calendar month in EVE time, "2026-11" (1.26.1).
INTEL_MONTH = re.compile(r"(20\d\d)-(0[1-9]|1[0-2])")
# A run longer than this is a forgotten Done click, not a real run time.
MAX_RUN_SECONDS = 3 * 60 * 60


def _average(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def intel(
    db: sqlite3.Connection,
    guild_id: str,
    period: str,
    now: float,
    isk_per_site: dict,
    lp_per_site: dict | None = None,
) -> dict:
    """Run times, reports per day, ISK, busy hours and per-pilot numbers."""
    month = INTEL_MONTH.fullmatch(period)
    if month:  # the whole month, or up to now while it is still running
        first_day = datetime(int(month[1]), int(month[2]), 1, tzinfo=UTC)
        start = int(first_day.timestamp())
        end = min(now, (first_day + timedelta(days=32)).replace(day=1).timestamp())
        days = max(1.0, (end - start) / 86400)
    elif period not in INTEL_PERIODS:
        raise ValueError("Unknown period.")
    else:
        days = INTEL_PERIODS[period]
        start = int(now - days * 86400) if days else 0
        end = now
    before = end if month else 2**62  # only a month has an end
    timers = db.execute(
        "SELECT id, system, author_id, author_name, payout_at, due_at FROM timers "
        f"WHERE guild_id = ? AND payout_at >= ? AND payout_at < ? {REAL} ORDER BY payout_at",
        (guild_id, start, before),
    ).fetchall()
    sites = db.execute(
        "SELECT s.system, s.status, s.finder_id, s.finder_name, s.found_at, s.claimed_at, "
        "s.claimer_id, s.claimer_name, t.payout_at "
        "FROM board_sites s LEFT JOIN timers t ON t.id = s.timer_id "
        "WHERE s.guild_id = ? AND s.found_at >= ? AND s.found_at < ? ORDER BY s.found_at",
        (guild_id, start, before),
    ).fetchall()
    first = min(
        [row["payout_at"] for row in timers] + [row["found_at"] for row in sites], default=None
    )
    # Days covered: the whole period, or less when the bot's first record ever is newer
    # (audit 2: a bot that has run for three days does not divide by seven).
    ever = db.execute(
        "SELECT MIN(t) FROM (SELECT MIN(payout_at) AS t FROM timers WHERE guild_id = ? "
        f"{REAL} UNION ALL SELECT MIN(found_at) FROM board_sites WHERE guild_id = ?)",
        (guild_id, guild_id),
    ).fetchone()[0]
    first = ever if ever is not None else first
    since_first = max(1.0, (end - first) / 86400) if first else 1.0
    span_days = min(days, since_first) if days else since_first

    def isk(system: str) -> float:
        value = isk_per_site.get(system)
        return float(value) if isinstance(value, (int, float)) else 0.0

    def lp(system: str) -> float:
        value = (lp_per_site or {}).get(system)
        return float(value) if isinstance(value, (int, float)) else 0.0

    systems: dict[str, dict] = {}
    for system in (*SYSTEMS, "all"):
        done = [row for row in timers if system in ("all", row["system"])]
        reported = [row for row in sites if system in ("all", row["system"])]
        runs = [
            row["payout_at"] - row["claimed_at"]
            for row in reported
            if row["status"] == "done"
            and row["claimed_at"]
            and row["payout_at"]
            and 0 < row["payout_at"] - row["claimed_at"] <= MAX_RUN_SECONDS
        ]
        waits = [
            row["claimed_at"] - row["found_at"]
            for row in reported
            if row["claimed_at"] and row["claimed_at"] >= row["found_at"]
        ]
        earned = sum(isk(row["system"]) for row in done)
        points = sum(lp(row["system"]) for row in done)
        systems[system] = {
            "done": len(done),
            "reported": len(reported),
            "gone": sum(row["status"] == "expired" for row in reported),
            "done_per_day": len(done) / span_days,
            "reported_per_day": len(reported) / span_days,
            "avg_run": _average(runs),
            "median_run": _median(runs),
            "fastest_run": min(runs) if runs else None,
            "avg_wait": _average(waits),
            "isk_per_site": isk(system) if system != "all" else None,
            "isk_total": earned,
            "isk_per_day": earned / span_days,
            "lp_per_site": lp(system) if system != "all" else None,
            "lp_total": points,
            "lp_per_day": points / span_days,
        }

    # How fast a respawned site is reported: from the respawn time to the next report.
    # The three systems share one site, so the respawn may come from any of them.
    pickups: dict[str, list[float]] = {system: [] for system in SYSTEMS}
    # All respawn times once, then a binary search per site (audit 2: one query per site
    # took 93 s on a year of data).
    respawns = [
        row[0]
        for row in db.execute(
            f"SELECT due_at FROM timers WHERE guild_id = ? AND due_at IS NOT NULL {REAL} "
            "ORDER BY due_at",
            (guild_id,),
        )
    ]
    for row in sites:
        at = bisect.bisect_right(respawns, row["found_at"])
        previous = respawns[at - 1] if at else None
        if previous is not None and row["found_at"] - previous <= 6 * 60 * 60:
            pickups[row["system"]].append(row["found_at"] - previous)
    for system in SYSTEMS:
        systems[system]["avg_pickup"] = _average(pickups[system])
    systems["all"]["avg_pickup"] = _average([v for values in pickups.values() for v in values])

    hours = [0] * 24
    for row in timers:
        hours[datetime.fromtimestamp(row["payout_at"], UTC).hour] += 1

    daily: dict[str, int] = {}
    # 7d and 30d reach into one more calendar day: that first part day shows too (audit 2).
    day_start = first_day if month else None
    while day_start and day_start.timestamp() < end:  # every day of the month so far
        daily[day_start.strftime("%Y-%m-%d")] = 0
        day_start += timedelta(days=1)
    last_days = 0 if month else 30 if days is None or days > 30 else days + 1
    for offset in range(last_days - 1, -1, -1):
        day = datetime.fromtimestamp(now - offset * 86400, UTC).strftime("%Y-%m-%d")
        daily[day] = 0
    for row in timers:
        day = datetime.fromtimestamp(row["payout_at"], UTC).strftime("%Y-%m-%d")
        if day in daily:
            daily[day] += 1

    pilots: dict[str, dict] = {}

    def pilot(author_id: str, name: str) -> dict:
        entry = pilots.setdefault(
            author_id,
            {"pilot": name, "done": 0, "reported": 0, "runs": [], "isk": 0.0, "lp": 0.0},
        )
        entry["pilot"] = name or entry["pilot"]
        return entry

    newest = latest_names(db, guild_id)
    for row in timers:
        entry = pilot(row["author_id"], newest.get(row["author_id"]) or row["author_name"])
        entry["done"] += 1
        entry["isk"] += isk(row["system"])
        entry["lp"] += lp(row["system"])
    for row in sites:
        finder = newest.get(row["finder_id"]) or row["finder_name"]
        pilot(row["finder_id"], finder)["reported"] += 1
        if (
            row["status"] == "done"
            and row["claimer_id"]
            and row["claimed_at"]
            and row["payout_at"]
            and 0 < row["payout_at"] - row["claimed_at"] <= MAX_RUN_SECONDS
        ):
            claimer = newest.get(row["claimer_id"]) or row["claimer_name"] or ""
            pilot(row["claimer_id"], claimer)["runs"].append(row["payout_at"] - row["claimed_at"])
    table = []
    for entry in pilots.values():
        # Never an empty row (audit 2), nor a bare Discord ID (audit 3).
        entry["pilot"] = entry["pilot"] or UNKNOWN_PILOT
        runs = entry.pop("runs")
        entry["avg_run"] = _average(runs)
        entry["fastest_run"] = min(runs) if runs else None
        entry["per_day"] = entry["done"] / span_days
        table.append(entry)
    table.sort(key=lambda entry: (-entry["done"], -entry["reported"], entry["pilot"].casefold()))

    return {
        "period": period,
        "days": span_days,
        "systems": systems,
        "hours": hours,
        "daily": [{"day": day, "done": count} for day, count in daily.items()],
        "pilots": table[:RANKING_LIMIT],
        # The first month with any record: the month browser stops there.
        "first": datetime.fromtimestamp(ever, UTC).strftime("%Y-%m") if ever is not None else None,
    }
