"""The Market tab's item page: order book, price changes, hubs, own taxes, recorded prices."""

import asyncio
import sqlite3
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer

from wabot import panel_routes_market
from wabot.desktop_support import json_bytes
from wabot.item_catalog import CatalogItem, ItemCatalog
from wabot.market_config import MarketSettings
from wabot.market_esi import ESIError, FetchedOrders, HistoryDay
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users, set_user
from wabot.panel_market import PRICES_KEPT_DAYS, MarketWatch
from wabot.panel_store import STORE_NAME, PanelStore

NOW = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
LAST_DAY = date(2026, 11, 11)
JITA, AMARR, DODIXIE, PLEX_REGION = 10000002, 10000043, 10000032, 19000001
JITA_STATION, AMARR_STATION, DODIXIE_STATION = 60003760, 60008494, 60011866
PLEX = 44992
HEADERS = {"X-Wabot-Panel": "1"}
SETTINGS = MarketSettings.from_config(None, environ={})


def order(buy, price, units, location=JITA_STATION, **more):
    return {
        "location_id": location,
        "price": price,
        "volume_remain": units,
        "is_buy_order": buy,
        **more,
    }


class FakeESI:
    def __init__(self, orders=None, history=None):
        self.orders = orders or {}
        self.days = history or []
        self.asked = []
        self.down = set()  # regions or type IDs that fail

    async def fetch_orders(self, region, type_id):
        self.asked.append(("orders", region, type_id))
        if {region, type_id} & self.down:
            raise ESIError("ESI HTTP 500")
        return FetchedOrders(self.orders.get(region, []), NOW)

    async def fetch_history(self, region, type_id):
        self.asked.append(("history", region, type_id))
        return self.days

    async def close(self):
        pass


def day(ago, average, volume=100):
    price = Decimal(average)
    return HistoryDay(LAST_DAY - timedelta(days=ago), price, price + 5, price - 5, volume, 3)


@pytest.fixture
def make(tmp_path):
    def build(esi, clock=NOW.timestamp):
        catalog = ItemCatalog(
            [
                CatalogItem(1, "Datacaster", True),
                CatalogItem(3, "Tritanium", True),
                CatalogItem(PLEX, "PLEX", True),
            ],
            "test",
        )
        return MarketWatch(
            SETTINGS, tmp_path / "watchlists.json", catalog=catalog, esi=esi, clock=clock
        )

    return build


# Prices of one item ---------------------------------------------------------------


async def test_plex_is_asked_for_on_its_own_market_with_every_order_there(make):
    # PLEX has one market for all of EVE, region 19000001: The Forge has no order for it.
    esi = FakeESI(
        {PLEX_REGION: [order(True, 90, 5, 1040000000000), order(False, 100, 7, 60000001)]},
        [day(n, 95) for n in range(40, -1, -1)],
    )
    data = await make(esi).detail(PLEX, 30)
    assert (data["best_buy"], data["best_sell"]) == (90, 100)
    assert data["analysis"]["volume"] == 100
    assert {region for _, region, _ in esi.asked} == {PLEX_REGION}
    assert await make(esi).hubs(PLEX) == []


async def test_the_order_book_has_levels_from_the_best_price_down_without_joke_bids(make):
    esi = FakeESI(
        {
            JITA: [
                order(True, 100, 10),
                order(True, 100, 5),
                order(True, 100, 50, min_volume=20),
                order(True, 110, 1),
                order(True, 2, 11_000_000),  # below half of the best bid: nobody sells to it
                order(False, 130, 4),
                order(False, 120, 6),
                order(False, 119, 9, location=60000001),  # another station
            ]
        }
    )
    book = (await make(esi).detail(1, 30))["book"]
    assert book["buy"] == [[110, 1, 1], [100, 15, 1], [100, 50, 20]]  # price, units, minimum
    assert book["sell"] == [[120, 6], [130, 4]]


async def test_orders_with_a_smallest_sale_are_not_added_up(make):
    # Selling 15 to two orders that each want at least 10 fills only one of them.
    esi = FakeESI(
        {JITA: [order(True, 100, 10, min_volume=10), order(True, 100, 10, min_volume=10)]}
    )
    assert (await make(esi).detail(1, 30))["book"]["buy"] == [[100, 10, 10], [100, 10, 10]]
    # The rest of an order can be smaller than its smallest sale: then the rest is enough.
    esi = FakeESI({JITA: [order(True, 100, 3, min_volume=10)]})
    assert (await make(esi).detail(1, 30))["book"]["buy"] == [[100, 3, 3]]


async def test_changes_compare_the_newest_day_with_the_day_that_long_ago(make):
    days = [day(365, 50), day(31, 80), day(7, 100), day(1, 160), day(0, 120)]
    data = await make(FakeESI(history=days)).detail(1, 30)
    # Nobody traded 30 days ago: the day before that counts.
    assert data["changes"] == {"1": -25, "7": 20, "30": 50, "365": 140}
    young = await make(FakeESI(history=[day(1, 100), day(0, 110)])).item(3, 30)
    assert young["changes"] == {"1": 10, "7": None, "30": None, "365": None}
    assert (await make(FakeESI()).item(3, 30))["changes"]["1"] is None


async def test_the_item_page_gets_the_whole_daily_history(make):
    days = [day(n, 100 + n, volume=n) for n in range(390, -1, -1)]
    data = await make(FakeESI(history=days)).detail(1, 7)
    assert len(data["history"]) == 391
    assert data["history"][-1] == ["2026-11-11", 100, 95, 105, 0]  # day, average, low, high, units
    assert len(data["analysis"]["days"]) == 7


# Trade hubs -----------------------------------------------------------------------


async def test_hubs_show_the_best_prices_of_each_hub_station(make):
    esi = FakeESI(
        {
            JITA: [order(False, 100, 1), order(True, 90, 1)],
            AMARR: [
                order(False, 125, 1, AMARR_STATION),
                order(False, 60, 1, 60000001),  # somewhere else in the region
            ],
        }
    )
    assert await make(esi).hubs(1) == [
        {"hub": "Jita", "best_buy": 90, "best_sell": 100},
        {"hub": "Amarr", "best_buy": None, "best_sell": 125},
        {"hub": "Dodixie", "best_buy": None, "best_sell": None},
    ]


async def test_a_hub_that_does_not_answer_does_not_hide_the_others(make):
    esi = FakeESI({JITA: [order(False, 100, 1)]})
    esi.down = {AMARR}
    hubs = await make(esi).hubs(1)
    assert [h["hub"] for h in hubs if h.get("failed")] == ["Amarr"]
    assert hubs[0]["best_sell"] == 100


async def test_hubs_are_kept_like_the_other_prices(make):
    esi = FakeESI()
    watch = make(esi)
    assert watch.hubs_cached(1) is False
    await watch.hubs(1)
    asked = len(esi.asked)
    await watch.hubs(1)
    assert len(esi.asked) == asked == 3 and watch.hubs_cached(1) is True
    assert watch.hubs_cached(PLEX) is True  # nothing to ask for


# Own taxes ------------------------------------------------------------------------


def test_every_account_has_its_own_taxes_and_the_bots_until_then(make):
    watch = make(FakeESI())
    assert watch.watchlist("dax")["taxes"] == {"sales_tax": 3.375, "broker_fee": 1.5}
    saved = watch.save("dax", [1], 30, {"sales_tax": "2,25", "broker_fee": 1})
    assert saved["taxes"] == {"sales_tax": 2.25, "broker_fee": 1}
    # A save without taxes (a page from before the update) keeps them.
    assert watch.save("dax", [1, 3], 7)["taxes"] == {"sales_tax": 2.25, "broker_fee": 1}
    assert watch.watchlist("orin")["taxes"]["sales_tax"] == 3.375


@pytest.mark.parametrize(
    "taxes",
    [
        {"sales_tax": -1, "broker_fee": 1},
        {"sales_tax": "a lot", "broker_fee": 1},
        {"sales_tax": 60, "broker_fee": 40},
        {"sales_tax": 3},
        [3, 1],
    ],
)
def test_impossible_taxes_are_refused_and_nothing_is_saved(make, taxes):
    watch = make(FakeESI())
    watch.save("dax", [1], 30)
    with pytest.raises(ValueError):
        watch.save("dax", [3], 30, taxes)
    assert [i["type_id"] for i in watch.watchlist("dax")["items"]] == [1]


# Recorded prices ------------------------------------------------------------------


async def test_the_server_records_the_prices_of_every_followed_item(make):
    now = [NOW.timestamp()]
    esi = FakeESI({JITA: [order(True, 90, 1), order(False, 100, 1)]})
    watch = make(esi, clock=lambda: now[0])
    watch.save("dax", [1], 30)
    watch.save("orin", [1, 3], 30)
    assert await watch.record_prices() == 2  # each item once
    assert (await watch.detail(3, 7))["prices"] == [[NOW.timestamp(), 90, 100]]
    # The same ESI answer again is not a second price.
    await watch.record_prices()
    assert len((await watch.detail(3, 7))["prices"]) == 1


async def test_a_failed_lookup_leaves_a_gap_and_the_rest_goes_on(make):
    esi = FakeESI({JITA: [order(False, 100, 1)]})
    esi.down = {1}
    watch = make(esi)
    watch.save("dax", [1, 3], 30)
    assert await watch.record_prices() == 1
    esi.down = set()
    watch._orders.clear()
    assert (await watch.detail(1, 7))["prices"] == []
    assert (await watch.detail(3, 7))["prices"] == [[NOW.timestamp(), None, 100]]


async def test_an_item_nobody_sells_or_buys_gets_no_price(make):
    watch = make(FakeESI())
    watch.save("dax", [1], 30)
    assert await watch.record_prices() == 0


async def test_a_dead_esi_is_not_asked_for_every_item(make, monkeypatch):
    # One request waits for the other, so a long list of failing ones would hold up the pilots.
    esi = FakeESI()
    esi.down = {JITA}
    watch = make(esi)
    monkeypatch.setattr(watch, "_followed", lambda: list(range(100, 200)))
    assert await watch.record_prices() == 0
    assert len(esi.asked) == 3


async def test_single_failures_do_not_end_the_round(make, monkeypatch):
    esi = FakeESI({JITA: [order(False, 100, 1)]})
    esi.down = {100, 101, 103, 104}
    watch = make(esi)
    monkeypatch.setattr(watch, "_followed", lambda: [100, 101, 102, 103, 104, 105])
    assert await watch.record_prices() == 2


async def test_old_prices_go_and_the_page_gets_one_week(make):
    now = [NOW.timestamp()]
    watch = make(FakeESI({JITA: [order(False, 100, 1)]}), clock=lambda: now[0])
    watch.save("dax", [1], 30)
    old = now[0] - PRICES_KEPT_DAYS * 86400
    with watch._lists().write() as db:
        db.executemany(
            "INSERT INTO market_prices (type_id, at, buy, sell) VALUES (1, ?, 1, 2)",
            [(old - 1,), (old + 60,), (now[0] - 8 * 86400,), (now[0] - 6 * 86400,)],
        )
    await watch.record_prices()
    left = watch._lists().db.execute("SELECT count(*) FROM market_prices").fetchone()[0]
    assert left == 4  # only the oldest one is gone
    prices = (await watch.detail(1, 7))["prices"]
    assert [at for at, _, _ in prices] == [now[0] - 6 * 86400, now[0]]


def test_a_panel_database_of_2_19_gets_the_price_table_and_keeps_its_data(tmp_path):
    path = tmp_path / STORE_NAME
    store = PanelStore(path)
    store.save_document("watchlists", {"dax": {"items": [1], "window": 14}})
    store.close()
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE market_prices")
        db.execute("PRAGMA user_version = 6")
    db.close()
    store = PanelStore(path)
    assert store.db.execute("SELECT count(*) FROM market_prices").fetchone()[0] == 0
    assert store.document("watchlists") == {"dax": {"items": [1], "window": 14}}
    store.close()


# The routes -----------------------------------------------------------------------


@pytest.fixture
async def client(tmp_path, make):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": [], "servers": []}))
    store = PanelStore(tmp_path / STORE_NAME)
    set_user(store, "dax", "dax password 1", admin=True)
    set_user(store, "orin", "orin password 1")
    users = load_users(store)
    users["orin"]["roles"] = []
    save_users(store, users)
    store.close()
    esi = FakeESI({JITA: [order(True, 90, 1), order(False, 100, 1)]}, [day(n, 95) for n in (1, 0)])
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        store_path=tmp_path / STORE_NAME,
        control_path=tmp_path / "request",
        options_path=tmp_path / "options.json",
        audit_path=tmp_path / "audit.log",
        market_watch=make(esi),
        clock=NOW.timestamp,
    )
    test_client = TestClient(TestServer(create_app(panel)))
    await test_client.start_server()
    test_client.esi = esi
    yield test_client
    await test_client.close()


async def login(client, name):
    body = {"username": name, "password": f"{name} password 1"}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def test_the_item_page_routes_answer(client):
    await login(client, "dax")
    detail = await (await client.get("/api/watch/1/detail?window=7")).json()
    assert detail["best_sell"] == 100 and detail["book"]["sell"] == [[100, 1]]
    hubs = await (await client.get("/api/watch/1/hubs")).json()
    assert [h["hub"] for h in hubs["hubs"]] == ["Jita", "Amarr", "Dodixie"]
    for bad in ("2/detail", "x/detail", "1/detail?window=8", "2/hubs", "x/hubs"):
        assert (await client.get(f"/api/watch/{bad}")).status == 400, bad


async def test_taxes_are_saved_with_the_watchlist(client):
    await login(client, "dax")
    body = {"items": [1], "window": 30, "taxes": {"sales_tax": 2, "broker_fee": 1}}
    saved = await client.put("/api/watchlist", json=body, headers=HEADERS)
    assert (await saved.json())["taxes"] == {"sales_tax": 2, "broker_fee": 1}
    body["taxes"] = {"sales_tax": 200, "broker_fee": 1}
    refused = await client.put("/api/watchlist", json=body, headers=HEADERS)
    assert refused.status == 400


async def test_the_item_page_needs_the_market_right(client):
    await login(client, "orin")
    for path in ("/api/watch/1/detail", "/api/watch/1/hubs"):
        assert (await client.get(path)).status == 403, path


async def test_lookups_of_the_item_page_share_the_limit(client):
    await login(client, "dax")
    for _ in range(panel_routes_market.WATCH_PER_MINUTE):
        assert (await client.get("/api/watch/2/detail")).status == 400
    assert (await client.get("/api/watch/2/detail")).status == 429
    assert (await client.get("/api/watch/2/hubs")).status == 429


async def test_prices_are_recorded_while_the_panel_runs(client, monkeypatch):
    rounds = asyncio.Event()

    async def record():
        rounds.set()
        raise RuntimeError("one bad round must not end the recording")

    panel = client.app[panel_routes_market.PANEL]
    monkeypatch.setattr(panel.market_watch, "record_prices", record)
    monkeypatch.setattr(panel_routes_market, "PRICES_FIRST_SECONDS", 0)
    monkeypatch.setattr(panel_routes_market, "PRICES_EVERY_SECONDS", 0.01)
    running = panel_routes_market.market_prices(client.app)
    await anext(running)
    for _ in range(2):
        await asyncio.wait_for(rounds.wait(), 2)
        rounds.clear()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(running), 2)
