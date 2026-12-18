"""Market tab: the bot's last report and personal watchlists."""

from __future__ import annotations

import asyncio

from aiohttp import web

from wabot import panel_data
from wabot.panel_core import PANEL_USER, error, json_body

WATCH_PER_MINUTE = 60  # market lookups per person (the page asks one per item)


class MarketRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    # Personal market watchlists (every account)

    async def items(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        try:
            found = await asyncio.to_thread(self.market_watch.search, request.query.get("q", ""))
        except ValueError as exc:
            return error(str(exc), 503)
        return web.json_response({"items": found})

    async def watchlist(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        try:
            data = await asyncio.to_thread(self.market_watch.watchlist, request[PANEL_USER])
        except ValueError as exc:
            return error(str(exc), 503)
        return web.json_response(data)

    async def save_watchlist(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        body = await json_body(request)
        try:
            data = await asyncio.to_thread(
                self.market_watch.save, request[PANEL_USER], body.get("items"), body.get("window")
            )
        except ValueError as exc:
            return error(str(exc), 400)
        return web.json_response(data)

    async def watch_item(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        if not self._spend("watch", request[PANEL_USER], WATCH_PER_MINUTE, 60):
            return error("Slow down a little: too many market lookups.", 429)
        try:
            type_id = int(request.match_info["type_id"])
            window = int(request.query.get("window", "30"))
        except ValueError:
            return error("Invalid item or window.", 400)
        try:
            data = await self.market_watch.item(type_id, window)
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            return error(f"EVE market data is not available right now ({type(exc).__name__}).", 502)
        return web.json_response(data)

    async def market(self, request: web.Request) -> web.Response:
        data = None
        if self.market_path is not None:
            data = await asyncio.to_thread(panel_data.read_market, self.market_path)
        return web.json_response({"market": data})
