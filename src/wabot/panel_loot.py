"""Loot on Live (2.19.0): Jita prices and every pilot's own, private list of runs."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

import aiohttp

from wabot.item_catalog import BUNDLED_CATALOG, ItemCatalog
from wabot.loot import LootItems, compare, read_cargo, summary, unit_prices
from wabot.panel_store import PanelStore

# Fuzzwork's market summary: one request prices up to 100 items. "percentile" is the
# average of the best 5% of the volume, so one silly order does not set the price.
PRICES_URL = "https://market.fuzzwork.co.uk/aggregates/"
MARKETS = {"jita": "station=60003760", "forge": "region=10000002"}
PRICE_SECONDS = 3600
NO_PRICE_SECONDS = 300  # an item without any price is asked for again sooner (2.19.1)
MAX_LOOT_TYPES = 300  # different items in one count: at most six requests for prices
PRICES_KEPT = 5000
RUNS_KEPT = 500  # per account; the oldest go when a new one is saved
RUNS_SHOWN = 100


class PricesDown(RuntimeError):
    """The price service did not answer as expected."""


class TooManyItems(ValueError):
    """More different items than one count prices."""


async def fetch_json(url: str):
    timeout = aiohttp.ClientTimeout(total=15)
    headers = {"User-Agent": "wabot-panel"}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        async with session.get(url) as response:
            if response.status != 200:
                raise PricesDown(f"HTTP {response.status}")
            return json.loads(await response.read())


def _side(row) -> float | None:
    try:
        price, orders = float(row["percentile"]), float(row["orderCount"])
    except (KeyError, TypeError, ValueError):
        return None
    return price if price > 0 and orders > 0 else None


@dataclass
class LootPrices:
    fetch: object = fetch_json
    clock: object = time.time
    _kept: dict = field(default_factory=dict)  # type ID -> (when, quote)

    async def quotes(self, type_ids: list[int]) -> dict[int, dict]:
        now = self.clock()
        wanted = [
            t for t in type_ids if t not in self._kept or now - self._kept[t][0] >= PRICE_SECONDS
        ]
        if wanted:
            fresh: dict[int, dict] = {t: {} for t in wanted}
            for market, where in MARKETS.items():
                for start in range(0, len(wanted), 100):
                    part = wanted[start : start + 100]
                    try:
                        data = await self.fetch(f"{PRICES_URL}?{where}&types={','.join(map(str, part))}")
                    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                        raise PricesDown(type(exc).__name__) from exc
                    if not isinstance(data, dict):
                        raise PricesDown("unexpected answer")
                    for type_id in part:
                        row = data.get(str(type_id))
                        row = row if isinstance(row, dict) else {}
                        fresh[type_id][market] = {
                            "sell": _side(row.get("sell")),
                            "buy": _side(row.get("buy")),
                        }
            if len(self._kept) > PRICES_KEPT:
                self._kept.clear()
            early = PRICE_SECONDS - NO_PRICE_SECONDS
            for t, quote in fresh.items():
                priced = unit_prices(quote) != (None, None)
                self._kept[t] = (now if priced else now - early, quote)
        return {t: self._kept[t][1] for t in type_ids}


def loot_items(catalog: ItemCatalog) -> LootItems:
    return LootItems(catalog, ItemCatalog.read(BUNDLED_CATALOG))


async def work_out(before: str, after: str, skip: bool, items: LootItems, prices: LootPrices) -> dict:
    """Everything the page shows for two pasted cargo holds. `skip`: lines that could not
    be read are left out instead of stopping the count."""
    holds = {"before": read_cargo(before, items), "after": read_cargo(after, items)}
    problems = [
        {"side": side, **problem} for side, hold in holds.items() for problem in hold.problems
    ]
    if problems and not skip:
        return {"ready": False, "problems": problems}
    change = compare(holds["before"], holds["after"], items)
    if len(change.loot) > MAX_LOOT_TYPES:
        raise TooManyItems
    quotes = await prices.quotes(list(change.loot))

    def names(amounts: dict[int, int]) -> list[dict]:
        return [{"name": items.by_id[t].name, "amount": n} for t, n in amounts.items()]

    rows = []
    for type_id, amount in change.loot.items():
        quote = quotes.get(type_id) or {}
        sell, buy = unit_prices(quote)
        jita_sell = (quote.get("jita") or {}).get("sell")
        rows.append(
            {
                "type_id": type_id,
                "name": items.by_id[type_id].name,
                "amount": amount,
                "salvage": items.kind(type_id) == "salvage",
                "sell": sell,
                "buy": buy,
                # Which price the value uses when Jita has no sell order (2.19.1).
                "priced": "" if jita_sell or not (sell or buy) else "forge" if sell else "buy",
                "value": round((sell or buy or 0) * amount, 2),
            }
        )
    rows.sort(key=lambda row: (-row["value"], row["name"]))
    return {
        "ready": True,
        "problems": problems,
        "items": rows,
        "used": names(change.used),
        "blueprints": names(change.blueprints),
        "total_sell": round(sum(row["value"] for row in rows), 2),
        "total_buy": round(sum((row["buy"] or 0) * row["amount"] for row in rows), 2),
        "unpriced": [row["name"] for row in rows if not row["sell"] and not row["buy"]],
    }


class LootBook:
    """The saved runs. Every read and write names the account: nobody sees another's."""

    def __init__(self, store: PanelStore):
        self.store = store

    def add(self, account: str, at: float, result: dict) -> int:
        rows = [[r["type_id"], r["amount"], r["sell"], r["buy"]] for r in result["items"]]
        with self.store.write() as db:
            run_id = db.execute(
                "INSERT INTO loot_runs (account, at, total_sell, total_buy, items)"
                " VALUES (?, ?, ?, ?, ?)",
                (account, at, result["total_sell"], result["total_buy"], json.dumps(rows)),
            ).lastrowid
            db.execute(
                "DELETE FROM loot_runs WHERE account = ? AND id NOT IN (SELECT id FROM"
                " loot_runs WHERE account = ? ORDER BY at DESC, id DESC LIMIT ?)",
                (account, account, RUNS_KEPT),
            )
        return run_id

    def remove(self, account: str, run_id: int) -> bool:
        with self.store.write() as db:
            done = db.execute(
                "DELETE FROM loot_runs WHERE account = ? AND id = ?", (account, run_id)
            ).rowcount
        return bool(done)

    def forget(self, account: str) -> None:
        with self.store.write() as db:
            db.execute("DELETE FROM loot_runs WHERE account = ?", (account,))

    def view(self, account: str, items: LootItems) -> dict:
        with self.store.lock:
            found = self.store.db.execute(
                "SELECT id, at, total_sell, total_buy, items FROM loot_runs WHERE account = ?"
                " ORDER BY at DESC, id DESC",
                (account,),
            ).fetchall()
        runs = []
        for run_id, at, total_sell, total_buy, rows in found:
            listed = []
            for type_id, amount, sell, buy in json.loads(rows):
                item = items.by_id.get(type_id)
                listed.append(
                    {
                        "type_id": type_id,
                        "name": item.name if item else f"Type {type_id}",
                        "amount": amount,
                        "value": round((sell or buy or 0) * amount, 2),
                    }
                )
            runs.append(
                {"id": run_id, "at": at, "total": total_sell, "buy": total_buy, "items": listed}
            )
        return {"summary": summary(runs), "runs": runs[:RUNS_SHOWN]}
