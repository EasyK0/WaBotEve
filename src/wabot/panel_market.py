"""Personal market watchlists for the web panel.

Every panel account picks its own items and the history window (7 to 365 days)
for the "is it a good time to sell" analysis. The panel asks ESI itself, with
the same client and scope (Jita 4-4 and Perimeter) as the bot's report. The taxes are
the account's own, the bot's until it saves some.
"""

from __future__ import annotations

import asyncio
import math
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from wabot.item_catalog import ItemCatalog
from wabot.market_analysis import analyze
from wabot.market_config import MarketSettings, _percent
from wabot.market_esi import ESIClient, HistoryDay
from wabot.market_report import MarketAnalysis, analyze_orders, group_orders
from wabot.panel_data import _number
from wabot.panel_store import STORE_NAME, PanelStore

WINDOWS = (7, 14, 30, 90, 180, 365)
DEFAULT_WINDOW = 30
MAX_ITEMS = 30
STORE_LOCK = threading.Lock()
FAILED_SECONDS = 60  # a failed ESI answer is kept this long


@dataclass(frozen=True)
class Failed:
    """A lookup that failed: its kind and message only, no traceback or frames."""

    kind: type
    message: str

    def again(self) -> Exception:
        try:
            return self.kind(self.message)
        except Exception:  # an exception class that wants other arguments
            return RuntimeError(self.message)


SEARCH_LIMIT = 25
# Longer than any item name. A query of 3000 one-letter words would take the catalog search
# about 2 s of CPU per request.
SEARCH_MAX_QUERY = 100
ORDER_SECONDS = 5 * 60
HISTORY_SECONDS = 60 * 60
CATALOG_DAYS = 7  # how often the server gets CCP's item list again (new ships, items)
CACHE_KEPT = 500  # items per cache (orders, history)
CHANGE_DAYS = (1, 7, 30, 365)
# PLEX has one market for all of EVE, a region of its own. The Forge has no order for it.
PLEX, PLEX_REGION = 44992, 19000001
# The other trade hubs: name, region, station.
HUBS = (("Amarr", 10000043, 60008494), ("Dodixie", 10000032, 60011866))
PRICES_SHOWN_DAYS = 7
PRICES_KEPT_DAYS = 90
PRICE_FAILURES = 3  # lookups that fail one after another: ESI is down, the round ends
MAX_ALERTS = 20  # per account


def _changes(history: list[HistoryDay]) -> dict:
    """Percent between the newest day's average and the one that many days before (or the
    last trading day before that)."""
    found = dict.fromkeys(map(str, CHANGE_DAYS))
    for ago in CHANGE_DAYS if history else ():
        then = history[-1].day - timedelta(days=ago)
        old = next((day.average for day in reversed(history) if day.day <= then), None)
        if old:
            found[str(ago)] = round(float((history[-1].average / old - 1) * 100), 2)
    return found


def _book(orders: list[dict], best_buy: Decimal | None) -> dict:
    """Price levels from the best one on: [price, units, smallest sale] and [price, units].
    Bids below half of the best one are jokes (2 ISK for anything) and left out. A bid with a
    smallest sale stays on its own: two of them cannot share what neither takes alone."""
    buy, sell, picky = {}, {}, []
    for order in orders:
        price, units = Decimal(str(order["price"])), order["volume_remain"]
        if not units:
            continue
        if not order["is_buy_order"]:
            sell[price] = sell.get(price, 0) + units
        elif price * 2 >= best_buy:
            least = min(order.get("min_volume", 1), units)
            if least > 1:
                picky.append([float(price), units, least])
            else:
                buy[price] = buy.get(price, 0) + units
    return {
        "buy": sorted(
            [[float(price), units, 1] for price, units in buy.items()] + picky,
            key=lambda level: (-level[0], level[2]),
        ),
        "sell": [[float(price), sell[price]] for price in sorted(sell)],
    }


def _reached(alert: dict, quotes: MarketAnalysis) -> Decimal | None:
    """The price now, when it is at the alert's price or past it."""
    now = quotes.best_sell if alert["side"] == "sell" else quotes.best_buy
    wanted = Decimal(str(alert["price"]))
    if now is None or (now < wanted if alert["above"] else now > wanted):
        return None
    return now


@dataclass
class MarketWatch:
    settings: MarketSettings
    # watchlists.json before 2.0.0: the lists are now in the panel database in the same
    # folder, where CCP's item list (eve-items.json.gz) stays a file.
    store_path: Path
    catalog: ItemCatalog | None = None
    esi: ESIClient | None = None
    clock: object = time.time
    _orders: dict = field(default_factory=dict)
    _history: dict = field(default_factory=dict)
    _hubs: dict = field(default_factory=dict)
    _store: PanelStore | None = field(default=None, repr=False)

    # Items and lists

    def _catalog(self) -> ItemCatalog:
        if self.catalog is None:
            self.catalog = ItemCatalog.load(self.store_path.with_name("eve-items.json.gz"))
        return self.catalog

    def refresh_catalog(self, max_age: float = CATALOG_DAYS * 86400) -> bool:
        """Download CCP's newest item list when the saved one is older than `max_age`,
        so ships and items from a new EVE patch can be found. True when it changed."""
        path = self.store_path.with_name("eve-items.json.gz")
        try:
            if self.clock() - path.stat().st_mtime < max_age:
                return False
        except OSError:
            pass  # no download yet: the list bundled with the release is used until then
        self.catalog = ItemCatalog.download(path)
        return True

    def search(self, query: str) -> list[dict]:
        query = " ".join(dict.fromkeys(str(query)[: SEARCH_MAX_QUERY * 4].split()))
        if len(query) < 2 or len(query) > SEARCH_MAX_QUERY:
            return []
        items, _ = self._catalog().search(query, limit=200)
        found = [item for item in items if item.marketable][:SEARCH_LIMIT]
        return [{"type_id": item.type_id, "name": item.name} for item in found]

    def name(self, type_id: int) -> str:
        item = self._catalog().by_id.get(type_id)
        return item.name if item else f"Type {type_id}"

    def _all(self, quiet: bool = True) -> dict:
        """Every account's list. A database error is {} only to look at (quiet), else
        raised, so a save never writes one list over everyone's."""
        try:
            data = self._lists().document("watchlists", self.store_path)
        except sqlite3.Error:
            if not quiet:
                raise
            return {}
        return data if isinstance(data, dict) else {}

    def _lists(self) -> PanelStore:
        if self._store is None:
            self._store = PanelStore(self.store_path.with_name(STORE_NAME))
        return self._store

    def watchlist(self, user: str) -> dict:
        entry = self._all().get(user)
        if not isinstance(entry, dict):
            # First visit: start with the items of the bot's own report.
            items = [item.type_id for item in self.settings.enabled_items][:MAX_ITEMS]
            window = DEFAULT_WINDOW
        else:
            items = [i for i in entry.get("items", []) if type(i) is int][:MAX_ITEMS]
            window = entry.get("window") if entry.get("window") in WINDOWS else DEFAULT_WINDOW
        taxes = entry.get("taxes") if isinstance(entry, dict) else None
        return {
            "items": [{"type_id": type_id, "name": self.name(type_id)} for type_id in items],
            "window": window,
            "windows": list(WINDOWS),
            "taxes": taxes
            or {
                "sales_tax": float(self.settings.sales_tax_percent),
                "broker_fee": float(self.settings.broker_fee_percent),
            },
        }

    def save(self, user: str, items, window, taxes=None) -> dict:
        """`taxes` None (a page from before 2.20.0) keeps the saved ones."""
        if window not in WINDOWS:
            raise ValueError("Choose 7, 14, 30, 90, 180 or 365 days.")
        if not isinstance(items, list) or any(type(i) is not int for i in items):
            raise ValueError("Invalid item list.")
        unique = list(dict.fromkeys(items))
        if len(unique) > MAX_ITEMS:
            raise ValueError(f"You can follow at most {MAX_ITEMS} items.")
        catalog = self._catalog()
        for type_id in unique:
            item = catalog.by_id.get(type_id)
            if item is None or not item.marketable:
                raise ValueError(f"Item {type_id} cannot be traded on the market.")
        if taxes is not None:
            taxes = self._taxes(taxes)
        with STORE_LOCK:  # two people saving at once both keep their list
            data = self._all(quiet=False)
            old = data[user] if isinstance(data.get(user), dict) else {}
            data[user] = {"items": unique, "window": window}
            if taxes or old.get("taxes"):
                data[user]["taxes"] = taxes or old["taxes"]
            # An item that is no longer followed takes its alerts with it.
            if alerts := [a for a in old.get("alerts", []) if a["type_id"] in unique]:
                data[user]["alerts"] = alerts
            self._lists().save_document("watchlists", data)
        return self.watchlist(user)

    @staticmethod
    def _taxes(taxes) -> dict:
        if not isinstance(taxes, dict):
            raise ValueError("Sales tax must be a percentage from 0 to 100.")
        sales_tax = _percent(taxes.get("sales_tax"), "Sales tax")
        broker_fee = _percent(taxes.get("broker_fee"), "Broker fee")
        if sales_tax + broker_fee >= 100:
            raise ValueError("Sales tax and broker fee together must be below 100%.")
        return {"sales_tax": float(sales_tax), "broker_fee": float(broker_fee)}

    def forget(self, user: str) -> None:
        with STORE_LOCK:
            data = self._all(quiet=False)
            if data.pop(user, None) is not None:
                self._lists().save_document("watchlists", data)

    # Prices

    def _client(self) -> ESIClient:
        if self.esi is None:
            self.esi = ESIClient(timeout_seconds=self.settings.request_timeout_seconds)
        return self.esi

    async def close(self) -> None:
        if self.esi is not None:
            await self.esi.close()

    async def _cached(self, store: dict, key: int, seconds: int, fetch):
        hit = store.get(key)
        if self._fresh(store, key, seconds):
            if isinstance(hit[1], Failed):
                # ESI failed a moment ago: do not ask again at once. A new exception each time:
                # raising the kept one again would grow its traceback.
                raise hit[1].again() from None
            return hit[1]
        try:
            value = await fetch()
        except Exception as exc:
            store[key] = (self.clock(), Failed(type(exc), str(exc)))
            self._trim(store)
            raise
        store[key] = (self.clock(), value)
        self._trim(store)
        return value

    def _fresh(self, store: dict, key: int, seconds: int) -> bool:
        hit = store.get(key)
        return hit is not None and self.clock() - hit[0] < (
            FAILED_SECONDS if isinstance(hit[1], Failed) else seconds
        )

    def cached(self, type_id: int) -> bool:
        """True when item() answers from memory, without asking ESI: such answers do not count
        against the per-person lookup limit."""
        return self._fresh(self._orders, type_id, ORDER_SECONDS) and self._fresh(
            self._history, type_id, HISTORY_SECONDS
        )

    @staticmethod
    def _trim(store: dict) -> None:
        """At most CACHE_KEPT entries, failures included; the oldest go first."""
        while len(store) > CACHE_KEPT:
            store.pop(next(iter(store)))

    def _tradable(self, type_id: int) -> str:
        """The item's name; ValueError for what has no market."""
        item = self._catalog().by_id.get(type_id)
        if item is None or not item.marketable:
            raise ValueError("This item cannot be traded on the market.")
        return item.name

    def _region(self, type_id: int) -> int:
        return PLEX_REGION if type_id == PLEX else self.settings.region_id

    async def _local_orders(self, type_id: int) -> tuple[list[dict], MarketAnalysis, float]:
        """The orders in Jita 4-4 and Perimeter (PLEX: all), their best prices, and when."""
        region, esi = self._region(type_id), self._client()
        fetched = await self._cached(
            self._orders, type_id, ORDER_SECONDS, lambda: esi.fetch_orders(region, type_id)
        )
        orders = fetched.orders
        if type_id != PLEX:
            groups = group_orders(orders, self.settings)
            orders = [order for local in groups.values() for order in local]
        return orders, analyze_orders(orders), fetched.fetched_at.timestamp()

    async def _days(self, type_id: int) -> list[HistoryDay]:
        region, esi = self._region(type_id), self._client()
        return await self._cached(
            self._history, type_id, HISTORY_SECONDS, lambda: esi.fetch_history(region, type_id)
        )

    async def item(self, type_id: int, window: int) -> dict:
        """Current quotes plus the sell-timing verdict over `window` days."""
        if window not in WINDOWS:
            raise ValueError("Choose 7, 14, 30, 90, 180 or 365 days.")
        name = self._tradable(type_id)
        _, quotes, fetched_at = await self._local_orders(type_id)
        history = await self._days(type_id)
        result = analyze(
            history,
            quotes.best_buy,
            quotes.best_sell,
            today=datetime.fromtimestamp(self.clock(), UTC).date(),
            window=window,
        )
        data = {
            "type_id": type_id,
            "name": name,
            "window": window,
            "best_buy": _number(quotes.best_buy),
            "buy_volume": quotes.best_buy_volume,
            "best_sell": _number(quotes.best_sell),
            "sell_volume": quotes.best_sell_volume,
            "fetched_at": fetched_at,
            "changes": _changes(history),
            "analysis": None,
        }
        if result is not None:
            data["analysis"] = {
                "verdict": result.verdict,
                "label": result.label,
                "price_now": _number(result.price_now),
                "avg7": _number(result.avg7),
                "recent_days": result.recent_days,
                "average": _number(result.avg30),
                "low": _number(result.low30),
                "high": _number(result.high30),
                "position": _number(result.position),
                "trend": _number(result.trend),
                "volume7": _number(result.volume7),
                "volume": _number(result.volume30),
                "best_weekday": result.best_weekday,
                "notes": list(result.notes),
                "days": [
                    {"day": day.day.isoformat(), "average": float(day.average)}
                    for day in result.days
                ],
            }
        return data

    async def detail(self, type_id: int, window: int) -> dict:
        """item() plus what only the opened item shows: order book, history, recorded prices."""
        data = await self.item(type_id, window)
        orders, quotes, _ = await self._local_orders(type_id)
        data["book"] = _book(orders, quotes.best_buy)
        data["history"] = [
            [d.day.isoformat(), float(d.average), float(d.lowest), float(d.highest), d.volume]
            for d in await self._days(type_id)
        ]
        data["prices"] = await asyncio.to_thread(self._prices, type_id)
        return data

    # Trade hubs

    async def hubs(self, type_id: int) -> list[dict]:
        """The best prices in Jita, Amarr and Dodixie; nothing to compare for PLEX."""
        self._tradable(type_id)
        if type_id == PLEX:
            return []
        esi = self._client()

        async def quotes(region: int, station: int) -> MarketAnalysis:
            fetched = await self._cached(
                self._hubs,
                (region, type_id),
                ORDER_SECONDS,
                lambda: esi.fetch_orders(region, type_id),
            )
            return analyze_orders([o for o in fetched.orders if o.get("location_id") == station])

        async def jita() -> MarketAnalysis:
            return (await self._local_orders(type_id))[1]

        answers = await asyncio.gather(
            jita(),
            *(quotes(region, station) for _, region, station in HUBS),
            return_exceptions=True,
        )
        return [
            {"hub": name, "best_buy": None, "best_sell": None, "failed": True}
            if isinstance(answer, BaseException)
            else {
                "hub": name,
                "best_buy": _number(answer.best_buy),
                "best_sell": _number(answer.best_sell),
            }
            for name, answer in zip(("Jita", *(hub[0] for hub in HUBS)), answers, strict=True)
        ]

    def hubs_cached(self, type_id: int) -> bool:
        """Like cached(), for hubs()."""
        return type_id == PLEX or (
            self._fresh(self._orders, type_id, ORDER_SECONDS)
            and all(
                self._fresh(self._hubs, (region, type_id), ORDER_SECONDS) for _, region, _ in HUBS
            )
        )

    # Price alerts, kept with the account's watchlist

    def alerts(self, user: str) -> list[dict]:
        entry = self._all().get(user)
        return entry.get("alerts", []) if isinstance(entry, dict) else []

    def _change_alerts(self, user: str, change) -> list[dict]:
        """change(alerts, followed type IDs) gives the alerts to save."""
        with STORE_LOCK:
            data = self._all(quiet=False)
            if not isinstance(data.get(user), dict):  # still on the list a new account starts with
                seen = self.watchlist(user)
                items = [item["type_id"] for item in seen["items"]]
                data[user] = {"items": items, "window": seen["window"]}
            entry = data[user]
            entry["alerts"] = change(entry.get("alerts", []), entry.get("items", []))
            self._lists().save_document("watchlists", data)
            return entry["alerts"]

    async def _not_there_yet(self, alert: dict) -> None:
        """ValueError when the alert would ring at once."""
        try:
            _, quotes, _ = await self._local_orders(alert["type_id"])
        except Exception:  # EVE does not answer: the next round looks
            return
        if _reached(alert, quotes) is not None:
            raise ValueError("The price is already there. Choose one it has not reached yet.")

    async def add_alert(self, user: str, type_id, side, above, price) -> list[dict]:
        if type(type_id) is not int or side not in ("buy", "sell") or type(above) is not bool:
            raise ValueError("Invalid alert.")
        # The top is far above any price in EVE, and keeps a huge whole number out of isfinite().
        if type(price) not in (int, float) or not 0 < price < 1e15 or not math.isfinite(price):
            raise ValueError("Type a price, e.g. 1.25b or 450m.")
        self._tradable(type_id)
        alert = {
            "id": secrets.token_hex(4),
            "type_id": type_id,
            "side": side,
            "above": above,
            "price": price,
            "on": True,
            "rang_at": None,
            "rang_price": None,
        }
        await self._not_there_yet(alert)

        def add(alerts: list[dict], followed: list[int]) -> list[dict]:
            if type_id not in followed:
                raise ValueError("Follow the item first.")
            if len(alerts) >= MAX_ALERTS:
                raise ValueError(f"You can have at most {MAX_ALERTS} price alerts.")
            return [*alerts, alert]

        return await asyncio.to_thread(self._change_alerts, user, add)

    async def rearm_alert(self, user: str, alert_id: str) -> list[dict]:
        """Switch an alert that rang on again."""
        alert = next((a for a in self.alerts(user) if a["id"] == alert_id), None)
        if alert is None:
            raise ValueError("This alert is gone.")
        await self._not_there_yet(alert)
        on = {"on": True, "rang_at": None, "rang_price": None}
        return await asyncio.to_thread(
            self._change_alerts,
            user,
            lambda alerts, _: [{**a, **on} if a["id"] == alert_id else a for a in alerts],
        )

    def remove_alert(self, user: str, alert_id: str) -> list[dict]:
        return self._change_alerts(
            user, lambda alerts, _: [a for a in alerts if a["id"] != alert_id]
        )

    async def check_alerts(self, allowed) -> list[tuple[str, dict]]:
        """The alerts whose price is there now, as (account, alert). Each is switched off
        before it is given back, so it rings once. Those of accounts that are not
        allowed(account) wait."""
        armed = {}
        for user, entry in (await asyncio.to_thread(self._all)).items():
            alerts = entry.get("alerts", []) if isinstance(entry, dict) else []
            on = [alert for alert in alerts if alert["on"]]
            if on and allowed(user):
                for alert in on:
                    armed.setdefault(alert["type_id"], []).append((user, alert))
        rang = {}
        async for type_id, quotes, at in self._best_prices(sorted(armed)):
            for user, alert in armed[type_id]:
                price = _reached(alert, quotes)
                if price is not None:
                    rang[user, alert["id"]] = {
                        "on": False,
                        "rang_at": at,
                        "rang_price": _number(price),
                    }
        return await asyncio.to_thread(self._switch_off, rang) if rang else []

    def _switch_off(self, rang: dict) -> list[tuple[str, dict]]:
        """Save what rang; one that was removed or switched off meanwhile does not ring."""
        done = []
        with STORE_LOCK:
            data = self._all(quiet=False)
            for (user, alert_id), change in rang.items():
                for alert in (data.get(user) or {}).get("alerts", []):
                    if alert["id"] == alert_id and alert["on"]:
                        alert.update(change)
                        done.append((user, alert))
            self._lists().save_document("watchlists", data)
        return done

    # Recorded prices

    def _followed(self) -> list[int]:
        """Every item on someone's list, and the bot's own: a new account starts with those."""
        found = {item.type_id for item in self.settings.enabled_items}
        for entry in self._all().values():
            if isinstance(entry, dict):
                found.update(i for i in entry.get("items", []) if type(i) is int)
        by_id = self._catalog().by_id
        return sorted(i for i in found if i in by_id and by_id[i].marketable)

    async def _best_prices(self, type_ids: list[int]):
        """(type ID, best prices, when) of each item EVE answers for."""
        failures = 0
        for type_id in type_ids:
            try:
                _, quotes, at = await self._local_orders(type_id)
            except Exception:  # left out, never an invented price
                failures += 1
                if failures == PRICE_FAILURES:
                    return
                continue
            failures = 0
            yield type_id, quotes, at

    async def record_prices(self) -> int:
        """Save the best prices of every followed item now; how many were saved."""
        rows = []
        followed = await asyncio.to_thread(self._followed)
        async for type_id, quotes, at in self._best_prices(followed):
            if quotes.best_buy is not None or quotes.best_sell is not None:
                rows.append((type_id, at, _number(quotes.best_buy), _number(quotes.best_sell)))
        await asyncio.to_thread(self._save_prices, rows)
        return len(rows)

    def _save_prices(self, rows: list[tuple]) -> None:
        with self._lists().write() as db:
            db.executemany(
                "INSERT INTO market_prices (type_id, at, buy, sell) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (type_id, at) DO NOTHING",
                rows,
            )
            db.execute(
                "DELETE FROM market_prices WHERE at < ?",
                (self.clock() - PRICES_KEPT_DAYS * 86400,),
            )

    def _prices(self, type_id: int) -> list[list]:
        store = self._lists()
        with store.lock:
            rows = store.db.execute(
                "SELECT at, buy, sell FROM market_prices WHERE type_id = ? AND at >= ? ORDER BY at",
                (type_id, self.clock() - PRICES_SHOWN_DAYS * 86400),
            ).fetchall()
        return [list(row) for row in rows]
