"""Market tab: the bot's last report and personal watchlists."""

from __future__ import annotations

import asyncio
import contextlib

from aiohttp import web

from wabot import panel_data
from wabot.panel_core import PANEL, PANEL_USER, error, json_body, log
from wabot.panel_market import ORDER_SECONDS

# ESI lookups per person (the page asks one per item, 30 at most). Answers from the server's
# cache are not counted: three visits to the tab with 30 items would reach the limit.
WATCH_PER_MINUTE = 90
PRICES_FIRST_SECONDS = 120  # not right at start: the panel is busy then
PRICES_EVERY_SECONDS = 30 * 60
ALERTS_FIRST_SECONDS = 150
# From the end of a round: the prices the last one asked for are then no longer kept.
ALERTS_EVERY_SECONDS = ORDER_SECONDS


# Background work for the app (create_app in wabot.panel adds it).


async def close_market(app):
    panel = app[PANEL]
    if panel.market_watch is not None:
        await panel.market_watch.close()


async def item_catalog(app):
    panel = app[PANEL]
    stop = asyncio.Event()

    async def run():
        wait = 120  # not right at start: the panel is busy then
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), wait)
            if stop.is_set():
                return
            try:
                if await asyncio.to_thread(panel.market_watch.refresh_catalog):
                    log.info("Item catalog updated from CCP")
            except Exception as exc:  # tomorrow tries again
                log.warning("Item catalog update failed: %s", type(exc).__name__)
            wait = 86400

    task = asyncio.create_task(run())
    yield
    stop.set()
    await task


async def _rounds(first: float, every: float, job, what: str):
    async def run():
        await asyncio.sleep(first)
        while True:
            try:
                await job()
            except Exception as exc:  # the next round tries again
                log.warning("%s failed: %s", what, type(exc).__name__)
            await asyncio.sleep(every)

    task = asyncio.create_task(run())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def market_prices(app):
    """Record the prices of all followed items, for the 1D and 1W charts."""
    panel = app[PANEL]
    return _rounds(
        PRICES_FIRST_SECONDS,
        PRICES_EVERY_SECONDS,
        lambda: panel.market_watch.record_prices(),
        "Recording market prices",
    )


def price_alerts(app):
    """Ring the price alerts, also while nobody has the page open."""
    job = app[PANEL].ring_price_alerts
    return _rounds(ALERTS_FIRST_SECONDS, ALERTS_EVERY_SECONDS, job, "Checking price alerts")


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
                self.market_watch.save,
                request[PANEL_USER],
                body.get("items"),
                body.get("window"),
                body.get("taxes"),
            )
        except ValueError as exc:
            return error(str(exc), 400)
        return web.json_response(data)

    async def watch_item(self, request: web.Request) -> web.Response:
        return await self._watch(request, "item")

    async def watch_detail(self, request: web.Request) -> web.Response:
        return await self._watch(request, "detail")

    async def watch_hubs(self, request: web.Request) -> web.Response:
        return await self._watch(request, "hubs")

    async def _watch(self, request: web.Request, what: str) -> web.Response:
        watch = self.market_watch
        if watch is None:
            return error("Market lookups are not available.", 503)
        try:
            type_id = int(request.match_info["type_id"])
            window = int(request.query.get("window", "30"))
        except ValueError:
            return error("Invalid item or window.", 400)
        cached = watch.hubs_cached(type_id) if what == "hubs" else watch.cached(type_id)
        if not cached and not self._spend("watch", request[PANEL_USER], WATCH_PER_MINUTE, 60):
            return error("Slow down a little: too many market lookups.", 429)
        try:
            if what == "hubs":
                data = {"hubs": await watch.hubs(type_id)}
            else:
                data = await getattr(watch, what)(type_id, window)
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            return error(f"EVE market data is not available right now ({type(exc).__name__}).", 502)
        return web.json_response(data)

    # Price alerts (the account's own)

    async def alerts(self, request: web.Request) -> web.Response:
        return await self._alerts(request)

    async def alert_add(self, request: web.Request) -> web.Response:
        body = await json_body(request)
        wanted = [body.get(key) for key in ("type_id", "side", "above", "price")]
        return await self._alerts(request, "add_alert", *wanted)

    async def alert_rearm(self, request: web.Request) -> web.Response:
        return await self._alerts(request, "rearm_alert", request.match_info["alert_id"])

    async def alert_remove(self, request: web.Request) -> web.Response:
        return await self._alerts(request, "remove_alert", request.match_info["alert_id"])

    async def _alerts(self, request: web.Request, change: str = "", *args) -> web.Response:
        """The account's alerts, after the change."""
        watch, name = self.market_watch, request[PANEL_USER]
        if watch is None:
            return error("Market lookups are not available.", 503)
        # Adding one and switching one on look at the price.
        if change in ("add_alert", "rearm_alert") and not self._spend(
            "watch", name, WATCH_PER_MINUTE, 60
        ):
            return error("Slow down a little: too many market lookups.", 429)
        try:
            if change == "remove_alert":
                data = await asyncio.to_thread(watch.remove_alert, name, *args)
            elif change:
                data = await getattr(watch, change)(name, *args)
            else:
                data = watch.alerts(name)
        except ValueError as exc:
            return error(str(exc), 400)
        return web.json_response({"alerts": data})

    async def ring_price_alerts(self) -> None:
        watch = self.market_watch
        for name, alert in await watch.check_alerts(lambda user: "market" in self._tabs_of(user)):
            if self.user_status(name) == "dnd":
                continue
            self.push_center().notify(
                [name],
                {
                    "id": alert["id"],
                    "room": "market",
                    "name": watch.name(alert["type_id"]),
                    "text": "",
                    "alert": {
                        "side": alert["side"],
                        "above": alert["above"],
                        "price": alert["price"],
                        "now": alert["rang_price"],
                        "at": alert["rang_at"],
                    },
                },
            )

    async def market(self, request: web.Request) -> web.Response:
        data = None
        if self.market_path is not None:
            data = await asyncio.to_thread(panel_data.read_market, self.market_path)
        return web.json_response({"market": data})
