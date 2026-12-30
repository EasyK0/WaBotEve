"""Loot from a site: what a cargo hold gained between two copies of it (2.19.0).

A pilot copies the cargo window before the site and again after it; only what grew is loot.
Nothing here reads a file, a database or the network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from wabot.item_catalog import CatalogItem, ItemCatalog, _fold

MAX_PASTE_CHARS = 25_000  # two of them fit in one request to the panel
MAX_AMOUNT = 1_000_000_000_000
SPACES = re.compile("[\u00a0\u2007\u2009\u202f ]+")
PLAIN = re.compile(r"\d+")
# 1,080 1.080 1'080 and 1 080; never 1.5, which could be a decimal or a separator.
GROUPED = re.compile(r"\d{1,3}([,.' ])\d{3}(\1\d{3})*")
AMOUNT_AFTER = re.compile(r"(.+?) +[x\u00d7] ?(\d[\d,.' ]*)", re.IGNORECASE)
AMOUNT_BEFORE = re.compile(r"(\d[\d,.' ]*?) ?[x\u00d7] +(.+)", re.IGNORECASE)
AMOUNT_LAST = re.compile(r"(.+?) +(\d[\d,.']*)")


def read_amount(text: str) -> int | None:
    text = SPACES.sub(" ", text.strip()).replace("\u2019", "'")
    if not PLAIN.fullmatch(text) and not GROUPED.fullmatch(text):
        return None
    amount = int(re.sub("[,.' ]", "", text))
    return amount if 0 < amount <= MAX_AMOUNT else None


def clean_name(name: str) -> str:
    """As the catalog spells it: single spaces, and no * that marks a translated name."""
    return SPACES.sub(" ", name).strip().removesuffix("*").strip()


class LootItems:
    """EVE items by their exact name; a dozen names belong to two items."""

    def __init__(self, catalog: ItemCatalog, kinds: ItemCatalog | None = None):
        self.by_id = catalog.by_id
        self.by_name: dict[str, list[CatalogItem]] = {}
        for item in catalog.items:
            self.by_name.setdefault(_fold(clean_name(item.name)), []).append(item)
        # A list downloaded before 2.19.0 has no kinds yet: the bundled one tells them.
        source = catalog if any(item.kind for item in catalog.items) or kinds is None else kinds
        self.kinds = {item.type_id: item.kind for item in source.items if item.kind}

    def named(self, name: str) -> list[CatalogItem]:
        return self.by_name.get(_fold(clean_name(name)), [])

    def kind(self, type_id: int) -> str:
        return self.kinds.get(type_id, "")


@dataclass
class Cargo:
    amounts: dict[int, int] = field(default_factory=dict)
    problems: list[dict] = field(default_factory=list)


def _read_line(raw: str, items: LootItems) -> tuple[str, int | None] | None:
    if "\t" in raw:
        cells = raw.split("\t")
        name = clean_name(cells[0])
        if not name:
            return None
        amount = cells[1].strip()
        # The game leaves the amount empty for one assembled item.
        return name, 1 if amount == "" else read_amount(amount)
    text = clean_name(raw)
    # The whole name first: names like "Cap Booster 25" end in a number.
    if items.named(text):
        return text, 1
    if found := AMOUNT_AFTER.fullmatch(text):
        return found[1], read_amount(found[2])
    if found := AMOUNT_BEFORE.fullmatch(text):
        return found[2], read_amount(found[1])
    found = AMOUNT_LAST.fullmatch(text)
    if found and items.named(found[1]):
        return found[1], read_amount(found[2])
    return None


def read_cargo(text: str, items: LootItems) -> Cargo:
    cargo = Cargo()
    for number, raw in enumerate(re.split("\r\n|\n|\r", text), start=1):
        if not raw.strip():
            continue
        reading = _read_line(raw, items)
        found = items.named(reading[0]) if reading else []
        if not reading:
            why = "This line is not an item with an amount."
        elif not found:
            why = "No EVE item has this name."
        elif len(found) > 1:
            why = "Two EVE items share this name."
        elif reading[1] is None:
            why = "The amount is not a whole number."
        else:
            type_id = found[0].type_id
            cargo.amounts[type_id] = cargo.amounts.get(type_id, 0) + reading[1]
            continue
        cargo.problems.append({"line": number, "text": raw.strip()[:120], "why": why})
    return cargo


@dataclass
class Difference:
    loot: dict[int, int]
    used: dict[int, int]  # what left the hold: ammo, paste; never taken off the loot
    blueprints: dict[int, int]  # never loot: a copy in the hold says nothing about its worth


def compare(before: Cargo, after: Cargo, items: LootItems) -> Difference:
    result = Difference({}, {}, {})
    for type_id in sorted(before.amounts.keys() | after.amounts.keys()):
        change = after.amounts.get(type_id, 0) - before.amounts.get(type_id, 0)
        if change > 0:
            kept = result.blueprints if items.kind(type_id) == "blueprint" else result.loot
            kept[type_id] = change
        elif change < 0:
            result.used[type_id] = -change
    return result


def unit_prices(quote: dict | None) -> tuple[float | None, float | None]:
    """(sell, buy) of one unit: Jita 4-4 first, then The Forge for what Jita does not sell."""
    quote = quote or {}

    def first(side: str) -> float | None:
        for market in ("jita", "forge"):
            price = (quote.get(market) or {}).get(side)
            if price:
                return price
        return None

    return first("sell"), first("buy")


def median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def summary(runs: list[dict]) -> dict:
    """One pilot's own figures. `runs` are newest first, each with `total` and `items`."""
    totals = [run["total"] for run in runs]
    seen: dict[int, dict] = {}
    for run in runs:
        for item in run["items"]:
            row = seen.setdefault(
                item["type_id"],
                {"type_id": item["type_id"], "name": item["name"], "runs": 0, "amount": 0, "value": 0.0},
            )
            row["runs"] += 1
            row["amount"] += item["amount"]
            row["value"] += item["value"]
    best = max(runs, key=lambda run: run["total"], default=None)
    return {
        "runs": len(runs),
        "total": sum(totals),
        "median": median(totals),
        "average": sum(totals) / len(totals) if totals else 0.0,
        "best": {"total": best["total"], "at": best["at"]} if best else None,
        "last": {"total": runs[0]["total"], "at": runs[0]["at"]} if runs else None,
        "items": sorted(seen.values(), key=lambda row: (-row["value"], row["name"])),
    }
