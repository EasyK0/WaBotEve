"""Daily check of the 7.62 list (1.15.0).

The Discord forum stays the base list: owners, packs and bans are set by hand.
Once a day the bot checks what changed in the game and writes it to
`roster-watch.json` in the panel folder:

- which corporation every listed character is in now (ESI affiliation),
- when each one was last seen on a killmail and in which ship (zKillboard + ESI),
- characters of a pack's corporation that are not on the list yet ("new"),
- a pack's status: active with a killmail in the last 30 days, else inactive.

The panel shows it on the 7.62 list. The admin decides about new characters on
the panel (`roster-review.json`); the bot gets a short summary as a DM.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import aiohttp

from wabot.panel_data import apply_moves, pack_rows
from wabot.panel_link import ROSTER_FORUM_FILE, read_json, write_json
from wabot.panel_names import may_be_character

log = logging.getLogger(__name__)

WATCH_FILE = "roster-watch.json"  # bot writes
REVIEW_FILE = (
    "roster-review.json"  # panel writes: {"added": {id: {...}}, "ignored": [...], "check_at"}
)
RUN_HOUR_UTC = 12  # after EVE downtime
POLL_SECONDS = 5 * 60
RETRY_AFTER = (30 * 60, 60 * 60, 2 * 60 * 60)  # a failed check, the same day
INACTIVE_DAYS = 30
FIRST_KILLS_PER_CORP = 50  # first run: the newest killmails of each corporation
KILLS_PER_CORP = 200  # later runs: everything new, at most one zKillboard page
MAX_CHANGES = 300
# How sure the bot is about a character that is not on the list (2026-11-14):
# a killmail counts when at least PACK_MEMBERS listed pilots of one pack attacked on it
# and the character flew the same ship as most of them.
PACK_MEMBERS = 2
LIKELY_KILLS = 2  # shown as "likely" on the panel
AUTO_ADD_KILLS = 5  # added to the pack without asking (an admin can take it off again)
AUTO_ADD_SHARE = 0.8  # ...when that is most of the killmails the character was seen on
SCORING = 4  # raise it to read the killmails again after the scoring rules change
# A new pack (2026-12-04): an owner starts another pack in the same corporation. Its
# characters attack mostly with each other, at most with a few listed pilots, so the
# old rules suggested (or auto-added) them to the owner's existing pack. A killmail
# counts as "own" when NEW_PACK_MEMBERS+ unlisted characters of the packs' corporations
# attacked on it and they outnumber the listed pilots there.
NEW_PACK_MEMBERS = 3
NEW_PACK_KILLS = 2  # own killmails before the character is shown as a possible new pack
CREW_KEEP = 40  # unlisted characters remembered per character (who it flies with)
# Where a pack hunts (2026-11-19): players leave each pack parked in one part of Pochven
# (Krai Veles, Krai Svarog or Krai Perun) and log between them. Counted from the
# killmails the pack attacked on together (PACK_MEMBERS+), the newest PLACE_KILLS of them.
PLACE_KILLS = 200
POCHVEN = 10000070
# A character's own history (2026-11-14): which ships it flies and when, like the forum
# describes a pack. Read for characters added on the site and for likely alts.
PROFILE_KILLS = 100  # the newest killmails of one character
PROFILES_PER_RUN = 40  # a small server and zKillboard's limit: the rest waits a day
PROFILE_DAYS = 7  # read again after a week
PROFILE_MIN_KILLS = 10  # fewer killmails say nothing about hours
# Peak hours (2026-12-21): the shortest run of hours holding PEAK_SHARE of the recent
# killmails, 2 to 12 hours long, instead of the forum's fixed six; longer is "all day".
PEAK_SHARE = 0.7
PEAK_MIN_HOURS = 2
PEAK_MAX_HOURS = 12
PEAK_HALF_LIFE_DAYS = 60  # a killmail this old counts half
ALL_DAY = "all day"
# Peak hours from the killmails before the bot watched (2026-12-21): older zKillboard pages
# of each pack corporation, hours only, a share per run until HISTORY_DAYS back.
HISTORY_DAYS = 90
HISTORY_PAGES = 20  # per corporation
HISTORY_KILLS_PER_RUN = 3000
HISTORY_EVERY = 3 * 60 * 60  # while unfinished, a history round this often
ZKILL_CHAR = "https://zkillboard.com/api/characterID/{char}/"
MAX_NEW = 500
KILL_RETRIES = 5  # a killmail ESI does not return is asked for again this many times
MAX_KILL_RETRY = 100  # failed killmails kept per corporation
ESI = "https://esi.evetech.net/latest"
ZKILL_CORP = "https://zkillboard.com/api/corporationID/{corp}/"
USER_AGENT = "Wabot-Pochven/1.15 (7.62 list check)"
DAY = 86400
RETRY_DELAYS = (3, 10, 30)  # after a 5xx / 420 / 429 or a dropped connection
# ESI answers 429 when many killmails are read at once (seen 2026-11-19 on a full re-read):
# fewer at a time, and on a 429 every request waits for the Retry-After ESI asks for.
ESI_PARALLEL = 4
MAX_RETRY_AFTER = 120
AFFILIATION_CHUNK = 250  # ESI times out on large batches now and then
IDS_CHUNK = 100  # /universe/ids/ answers 504 to large batches of names
NAMES_CHUNK = 250


class WatchApi:
    """The few public EVE calls the check needs; one session per check."""

    def __init__(self, session_factory=None, sleep=asyncio.sleep):
        self._sleep = sleep
        self._factory = session_factory or (
            lambda: aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30),
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            )
        )
        self._session = None
        self._esi = asyncio.Semaphore(ESI_PARALLEL)
        self._pause_until = 0.0  # loop time: everyone waits after a 429

    async def __aenter__(self):
        self._session = self._factory()
        return self

    async def __aexit__(self, *exc):
        await self._session.close()

    async def _json(self, method, url, body=None):
        loop = asyncio.get_running_loop()
        for attempt, delay in enumerate((*RETRY_DELAYS, None)):
            wait = self._pause_until - loop.time()
            if wait > 0:
                await self._sleep(wait)
            try:
                async with self._session.request(method, url, json=body) as response:
                    if response.status == 200:
                        try:
                            return await response.json(content_type=None)
                        except ValueError:  # 200 with a broken body: like a failed call
                            raise RuntimeError(f"bad JSON from {_where(url)}") from None
                    error = RuntimeError(f"HTTP {response.status} from {_where(url)}")
                    if response.status < 500 and response.status not in (420, 429):
                        raise error  # a real answer: retrying will not help
                    if response.status in (420, 429) and delay is not None:
                        asked = _retry_after(getattr(response, "headers", None) or {})
                        delay = max(delay, asked)
                        self._pause_until = max(self._pause_until, loop.time() + delay)
            except (aiohttp.ClientError, TimeoutError) as exc:
                error = RuntimeError(f"{type(exc).__name__} from {_where(url)}")
            if delay is None:
                raise error
            log.info("%s, try %s again in %ss", error, attempt + 2, delay)
            await self._sleep(delay)

    async def ids(self, names: list[str]) -> dict[str, int]:
        found = {}
        for start in range(0, len(names), IDS_CHUNK):
            chunk = names[start : start + IDS_CHUNK]
            try:
                data = await self._json("POST", ESI + "/universe/ids/", chunk)
            except RuntimeError as exc:
                # Those names wait for the next check; the rest goes on.
                log.warning("IDs of %s names unavailable (%s)", len(chunk), exc)
                continue
            # A malformed answer must not stop the whole check (audit 7).
            rows = data.get("characters") if isinstance(data, dict) else None
            for row in rows if isinstance(rows, list) else []:
                if _good(row, "name", str) and _good(row, "id", int):
                    found[row["name"].casefold()] = row["id"]
        return found

    async def affiliation(self, ids: list[int]) -> dict[int, tuple[int, int | None]]:
        found = {}
        for start in range(0, len(ids), AFFILIATION_CHUNK):
            chunk = ids[start : start + AFFILIATION_CHUNK]
            try:
                rows = await self._json("POST", ESI + "/characters/affiliation/", chunk)
            except RuntimeError as exc:
                # One bad batch keeps the corporations known from the last check.
                log.warning("Affiliation of %s characters unavailable (%s)", len(chunk), exc)
                continue
            for row in rows if isinstance(rows, list) else []:
                if _good(row, "character_id", int) and _good(row, "corporation_id", int):
                    found[row["character_id"]] = (row["corporation_id"], row.get("alliance_id"))
        return found

    async def corp_kills(self, corp: int, page: int = 1) -> list[tuple[int, str]]:
        await self._sleep(1)  # zKillboard asks for one request per second
        url = ZKILL_CORP.format(corp=int(corp)) + (f"page/{int(page)}/" if page > 1 else "")
        rows = await self._json("GET", url)
        rows = rows if isinstance(rows, list) else []  # zKillboard's {"error": ...}
        return [
            (row["killmail_id"], row["zkb"]["hash"])
            for row in rows
            if _good(row, "killmail_id", int)
            and isinstance(row.get("zkb"), dict)
            and _is_hash(row["zkb"].get("hash"))
        ]

    async def char_kills(self, char: int) -> list[tuple[int, str]]:
        await self._sleep(1)  # zKillboard asks for one request per second
        rows = await self._json("GET", ZKILL_CHAR.format(char=int(char)))
        rows = rows if isinstance(rows, list) else []
        return [
            (row["killmail_id"], row["zkb"]["hash"])
            for row in rows
            if _good(row, "killmail_id", int)
            and isinstance(row.get("zkb"), dict)
            and _is_hash(row["zkb"].get("hash"))
        ]

    async def killmail(self, kill_id: int, hash_: str) -> dict:
        async with self._esi:
            return await self._json("GET", f"{ESI}/killmails/{int(kill_id)}/{hash_}/")

    async def place(self, system: int) -> tuple[str, str]:
        """System name and its part of space: "Veles" for Krai Veles, else the region."""
        async with self._esi:
            data = await self._json("GET", f"{ESI}/universe/systems/{int(system)}/")
            group = await self._json(
                "GET", f"{ESI}/universe/constellations/{int(data['constellation_id'])}/"
            )
            if group.get("region_id") == POCHVEN:
                return data["name"], str(group["name"]).removeprefix("Krai ").strip()
            region = await self._json("GET", f"{ESI}/universe/regions/{int(group['region_id'])}/")
            return data["name"], region["name"]

    async def names(self, ids: list[int]) -> dict[int, str]:
        found = {}
        for start in range(0, len(ids), NAMES_CHUNK):
            chunk = ids[start : start + NAMES_CHUNK]
            try:
                rows = await self._json("POST", ESI + "/universe/names/", chunk)
            except RuntimeError as exc:
                log.warning("Names of %s IDs unavailable (%s)", len(chunk), exc)
                continue
            for row in rows if isinstance(rows, list) else []:
                if _good(row, "id", int) and _good(row, "name", str):
                    found[row["id"]] = row["name"]
        return found


def _good(row, key: str, kind: type) -> bool:
    """`row[key]` is there and of this type (bool is not an int here)."""
    return isinstance(row, dict) and type(row.get(key)) is kind


def _is_hash(value) -> bool:
    """A killmail hash goes into the ESI path: hex only, never `../` or `?` (audit 7)."""
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{1,64}", value) is not None


def _retry_after(headers) -> float:
    """Seconds ESI asks to wait (Retry-After), at most MAX_RETRY_AFTER; 0 when not said."""
    try:
        return min(float(headers.get("Retry-After", 0)), MAX_RETRY_AFTER)
    except (TypeError, ValueError):
        return 0.0


def _where(url: str) -> str:
    """Host and endpoint, without IDs: `esi.evetech.net /universe/ids/`."""
    host, _, path = url.split("://", 1)[-1].partition("/")
    path = "/" + "/".join(
        part for part in path.split("/") if part and not part.isdigit() and len(part) < 32
    )
    return f"{host} {path.removeprefix('/latest')}/"


def _cached_ids(folder: Path) -> dict[str, int]:
    """Character IDs the panel already looked up (`names.json`: id -> name)."""
    # names.json names corporations, alliances and systems too: one called like a listed
    # pilot must not answer for its character ID (audit 7, like 5B-2 in panel_names).
    others = read_json(folder / "name-kinds.json").get("others")
    others = {i for i in others if type(i) is int} if isinstance(others, list) else set()
    found = {}
    for key, name in read_json(folder / "names.json").items():
        if not (str(key).isascii() and str(key).isdigit()) or not isinstance(name, str):
            continue
        if int(key) in others or not may_be_character(int(key)):
            continue
        found.setdefault(name.casefold(), int(key))
    return found


def peak_window(hours: list[float], kills: int | None = None) -> tuple[str, int | None]:
    """The shortest run of hours (over midnight too) holding PEAK_SHARE of the killmails,
    as the forum writes it (`20–23`, the end hour not included), and its share in percent.

    `hours` may be weighted (older killmails less); `kills` is the plain count, at least
    PROFILE_MIN_KILLS. Ties: more weight, then the earlier start. "all day" past 12 hours."""
    total = sum(hours) if len(hours) == 24 else 0
    count = round(total) if kills is None else kills
    if total <= 0 or count < PROFILE_MIN_KILLS:
        return "", None
    for length in range(PEAK_MIN_HOURS, PEAK_MAX_HOURS + 1):
        weight, start = max(
            (sum(hours[(s + i) % 24] for i in range(length)), -s) for s in range(24)
        )
        if weight >= PEAK_SHARE * total - 1e-9:
            return f"{-start:02d}–{(length - start) % 24:02d}", round(100 * weight / total)
    return ALL_DAY, None


def recency(when: int, now: int) -> float:
    """How much a killmail counts: half after PEAK_HALF_LIFE_DAYS."""
    return 0.5 ** (max(0, now - when) / DAY / PEAK_HALF_LIFE_DAYS)


def profile_peak(profile: dict) -> tuple[str, int | None]:
    """A character's own peak, from its stored hours (old profiles too)."""
    hours = profile.get("hours")
    if not isinstance(hours, list) or len(hours) != 24:
        return "", None
    return peak_window([float(h or 0) for h in hours], int(profile.get("kills") or 0))


def _fade_hours(entry: dict, now: int) -> None:
    """Older killmails count less: what the stored hours were worth then, worth now."""
    if isinstance(entry.get("hours"), list) and len(entry["hours"]) == 24:
        fade = recency(int(entry.get("hours_at") or now), now)
        entry.update(hours=[float(h or 0) * fade for h in entry["hours"]], hours_at=now)


def _add_hour(entry: dict, hour: int, weight: float, now: int) -> None:
    """One killmail more in a pilot's or pack's hours."""
    if not isinstance(entry.get("hours"), list) or len(entry["hours"]) != 24:
        entry.update(hours=[0.0] * 24, hours_n=0, hours_at=now)
    entry["hours"][hour] += weight
    entry["hours_n"] = int(entry.get("hours_n") or 0) + 1


def _set_peak(entry: dict) -> None:
    """A pilot's or pack's peak from its stored hours."""
    if isinstance(entry.get("hours"), list) and len(entry["hours"]) == 24:
        entry["hours"] = [round(h, 3) for h in entry["hours"]]
        kills = int(entry.get("hours_n") or 0)
        peak, share = peak_window(entry["hours"], kills)
        entry.update(peak=peak, peak_share=share, peak_kills=kills)


def count_hours(data: dict, pilots: dict, packs: dict, listed: dict, now: int, corp=None) -> None:
    """The killmail's hour for every listed pilot on it and for their packs, each once.

    `corp`: only the pilots flying for that corporation on it (history: a killmail in the
    lists of two corporations counts for each pilot once, whatever run reads it)."""
    when = _when(data)
    if when is None:
        return
    hour, weight = datetime.fromtimestamp(when, UTC).hour, recency(when, now)
    victim = data.get("victim") if isinstance(data.get("victim"), dict) else {}
    people = [victim, *(a for a in data.get("attackers") or [] if isinstance(a, dict))]
    counted: set = set()
    for person in people:
        char = person.get("character_id")
        if type(char) is not int or char not in listed or char in counted:
            continue
        if corp is not None and person.get("corporation_id") != corp:
            continue
        counted.add(char)
        _add_hour(pilots[str(char)], hour, weight, now)
        row = listed[char]
        key = pack_key(row["owner"], row["pack"])
        if key not in counted:
            counted.add(key)
            pack = packs.setdefault(key, {"owner": row["owner"], "pack": row["pack"]})
            _add_hour(pack, hour, weight, now)


def history_progress(history: dict, corps) -> dict:
    """For the page: corporations whose history is read, of all, and its killmails."""
    entries = [history.get(str(c)) or {} for c in corps]
    return {
        "corps": len(entries),
        "done": sum(1 for e in entries if e.get("done")),
        "kills": sum(int(e.get("kills") or 0) for e in entries),
    }


def known_peak(entry: dict) -> tuple[str, int | None, int]:
    """A pilot's or pack's peak from the corporations' killmails, when enough of them."""
    kills = entry.get("peak_kills") or 0
    if kills >= PROFILE_MIN_KILLS and entry.get("peak"):
        return str(entry["peak"]), entry.get("peak_share"), kills
    return "", None, 0


def _hours_of(peak: str) -> set[int]:
    try:
        start, end = (int(part) for part in peak.replace("-", "–").split("–"))
    except ValueError:
        return set()
    return {h % 24 for h in range(start, end if end > start else end + 24)}


def peaks_fit(one: str, other: str) -> bool:
    """False only when both are known and share no hour."""
    a, b = _hours_of(one), _hours_of(other)
    return not a or not b or bool(a & b)


def profile_of(char: int, mails: list[dict], now: int) -> dict:
    """Ships and hours of one character from its killmails (recent ones count more)."""
    ships: Counter = Counter()
    hours = [0.0] * 24
    kills = 0
    for data in mails:
        when = _when(data)
        if when is None:
            continue
        victim = data.get("victim") if isinstance(data.get("victim"), dict) else {}
        people = [victim, *(a for a in data.get("attackers") or [] if isinstance(a, dict))]
        me = next((x for x in people if x.get("character_id") == char), None)
        if me is None:
            continue
        hours[datetime.fromtimestamp(when, UTC).hour] += recency(when, now)
        kills += 1
        if type(me.get("ship_type_id")) is int:
            ships[me["ship_type_id"]] += 1
    peak, share = peak_window(hours, kills)
    return {
        "at": now,
        "kills": kills,
        "ships": [[ship, count] for ship, count in ships.most_common(6)],
        "hours": [round(h, 3) for h in hours],
        "peak": peak,
        "peak_share": share,
    }


def _when(data: dict) -> int | None:
    try:
        return int(datetime.fromisoformat(data["killmail_time"].replace("Z", "+00:00")).timestamp())
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def new_pack(entry: dict) -> bool:
    """The character flies in a group of unlisted characters, not as an alt of a listed pack:
    at least as many "own" killmails as killmails in the ship of the pack it was guessed for."""
    own = entry.get("own") or 0
    same = (entry.get("same") or {}).get(entry.get("guess"), 0)
    return own >= NEW_PACK_KILLS and own >= same


def pack_key(owner: str, pack: str) -> str:
    return f"{owner}|{pack}"


def corp_packs(review: dict) -> dict[int, tuple[str, str]]:
    """Whole corporations added as packs on the panel: {corp id: (owner, pack)}."""
    corps = review.get("corps")
    found = {}
    for key, entry in corps.items() if isinstance(corps, dict) else ():
        if re.fullmatch(r"[0-9]{1,18}", str(key)) and isinstance(entry, dict):
            owner, pack = str(entry.get("owner") or ""), str(entry.get("pack") or "")
            if owner and pack:
                found[int(key)] = (owner, pack)
    return found


class RosterWatch:
    def __init__(self, folder: Path, *, api_factory=WatchApi, alerts=None, clock=time.time):
        self.folder = Path(folder)
        self.api_factory = api_factory
        self.alerts = alerts
        self.clock = clock
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    def due(self) -> bool:
        state = read_json(self.folder / WATCH_FILE)
        retry = state.get("retry_at")
        if state.get("error") and isinstance(retry, (int, float)) and self.clock() >= retry:
            return True
        last = state.get("checked_at") or 0
        if not isinstance(last, (int, float)):
            last = 0
        asked = read_json(self.folder / REVIEW_FILE).get("check_at") or 0
        if isinstance(asked, (int, float)) and asked > last:
            return True
        now = datetime.fromtimestamp(self.clock(), UTC)
        today = now.replace(hour=RUN_HOUR_UTC, minute=0, second=0, microsecond=0).timestamp()
        return now.hour >= RUN_HOUR_UTC and last < today

    def history_due(self) -> bool:
        """Killmail history not read to the end yet: another share every HISTORY_EVERY."""
        state = read_json(self.folder / WATCH_FILE)
        progress = state.get("history_progress")
        if not isinstance(progress, dict) or state.get("running_since"):
            return False
        if int(progress.get("done") or 0) >= int(progress.get("corps") or 0):
            return False
        last = max(int(state.get("checked_at") or 0), int(state.get("history_at") or 0))
        return self.clock() - last >= HISTORY_EVERY

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await self._round()
            except Exception as exc:  # a bad state file or a full disk must not stop the bot
                log.warning("7.62 list check could not run (%s: %s)", type(exc).__name__, exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass

    async def _round(self) -> None:
        """One poll. Its errors are kept away from the bot (audit 2026-12-16): before,
        a damaged checked_at or a failed save here ended the worker and with it the bot."""
        if (self.folder / ROSTER_FORUM_FILE).exists() and self.due():
            try:
                await self._check_until_stopped()
            except Exception as exc:
                log.warning("7.62 list check failed (%s: %s)", type(exc).__name__, exc)
                # Try again at the next poll, not in a tight loop.
                state = read_json(self.folder / WATCH_FILE)
                day = int(self.clock()) // 86400
                if int(state.get("checked_at") or 0) // 86400 != day:
                    state["retries"] = 0  # a new day: its own retries
                state["checked_at"] = int(self.clock())
                state["error"] = f"{type(exc).__name__}: {exc}"[:200]
                state["running_since"] = None
                # The same day again after 30 min, 1 h and 2 h (fix plan, package 5).
                tries = int(state.get("retries") or 0) + 1
                state["retries"] = tries
                if tries <= len(RETRY_AFTER):
                    state["retry_at"] = int(self.clock()) + RETRY_AFTER[tries - 1]
                else:
                    state["retry_at"] = None
                write_json(self.folder / WATCH_FILE, state)
        elif (self.folder / ROSTER_FORUM_FILE).exists() and self.history_due():
            try:
                await self._check_until_stopped(self.history_round)
            except Exception as exc:
                log.warning("7.62 list history failed (%s: %s)", type(exc).__name__, exc)
                state = read_json(self.folder / WATCH_FILE)
                state["history_at"] = int(self.clock())  # not again before HISTORY_EVERY
                write_json(self.folder / WATCH_FILE, state)

    async def _check_until_stopped(self, job=None) -> None:
        """One check; stop() cancels it so closing the bot never waits for a whole check."""
        check = asyncio.ensure_future((job or self.check)())
        stop = asyncio.ensure_future(self._stop.wait())
        try:
            await asyncio.wait({check, stop}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            if not check.done():
                check.cancel()
                await asyncio.gather(check, return_exceptions=True)
                # Nothing of the stopped check is saved; it runs again after the restart.
                state = read_json(self.folder / WATCH_FILE)
                if state.get("running_since"):
                    state["running_since"] = None
                    write_json(self.folder / WATCH_FILE, state)
                log.info("7.62 list check stopped before it finished")
        if not check.cancelled():
            check.result()

    def members(self) -> list[dict]:
        """The listed characters: the forum, the ones added on the panel and by the bot."""
        rows = pack_rows(read_json(self.folder / ROSTER_FORUM_FILE).get("threads") or [])
        known = {row["name"].casefold() for row in rows}
        review = read_json(self.folder / REVIEW_FILE)
        ignored = {str(i) for i in review.get("ignored") or []}
        # Taken back on the panel ("Undo"): waits for a decision again (2026-12-04).
        ignored |= {str(i) for i in review.get("returned") or {}}
        auto = read_json(self.folder / WATCH_FILE).get("auto") or {}
        added = {k: v for k, v in auto.items() if k not in ignored} | (review.get("added") or {})
        for key, entry in added.items():
            if isinstance(entry, dict) and str(entry.get("name", "")).casefold() not in known:
                known.add(str(entry.get("name", "")).casefold())
                rows.append(
                    {
                        "name": str(entry.get("name")),
                        "owner": str(entry.get("owner", "")),
                        "pack": str(entry.get("pack", "")),
                        "corp_id": entry.get("corp_id"),
                        "id": int(key) if str(key).isdigit() else None,
                        "status": "active",
                    }
                )
        return apply_moves(rows, review.get("moved"))

    async def check(self) -> dict:
        now = int(self.clock())
        rows = self.members()
        state = read_json(self.folder / WATCH_FILE)
        first = not state.get("pilots")
        # The panel shows "checking now" instead of the last result while this runs.
        write_json(self.folder / WATCH_FILE, {**state, "running_since": now})
        pilots: dict = state.get("pilots") or {}
        packs: dict = state.get("packs") or {}
        new: dict = state.get("new") or {}
        cursor: dict = state.get("cursor") or {}
        # Killmails ESI did not return, read again next time by ID (audit 3, M9): moving the
        # cursor back read the good ones again and counted their pilots twice.
        retry: dict = state.get("kill_retry") or {}
        review = read_json(self.folder / REVIEW_FILE)
        ignored = {str(i) for i in review.get("ignored") or []}
        returned = {str(i) for i in review.get("returned") or {}}
        whole_corps = corp_packs(review)
        auto: dict = {
            k: v for k, v in (state.get("auto") or {}).items() if k not in ignored | returned
        }
        profiles: dict = state.get("profiles") or {}
        changes: list[dict] = []
        # New scoring rules: read the corporations' killmails again, quietly.
        rescore = not first and state.get("scoring") != SCORING
        history: dict = state.get("history") or {}
        if rescore:
            new, cursor, retry, history = {}, {}, {}, {}
            for pack in packs.values():
                pack.pop("hunts", None)  # read again with the killmails
        hunts: dict[str, dict] = {}  # pack key -> {kill id: system id}, this check

        async with self.api_factory() as api:
            by_name = {p.get("name", "").casefold(): int(i) for i, p in pilots.items()}
            missing = [
                r["name"] for r in rows if not r.get("id") and r["name"].casefold() not in by_name
            ]
            if missing:
                cached = _cached_ids(self.folder)
                by_name.update(
                    {n.casefold(): cached[n.casefold()] for n in missing if n.casefold() in cached}
                )
                missing = [n for n in missing if n.casefold() not in by_name]
            if missing:
                by_name.update(await api.ids(missing))
            listed: dict[int, dict] = {}
            for row in rows:
                char = row.get("id") or by_name.get(row["name"].casefold())
                if char:
                    listed[int(char)] = row
            affiliation = await api.affiliation(sorted(listed))
            moved = []
            for char, row in listed.items():
                entry = pilots.setdefault(str(char), {})
                corp, alliance = affiliation.get(char, (entry.get("corp"), entry.get("alliance")))
                if entry.get("corp") and corp and corp != entry["corp"]:
                    moved.append((row, entry["corp"], corp))
                entry.update(
                    name=row["name"],
                    owner=row["owner"],
                    pack=row["pack"],
                    corp=corp,
                    alliance=alliance,
                    list_corp=row.get("corp_id"),
                )
            for key in [k for k in pilots if int(k) not in listed]:
                del pilots[key]  # taken off the list by hand
            for entry in [*pilots.values(), *packs.values()]:
                if rescore:  # the killmails are read again: their hours too
                    for field in ("hours", "hours_n", "hours_at"):
                        entry.pop(field, None)
                else:
                    _fade_hours(entry, now)
            for key in [k for k in new if int(k) in listed or k in ignored]:
                del new[key]  # added to the list or ignored on the panel

            # Killmails of the packs' corporations since the last check.
            corps = sorted(
                {r["corp_id"] for r in listed.values() if r.get("corp_id")} | set(whole_corps)
            )
            pack_corps = set(corps)
            seen_kills: set[int] = set()
            page_one: dict[int, list] = {}
            limit = FIRST_KILLS_PER_CORP if first else KILLS_PER_CORP
            labels = {
                f"{r['pack']} ({r['owner']})": (r["owner"], r["pack"], r.get("corp_id"))
                for r in listed.values()
            }
            for corp in corps:
                try:
                    kills = await api.corp_kills(corp)
                except Exception as exc:
                    log.info("zKillboard list of corporation %s unavailable (%s)", corp, exc)
                    continue
                start = int(cursor.get(str(corp)) or 0)
                fresh = [(k, h) for k, h in kills if k > start and k not in seen_kills][:limit]
                tries = {
                    int(item[0]): (item[1], int(item[2]))
                    for item in retry.get(str(corp)) or []
                    if isinstance(item, list) and len(item) == 3 and type(item[0]) is int
                }
                taken = {k for k, _ in fresh} | seen_kills
                again = [(k, h) for k, (h, _) in tries.items() if k not in taken]
                batch = fresh + again
                page_one[corp] = kills
                if str(corp) not in history:
                    # History: only what is older than the killmails read from now on.
                    read = [k for k, _ in kills if k > start][:limit]
                    history[str(corp)] = {"page": 1, "before": min(read, default=None), "kills": 0}
                if kills:
                    cursor[str(corp)] = max(start, max(k for k, _ in kills))
                details = await asyncio.gather(
                    *(api.killmail(k, h) for k, h in batch), return_exceptions=True
                )
                # Read again next time (a pilot seen only there is not lost, audit 2), by ID,
                # a few times at most; the ones read now are never read twice.
                failed = [
                    [k, h, tries.get(k, (h, 0))[1] + 1]
                    for (k, h), d in zip(batch, details, strict=True)
                    if not isinstance(d, dict) and tries.get(k, (h, 0))[1] + 1 < KILL_RETRIES
                ]
                if failed:
                    retry[str(corp)] = failed[-MAX_KILL_RETRY:]
                else:
                    retry.pop(str(corp), None)
                for (kill_id, _), data in zip(batch, details, strict=True):
                    seen_kills.add(kill_id)
                    if isinstance(data, dict):
                        try:
                            self._read_kill(
                                data, kill_id, pilots, packs, listed, pack_corps, ignored, new, now
                            )
                            self._read_hunt(data, kill_id, listed, hunts)
                        except (TypeError, AttributeError, KeyError, ValueError) as exc:
                            # One malformed killmail must not fail every check (audit 7).
                            log.info("Killmail %s skipped (%s)", kill_id, type(exc).__name__)

            # Pack status from the last time any of its members was seen.
            since = state.get("since") or now
            for row in listed.values():
                key = pack_key(row["owner"], row["pack"])
                packs.setdefault(key, {"owner": row["owner"], "pack": row["pack"]})
            for key, pack in packs.items():
                members = [p for p in pilots.values() if pack_key(p["owner"], p["pack"]) == key]
                if not members:
                    continue
                last = max((p.get("last_seen") or 0 for p in members), default=0)
                pack["last_seen"] = last or None
                if last and now - last < INACTIVE_DAYS * DAY:
                    status = "active"
                elif now - since >= INACTIVE_DAYS * DAY or last:
                    status = "inactive"
                else:
                    status = None  # not watched long enough: the forum's status stands
                if pack.get("status") and status and status != pack["status"]:
                    changes.append(
                        {
                            "kind": "pack",
                            "text": f"Pack {pack['pack']} ({pack['owner']}) is now {status}",
                        }
                    )
                pack["status"] = status

            pending = {item[0] for items in retry.values() for item in items if item}
            await self._read_history(
                api, history, corps, page_one, seen_kills | pending, pilots, packs, listed, now
            )
            # Peak hours of every pilot and pack, from the killmails read here.
            for entry in [*pilots.values(), *packs.values()]:
                _set_peak(entry)
            # The pack's own hours, else the forum's, decide if a character fits it.
            # (Characters added on the site carry no forum peak: the pack's other rows do.)
            pack_peaks = {
                f"{r['pack']} ({r['owner']})": r["peak"] for r in listed.values() if r.get("peak")
            }
            for owner, pack, _ in labels.values():
                peak = known_peak(packs.get(pack_key(owner, pack)) or {})[0]
                if peak:
                    pack_peaks[f"{pack} ({owner})"] = peak

            # Where each pack hunts: its part of Pochven (or region) and system.
            places: dict = state.get("places") or {}
            for key, seen in hunts.items():
                pack = packs.get(key)
                if pack is None:
                    continue
                kept = {**(pack.get("hunts") or {}), **{str(k): v for k, v in seen.items()}}
                newest = sorted(kept, key=int, reverse=True)[:PLACE_KILLS]
                pack["hunts"] = {k: kept[k] for k in newest}
            wanted_places = {
                str(sys)
                for pack in packs.values()
                for sys in (pack.get("hunts") or {}).values()
                if str(sys) not in places
            }
            for sys in sorted(wanted_places):
                try:
                    places[sys] = list(await api.place(int(sys)))
                except Exception as exc:
                    log.info("Where system %s is: unavailable (%s)", sys, exc)
            for pack in packs.values():
                pack.update(hunt_place(pack.get("hunts") or {}, places))

            # Names for the summary and the panel.
            corp_names = state.get("corp_names") or {}
            corps_now = {p.get("corp") for p in pilots.values()} | {
                n.get("corp") for n in new.values()
            }
            corps_now |= {c for _, a, b in moved for c in (a, b)}
            corps_now |= set(whole_corps)
            wanted = {c for c in corps_now if c and str(c) not in corp_names}
            wanted |= {int(k) for k, n in new.items() if not n.get("name")}
            names = await api.names(sorted(i for i in wanted if i)) if wanted else {}
            corp_names.update({str(k): v for k, v in names.items()})
            for key, entry in new.items():
                if not entry.get("name"):
                    entry["name"] = names.get(int(key), "")
                if entry.pop("is_new", False):
                    changes.append(
                        {
                            "kind": "new",
                            "text": f"New: {entry['name'] or key} in "
                            f"{corp_names.get(str(entry.get('corp')), entry.get('corp'))}"
                            + (f", flies with {entry['guess']}" if entry.get("guess") else ""),
                        }
                    )
            # The history of the characters that matter: added on the site, and likely alts.
            wanted_profiles = [k for k in [*(review.get("added") or {}), *auto] if k.isdigit()]
            wanted_profiles += sorted(
                (k for k, n in new.items() if max((n.get("same") or {}).values(), default=0)),
                key=lambda k: -max(new[k]["same"].values()),
            )
            stale = now - PROFILE_DAYS * DAY
            todo = [
                k
                for k in dict.fromkeys(wanted_profiles)
                if profiles.get(k, {}).get("at", 0) < stale
            ]
            for key in todo[:PROFILES_PER_RUN]:
                try:
                    kills = (await api.char_kills(int(key)))[:PROFILE_KILLS]
                except Exception as exc:
                    log.info("zKillboard history of character %s unavailable (%s)", key, exc)
                    continue
                details = await asyncio.gather(
                    *(api.killmail(k, h) for k, h in kills), return_exceptions=True
                )
                mails = [d for d in details if isinstance(d, dict)]
                if kills and not mails:  # ESI gave none of them: try again next check
                    log.info("Killmails of character %s unavailable", key)
                    continue
                profiles[key] = profile_of(int(key), mails, now)
            keep = set(new) | set(auto) | set(review.get("added") or {})
            profiles = {k: v for k, v in profiles.items() if k in keep}
            read_profiles = len(todo[:PROFILES_PER_RUN])

            # A whole corporation added as a pack: its characters go into that pack, always.
            for key, entry in list(new.items()):
                owner, pack = whole_corps.get(entry.get("corp"), (None, None))
                if pack is None or key in returned or not entry.get("name"):
                    continue
                auto[key] = {
                    "name": entry["name"],
                    "owner": owner,
                    "pack": pack,
                    "corp_id": entry["corp"],
                    "corp": corp_names.get(str(entry["corp"]), ""),
                    "kills": entry.get("kills", 0),
                    "at": now,
                }
                del new[key]
                changes.append(
                    {
                        "kind": "auto",
                        "text": f"Added with the corporation: {entry['name']} to {pack} ({owner})",
                    }
                )

            # Sure ones go on the list by themselves; an admin can switch this off.
            if review.get("auto", True) is not False:
                for key, entry in list(new.items()):
                    label = entry.get("guess")
                    owner, pack, corp = labels.get(label, (None, None, None))
                    same = (entry.get("same") or {}).get(label, 0)
                    if (
                        pack is None
                        # Taken back by an admin, or flies as a pack of its own: a person decides.
                        or key in returned
                        or new_pack(entry)
                        or same < AUTO_ADD_KILLS
                        or same < AUTO_ADD_SHARE * entry.get("kills", 0)
                        or not entry.get("name")
                        or (corp and entry.get("corp") != corp)
                        # Plays at other hours than the pack: somebody else's character.
                        or not peaks_fit(
                            profile_peak(profiles.get(key, {}))[0], pack_peaks.get(label, "")
                        )
                    ):
                        continue
                    auto[key] = {
                        "name": entry["name"],
                        "owner": owner,
                        "pack": pack,
                        "corp_id": entry.get("corp"),
                        "corp": corp_names.get(str(entry.get("corp")), ""),
                        "kills": same,
                        "at": now,
                    }
                    del new[key]
                    changes.append(
                        {
                            "kind": "auto",
                            "text": f"Added automatically: {entry['name']} to {label}, "
                            f"{same} killmails together in the same ship",
                        }
                    )
            for row, before, after in moved:
                changes.append(
                    {
                        "kind": "moved",
                        "text": f"{row['name']} ({row['owner']} · {row['pack']}) left "
                        f"{corp_names.get(str(before), before)} → "
                        f"{corp_names.get(str(after), after)}",
                    }
                )

        first_note = None
        if first:
            # The first check sets the starting point; no flood of "news".
            changes = [c for c in changes if c["kind"] == "auto"]
            first_note = (
                f"First check done: {len(listed)} pilots, {len(seen_kills)} killmails read, "
                f"{len(new)} characters of the packs' corporations to check (7.62 list tab). "
                "From now on you get the changes once a day."
            )
        elif rescore:
            changes = [c for c in changes if c["kind"] != "new"]
        for change in changes:
            change["at"] = now
        state.update(
            checked_at=now,
            running_since=None,
            since=since,
            error=None,
            retries=0,
            retry_at=None,
            pilots=pilots,
            packs=packs,
            new=dict(
                sorted(new.items(), key=lambda item: -(item[1].get("last_seen") or 0))[:MAX_NEW]
            ),
            auto=auto,
            profiles=profiles,
            scoring=SCORING,
            history=history,
            history_progress=history_progress(history, corps),
            cursor=cursor,
            kill_retry={c: r for c, r in retry.items() if c in {str(x) for x in pack_corps}},
            corp_names=corp_names,
            places=places,
            changes=(changes + (state.get("changes") or []))[:MAX_CHANGES],
            last_run={
                "kills": len(seen_kills),
                "pilots": len(listed),
                "first": first,
                "profiles": read_profiles,
                "profiles_waiting": max(0, len(todo) - PROFILES_PER_RUN),
            },
        )
        write_json(self.folder / WATCH_FILE, state)
        log.info(
            "7.62 list checked: %s pilots, %s killmails, %s changes",
            len(listed),
            len(seen_kills),
            len(changes),
        )
        text = summary(changes) if changes else first_note
        if text and self.alerts is not None and self.alerts.enabled:
            await self.alerts.send(
                "roster-check",
                text,
                prefix="📋 **7.62 list** —",
                channel_id=self.alerts.list_channel_id,
            )
        return state

    async def history_round(self) -> None:
        """Between the daily checks: the next share of the killmail history, hours only."""
        now = int(self.clock())
        state = read_json(self.folder / WATCH_FILE)
        pilots: dict = state.get("pilots") or {}
        packs: dict = state.get("packs") or {}
        history: dict = state.get("history") or {}
        listed = {
            int(k): p
            for k, p in pilots.items()
            if str(k).isdigit() and isinstance(p, dict) and "owner" in p and "pack" in p
        }
        corps = sorted(
            {p["list_corp"] for p in listed.values() if p.get("list_corp")}
            | set(corp_packs(read_json(self.folder / REVIEW_FILE)))
        )
        retry = state.get("kill_retry") or {}
        pending = {item[0] for items in retry.values() for item in items if item}
        for entry in [*pilots.values(), *packs.values()]:
            _fade_hours(entry, now)
        async with self.api_factory() as api:
            await self._read_history(api, history, corps, {}, pending, pilots, packs, listed, now)
        for entry in [*pilots.values(), *packs.values()]:
            _set_peak(entry)
        state.update(
            pilots=pilots,
            packs=packs,
            history=history,
            history_progress=history_progress(history, corps),
            history_at=now,
        )
        write_json(self.folder / WATCH_FILE, state)

    @staticmethod
    async def _read_history(api, history, corps, page_one, skip, pilots, packs, listed, now):
        """Older pages of each pack corporation, newest first, until HISTORY_DAYS back, an
        empty page or HISTORY_PAGES; at most HISTORY_KILLS_PER_RUN killmails a run. Hours
        only: no candidates, changes, last seen or hunts. `skip`: read already this run."""
        budget = HISTORY_KILLS_PER_RUN
        oldest = now - HISTORY_DAYS * DAY
        fetched: dict = {}  # a killmail in two corporations' lists is asked for once
        for corp in corps:
            entry = history.get(str(corp))
            while entry is not None and not entry.get("done") and budget > 0:
                page = int(entry.get("page") or 1)
                if page > HISTORY_PAGES:
                    entry["done"] = True
                    break
                try:
                    kills = (
                        page_one[corp]
                        if page == 1 and corp in page_one
                        else (await api.corp_kills(corp, page))
                    )
                except Exception as exc:
                    log.info("zKillboard history of corporation %s unavailable (%s)", corp, exc)
                    break
                if not kills:
                    entry["done"] = True
                    break
                # Below what the daily reading counts and below what history read before
                # (new killmails push the older ones onto later pages).
                bound = min((b for b in (entry.get("before"), entry.get("low")) if b), default=None)
                wanted = [
                    (k, h) for k, h in kills if (bound is None or k < bound) and k not in skip
                ]
                todo = wanted[:budget]
                ask = [(k, h) for k, h in todo if k not in fetched]
                budget -= len(ask)
                details = await asyncio.gather(
                    *(api.killmail(k, h) for k, h in ask), return_exceptions=True
                )
                fetched.update({k: d for (k, _), d in zip(ask, details, strict=True)})
                too_old = False
                for kill_id, _ in todo:
                    data = fetched[kill_id]
                    entry["low"] = min(kill_id, entry.get("low") or kill_id)
                    when = _when(data) if isinstance(data, dict) else None
                    if when is None:
                        continue  # not returned by ESI: skipped
                    if when < oldest:
                        too_old = True
                    else:
                        try:
                            count_hours(data, pilots, packs, listed, now, corp)
                            entry["kills"] = int(entry.get("kills") or 0) + 1
                        except (TypeError, AttributeError, KeyError, ValueError) as exc:
                            log.info("Killmail %s skipped (%s)", kill_id, type(exc).__name__)
                if too_old:
                    entry["done"] = True
                elif len(todo) == len(wanted):
                    entry["page"] = page + 1  # else the same page again next run

    @staticmethod
    def _read_hunt(data, kill_id, listed, hunts) -> None:
        """A killmail on which 2+ listed pilots of one pack attacked: where it happened."""
        system = data.get("solar_system_id")
        if type(system) is not int:
            return
        count: Counter = Counter()
        for person in data.get("attackers") or []:
            row = listed.get(person.get("character_id")) if isinstance(person, dict) else None
            if row is not None:
                count[pack_key(row["owner"], row["pack"])] += 1
        for key, members in count.items():
            if members >= PACK_MEMBERS:
                hunts.setdefault(key, {})[kill_id] = system

    def _read_kill(
        self, data, kill_id, pilots, packs, listed, pack_corps, ignored, new, now
    ) -> None:
        when = _when(data)
        if when is None:
            return
        count_hours(data, pilots, packs, listed, now)
        victim = data.get("victim") if isinstance(data.get("victim"), dict) else {}
        attackers = [a for a in data.get("attackers") or [] if isinstance(a, dict)]
        people = [victim, *attackers]
        # The packs that attacked here together, with the ships their pilots flew.
        fleets: dict[str, Counter] = {}
        for person in attackers:
            row = listed.get(person.get("character_id"))
            if row is not None:
                label = f"{row['pack']} ({row['owner']})"
                fleets.setdefault(label, Counter())[person.get("ship_type_id")] += 1
        listed_here = sum(sum(v.values()) for v in fleets.values())
        fleets = {k: v for k, v in fleets.items() if sum(v.values()) >= PACK_MEMBERS}
        attacking = {a.get("character_id") for a in attackers}
        # Unlisted characters of the packs' corporations attacking here: a new pack when
        # there are enough of them and they outnumber the listed pilots (2026-12-04).
        crew = {
            str(a.get("character_id"))
            for a in attackers
            if type(a.get("character_id")) is int
            and a.get("character_id") not in listed
            and a.get("corporation_id") in pack_corps
            and str(a.get("character_id")) not in ignored
        }
        own = len(crew) >= NEW_PACK_MEMBERS and len(crew) > listed_here
        for person in people:
            char = person.get("character_id")
            if type(char) is not int:
                continue
            ship = person.get("ship_type_id")
            if char in listed:
                entry = pilots[str(char)]
                if when >= (entry.get("last_seen") or 0):
                    entry.update(last_seen=when, ship=ship, kill=kill_id)
            elif person.get("corporation_id") in pack_corps and str(char) not in ignored:
                entry = new.get(str(char))
                if entry is None:
                    entry = new[str(char)] = {"first_seen": when, "kills": 0, "is_new": True}
                entry["kills"] += 1
                entry["corp"] = person.get("corporation_id")
                if when >= (entry.get("last_seen") or 0):
                    entry.update(last_seen=when, ship=ship, kill=kill_id)
                if char in attacking and own:
                    entry["own"] = entry.get("own", 0) + 1
                    mates = Counter(entry.get("crew") or {})
                    mates.update(c for c in crew if c != str(char))
                    entry["crew"] = dict(mates.most_common(CREW_KEEP))
                if char in attacking:
                    for label, ships in fleets.items():
                        together = entry.setdefault("with", {})
                        together[label] = together.get(label, 0) + 1
                        if ship is not None and ship == ships.most_common(1)[0][0]:
                            same = entry.setdefault("same", {})
                            same[label] = same.get(label, 0) + 1
                if entry.get("with"):
                    same = entry.get("same") or {}
                    entry["guess"] = max(
                        entry["with"], key=lambda k: (same.get(k, 0), entry["with"][k])
                    )


def hunt_place(hunts: dict, places: dict) -> dict:
    """The pack's usual part of space and system, with how many of its killmails they hold."""
    systems = Counter(str(sys) for sys in hunts.values())
    areas: Counter = Counter()
    for sys, count in systems.items():
        if sys in places:
            areas[places[sys][1]] += count
    total = sum(systems.values())
    if not total or not areas:
        return {"area": None, "system": None, "hunt_kills": total}
    area, in_area = areas.most_common(1)[0]
    system = next((s for s, _ in systems.most_common() if s in places), None)
    return {
        "area": area,
        "area_kills": in_area,
        "system": places[system][0] if system else None,
        "system_kills": systems[system] if system else 0,
        "hunt_kills": total,
    }


def summary(changes: list[dict]) -> str:
    counts = Counter(c["kind"] for c in changes)
    head = ", ".join(
        f"{counts[k]} {label}"
        for k, label in (
            ("auto", "added automatically"),
            ("new", "new"),
            ("moved", "left their corp"),
            ("pack", "pack status"),
        )
        if counts[k]
    )
    lines = [head + ". Details on the 7.62 list (new characters to check)."]
    for change in changes[:15]:
        lines.append("• " + change["text"])
    if len(changes) > 15:
        lines.append(f"… and {len(changes) - 15} more on the site.")
    return "\n".join(lines)
