"""Loot on Live: count what a cargo hold gained, and keep one's own runs (2.19.0)."""

from __future__ import annotations

import asyncio

from aiohttp import web

from wabot.loot import MAX_PASTE_CHARS
from wabot.panel_core import PANEL_USER, error, json_body
from wabot.panel_loot import (
    LootBook,
    LootPrices,
    PricesDown,
    TooManyItems,
    loot_items,
    work_out,
)

COUNTS_PER_MINUTE = 30
SAVES_PER_HOUR = 60


class LootRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    def _loot_items(self):
        """None without the EVE item list. Built again when CCP's list was downloaded."""
        if self.market_watch is None:
            return None
        try:
            catalog = self.market_watch._catalog()
        except ValueError:
            return None
        if self._loot_names is None or self._loot_names[0] is not catalog:
            self._loot_names = (catalog, loot_items(catalog))
        return self._loot_names[1]

    def _loot_book(self) -> LootBook:
        return LootBook(self.store)

    async def _count_loot(self, request: web.Request, shown: bool = False):
        """The counted loot, or the answer that says why not. `shown`: the same paste gives
        the count this account saw last, so a saved run is the one that was on the page."""
        items = await asyncio.to_thread(self._loot_items)
        if items is None:
            return error("The EVE item list is not available.", 503)
        body = await json_body(request)
        before, after = body.get("before"), body.get("after")
        if not isinstance(before, str) or not isinstance(after, str) or not after.strip():
            return error("Paste your cargo from before and from after the site.", 400)
        if max(len(before), len(after)) > MAX_PASTE_CHARS:
            return error("The pasted cargo is too long.", 400)
        user, paste = request[PANEL_USER], (before, after, body.get("skip") is True)
        if shown and self._loot_counted.get(user, (None, None))[0] == paste:
            return self._loot_counted[user][1]
        if self.loot_prices is None:
            self.loot_prices = LootPrices()
        try:
            result = await work_out(*paste, items, self.loot_prices)
        except TooManyItems:
            return error("The pasted cargo is too long.", 400)
        except PricesDown:
            return error("Jita prices are not available right now. Try again in a minute.", 502)
        if len(self._loot_counted) > 500:
            self._loot_counted.clear()
        self._loot_counted[user] = (paste, result)
        return result

    async def loot_view(self, request: web.Request) -> web.Response:
        items = await asyncio.to_thread(self._loot_items)
        if items is None:
            return error("The EVE item list is not available.", 503)
        book = self._loot_book()
        return web.json_response(await asyncio.to_thread(book.view, request[PANEL_USER], items))

    async def loot_count(self, request: web.Request) -> web.Response:
        if not self._spend("loot", request[PANEL_USER], COUNTS_PER_MINUTE, 60):
            return error("Slow down a little: too many loot counts.", 429)
        result = await self._count_loot(request)
        return result if isinstance(result, web.Response) else web.json_response(result)

    async def loot_save(self, request: web.Request) -> web.Response:
        user = request[PANEL_USER]
        if not self._spend("loot-save", user, SAVES_PER_HOUR, 3600):
            return error("Slow down a little: too many saved runs.", 429)
        result = await self._count_loot(request, shown=True)
        if isinstance(result, web.Response):
            return result
        if not result["ready"]:
            return error("Some lines could not be read. Fix them or leave them out.", 400)
        if not result["items"]:
            return error("No loot found: nothing new is in the cargo after the site.", 400)
        run_id = await asyncio.to_thread(self._loot_book().add, user, self.clock(), result)
        return web.json_response({"ok": True, "id": run_id})

    async def loot_remove(self, request: web.Request) -> web.Response:
        try:
            run_id = int(request.match_info["run_id"])
        except ValueError:
            return error("No such run.", 404)
        book = self._loot_book()
        if not await asyncio.to_thread(book.remove, request[PANEL_USER], run_id):
            return error("No such run.", 404)
        return web.json_response({"ok": True})
