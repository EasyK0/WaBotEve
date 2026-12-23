from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import set_user, store_at

from wabot.desktop_support import json_bytes
from wabot.item_catalog import CatalogItem, ItemCatalog
from wabot.market_config import MarketSettings
from wabot.market_esi import FetchedOrders, HistoryDay
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users
from wabot.panel_market import MarketWatch

HEADERS = {"X-Wabot-Panel": "1"}
NOW = datetime(2026, 11, 12, 12, tzinfo=UTC)


class FakeESI:
    def __init__(self):
        self.calls = 0

    async def fetch_orders(self, region, type_id):
        self.calls += 1
        settings = MarketSettings.from_config(None, environ={})
        return FetchedOrders(
            [
                {
                    "location_id": settings.jita_location_id,
                    "price": 120.0,
                    "volume_remain": 10,
                    "is_buy_order": True,
                },
                {
                    "location_id": settings.jita_location_id,
                    "price": 130.0,
                    "volume_remain": 5,
                    "is_buy_order": False,
                },
            ],
            NOW,
        )

    async def fetch_history(self, region, type_id):
        # Prices rose from 60 to 119 over 60 days.
        return [
            HistoryDay(
                date(2026, 11, 11) - timedelta(days=59 - n),
                Decimal(60 + n),
                Decimal(60 + n),
                Decimal(60 + n),
                100,
                5,
            )
            for n in range(60)
        ]

    async def close(self):
        pass


def catalog():
    return ItemCatalog(
        [
            CatalogItem(1, "Datacaster", True),
            CatalogItem(2, "Data Blueprint", False),
            CatalogItem(3, "Tritanium", True),
        ],
        "test",
    )


@pytest.fixture
async def client(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": [], "servers": []}))
    set_user(store_at(tmp_path / "auth.json"), "admin", "admin password 1", admin=True)
    watch = MarketWatch(
        MarketSettings.from_config(None, environ={}),
        tmp_path / "watchlists.json",
        catalog=catalog(),
        esi=FakeESI(),
        clock=lambda: NOW.timestamp(),
    )
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "options.json",
        audit_path=tmp_path / "audit.log",
        market_watch=watch,
        clock=lambda: NOW.timestamp(),
    )
    test_client = TestClient(TestServer(create_app(panel)))
    await test_client.start_server()
    test_client.tmp = tmp_path
    yield test_client
    await test_client.close()


async def post(client, path, body):
    return await client.post(path, json=body, headers=HEADERS)


async def test_new_accounts_wait_for_admin_approval(client):
    assert (await (await client.get("/api/signup")).json())["signup"] == "approval"
    body = {"username": "pilot", "password": "pilot password 1"}
    created = await post(client, "/api/register", body)
    assert (await created.json())["pending"] is True
    assert load_users(store_at(client.tmp / "auth.json"))["pilot"]["pending"] is True
    assert (await post(client, "/api/register", body)).status == 409
    waiting = await post(
        client, "/api/login", {"username": "pilot", "password": "pilot password 1"}
    )
    assert waiting.status == 403 and "approve" in (await waiting.json())["error"]
    await post(client, "/api/login", {"username": "admin", "password": "admin password 1"})
    users = await (await client.get("/api/users")).json()
    assert {
        "username": "pilot",
        "name": "pilot",
        "admin": False,
        "pending": True,
        "avatar": "/avatars/5.png",
        "own_avatar": False,
        "roles": [],
        "lang": "en",
        "characters": [],
    } in users["users"]
    assert (await post(client, "/api/users/pilot/approve", {})).status == 200
    await post(client, "/api/logout", {})
    ok = await post(client, "/api/login", {"username": "pilot", "password": "pilot password 1"})
    assert ok.status == 200
    me = await (await client.get("/api/me")).json()
    assert me["username"] == "pilot" and me["admin"] is False
    assert (await post(client, "/api/users/pilot/approve", {})).status == 403


async def test_sign_up_modes_code_open_and_off(client):
    await post(client, "/api/login", {"username": "admin", "password": "admin password 1"})
    short = await client.put(
        "/api/users-signup", json={"mode": "code", "code": "abc", "code_roles": []}, headers=HEADERS
    )
    assert short.status == 400
    await client.put(
        "/api/users-signup",
        json={"mode": "code", "code": "pochven-2026", "code_roles": []},
        headers=HEADERS,
    )
    await post(client, "/api/logout", {})
    wrong = await post(
        client, "/api/register", {"username": "a1", "password": "pochven 0123", "code": "x"}
    )
    assert wrong.status == 403
    right = await post(
        client,
        "/api/register",
        {"username": "a2", "password": "pochven 0123", "code": "pochven-2026"},
    )
    assert right.status == 200 and (await (await client.get("/api/me")).json())["username"] == "a2"
    # Three sign-up attempts per address per hour.
    third = await post(client, "/api/register", {"username": "a3", "password": "pochven 0123"})
    assert third.status == 403
    fourth = await post(
        client,
        "/api/register",
        {"username": "a4", "password": "pochven 0123", "code": "pochven-2026"},
    )
    assert fourth.status == 429
    store_at(client.tmp / "auth.json").save_document("options", {"signup": "off"})
    closed = await client.post(
        "/api/register",
        json={"username": "a4", "password": "pochven 0123"},
        headers={**HEADERS, "X-Forwarded-For": "1.2.3.4"},
    )
    assert closed.status == 403


async def test_each_account_has_its_own_watchlist_and_period(client):
    set_user(store_at(client.tmp / "auth.json"), "pilot", "pilot password 1")
    await post(client, "/api/login", {"username": "pilot", "password": "pilot password 1"})
    found = await (await client.get("/api/items?q=data")).json()
    assert found["items"] == [{"type_id": 1, "name": "Datacaster"}]  # blueprints are not traded
    first = await (await client.get("/api/watchlist")).json()
    assert first["window"] == 30
    saved = await client.put(
        "/api/watchlist", json={"items": [3, 1, 3], "window": 7}, headers=HEADERS
    )
    data = await saved.json()
    assert [i["name"] for i in data["items"]] == ["Tritanium", "Datacaster"] and data["window"] == 7
    bad = await client.put("/api/watchlist", json={"items": [2], "window": 7}, headers=HEADERS)
    assert bad.status == 400
    bad = await client.put("/api/watchlist", json={"items": [1], "window": 5}, headers=HEADERS)
    assert bad.status == 400
    await post(client, "/api/logout", {})
    await post(client, "/api/login", {"username": "admin", "password": "admin password 1"})
    assert (await (await client.get("/api/watchlist")).json())["window"] == 30


async def test_sell_verdict_uses_the_chosen_window(client):
    await post(client, "/api/login", {"username": "admin", "password": "admin password 1"})
    week = await (await client.get("/api/watch/1?window=7")).json()
    two_months = await (await client.get("/api/watch/1?window=90")).json()
    assert week["best_buy"] == 120 and week["best_sell"] == 130
    assert len(week["analysis"]["days"]) == 7 and len(two_months["analysis"]["days"]) == 60
    assert two_months["analysis"]["low"] == 60 and week["analysis"]["low"] == 113
    # Today's 125 is above every day of history: a good time to sell in both windows.
    assert week["analysis"]["verdict"] == "good"
    assert (await client.get("/api/watch/1?window=8")).status == 400
    assert (await client.get("/api/watch/2?window=7")).status == 400


async def test_cached_market_answers_do_not_count_against_the_lookup_limit(client):
    # 2.9.3 report: 30 items and three visits to the tab within a minute blocked every card.
    await post(client, "/api/login", {"username": "admin", "password": "admin password 1"})
    for _ in range(200):
        response = await client.get("/api/watch/1?window=7")
        assert response.status == 200
    data = await response.json()
    assert data["analysis"]["recent_days"] == 3
    assert (await (await client.get("/api/watch/1?window=30")).json())["analysis"][
        "recent_days"
    ] == 7
    # Lookups that ask ESI (here: refused items, never cached) still have a limit; the first
    # lookup of item 1 above was one of them.
    for _ in range(89):
        assert (await client.get("/api/watch/2?window=7")).status == 400
    assert (await client.get("/api/watch/2?window=7")).status == 429


def test_watchlist_page_queues_saves_keeps_cards_in_place_and_retries():
    from page_source import STATIC, function_source

    script = (STATIC / "tabs" / "watchlist" / "watchlist.js").read_text(encoding="utf-8")
    # Each save starts from the list the previous one left, never from a stale copy.
    assert "saving.then(job)" in script and "body = change(watch)" in function_source(
        script, "saveWatch"
    )
    # A removed card keeps its place until the pointer leaves the list.
    assert "box.classList.add('gone')" in function_source(script, "card")
    assert "'pointerleave'" in script
    assert ".witem.gone" in (STATIC / "tabs" / "watchlist" / "watchlist.css").read_text(
        encoding="utf-8"
    )
    # A card the server asked to slow down tries again instead of staying stuck.
    assert "RETRY_MS" in function_source(script, "fetchCard")
    assert "'Avg ' + (a.recent_days || 7) + 'd'" in script
