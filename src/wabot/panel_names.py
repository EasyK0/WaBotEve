"""Names for the IDs on the panel's killboard (1.14.0).

Killmails carry only IDs. Ships and weapons come from the local EVE item
catalog; pilots, corporations, alliances and systems from ESI's bulk
`/universe/names/` call. Names are kept in `names.json` next to the panel files,
so each ID is looked up once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

from wabot.desktop_support import atomic_write

log = logging.getLogger(__name__)

NAMES_URL = "https://esi.evetech.net/latest/universe/names/"
IDS_URL = "https://esi.evetech.net/latest/universe/ids/"
IDS_CHUNK = 500
CHUNK = 1000
MAX_CACHED = 50_000
RETRY_SECONDS = 60
CURRENT_MAX_AGE = 6 * 3600  # how old a "current name" may get before ESI is asked again
UNKNOWN_ID_SECONDS = 3600  # an ID ESI does not know is asked again after this
UNKNOWN_KEPT = 20_000  # audit 7 (7C-2): past this, entries whose hour ran out go
# ID ranges that never hold characters (factions, NPC corporations, map, player
# corporations and alliances). Used for names.json entries cached before the
# category was kept (audit 5, 5B-2).
NOT_CHARACTER_RANGES = (
    (500_000, 2_000_000),
    (10_000_000, 90_000_000),
    (98_000_000, 100_000_000),
)


class Names(dict):
    """`id -> name`, plus `categories` (`id -> ESI category`) when ESI sent them."""

    def __init__(self, *args, categories: dict | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.categories = categories or {}


def may_be_character(character_id: int) -> bool:
    return not any(low <= character_id < high for low, high in NOT_CHARACTER_RANGES)


class NamesNotFound(RuntimeError):
    """ESI answered 404: at least one ID in the call is not a valid one."""


async def post_names(ids: list[int]) -> dict[int, str]:
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=15),
        headers={"User-Agent": "Wabot-panel/1.14 (killboard names)"},
    ) as session:
        async with session.post(NAMES_URL, json=ids) as response:
            if response.status == 404:
                raise NamesNotFound("ESI names HTTP 404")
            if response.status != 200:
                raise RuntimeError(f"ESI names HTTP {response.status}")
            rows = await response.json()
    good = [
        row
        for row in rows
        if isinstance(row, dict) and type(row.get("id")) is int and isinstance(row.get("name"), str)
    ]
    return Names(
        {row["id"]: row["name"] for row in good},
        categories={
            row["id"]: row["category"] for row in good if isinstance(row.get("category"), str)
        },
    )


async def post_ids(names: list[str]) -> dict[str, int]:
    """Character IDs for exact character names (names ESI does not know are left out)."""
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=15),
        headers={"User-Agent": "Wabot-panel/1.14 (killboard names)"},
    ) as session:
        async with session.post(IDS_URL, json=names) as response:
            if response.status != 200:
                raise RuntimeError(f"ESI ids HTTP {response.status}")
            data = await response.json()
    rows = data.get("characters") if isinstance(data, dict) else None
    return {
        row["name"]: row["id"]
        for row in rows or []
        if isinstance(row, dict) and type(row.get("id")) is int and isinstance(row.get("name"), str)
    }


@dataclass
class NameCache:
    path: Path | None
    fetch: object = post_names
    fetch_ids: object = post_ids
    clock: object = time.time
    _unknown: dict = field(default_factory=dict)
    _names: dict | None = None
    _current: dict | None = None
    _others: set | None = None  # IDs ESI named as something other than a character
    _retry_at: float = 0.0
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def _load(self) -> dict:
        if self._names is None:
            self._names = {}
            if self.path is not None:
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    self._names = {
                        int(key): value for key, value in data.items() if isinstance(value, str)
                    }
                except (OSError, ValueError, AttributeError):
                    pass
        return self._names

    def _kinds_path(self) -> Path | None:
        return None if self.path is None else self.path.with_name("name-kinds.json")

    def _load_others(self) -> set:
        if self._others is None:
            self._others = set()
            path = self._kinds_path()
            if path is not None:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    self._others = {i for i in data.get("others", []) if type(i) is int}
                except (OSError, ValueError, AttributeError, TypeError):
                    pass
        return self._others

    def _note_categories(self, found) -> bool:
        """Remember which fetched IDs are not characters; True when that changed."""
        categories = getattr(found, "categories", None) or {}
        others = self._load_others()
        before = len(others)
        for key, category in categories.items():
            if category == "character":
                others.discard(key)
            else:
                others.add(key)
        return len(others) != before

    def _is_character(self, key: int) -> bool:
        return key not in self._load_others() and may_be_character(key)

    def known(self, ids) -> dict[int, str]:
        names = self._load()
        return {i: names[i] for i in ids if i in names}

    async def resolve(self, ids) -> dict[int, str]:
        """Names of these IDs; IDs ESI cannot name right now are left out."""
        wanted = {i for i in ids if type(i) is int and i > 0}
        async with self._lock:
            names = self._load()
            now = self.clock()
            missing = sorted(
                i
                for i in wanted - names.keys()
                if now - self._unknown.get(i, -1e12) > UNKNOWN_ID_SECONDS
            )
            if missing and now >= self._retry_at:
                found = {}
                try:
                    for start in range(0, len(missing), CHUNK):
                        found.update(await self._fetch_split(missing[start : start + CHUNK]))
                except Exception as exc:
                    log.info("Killboard names unavailable: %s", type(exc).__name__)
                    self._retry_at = self.clock() + RETRY_SECONDS
                if found:
                    names.update(found)
                    if len(names) > MAX_CACHED:
                        for key in list(names)[: len(names) - MAX_CACHED]:
                            del names[key]
                    self._save()
            return {i: names[i] for i in wanted if i in names}

    def _forget_unknown(self) -> None:
        """Audit 7 (7C-2): every name or ID ESI did not know stayed here until a restart;
        a forum post rewritten with new made-up names added up to 2000 each time."""
        if len(self._unknown) >= UNKNOWN_KEPT:
            now = self.clock()
            self._unknown = {
                key: at for key, at in self._unknown.items() if now - at <= UNKNOWN_ID_SECONDS
            }

    async def _fetch_split(self, ids: list[int]) -> dict[int, str]:
        """One bad ID (a wrong alliance ID in the config) makes ESI answer 404 for the
        whole call: halve the call until that ID is alone and remember it (audit 4)."""
        try:
            found = await self.fetch(ids)
            self._note_categories(found)
            return found
        except NamesNotFound:
            if len(ids) == 1:
                self._forget_unknown()
                self._unknown[ids[0]] = self.clock()
                return {}
        half = len(ids) // 2
        found = await self._fetch_split(ids[:half])
        found.update(await self._fetch_split(ids[half:]))
        return found

    def is_unknown(self, name: str) -> bool:
        """ESI answered that no character has this name (not just: it could not be asked)."""
        return name.casefold() in self._unknown

    async def character_ids(self, names) -> dict[str, int]:
        """IDs of character names; asks ESI once per unknown name (again after an hour)."""
        async with self._lock:
            # Only characters: a corporation, alliance or system named like the
            # pilot must not answer for it (audit 5, 5B-2).
            known = {
                value.casefold(): key
                for key, value in self._load().items()
                if self._is_character(key)
            }
            found, missing = {}, []
            for name in names:
                if name.casefold() in known:
                    found[name] = known[name.casefold()]
                elif self.clock() - self._unknown.get(name.casefold(), -1e12) > 3600:
                    missing.append(name)
            if missing and self.clock() >= self._retry_at:
                fetched = {}
                try:
                    for start in range(0, len(missing), IDS_CHUNK):
                        fetched.update(await self.fetch_ids(missing[start : start + IDS_CHUNK]))
                except Exception as exc:
                    log.info("Character IDs unavailable: %s", type(exc).__name__)
                    self._retry_at = self.clock() + RETRY_SECONDS
                    return found
                lookup = {name.casefold(): (name, i) for name, i in fetched.items()}
                self._forget_unknown()
                for name in missing:
                    hit = lookup.get(name.casefold())
                    if hit is None:
                        self._unknown[name.casefold()] = self.clock()
                        continue
                    found[name] = hit[1]
                    self._names[hit[1]] = hit[0]
                    self._load_others().discard(hit[1])
                if fetched:
                    self._save()
            return found

    def _current_path(self) -> Path | None:
        return None if self.path is None else self.path.with_name("current-names.json")

    def _load_current(self) -> dict:
        if self._current is None:
            self._current = {}
            path = self._current_path()
            if path is not None:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    self._current = {
                        int(key): (value[0], float(value[1]))
                        for key, value in data.items()
                        if isinstance(value, list)
                        and len(value) == 2
                        and isinstance(value[0], str)
                        and isinstance(value[1], (int, float))
                    }
                except (OSError, ValueError, AttributeError, TypeError):
                    pass
        return self._current

    async def current(self, ids, max_age: float = CURRENT_MAX_AGE) -> dict[int, str]:
        """The name each character has in EVE now (players can rename).

        `names.json` keeps the name an ID was first seen with, because the forum and
        the bot still find characters by that name. This is a separate, refreshed copy
        (`current-names.json`), asked again when older than `max_age`."""
        wanted = {i for i in ids if type(i) is int and i > 0}
        async with self._lock:
            current = self._load_current()
            now = self.clock()
            stale = sorted(
                i
                for i in wanted
                if now - current.get(i, ("", -1e12))[1] > max_age
                and now - self._unknown.get(i, -1e12) > UNKNOWN_ID_SECONDS
            )
            if stale and now >= self._retry_at:
                found = {}
                try:
                    # Split like resolve() (audit 6, 6C-2): one ID ESI does not know made
                    # every call fail, and the shared retry pause then also stopped the
                    # killboard names and the 7.62 character IDs.
                    for start in range(0, len(stale), CHUNK):
                        found.update(await self._fetch_split(stale[start : start + CHUNK]))
                except Exception as exc:
                    log.info("Current character names unavailable: %s", type(exc).__name__)
                    self._retry_at = now + RETRY_SECONDS
                if found:
                    for key, name in found.items():
                        current[key] = (name, now)
                    if len(current) > MAX_CACHED:
                        for key in list(current)[: len(current) - MAX_CACHED]:
                            del current[key]
                    self._save_current()
            return {i: current[i][0] for i in wanted if i in current}

    def _save_current(self) -> None:
        path = self._current_path()
        if path is None:
            return
        try:
            data = json.dumps({str(k): [v[0], v[1]] for k, v in self._current.items()}).encode()
            atomic_write(path, data)
        except OSError:
            pass

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            data = json.dumps({str(k): v for k, v in self._names.items()}).encode()
            atomic_write(self.path, data)
        except OSError:
            pass
        # names.json keeps its old `id -> name` shape (roster_watch reads it too);
        # the categories live beside it.
        others = self._load_others()
        others &= self._names.keys()
        path = self._kinds_path()
        try:
            atomic_write(path, json.dumps({"others": sorted(others)}).encode())
        except OSError:
            pass
