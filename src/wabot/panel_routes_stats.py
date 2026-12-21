"""Live overview, Ranking, History, Intel, ISK per site and the Killboard."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3

from aiohttp import web

from wabot import panel_data
from wabot.desktop_support import read_config
from wabot.panel_core import PANEL_ACCESS, PANEL_USER, WEB_ID_PREFIX, error

SHARED_DATA_SECONDS = 5  # Ranking and History answers are shared this long
INTEL_CACHE_SECONDS = 60
# What one finished site pays, the same in Kino, Niarja and Archee, measured from a wallet
# before and after (2026-11-12). Fixed: it cannot be changed from the page.
PAYOUT = {"isk_per_site": 1_608_750_000, "lp_per_site": 128_704}


class StatsRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    # Live data (every account)

    def _guilds(self) -> list[dict]:
        try:
            servers = read_config(self.config_path).get("servers", [])
        except (OSError, ValueError):
            return []
        return [
            {"id": item.get("id"), "name": item.get("name") or str(item.get("id"))}
            for item in servers
            if isinstance(item, dict) and (item.get("features") or {}).get("timers")
        ]

    def _guild(self, request: web.Request) -> str | None:
        guilds = [guild["id"] for guild in self._guilds()]
        wanted = request.query.get("guild")
        if wanted in guilds:
            return wanted
        return guilds[0] if guilds and not wanted else None

    async def guilds(self, request: web.Request) -> web.Response:
        return web.json_response({"servers": self._guilds()})

    async def _guild_data(self, request: web.Request, function, *args) -> web.Response:
        guild = self._guild(request)
        if guild is None:
            return error("No server with respawn timers.", 404)
        try:
            data = await self._query(function, guild, *args)
        except (FileNotFoundError, sqlite3.Error):
            return error("The bot database is not available yet.", 503)
        return web.json_response({"guild": guild, "data": data})

    async def overview(self, request: web.Request) -> web.Response:
        guild = self._guild(request)
        if guild is None:
            return error("No server with respawn timers.", 404)
        try:
            data = await self._query(panel_data.overview, guild, self.clock())
        except (FileNotFoundError, sqlite3.Error):
            return error("The bot database is not available yet.", 503)
        name = request[PANEL_USER]
        link = self.discord_link(name)
        mine = link["discord_id"] if link else None
        if link is None and self.skips_link(request):
            mine = WEB_ID_PREFIX + self.web_id(name)
        sites = [data["systems"][name]["site"] for name in data["systems"]]
        sites.append(data["site"]["active"])
        for site in sites:
            if site:
                # Discord IDs stay on the server; the page only learns "this one is yours".
                site["mine"] = mine is not None and site.pop("claimer_id", None) == mine
                site.pop("claimer_id", None)
                # The finder can take a misclicked report back (Release) for 10 minutes.
                site["found_mine"] = mine is not None and site.pop("finder_id", None) == mine
                site.pop("finder_id", None)
        data["board"] = self.site_actions_ready(guild)
        # A "nolink" account uses the buttons as if it had linked Discord.
        data["linked"] = link is not None or self.skips_link(request)
        data["actions"] = data["board"] and data["linked"]
        data["admin"] = request[PANEL_ACCESS][0] is None
        data["site"]["bugged"] = self.bugged_notice(guild, data["site"])
        data["can_bug"] = self.trusted_up(request[PANEL_ACCESS])
        await asyncio.to_thread(self.save_bug_rights)
        return web.json_response({"guild": guild, "data": data})

    async def ranking(self, request: web.Request) -> web.Response:
        period = request.query.get("period", "week")
        if period not in panel_data.PERIODS:
            return error("Unknown period.", 400)
        return await self._shared_data(
            request, ("ranking", period), panel_data.ranking, period, self.clock()
        )

    async def history(self, request: web.Request) -> web.Response:
        # History's Show more asks for 30 more rows each time (limit=60, 90, ...).
        try:
            limit = int(request.query.get("limit", panel_data.HISTORY_LIMIT))
        except ValueError:
            return error("Unknown limit.", 400)
        if not 1 <= limit <= panel_data.HISTORY_MAX:
            return error("Unknown limit.", 400)
        return await self._shared_data(
            request, ("history", limit), panel_data.history, limit, PAYOUT
        )

    async def _shared_data(self, request: web.Request, key: tuple, function, *args):
        """Ranking and History are the same for everyone: one answer per guild every few
        seconds, not one database scan per viewer every 5 s (load test 2026-12-16)."""
        guild = self._guild(request)
        cache = self.__dict__.setdefault("_shared_cache", {})
        hit = cache.get((guild, *key))
        if hit is not None and 0 <= self.clock() - hit[0] < SHARED_DATA_SECONDS:
            return web.json_response(hit[1])
        # One database read at a time per answer: the viewers who ask while it runs get the
        # same one (600 pages opened at once each read the ranking, load test 2026-12-18).
        running = self.__dict__.setdefault("_shared_running", {})
        if (guild, *key) not in running:

            async def read():
                try:
                    response = await self._guild_data(request, function, *args)
                    data = json.loads(response.body)
                    if response.status == 200:
                        if len(cache) > 50:
                            cache.clear()
                        cache[(guild, *key)] = (self.clock(), data)
                    return response.status, data
                finally:
                    del running[(guild, *key)]

            running[(guild, *key)] = asyncio.ensure_future(read())
        status, data = await asyncio.shield(running[(guild, *key)])
        return web.json_response(data, status=status)

    def isk_per_site(self, key: str = "isk_per_site") -> dict:
        return dict.fromkeys(panel_data.SYSTEMS, PAYOUT[key])

    async def intel(self, request: web.Request) -> web.Response:
        period = request.query.get("period", "30d")
        if period not in panel_data.INTEL_PERIODS and not panel_data.INTEL_MONTH.fullmatch(period):
            return error("There are no statistics for that period.", 400)
        # The same numbers for everyone for a minute: many open Intel tabs ask the
        # database once (audit 2).
        guild = self._guild(request)
        isk, lp = self.isk_per_site(), self.isk_per_site("lp_per_site")
        key = (guild, period, json.dumps([isk, lp], sort_keys=True))
        cache = getattr(self, "_intel_cache", {})
        hit = cache.get(key)
        if hit is not None and self.clock() - hit[0] < INTEL_CACHE_SECONDS:
            return web.json_response(hit[1])
        response = await self._guild_data(request, panel_data.intel, period, self.clock(), isk, lp)
        if response.status == 200:
            self._intel_cache = {
                k: v for k, v in cache.items() if self.clock() - v[0] < INTEL_CACHE_SECONDS
            }
            self._intel_cache[key] = (self.clock(), json.loads(response.body))
        return response

    async def get_isk(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "isk_per_site": self.isk_per_site(),
                "lp_per_site": self.isk_per_site("lp_per_site"),
            }
        )

    def watched_alliances(self) -> list[int]:
        """The alliances chosen for the Discord alliance feed, on any server."""
        try:
            servers = read_config(self.config_path).get("servers", [])
        except (OSError, ValueError):
            return []
        found = set()
        for server in servers if isinstance(servers, list) else []:
            pvp = server.get("pvp") if isinstance(server, dict) else None
            for alliance in (pvp or {}).get("alliance_ids") or []:
                try:
                    found.add(int(alliance))
                except (TypeError, ValueError):
                    continue
        return sorted(found)

    def _type_names(self, ids) -> dict[int, str]:
        found = {}
        if self.market_watch is not None:
            with contextlib.suppress(ValueError, OSError):
                catalog = self.market_watch._catalog()
                found = {i: catalog.by_id[i].name for i in ids if i in catalog.by_id}
        # Ships newer than the item catalog: the names ESI gave before (type_names).
        if self.names is not None:
            found.update(self.names.known(set(ids) - found.keys()))
        return found

    async def type_names(self, ids) -> dict[int, str]:
        """Ship and item names; a type the catalog does not have yet (a ship from a new
        EVE patch showed as #95630) is asked from ESI once and kept in names.json."""
        ids = {i for i in ids if type(i) is int and i > 0}
        found = await asyncio.to_thread(self._type_names, ids)
        if self.names is not None and ids - found.keys():
            found.update(await self.names.resolve(ids - found.keys()))
        return found

    async def kills(self, request: web.Request) -> web.Response:
        """The Pochven killboard; `?view=ours` keeps the watched alliances' kills and losses,
        `?view=iseeu` (or another ISK_GROUPS key) that group's."""
        try:
            data = await self._query(panel_data.killfeed)
            day = await self._query(panel_data.isk_store, "kills24")
        except (FileNotFoundError, sqlite3.Error):
            data, day = [], {}
        ours = set(self.watched_alliances())
        pilots = set()
        # Reading the forum's 2000 pilots takes tens of ms: off the event loop, like the
        # rest of the 7.62 work (audit 6, 6A-5).
        roster = await asyncio.to_thread(self.roster_names)
        if roster and self.names is not None:
            pilots = set((await self.names.character_ids(roster)).values())
        for kill in data:
            kill["side"] = panel_data.kill_side(kill, ours, pilots)
            kill["ours"] = sorted(
                p["character"]
                for p in [kill.get("victim") or {}, *(kill.get("party") or [])]
                if isinstance(p, dict) and p.get("character") in pilots
            )
        isk = None
        view = request.query.get("view")
        group = panel_data.ISK_GROUPS.get(view)
        if group is not None:
            # ISEEU, ARK: KILL and LOSS are theirs, and only their killmails are listed.
            ours = set(group[1])
            for kill in data:
                kill["side"] = panel_data.kill_side(kill, ours)
                kill["ours"] = []
        if view == "ours" or group is not None:
            data = [kill for kill in data if kill["side"]]
            key = "isk762" if group is None else "isk_" + view
            try:
                store = await self._query(panel_data.isk_store, key)
            except (FileNotFoundError, sqlite3.Error):
                store = {}
            isk = panel_data.isk_summary(store, self.clock(), request.query.get("month"))
        types, others = panel_data.kill_ids(data)
        names = await self.type_names(types)
        others |= set(ours)
        if self.names is not None:
            names.update(await self.names.resolve(others))
        return web.json_response(
            {
                "kills": data,
                "names": {str(key): value for key, value in names.items()},
                "alliances": sorted(ours),
                "isk": isk,
                # Every Pochven kill of the last 24 h; the list above stops at RECENT_KILLS.
                "day": panel_data.day_totals(day, self.clock()),
            }
        )
