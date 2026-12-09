"""Audit 7, 7C-1..7C-2: the panel's helper modules (market item search, unknown names)."""

import time

from wabot import panel_names
from wabot.item_catalog import CatalogItem, ItemCatalog
from wabot.panel_market import MarketWatch
from wabot.panel_names import NameCache

# 7C-1 ----------------------------------------------------------------------------------


def test_a_huge_item_search_does_not_burn_the_cpu(tmp_path):
    items = [CatalogItem(i, f"Item {i} ee", True) for i in range(1, 30_001)]
    watch = MarketWatch(
        settings=None, store_path=tmp_path / "w.json", catalog=ItemCatalog(items, 0)
    )
    started = time.perf_counter()
    found = watch.search(" ".join(["e"] * 3000))
    # Before: every one of the 3000 words was checked against every item (seconds).
    assert time.perf_counter() - started < 0.3
    assert found == []


def test_item_search_still_finds_items(tmp_path):
    items = [CatalogItem(1, "Tritanium", True), CatalogItem(2, "Tritanium Thing", False)]
    watch = MarketWatch(
        settings=None, store_path=tmp_path / "w.json", catalog=ItemCatalog(items, 0)
    )
    assert watch.search("  trit   trit ") == [{"type_id": 1, "name": "Tritanium"}]


# 7C-2 ----------------------------------------------------------------------------------


async def test_names_esi_does_not_know_are_not_kept_forever(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_names, "UNKNOWN_KEPT", 100)
    now = [1_000_000.0]

    async def fetch_ids(names):
        return {}

    cache = NameCache(
        tmp_path / "names.json", fetch=None, fetch_ids=fetch_ids, clock=lambda: now[0]
    )
    for round_ in range(20):
        await cache.character_ids([f"Fake Name {round_} {i}" for i in range(50)])
        now[0] += 2 * 3600  # the forum post is rewritten later with new names
    assert len(cache._unknown) <= 150
