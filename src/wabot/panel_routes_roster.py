"""The 7.62 pilot list and the daily check's new characters."""

from __future__ import annotations

import asyncio
import re

from aiohttp import web

from wabot import panel_data, panel_link
from wabot.desktop_support import atomic_write
from wabot.panel_core import PANEL_ACCESS, error, json_body, plain_number
from wabot.roster_watch import (
    AUTO_ADD_KILLS,
    LIKELY_KILLS,
    NEW_PACK_KILLS,
    REVIEW_FILE,
    WATCH_FILE,
    corp_packs,
    known_peak,
    new_pack,
    peaks_fit,
    profile_peak,
)

ROSTER_CHECK_SECONDS = 30 * 60  # 7.62 "Check now" by someone who is not an admin
MAX_CORP_PACKS = 50  # whole corporations added as packs


class RosterRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    # The 7.62 pilot list (admins edit it, everyone with the Killboard sees it)

    def manual_roster(self) -> list[str]:
        if self.roster_path is None:
            return []
        try:
            return panel_data.parse_roster(self.roster_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []

    def forum_roster(self) -> dict:
        if self.link_folder is None:
            return {}
        return panel_link.read_json(self.link_folder / panel_link.ROSTER_FORUM_FILE)

    def roster_names(self) -> list[str]:
        names = self.manual_roster()
        known = {name.casefold() for name in names}
        threads = [t for t in self.forum_roster().get("threads") or [] if isinstance(t, dict)]
        added = [str(e.get("name", "")) for e in self.roster_extra().values()]
        for name in [*panel_data.forum_names(t.get("text") or "" for t in threads), *added]:
            if name and name.casefold() not in known:
                known.add(name.casefold())
                names.append(name)
        return names[: panel_data.ROSTER_LIMIT]

    # Daily 7.62 list check (the bot writes roster-watch.json) ----------------

    def roster_watch(self) -> dict:
        if self.link_folder is None:
            return {}
        return panel_link.read_json(self.link_folder / WATCH_FILE)

    def roster_review(self) -> dict:
        data = (
            {} if self.link_folder is None else panel_link.read_json(self.link_folder / REVIEW_FILE)
        )
        if not isinstance(data.get("added"), dict):
            data["added"] = {}
        if not isinstance(data.get("ignored"), list):
            data["ignored"] = []
        # Characters taken back from a pack ("Undo"), waiting for a decision again, and
        # empty packs an admin or editor removed from the site (2026-12-04).
        if not isinstance(data.get("returned"), dict):
            data["returned"] = {}
        if not isinstance(data.get("hidden_packs"), list):
            data["hidden_packs"] = []
        if not isinstance(data.get("banned_packs"), list):
            data["banned_packs"] = []
        if not isinstance(data.get("banned_owners"), list):
            data["banned_owners"] = []
        if not isinstance(data.get("corps"), dict):
            data["corps"] = {}
        return data

    def roster_auto(self) -> dict:
        """Characters the daily check added by itself and nobody took off again."""
        review = self.roster_review()
        ignored = {str(i) for i in review["ignored"]} | set(review["returned"])
        auto = self.roster_watch().get("auto") or {}
        return {k: v for k, v in auto.items() if isinstance(v, dict) and k not in ignored}

    def roster_profiles(self) -> dict:
        """What the daily check read about single characters, with ship names.

        {character id: {"ship", "also", "peak", "peak_share", "kills"}}"""
        raw = {
            k: v
            for k, v in (self.roster_watch().get("profiles") or {}).items()
            if isinstance(v, dict) and isinstance(v.get("ships"), list)
        }
        names = self._type_names({ship for v in raw.values() for ship, _ in v["ships"]})
        profiles = {}
        for key, entry in raw.items():
            total = max(1, entry.get("kills") or 0)
            ships = [(names.get(ship, ""), count) for ship, count in entry["ships"]]
            ships = [(name, count) for name, count in ships if name]
            # Worked out again from the hours: no old six-hour peak stays on the page.
            peak, share = profile_peak(entry)
            profiles[key] = {
                "ship": ships[0][0] if ships else "",
                # Like the forum's "also": other ships it flies a fair share of the time.
                "also": [name for name, count in ships[1:4] if count * 5 >= total],
                "peak": peak,
                "peak_share": share,
                "kills": entry.get("kills") or 0,
            }
        return profiles

    async def named_profiles(self) -> dict:
        """roster_profiles, after asking ESI for ships the item catalog does not know yet."""
        raw = (self.roster_watch().get("profiles") or {}).values()
        await self.type_names(
            {
                ship
                for v in raw
                if isinstance(v, dict) and isinstance(v.get("ships"), list)
                for ship, _ in v["ships"]
            }
        )
        return await asyncio.to_thread(self.roster_profiles)

    def roster_extra(self) -> dict:
        """Everything on the list that is not on the forum: added by the bot or by hand."""
        auto = {k: {**v, "auto": True} for k, v in self.roster_auto().items()}
        return auto | self.roster_review()["added"]

    def list_rows(self, moves: dict | None = None) -> list[dict]:
        """The forum's pilots plus the ones added from the daily check."""
        rows = panel_data.pack_rows(self.forum_roster().get("threads") or [])
        known = {row["name"].casefold() for row in rows}
        # A character added on the site gets what the forum says about its pack.
        packs: dict[tuple[str, str], dict] = {}
        for row in rows:
            packs.setdefault((row["owner"], row["pack"]), row)
        for entry in self.roster_extra().values():
            name = str(entry.get("name", ""))
            if not name or name.casefold() in known or len(rows) >= panel_data.ROSTER_LIMIT:
                continue
            known.add(name.casefold())
            owner, pack = str(entry.get("owner", ""))[:60], str(entry.get("pack", ""))[:60]
            like = packs.get((owner, pack), {})
            how = (
                f"Added automatically ({entry.get('kills', 0)} killmails with the pack)"
                if entry.get("auto")
                else "Added from the daily check"
            )
            rows.append(
                {
                    "name": name,
                    "owner": owner,
                    "note": " · ".join(part for part in (like.get("note"), how) if part)[:160],
                    "pack": pack,
                    "corp": like.get("corp") or str(entry.get("corp", ""))[:60],
                    "corp_id": like.get("corp_id") or entry.get("corp_id"),
                    "peak": like.get("peak", ""),
                    "ship": "",
                    "also": [],
                    "status": like.get("status", "active"),
                    "added": "auto" if entry.get("auto") else "hand",
                }
            )
        if moves is None:
            moves = self.roster_review().get("moved")
        rows = panel_data.apply_moves(rows, moves)
        # Packs an admin or editor marked banned on the site (2026-12-04); the forum stays.
        review = self.roster_review()
        banned = {str(k) for k in review["banned_packs"]}
        owners = {str(k) for k in review["banned_owners"]}  # the whole player, every pack
        for row in rows:
            if f"{row['owner']}|{row['pack']}" in banned:
                row["status"], row["banned_here"] = "banned", True
            if row["owner"] in owners:
                row["status"], row["banned_here"], row["owner_banned"] = "banned", True, True
        return rows

    async def roster(self, request: web.Request) -> web.Response:
        names = await asyncio.to_thread(self.roster_names)  # audit 6, 6A-5
        # The count of names not in EVE is over the 7.62 list's own rows: its parser skips
        # free-form forum lines (headings, notes) that roster_names still reads as names.
        listed = [row["name"] for row in await asyncio.to_thread(self.list_rows)]
        ids = await self.names.character_ids(names) if names and self.names is not None else {}
        forum = self.forum_roster()
        source = {}
        if self.link_folder is not None:
            source = panel_link.read_json(self.link_folder / panel_link.ROSTER_SOURCE_FILE)
        threads = [t for t in forum.get("threads") or [] if isinstance(t, dict)]
        # Pilots found in EVE first; names ESI does not know are probably not pilots.
        # Forum lines that are not EVE characters (headings, notes) are left out.
        manual = self.manual_roster()
        typed = {name.casefold() for name in manual}
        pilots = [
            {"name": name, "id": ids.get(name)}
            for name in names
            if ids.get(name) or name.casefold() in typed
        ]
        await self._add_current_names(pilots)
        return web.json_response(
            {
                "pilots": [p for p in pilots if p["id"]] + [p for p in pilots if not p["id"]],
                # Forum names ESI does not know: the 7.62 list shows them, this count does not.
                # Only names ESI answered for: while it is down, uncached pilots are not "unknown".
                "unknown": sum(
                    1
                    for name in listed
                    if not ids.get(name)
                    and name.casefold() not in typed
                    and self.names is not None
                    and self.names.is_unknown(name)
                ),
                "manual": manual,
                "forum": {
                    "channel_id": source.get("channel_id") or "",
                    "fetched_at": forum.get("fetched_at"),
                    "error": forum.get("error"),
                    "posts": [
                        {"title": str(t.get("title", ""))[:100], "text": str(t.get("text", ""))}
                        for t in threads
                    ],
                },
            }
        )

    async def _add_current_names(self, rows: list[dict]) -> None:
        """`now` = the character's name in EVE today, when it differs from the listed one.

        `name` stays the listed (forum) name: moving, adding and the post view use it."""
        if self.names is None:
            return
        ids = [row["id"] for row in rows if type(row.get("id")) is int]
        current = await self.names.current(ids) if ids else {}
        for row in rows:
            now = current.get(row.get("id"))
            if now and now.casefold() != str(row.get("name", "")).casefold():
                row["now"] = now

    async def list762(self, request: web.Request) -> web.Response:
        """Every character of the multibox forum with owner, pack, corporation and ship."""
        forum = self.forum_roster()
        rows = await asyncio.to_thread(self.list_rows)  # audit 6, 6A-5
        names = [row["name"] for row in rows]
        ids = await self.names.character_ids(names) if names and self.names is not None else {}
        watch = self.roster_watch()
        pilots = {
            str(p.get("name", "")).casefold(): p
            for p in (watch.get("pilots") or {}).values()
            if isinstance(p, dict)
        }
        packs = watch.get("packs") or {}
        corp_names = watch.get("corp_names") or {}
        ships = await self.type_names({p.get("ship") for p in pilots.values()})
        profiles = await self.named_profiles()
        extra_ids = {str(e.get("name", "")).casefold(): k for k, e in self.roster_extra().items()}
        for row in rows:
            row["id"] = ids.get(row["name"])
            # An added character is described from its own killmails, like the forum does.
            own = profiles.get(extra_ids.get(row["name"].casefold())) if row.get("added") else None
            if own:
                row["ship"], row["also"] = own["ship"], own["also"]
                row["analysed"] = own["kills"]
            seen = pilots.get(row["name"].casefold()) or {}
            pack = packs.get(f"{row['owner']}|{row['pack']}") or {}
            self._peak_of_row(row, own, seen, pack)
            row["last_seen"] = seen.get("last_seen")
            row["last_ship"] = ships.get(seen.get("ship"), "")
            row["kill"] = seen.get("kill")
            corp = seen.get("corp")
            row["corp_now_id"] = corp
            row["corp_now"] = corp_names.get(str(corp), "") if corp else ""
            row["left"] = bool(corp and row.get("corp_id") and corp != row["corp_id"])
            if row["status"] != "banned" and pack.get("status"):
                row["status"] = pack["status"]
            # Where the pack usually hunts (Veles / Svarog / Perun) and its usual system.
            for key in ("area", "area_kills", "system", "system_kills", "hunt_kills"):
                if pack.get(key):
                    row["hunt_" + key.removeprefix("hunt_")] = pack[key]
        await self._add_current_names(rows)
        week = int(self.clock()) - 7 * 86400
        changes = [
            c
            for c in watch.get("changes") or []
            if isinstance(c, dict) and (c.get("at") or 0) >= week
        ]
        posts = [
            {
                "id": str(t.get("id") or ""),
                "title": str(t.get("title") or "")[:100],
                "text": str(t.get("text") or ""),
            }
            for t in forum.get("threads") or []
            if isinstance(t, dict)
        ]
        return web.json_response(
            {
                "fetched_at": forum.get("fetched_at"),
                "pilots": rows,
                "posts": posts,
                "checked_at": watch.get("checked_at"),
                # Peak hours from the killmail history: how far the bot is.
                "history": watch.get("history_progress"),
                "changes": changes[:100],
                "hidden_packs": self.hidden_packs(rows),
            }
        )

    @staticmethod
    def _peak_of_row(row: dict, own: dict | None, seen: dict, pack: dict) -> None:
        """TZ of a pilot: its own killmail history, else the killmails the daily check read
        (the pilot's, then its pack's), else the forum. peak_from says which."""
        forum = row.get("peak") or ""
        pack_peak, pack_share, pack_kills = known_peak(pack)
        row["pack_peak"] = pack_peak or forum
        row["pack_peak_share"] = pack_share if pack_peak else None
        mine = known_peak(seen)
        for source, (peak, share, kills) in (
            ("own", (own["peak"], own["peak_share"], own["kills"]) if own else ("", None, 0)),
            ("pilot", mine),
            ("pack", (pack_peak, pack_share, pack_kills)),
        ):
            if peak:
                row.update(peak=peak, peak_share=share, peak_kills=kills, peak_from=source)
                return
        row.update(peak=forum, peak_share=None, peak_kills=None, peak_from="forum")

    def hidden_packs(self, rows: list[dict]) -> list[str]:
        """Removed empty packs ("owner|pack"); a pack that has pilots again shows again."""
        used = {f"{row['owner']}|{row['pack']}" for row in rows}
        return [str(k) for k in self.roster_review()["hidden_packs"] if str(k) not in used]

    async def roster_new(self, request: web.Request) -> web.Response:
        """Characters of the packs' corporations that are not on the list.

        For admins and roles with the "roster" right."""
        watch, review = self.roster_watch(), self.roster_review()
        done = {str(i) for i in review["ignored"]} | set(review["added"])
        corp_names = watch.get("corp_names") or {}
        waiting = self.roster_waiting(watch, review)
        new = [
            {
                "id": key,
                "name": entry.get("name") or "",
                "corp": corp_names.get(str(entry.get("corp")), ""),
                "corp_id": entry.get("corp"),
                "kills": entry.get("kills", 0),
                "together": (entry.get("with") or {}).get(entry.get("guess"), 0),
                "same": (entry.get("same") or {}).get(entry.get("guess"), 0),
                "first_seen": entry.get("first_seen"),
                "last_seen": entry.get("last_seen"),
                "kill": entry.get("kill"),
                "guess": entry.get("guess") or "",
                "own": entry.get("own", 0),
                "new_pack": new_pack(entry),
                "returned": key in review["returned"],
            }
            for key, entry in waiting.items()
            if key not in done
        ]
        profiles = await self.named_profiles()
        rows = await asyncio.to_thread(self.list_rows)  # audit 6, 6A-5
        packs = watch.get("packs") or {}
        pack_peaks = {}
        for row in rows:
            peak, share, _ = known_peak(packs.get(f"{row['owner']}|{row['pack']}") or {})
            if peak or row["peak"]:
                pack_peaks[f"{row['pack']} ({row['owner']})"] = (
                    (peak, share) if peak else (row["peak"], None)
                )
        for item in new:
            own = profiles.get(item["id"]) or {}
            item["ship"], item["also"] = own.get("ship", ""), own.get("also", [])
            item["peak"], item["analysed"] = own.get("peak", ""), own.get("kills", 0)
            item["peak_share"] = own.get("peak_share")
            item["pack_peak"], item["pack_peak_share"] = pack_peaks.get(item["guess"], ("", None))
            item["peak_fits"] = peaks_fit(item["peak"], item["pack_peak"])
        for item in new:
            # A possible new pack is never "likely" for the pack it was guessed for: adding
            # all likely alts would put it into the owner's old pack (2026-12-04).
            item["likely"] = item["same"] >= LIKELY_KILLS and not item["new_pack"]
        new.sort(key=lambda item: (-item["same"], -item["together"], -(item["last_seen"] or 0)))
        groups = self.new_pack_groups(waiting, {item["id"] for item in new if item["new_pack"]})
        for item in new:
            item["group"] = groups.get(item["id"], "")
        auto = [
            {
                "id": key,
                "name": entry.get("name") or "",
                "owner": entry.get("owner") or "",
                "pack": entry.get("pack") or "",
                "corp": entry.get("corp") or "",
                "kills": entry.get("kills", 0),
                "at": entry.get("at"),
            }
            for key, entry in self.roster_auto().items()
        ]
        auto.sort(key=lambda item: -(item["at"] or 0))
        pack_corps: dict[tuple[str, str], int | None] = {}
        for row in rows:
            if row["pack"]:
                key = (row["owner"], row["pack"])
                pack_corps[key] = pack_corps.get(key) or row.get("corp_id")
        packs = sorted(pack_corps)
        # Added by hand, newest first: a wrong pack can be taken back (2026-12-04).
        added = [
            {
                "id": key,
                "name": entry.get("name") or "",
                "owner": entry.get("owner") or "",
                "pack": entry.get("pack") or "",
                "corp": entry.get("corp") or "",
                "at": entry.get("at"),
            }
            for key, entry in review["added"].items()
            if isinstance(entry, dict)
        ]
        added.sort(key=lambda item: -(item["at"] or 0))
        # New groups first in the list: the possible new packs are shown together.
        shown = new[:300]
        shown += [i for i in new[300:] if i["group"]][:200]
        return web.json_response(
            {
                "new": shown,
                "added": added[:100],
                "added_total": len(added),
                "owners": sorted({o for o, _ in packs}, key=str.casefold),
                "new_pack_kills": NEW_PACK_KILLS,
                "total": len(new),
                "auto": auto[:300],
                "auto_on": review.get("auto", True) is not False,
                "auto_kills": AUTO_ADD_KILLS,
                "likely_kills": LIKELY_KILLS,
                "packs": [{"owner": o, "pack": p, "corp_id": pack_corps[(o, p)]} for o, p in packs],
                "checked_at": watch.get("checked_at"),
                "error": watch.get("error"),
                "last_run": watch.get("last_run"),
                # A check the bot did not finish (it stopped meanwhile) is not "running".
                "running_since": watch.get("running_since") if self.bot_alive() else None,
                "requested_at": review.get("check_at"),
                "corps": [
                    {
                        "corp_id": corp,
                        "corp": corp_names.get(str(corp), ""),
                        "owner": owner,
                        "pack": pack,
                    }
                    for corp, (owner, pack) in sorted(
                        corp_packs(review).items(), key=lambda item: item[1]
                    )
                ],
            }
        )

    def roster_waiting(self, watch: dict | None = None, review: dict | None = None) -> dict:
        """Characters waiting for a decision: the check's new ones, plus the ones taken back
        from a pack ("Undo") as they were when added (the check forgets listed ones)."""
        watch = self.roster_watch() if watch is None else watch
        review = self.roster_review() if review is None else review
        waiting = {str(k): v for k, v in (watch.get("new") or {}).items() if isinstance(v, dict)}
        for key, entry in review["returned"].items():
            if isinstance(entry, dict) and str(key) not in waiting:
                waiting[str(key)] = entry
        return waiting

    @staticmethod
    def new_pack_groups(waiting: dict, flagged: set[str]) -> dict[str, str]:
        """Possible new packs: flagged characters that attacked together (2+ killmails)
        are one group. {character id: group id (the smallest id in it)}."""
        parent = {key: key for key in flagged}

        def root(key: str) -> str:
            while parent[key] != key:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        for key in flagged:
            for mate, count in (waiting.get(key, {}).get("crew") or {}).items():
                if mate in parent and isinstance(count, int) and count >= 2:
                    a, b = root(key), root(mate)
                    if a != b:
                        parent[max(a, b, key=int)] = min(a, b, key=int)
        return {key: root(key) for key in flagged}

    def _added_entry(self, entry: dict, name: str, owner: str, pack: str, corp_names) -> dict:
        """One character put into a pack on the panel. `from` keeps what the check knew,
        so "Undo" puts it back on the waiting list as it was (2026-12-04)."""
        keep = ("name", "corp", "kills", "with", "same", "guess", "own", "crew")
        keep += ("first_seen", "last_seen", "kill", "ship")
        if "owner" in entry:  # one the bot added by itself: it has the corporation's name
            corp_id, corp, came = entry.get("corp_id"), str(entry.get("corp") or ""), {}
        else:
            corp_id, corp = entry.get("corp"), corp_names.get(str(entry.get("corp")), "")
            came = {k: entry[k] for k in keep if k in entry}
        return {
            "name": name,
            "owner": owner,
            "pack": pack,
            "corp_id": corp_id,
            "corp": corp,
            "at": int(self.clock()),
            "from": came,
        }

    async def _roster_undo(self, request: web.Request, char: str, review: dict) -> web.Response:
        """Take a character added on the site (by hand or by the bot) back out of its pack:
        it waits for a decision again, with what the check knew about it (2026-12-04)."""
        if not plain_number(char):
            return error("That character was not added on the site.", 404)
        if isinstance(review["added"].get(char), dict):
            entry = review["added"].pop(char)
            back = dict(entry.get("from") or {}) if isinstance(entry.get("from"), dict) else {}
            back.setdefault("name", entry.get("name") or "")
            back.setdefault("corp", entry.get("corp_id"))
            back.setdefault("kills", 0)
        elif isinstance(self.roster_auto().get(char), dict):
            entry = self.roster_auto()[char]
            label = f"{entry.get('pack', '')} ({entry.get('owner', '')})"
            kills = entry.get("kills") if isinstance(entry.get("kills"), int) else 0
            back = {
                "name": entry.get("name") or "",
                "corp": entry.get("corp_id"),
                "kills": kills,
                "with": {label: kills},
                "same": {label: kills},
                "guess": label,
            }
        else:
            return error("That character was not added on the site.", 404)
        name = str(entry.get("name") or char)
        moved = review.get("moved")
        if isinstance(moved, dict):
            moved.pop(name.casefold(), None)  # a drag after adding goes with it
        review["returned"][char] = {**back, "returned_at": int(self.clock())}
        if len(review["returned"]) > 2000:
            newest = sorted(
                review["returned"].items(), key=lambda kv: -(kv[1].get("returned_at") or 0)
            )
            review["returned"] = dict(newest[:2000])
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        where = f"{entry.get('pack', '')} ({entry.get('owner', '')})"
        self.audit(request, f"took {name} back out of {where} on the 7.62 list")
        return await self.roster_new(request)

    async def _roster_new_pack(
        self, request: web.Request, body: dict, review: dict, waiting: dict
    ) -> web.Response:
        """Put characters into a pack the forum does not have yet: an owner's next pack."""
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 500:
            return error("Send 1-500 characters.", 400)
        owner, pack = (str(body.get(k) or "").strip() for k in ("owner", "pack"))
        for text in (owner, pack):
            if not text or len(text) > 60 or "|" in text or not text.isprintable():
                return error(
                    "Give the owner and a name for the new pack (up to 60 characters).", 400
                )
        ids = [str(i) for i in ids if isinstance(waiting.get(str(i)), dict)]
        ids = [i for i in ids if plain_number(i) and waiting[i].get("name")]
        if not ids:
            return error("That character is not on the check list.", 404)
        corp_names = self.roster_watch().get("corp_names") or {}
        for char in ids:
            entry = waiting[char]
            review["added"][char] = self._added_entry(entry, entry["name"], owner, pack, corp_names)
        self._forget_returned(review, ids)
        review["hidden_packs"] = [k for k in review["hidden_packs"] if k != f"{owner}|{pack}"]
        self._cap_added(review)
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        self.audit(request, f"added {len(ids)} characters as new pack {pack} ({owner})")
        return await self.roster_new(request)

    async def _roster_ban_owner(
        self, request: web.Request, body: dict, review: dict
    ) -> web.Response:
        """Mark a player banned on the site: all of their packs, also ones added later."""
        owner = str(body.get("owner") or "")
        if not any(r["owner"] == owner for r in self.list_rows()):
            return error("No such owner on the list.", 400)
        rest = [k for k in review["banned_owners"] if k != owner]
        if body["action"] == "ban_owner":
            review["banned_owners"] = (rest + [owner])[-1000:]
            self.audit(request, f"marked the player {owner} banned on the 7.62 list")
        else:
            review["banned_owners"] = rest
            # "Not banned" for the player takes the marks off their single packs too.
            review["banned_packs"] = [
                k for k in review["banned_packs"] if str(k).split("|", 1)[0] != owner
            ]
            self.audit(request, f"took the banned mark off the player {owner}")
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    async def _roster_ban(self, request: web.Request, body: dict, review: dict) -> web.Response:
        """Mark a pack banned on the site, or take the mark off again (2026-12-04). Its
        pilots show as banned on the list; the forum is not edited."""
        owner, pack = str(body.get("owner") or ""), str(body.get("pack") or "")
        if not any(r["owner"] == owner and r["pack"] == pack for r in self.list_rows()):
            return error("That owner has no such pack.", 400)
        key = f"{owner}|{pack}"
        rest = [k for k in review["banned_packs"] if k != key]
        if body["action"] == "ban_pack":
            review["banned_packs"] = (rest + [key])[-1000:]
            self.audit(request, f"marked the pack {pack} ({owner}) banned on the 7.62 list")
        else:
            review["banned_packs"] = rest
            self.audit(request, f"took the banned mark off the pack {pack} ({owner})")
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    async def _roster_pack_view(
        self, request: web.Request, body: dict, review: dict
    ) -> web.Response:
        """Remove an empty pack from the site, or show the removed ones again. The forum
        is not edited; a removed pack that gets pilots again shows again (2026-12-04)."""
        owner, pack = str(body.get("owner") or ""), str(body.get("pack") or "")
        if not owner or len(owner) > 60 or len(pack) > 60:
            return error("Bad request.", 400)
        if body["action"] == "hide_pack":
            if not pack:
                return error("Bad request.", 400)
            if any(r["owner"] == owner and r["pack"] == pack for r in self.list_rows()):
                return error("Only an empty pack can be removed. Move its pilots first.", 400)
            key = f"{owner}|{pack}"
            if key not in review["hidden_packs"]:
                review["hidden_packs"] = (review["hidden_packs"] + [key])[-500:]
            self.audit(request, f"removed the empty pack {pack} ({owner}) from the 7.62 list")
        else:
            gone = [
                k
                for k in review["hidden_packs"]
                if str(k).split("|", 1)[0] == owner and (not pack or k == f"{owner}|{pack}")
            ]
            review["hidden_packs"] = [k for k in review["hidden_packs"] if k not in gone]
            self.audit(request, f"showed {len(gone)} removed packs of {owner} again")
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    async def _roster_corp(self, request: web.Request, body: dict, review: dict) -> web.Response:
        """Add a whole corporation as an owner's pack, or take it off again. The bot reads
        its killmails and puts every character of it into that pack."""
        text = str(body.get("corp_id") or "").strip()
        found = re.search(r"zkillboard\.com/corporation/([0-9]+)", text)
        corp = found.group(1) if found else text
        if not plain_number(corp) or not int(corp):
            return error("Give the corporation's ID or its zKillboard link.", 400)
        corp = str(int(corp))
        if body["action"] == "remove_corp":
            gone = review["corps"].pop(corp, None)
            if not isinstance(gone, dict):
                return error("That corporation is not a pack here.", 404)
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            self.audit(request, f"took the corporation {corp} off the 7.62 list packs")
            return await self.roster_new(request)
        owner, pack = (str(body.get(k) or "").strip() for k in ("owner", "pack"))
        if not any(r["owner"] == owner for r in self.list_rows()):
            return error("No such owner on the list.", 400)
        if not pack or len(pack) > 60 or "|" in pack or not pack.isprintable():
            return error("Give a name for the pack (up to 60 characters).", 400)
        if corp not in review["corps"] and len(review["corps"]) >= MAX_CORP_PACKS:
            return error("At most 50 corporations.", 400)
        now = int(self.clock())
        review["corps"][corp] = {"owner": owner, "pack": pack, "at": now}
        review["hidden_packs"] = [k for k in review["hidden_packs"] if k != f"{owner}|{pack}"]
        # Characters of it already waiting for a decision go into the pack at once.
        corp_names = self.roster_watch().get("corp_names") or {}
        ignored = {str(i) for i in review["ignored"]}
        waiting = self.roster_waiting(review=review)
        ids = [
            key
            for key, entry in waiting.items()
            if str(entry.get("corp")) == corp
            and entry.get("name")
            and plain_number(key)
            and key not in ignored
            and key not in review["added"]
        ]
        for char in ids:
            entry = waiting[char]
            review["added"][char] = self._added_entry(entry, entry["name"], owner, pack, corp_names)
        self._forget_returned(review, ids)
        self._cap_added(review)
        review["check_at"] = now  # the bot reads its killmails within minutes
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        self.audit(request, f"added the corporation {corp} as pack {pack} ({owner})")
        return await self.roster_new(request)

    def _forget_returned(self, review: dict, ids) -> None:
        for char in ids:
            review["returned"].pop(str(char), None)

    async def roster_decide(self, request: web.Request) -> web.Response:
        if self.link_folder is None or not self.link_folder.is_dir():
            return error("The bot is not on this server.", 503)
        body = await json_body(request)
        review = self.roster_review()
        admin = request[PANEL_ACCESS][0] is None
        for key in ("owner", "pack", "name"):
            if body.get(key) is not None and not isinstance(body.get(key), str):
                return error("Bad request.", 400)
        if body.get("action") == "check":
            asked = review.get("check_at")
            if (
                not admin
                and isinstance(asked, (int, float))
                and self.clock() - asked < ROSTER_CHECK_SECONDS
            ):
                # A full check reads many killmails: others ask at most every 30 min (audit 2).
                return error("A check was asked for a moment ago. Try again later.", 429)
            review["check_at"] = int(self.clock())
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            self.audit(request, "asked for a 7.62 list check")
            return await self.roster_new(request)
        if body.get("action") == "auto":
            if not admin:
                return error("Only a panel admin can switch automatic adding.", 403)
            review["auto"] = bool(body.get("on"))
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            state = "on" if review["auto"] else "off"
            self.audit(request, f"switched automatic adding to the 7.62 list {state}")
            return await self.roster_new(request)
        if body.get("action") == "move":
            # Drag on a forum post: another pack of the same owner. The forum is not edited.
            name, pack = str(body.get("name") or ""), body.get("pack")
            moved = dict(review["moved"]) if isinstance(review.get("moved"), dict) else {}
            moved.pop(name.casefold(), None)  # where the forum (or the check) has the pilot
            base = {row["name"].casefold(): row for row in self.list_rows(moves=moved)}
            row = base.get(name.casefold())
            if row is None:
                return error("That pilot is not on the list.", 404)
            if (row["owner"], pack) not in {(r["owner"], r["pack"]) for r in base.values()}:
                return error("That owner has no such pack.", 400)
            if pack != row["pack"]:
                moved[name.casefold()] = {
                    "name": row["name"],
                    "owner": row["owner"],
                    "pack": pack,
                    "at": int(self.clock()),
                }
                if len(moved) > 2000:
                    return error("Too many moved pilots.", 400)
            review["moved"] = moved
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            self.audit(request, f"moved {row['name']} to pack {pack} ({row['owner']})")
            return await self.roster_new(request)
        if body.get("action") in ("ban_owner", "unban_owner"):
            return await self._roster_ban_owner(request, body, review)
        if body.get("action") in ("ban_pack", "unban_pack"):
            return await self._roster_ban(request, body, review)
        if body.get("action") in ("hide_pack", "show_pack"):
            return await self._roster_pack_view(request, body, review)
        if body.get("action") in ("add_corp", "remove_corp"):
            return await self._roster_corp(request, body, review)
        waiting = self.roster_waiting(review=review)
        if body.get("action") == "new_pack":
            return await self._roster_new_pack(request, body, review, waiting)
        if body.get("action") in ("ignore_many", "add_many"):
            ids = body.get("ids")
            if not isinstance(ids, list) or not ids or len(ids) > 500:
                return error("Send 1-500 characters.", 400)
            ids = [str(i) for i in ids if isinstance(waiting.get(str(i)), dict)]
            done = 0
            if body["action"] == "ignore_many":
                review["ignored"] = (
                    review["ignored"] + [i for i in ids if i not in review["ignored"]]
                )[-5000:]
                self._forget_returned(review, ids)
                done = len(ids)
            else:
                labels = {f"{row['pack']} ({row['owner']})": row for row in self.list_rows()}
                corp_names = self.roster_watch().get("corp_names") or {}
                for char in ids:
                    row = labels.get(waiting[char].get("guess"))
                    # A possible new pack is not put into the pack it was guessed for.
                    if row is None or not waiting[char].get("name") or new_pack(waiting[char]):
                        continue
                    review["added"][char] = self._added_entry(
                        waiting[char], waiting[char]["name"], row["owner"], row["pack"], corp_names
                    )
                    self._forget_returned(review, [char])
                    done += 1
                self._cap_added(review)
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            verb = "ignored" if body["action"] == "ignore_many" else "added (suggested packs)"
            self.audit(request, f"{verb} {done} characters on the 7.62 check")
            return await self.roster_new(request)
        char = str(body.get("id") or "")
        if body.get("action") == "undo":
            return await self._roster_undo(request, char, review)
        entry = waiting.get(char) or self.roster_auto().get(char)
        if not plain_number(char) or not isinstance(entry, dict):
            return error("That character is not on the check list.", 404)
        name = entry.get("name") or char
        if body.get("action") == "ignore":
            if char not in review["ignored"]:
                review["ignored"].append(char)
            review["ignored"] = review["ignored"][-5000:]
            self._forget_returned(review, [char])
            self.audit(request, f"ignored {name} on the 7.62 check")
        elif body.get("action") == "add":
            owner, pack = body.get("owner"), body.get("pack")
            known = {(row["owner"], row["pack"]) for row in self.list_rows()}
            if (owner, pack) not in known:
                return error("Pick a pack from the list.", 400)
            corp_names = self.roster_watch().get("corp_names") or {}
            review["added"][char] = self._added_entry(entry, name, owner, pack, corp_names)
            self._forget_returned(review, [char])
            self.audit(request, f"added {name} to {pack} ({owner}) on the 7.62 list")
        else:
            return error("Unknown action.", 400)
        self._cap_added(review)
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    @staticmethod
    def _cap_added(review: dict) -> None:
        """Like the other lists (audit 2); also after adding many at once (audit 7, 7A-1)."""
        if len(review["added"]) > 5000:
            newest = sorted(review["added"].items(), key=lambda kv: -(kv[1].get("at") or 0))
            review["added"] = dict(newest[:5000])

    async def save_roster_source(self, request: web.Request) -> web.Response:
        channel = str((await json_body(request)).get("channel_id") or "").strip()
        if channel and not re.fullmatch(r"[1-9][0-9]{16,19}", channel):
            return error(
                "Paste the forum's channel ID (right-click the forum → Copy Channel ID).", 400
            )
        if self.link_folder is None or not self.link_folder.is_dir():
            return error("The bot is not on this server.", 503)
        panel_link.write_json(
            self.link_folder / panel_link.ROSTER_SOURCE_FILE,
            {"channel_id": channel, "requested_at": self.clock()},
        )
        self.audit(request, f"set the 7.62 forum to {channel or 'none'}")
        return web.json_response({"ok": True})

    async def save_roster(self, request: web.Request) -> web.Response:
        text = (await json_body(request)).get("text")
        if not isinstance(text, str) or len(text) > 100_000:
            return error("Paste the names as text, one per line.", 400)
        try:
            names = panel_data.parse_roster(text)
        except ValueError as exc:
            return error(str(exc), 400)
        if self.roster_path is None:
            return error("The list cannot be saved here.", 500)
        atomic_write(self.roster_path, ("\n".join(names) + "\n").encode())
        self.audit(request, f"saved the 7.62 pilot list ({len(names)} names)")
        return web.json_response({"ok": True, "count": len(names)})
