"""Personal market watchlists for the web panel (1.13.0).

Every panel account picks its own items and the history window (7 to 365 days)
for the "is it a good time to sell" analysis. The panel asks ESI itself, with
the same client, scope (Jita 4-4 and Perimeter) and taxes as the bot's report.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from wabot.item_catalog import ItemCatalog
from wabot.market_analysis import analyze
from wabot.market_config import MarketSettings
from wabot.market_esi import ESIClient
from wabot.market_report import analyze_orders, group_orders
from wabot.panel_store import STORE_NAME, PanelStore

WINDOWS = (7, 14, 30, 90, 180, 365)
DEFAULT_WINDOW = 30
MAX_ITEMS = 30
STORE_LOCK = threading.Lock()
FAILED_SECONDS = 60  # a failed ESI answer is kept this long


@dataclass(frozen=True)
class Failed:
    """A lookup that failed: its kind and message only, no traceback or frames (audit 3)."""

    kind: type
    message: str

    def again(self) -> Exception:
        try:
            return self.kind(self.message)
        except Exception:  # an exception class that wants other arguments
            return RuntimeError(self.message)


SEARCH_LIMIT = 25
# Audit 7 (7C-1): longer than any item name. A query of 3000 one-letter words took the
# catalog search about 2 s of CPU per request, with no limit on the requests.
SEARCH_MAX_QUERY = 100
ORDER_SECONDS = 5 * 60
HISTORY_SECONDS = 60 * 60
CATALOG_DAYS = 7  # how often the server gets CCP's item list again (new ships, items)
CACHE_KEPT = 500  # items per cache (orders, history)


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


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
        return {
            "items": [{"type_id": type_id, "name": self.name(type_id)} for type_id in items],
            "window": window,
            "windows": list(WINDOWS),
        }

    def save(self, user: str, items, window) -> dict:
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
        with STORE_LOCK:  # two people saving at once both keep their list (audit B7)
            data = self._all(quiet=False)
            data[user] = {"items": unique, "window": window}
            self._lists().save_document("watchlists", data)
        return self.watchlist(user)

    def rename(self, old: str, new: str) -> None:
        with STORE_LOCK:
            data = self._all(quiet=False)
            if old in data:
                data[new] = data.pop(old)
                self._lists().save_document("watchlists", data)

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
                # ESI failed a moment ago: do not ask again at once (audit 2). A new exception
                # each time: raising the kept one again grew its traceback (audit 3).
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
        """True when item() answers from memory, without asking ESI (2.9.3: cached answers
        no longer count against the per-person lookup limit)."""
        return self._fresh(self._orders, type_id, ORDER_SECONDS) and self._fresh(
            self._history, type_id, HISTORY_SECONDS
        )

    @staticmethod
    def _trim(store: dict) -> None:
        """At most CACHE_KEPT entries, the oldest go first. Audit 6 (6C-6): failures were
        never counted, and one pop per success never brought the cache back down."""
        while len(store) > CACHE_KEPT:
            store.pop(next(iter(store)))

    async def item(self, type_id: int, window: int) -> dict:
        """Current Jita/Perimeter quotes plus the sell-timing verdict over `window` days."""
        if window not in WINDOWS:
            raise ValueError("Choose 7, 14, 30, 90, 180 or 365 days.")
        catalog_item = self._catalog().by_id.get(type_id)
        if catalog_item is None or not catalog_item.marketable:
            raise ValueError("This item cannot be traded on the market.")
        region = self.settings.region_id
        esi = self._client()
        fetched = await self._cached(
            self._orders, type_id, ORDER_SECONDS, lambda: esi.fetch_orders(region, type_id)
        )
        history = await self._cached(
            self._history, type_id, HISTORY_SECONDS, lambda: esi.fetch_history(region, type_id)
        )
        groups = group_orders(fetched.orders, self.settings)
        quotes = analyze_orders([order for local in groups.values() for order in local])
        result = analyze(
            history,
            quotes.best_buy,
            quotes.best_sell,
            today=datetime.fromtimestamp(self.clock(), UTC).date(),
            sales_tax=self.settings.sales_tax_percent,
            broker_fee=self.settings.broker_fee_percent,
            window=window,
        )
        data = {
            "type_id": type_id,
            "name": catalog_item.name,
            "window": window,
            "best_buy": _number(quotes.best_buy),
            "buy_volume": quotes.best_buy_volume,
            "best_sell": _number(quotes.best_sell),
            "sell_volume": quotes.best_sell_volume,
            "fetched_at": fetched.fetched_at.timestamp(),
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
                "instant_net": _number(result.instant_net),
                "listing_net": _number(result.listing_net),
                "notes": list(result.notes),
                "days": [
                    {"day": day.day.isoformat(), "average": float(day.average)}
                    for day in result.days
                ],
            }
        return data
