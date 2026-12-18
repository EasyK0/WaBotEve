"""7.62 list pilots on a Pochven killmail: one short post in the 7.62 list alerts channel (2.4.0).

At most one post per pack and system per 30 minutes (the admin alerts' cooldown), so a fight
does not flood the channel. Nothing here may slow or stop the killfeed: the list is read from the
roster check's file only when it changes, and every error is logged and dropped.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from wabot.panel_link import read_json

log = logging.getLogger(__name__)
WATCH_FILE = "roster-watch.json"  # written by the daily 7.62 list check (roster_watch.py)
PREFIX = "📋 **7.62 in Pochven** —"
MAX_SHIPS_SHOWN = 6


class ListSightings:
    def __init__(self, folder: Path, alerts, names) -> None:
        self.folder = Path(folder)
        self.alerts = alerts
        # async (kind, id) -> name or None, the killfeed's cached ESI names.
        self.names = names
        self._stamp = None
        self._pilots: dict[int, tuple[str, str, str]] = {}
        self._tasks: set[asyncio.Task] = set()

    @property
    def active(self) -> bool:
        alerts = self.alerts
        return bool(alerts is not None and alerts.list_pochven and alerts.list_channel_id)

    def pilots(self) -> dict[int, tuple[str, str, str]]:
        """Character ID -> (name, owner, pack) of the listed pilots, read again on a change."""
        path = self.folder / WATCH_FILE
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return {}
        if stamp != self._stamp:
            pilots = {}
            for key, entry in (read_json(path).get("pilots") or {}).items():
                if str(key).isdigit() and isinstance(entry, dict):
                    name = str(entry.get("name") or key)
                    pack = str(entry.get("pack") or name)
                    pilots[int(key)] = (name, str(entry.get("owner") or ""), pack)
            self._pilots, self._stamp = pilots, stamp
        return self._pilots

    def matches(self, data: dict) -> list[dict]:
        """One entry per listed pack on the killmail: its pilots and whether it is their loss."""
        pilots = self.pilots()
        if not pilots:
            return []
        victim = data.get("victim") or {}
        packs: dict[str, dict] = {}
        parties = [(victim, True)] + [(a, False) for a in data.get("attackers") or []]
        for party, is_victim in parties:
            if not isinstance(party, dict):
                continue
            listed = pilots.get(party.get("character_id"))
            if listed is None:
                continue
            name, owner, pack = listed
            entry = packs.setdefault(
                pack, {"pack": pack, "owner": owner, "loss": False, "pilots": []}
            )
            entry["loss"] = entry["loss"] or is_victim
            entry["pilots"].append((name, party.get("ship_type_id")))
        return list(packs.values())

    def check(self, kill: dict, data: dict) -> None:
        """Called by the killfeed for every live Pochven killmail; never waits, never raises."""
        if not self.active:
            return
        try:
            found = self.matches(data)
        except Exception as exc:
            log.warning("7.62 list sighting skipped (%s)", type(exc).__name__)
            return
        for entry in found:
            task = asyncio.create_task(self._post(kill, entry), name="list-sighting")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _post(self, kill: dict, entry: dict) -> None:
        try:
            system = await self.names("system", kill["system"]) or str(kill["system"])
            ships = []
            for name, ship in entry["pilots"][:MAX_SHIPS_SHOWN]:
                ship_name = await self.names("type", ship) if ship else None
                ships.append(f"{name} ({ship_name})" if ship_name else name)
            more = len(entry["pilots"]) - MAX_SHIPS_SHOWN
            if more > 0:
                ships.append(f"+{more}")
            who = f"{entry['owner']} · {entry['pack']}" if entry["owner"] else entry["pack"]
            side = "🔴 LOSS" if entry["loss"] else "🟢 KILL"
            when = datetime.fromtimestamp(kill["time"], UTC).strftime("%H:%M")
            count = len(entry["pilots"])
            text = (
                f"**{who}** in **{system}**: {side} for them, {count} "
                f"pilot{'s' if count != 1 else ''} on it: {', '.join(ships)} · {when} EVE · "
                f"https://zkillboard.com/kill/{kill['id']}/"
            )
            await self.alerts.send(
                f"sighting:{entry['pack'].casefold()}:{kill['system']}",
                text,
                prefix=PREFIX,
                channel_id=self.alerts.list_channel_id,
                direct=False,
            )
        except Exception as exc:
            log.warning("7.62 list sighting not posted (%s)", type(exc).__name__)

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
