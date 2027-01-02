"""Price alerts of the Market tab: who sets them, when they ring, and that they ring once."""

import asyncio
from datetime import UTC, datetime

import pytest
from aiohttp.test_utils import TestClient, TestServer

from wabot import panel_routes_market
from wabot.desktop_support import json_bytes
from wabot.item_catalog import CatalogItem, ItemCatalog
from wabot.market_config import MarketSettings
from wabot.market_esi import ESIError, FetchedOrders
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users, set_user
from wabot.panel_market import MAX_ALERTS, MarketWatch
from wabot.panel_push import PENDING_SECONDS
from wabot.panel_store import STORE_NAME, PanelStore

START = datetime(2027, 1, 3, 12, 0, tzinfo=UTC).timestamp()
HEADERS = {"X-Wabot-Panel": "1"}
PHONE = "https://fcm.googleapis.com/fcm/send/phone-" + "a" * 40


class FakeESI:
    """One seller and one buyer per item, at prices the test moves."""

    def __init__(self, now):
        self.now = now
        self.sell, self.buy = {1: 100, 3: 100}, {1: 90, 3: 90}
        self.asked, self.down = [], set()

    async def fetch_orders(self, region, type_id):
        self.asked.append(type_id)
        if type_id in self.down:
            raise ESIError("ESI HTTP 500")
        orders = [
            {"location_id": 60003760, "price": p, "volume_remain": 5, "is_buy_order": buy}
            for side, buy in ((self.sell, False), (self.buy, True))
            if (p := side.get(type_id)) is not None
        ]
        return FetchedOrders(orders, datetime.fromtimestamp(self.now[0], UTC))

    async def close(self):
        pass


@pytest.fixture
def now():
    return [START]


@pytest.fixture
def watch(tmp_path, now):
    catalog = ItemCatalog(
        [CatalogItem(1, "Datacaster", True), CatalogItem(3, "Tritanium", True)], "test"
    )
    found = MarketWatch(
        MarketSettings.from_config(None, environ={}),
        tmp_path / "watchlists.json",
        catalog=catalog,
        esi=FakeESI(now),
        clock=lambda: now[0],
    )
    found.save("dax", [1, 3], 30)
    return found


async def check(watch, now, allowed=lambda user: True):
    """The next round, five minutes later."""
    now[0] += 300
    return [(user, alert["id"]) for user, alert in await watch.check_alerts(allowed)]


# Setting them ---------------------------------------------------------------------


async def test_an_alert_belongs_to_its_account_and_waits(watch):
    [alert] = await watch.add_alert("dax", 1, "sell", True, 120)
    assert {k: v for k, v in alert.items() if k != "id"} == {
        "type_id": 1,
        "side": "sell",
        "above": True,
        "price": 120,
        "on": True,
        "rang_at": None,
        "rang_price": None,
    }
    assert watch.alerts("dax") == [alert] and watch.alerts("orin") == []


@pytest.mark.parametrize(
    "bad",
    [
        (1, "both", True, 120),
        (1, "sell", "yes", 120),
        ("1", "sell", True, 120),
        (1, "sell", True, 0),
        (1, "sell", True, -5),
        (1, "sell", True, True),
        (1, "sell", True, "120"),
        (1, "sell", True, float("nan")),
        (1, "sell", True, float("inf")),
        (1, "sell", True, 10**400),
        (2, "sell", True, 120),  # no such item
    ],
)
async def test_a_wrong_alert_is_refused(watch, bad):
    with pytest.raises(ValueError):
        await watch.add_alert("dax", *bad)
    assert watch.alerts("dax") == []


async def test_only_followed_items_can_have_one(watch):
    watch.save("dax", [3], 30)
    with pytest.raises(ValueError, match="Follow"):
        await watch.add_alert("dax", 1, "sell", True, 120)


async def test_a_price_that_is_there_already_is_refused(watch):
    for side, above, price in (
        ("sell", True, 100),
        ("sell", False, 100),
        ("buy", True, 80),
        ("buy", False, 95),
    ):
        with pytest.raises(ValueError, match="already"):
            await watch.add_alert("dax", 1, side, above, price)
    # EVE does not answer: the alert is taken, the next round looks.
    watch._orders.clear()
    watch.esi.down = {1}
    assert len(await watch.add_alert("dax", 1, "sell", True, 50)) == 1


async def test_an_account_has_at_most_so_many(watch):
    for n in range(MAX_ALERTS):
        await watch.add_alert("dax", 1, "sell", True, 200 + n)
    with pytest.raises(ValueError, match=str(MAX_ALERTS)):
        await watch.add_alert("dax", 1, "sell", True, 999)
    assert len(watch.alerts("dax")) == MAX_ALERTS


async def test_alerts_stay_with_the_list_and_go_with_the_item_and_the_account(watch):
    await watch.add_alert("dax", 1, "sell", True, 120)
    await watch.add_alert("dax", 3, "sell", True, 120)
    watch.save("dax", [3, 1], 90, {"sales_tax": 2, "broker_fee": 1})
    assert len(watch.alerts("dax")) == 2
    watch.save("dax", [3], 90)
    assert [a["type_id"] for a in watch.alerts("dax")] == [3]
    assert watch.watchlist("dax")["taxes"]["sales_tax"] == 2
    watch.forget("dax")
    assert watch.alerts("dax") == []


async def test_the_first_alert_of_a_new_account_keeps_the_list_it_sees(watch):
    shown = watch.watchlist("newbie")
    type_id = shown["items"][0]["type_id"]
    watch.catalog.by_id[type_id] = CatalogItem(type_id, "First item", True)
    await watch.add_alert("newbie", type_id, "sell", True, 120)
    after = watch.watchlist("newbie")
    assert [i["type_id"] for i in after["items"]] == [i["type_id"] for i in shown["items"]]


# Ringing --------------------------------------------------------------------------


async def test_it_rings_once_when_the_price_gets_there(watch, now):
    [up] = await watch.add_alert("dax", 1, "sell", True, 120)
    down = (await watch.add_alert("dax", 1, "buy", False, 80))[1]
    assert await check(watch, now) == []
    watch.esi.sell[1] = 120
    assert await check(watch, now) == [("dax", up["id"])]
    saved = watch.alerts("dax")[0]
    assert (saved["on"], saved["rang_price"], saved["rang_at"]) == (False, 120, now[0])
    assert await check(watch, now) == []  # still above, already rung
    watch.esi.buy[1] = 79.5
    assert await check(watch, now) == [("dax", down["id"])]


async def test_a_price_with_cents_counts_as_reached(watch, now):
    # 0.1 as a binary fraction is a little more than the 0.10 ISK of the order.
    watch.esi.sell[1] = 0.05
    await watch.add_alert("dax", 1, "sell", True, 0.1)
    watch.esi.sell[1] = 0.1
    assert len(await check(watch, now)) == 1


async def test_no_orders_and_no_answer_ring_nothing(watch, now):
    await watch.add_alert("dax", 1, "sell", False, 50)
    watch.esi.sell[1] = None
    assert await check(watch, now) == []
    watch.esi.down = {1}
    assert await check(watch, now) == []
    watch.esi.down, watch.esi.sell[1] = set(), 40
    assert len(await check(watch, now)) == 1


async def test_it_can_be_switched_on_again_once_the_price_left(watch, now):
    [alert] = await watch.add_alert("dax", 1, "sell", True, 120)
    watch.esi.sell[1] = 130
    await check(watch, now)
    with pytest.raises(ValueError, match="already"):
        await watch.rearm_alert("dax", alert["id"])
    watch.esi.sell[1] = 110
    now[0] += 300
    [again] = await watch.rearm_alert("dax", alert["id"])
    assert (again["on"], again["rang_at"], again["rang_price"]) == (True, None, None)
    watch.esi.sell[1] = 125
    assert await check(watch, now) == [("dax", alert["id"])]


async def test_each_item_is_asked_for_once_and_rung_alerts_ask_for_nothing(watch, now):
    watch.save("orin", [1], 30)
    for user in ("dax", "orin"):
        await watch.add_alert(user, 1, "sell", True, 120)
    await watch.add_alert("dax", 1, "buy", False, 50)
    watch.esi.asked.clear()
    watch.esi.sell[1], watch.esi.buy[1] = 130, 40
    assert len(await check(watch, now)) == 3
    assert watch.esi.asked == [1]
    await check(watch, now)
    assert watch.esi.asked == [1]


async def test_without_the_market_right_it_waits(watch, now):
    await watch.add_alert("dax", 1, "sell", True, 120)
    watch.esi.sell[1] = 130
    assert await check(watch, now, lambda user: False) == []
    assert watch.alerts("dax")[0]["on"] is True
    assert len(await check(watch, now)) == 1


async def test_an_alert_removed_while_eve_was_asked_does_not_ring(watch, now):
    [alert] = await watch.add_alert("dax", 1, "sell", True, 120)
    watch.esi.sell[1] = 130
    answer = watch.esi.fetch_orders

    async def slow(region, type_id):
        watch.remove_alert("dax", alert["id"])
        return await answer(region, type_id)

    watch.esi.fetch_orders = slow
    assert await check(watch, now) == [] and watch.alerts("dax") == []


# The routes and the notification --------------------------------------------------


@pytest.fixture
async def client(tmp_path, watch, now):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": [], "servers": []}))
    store = PanelStore(tmp_path / STORE_NAME)
    for name in ("dax", "orin"):
        set_user(store, name, f"{name} password 1", admin=name == "dax")
    set_user(store, "guest", "guest password 1")
    users = load_users(store)
    users["orin"]["roles"], users["guest"]["roles"] = {"stats": 1.0}, {}
    save_users(store, users)
    store.close()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        store_path=tmp_path / STORE_NAME,
        control_path=tmp_path / "request",
        options_path=tmp_path / "options.json",
        audit_path=tmp_path / "audit.log",
        link_folder=tmp_path,
        market_watch=watch,
        clock=lambda: now[0],
    )
    test_client = TestClient(TestServer(create_app(panel)))
    await test_client.start_server()
    test_client.panel, test_client.sent = panel, []

    async def post(endpoint, headers, body=b""):
        test_client.sent.append((endpoint, headers))
        return 201

    panel.push_center().post = post
    yield test_client
    await test_client.close()


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": f"{name} password 1"}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def ask(client, method, path, body=None):
    answer = await client.request(method, path, json=body, headers=HEADERS)
    return answer.status, await answer.json()


WANTED = {"type_id": 1, "side": "sell", "above": True, "price": 120}


async def test_alerts_are_set_listed_and_removed(client, watch, now):
    await login(client, "dax")
    status, data = await ask(client, "POST", "/api/alerts", WANTED)
    assert status == 200 and len(data["alerts"]) == 1
    path = "/api/alerts/" + data["alerts"][0]["id"]
    assert (await ask(client, "GET", "/api/alerts"))[1] == data
    assert (await ask(client, "POST", "/api/alerts", {**WANTED, "price": 5}))[0] == 400
    # Nobody else sees, switches or removes it.
    watch.save("orin", [1], 30)
    await login(client, "orin")
    assert (await ask(client, "GET", "/api/alerts"))[1] == {"alerts": []}
    assert (await ask(client, "PUT", path))[0] == 400
    assert (await ask(client, "DELETE", path))[1] == {"alerts": []}
    await login(client, "dax")
    assert len((await ask(client, "GET", "/api/alerts"))[1]["alerts"]) == 1
    assert (await ask(client, "PUT", path))[0] == 200
    assert (await ask(client, "DELETE", path))[1] == {"alerts": []}


async def test_alerts_need_the_market_right(client):
    await login(client, "guest")
    for method, path in (("GET", ""), ("POST", ""), ("PUT", "/x"), ("DELETE", "/x")):
        assert (await ask(client, method, "/api/alerts" + path, WANTED))[0] == 403, method


async def test_new_alerts_share_the_lookup_limit(client, watch):
    await login(client, "dax")
    watch._orders.clear()
    watch.esi.down = {1, 3}
    client.panel.budgets[("watch", "dax")] = [client.panel.clock()] * 90
    assert (await ask(client, "POST", "/api/alerts", WANTED))[0] == 429


async def ring(client):
    await client.panel.ring_price_alerts()
    await asyncio.gather(*client.panel.push_center()._tasks)
    return client.sent


async def test_the_phone_rings_also_when_the_page_is_closed(client, watch, now):
    await login(client, "orin")
    assert (await ask(client, "POST", "/api/push", {"endpoint": PHONE}))[0] == 200
    watch.save("orin", [1], 30)
    _, data = await ask(client, "POST", "/api/alerts", WANTED)
    assert await ring(client) == []
    watch.esi.sell[1] = 130
    now[0] += 300
    [(endpoint, headers)] = await ring(client)
    assert endpoint == PHONE
    # A phone that is asleep or offline gets it later, not never.
    assert headers["Urgency"] == "high" and int(headers["TTL"]) > PENDING_SECONDS
    _, waiting = await ask(client, "POST", "/api/push/pending", {"endpoint": PHONE})
    assert waiting["items"] == [
        {
            "id": data["alerts"][0]["id"],
            "room": "market",
            "name": "Datacaster",
            "text": "",
            "alert": {"side": "sell", "above": True, "price": 120, "now": 130, "at": now[0]},
        }
    ]


async def test_do_not_disturb_and_a_lost_role_stay_quiet(client, watch, now, monkeypatch):
    await login(client, "orin")
    await ask(client, "POST", "/api/push", {"endpoint": PHONE})
    watch.save("orin", [1, 3], 30)
    await ask(client, "POST", "/api/alerts", WANTED)
    await ask(client, "POST", "/api/alerts", {**WANTED, "type_id": 3})
    watch.esi.sell[1] = 130
    now[0] += 300
    monkeypatch.setattr(client.panel, "user_status", lambda name: "dnd")
    assert await ring(client) == []
    assert watch.alerts("orin")[0]["rang_price"] == 130  # the page still shows it
    monkeypatch.undo()
    users = load_users(client.panel.store)
    users["orin"]["roles"] = {}
    save_users(client.panel.store, users)
    watch.esi.sell[3] = 130
    now[0] += 300
    assert await ring(client) == []
    assert watch.alerts("orin")[1]["on"] is True


async def test_alerts_are_checked_while_the_panel_runs(client, monkeypatch):
    rounds = asyncio.Event()

    async def one_round():
        rounds.set()
        raise RuntimeError("one bad round must not end the checking")

    monkeypatch.setattr(client.panel, "ring_price_alerts", one_round)
    monkeypatch.setattr(panel_routes_market, "ALERTS_FIRST_SECONDS", 0)
    monkeypatch.setattr(panel_routes_market, "ALERTS_EVERY_SECONDS", 0.01)
    running = panel_routes_market.price_alerts(client.app)
    await anext(running)
    for _ in range(2):
        await asyncio.wait_for(rounds.wait(), 2)
        rounds.clear()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(running), 2)
