"""Loot on Live (2.19.0): reading pasted cargo, the difference, prices and private runs."""

import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import set_user, store_at

from wabot.desktop_support import json_bytes
from wabot.item_catalog import BUNDLED_CATALOG, CatalogItem, ItemCatalog
from wabot.loot import LootItems, compare, median, read_amount, read_cargo, summary, unit_prices
from wabot.market_config import MarketSettings
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users
from wabot.panel_loot import LootPrices, PricesDown
from wabot.panel_market import MarketWatch

HEADERS = {"X-Wabot-Panel": "1"}
OCCULT, DATABASE, MODULE, SALVAGE, COPY, PASTE, BOOSTER = 1, 2, 3, 4, 5, 6, 7


def catalog():
    return ItemCatalog(
        [
            CatalogItem(OCCULT, "Occult L", True, "charge"),
            CatalogItem(DATABASE, "Triglavian Survey Database", True),
            CatalogItem(MODULE, "Zorya's Entropic Radiation Sink", True),
            CatalogItem(SALVAGE, "Burned Logic Circuit", True, "salvage"),
            CatalogItem(COPY, "Damavik Blueprint", False, "blueprint"),
            CatalogItem(PASTE, "Nanite Repair Paste", True),
            CatalogItem(BOOSTER, "Cap Booster 25", True, "charge"),
            CatalogItem(8, "Spiked Quafe", True),
            CatalogItem(9, "Spiked Quafe", False),
        ],
        "test",
    )


@pytest.fixture
def items():
    return LootItems(catalog())


@pytest.mark.parametrize(
    "text, amount",
    [
        ("7", 7),
        ("1,080", 1080),
        ("1.080", 1080),
        ("1'080", 1080),
        ("1\u2019080", 1080),
        ("1 080", 1080),
        ("1\u00a0080\u00a0000", 1080000),
        ("1.5", None),
        ("1,08", None),
        ("1,080.000", None),
        ("0", None),
        ("-3", None),
        ("abc", None),
        ("9999999999999", None),
    ],
)
def test_amounts_with_every_thousands_separator(text, amount):
    assert read_amount(text) == amount


def test_cargo_window_copy_is_read_and_stacks_add_up(items):
    text = (
        "Occult L\t2 000\tAdvanced Exotic Plasma Charge\n"
        "Occult L\t1,500\tAdvanced Exotic Plasma Charge\r\n"
        "\n"
        "Zorya\u2019s  Entropic Radiation Sink\t\tModule\n"
        "triglavian survey database*\t44\n"
    )
    cargo = read_cargo(text, items)
    assert cargo.problems == []
    assert cargo.amounts == {OCCULT: 3500, MODULE: 1, DATABASE: 44}


def test_lines_typed_by_hand(items):
    text = "Cap Booster 25\nCap Booster 25 x 3\n2 x Nanite Repair Paste\nOccult L 1,200"
    assert read_cargo(text, items).amounts == {BOOSTER: 4, PASTE: 2, OCCULT: 1200}


def test_lines_that_cannot_be_read_are_named(items):
    text = "Occult L\t10\nNo Such Thing\t5\nOccult L\t1.5\nSpiked Quafe\t2\n???"
    cargo = read_cargo(text, items)
    assert cargo.amounts == {OCCULT: 10}
    assert [(p["line"], p["why"]) for p in cargo.problems] == [
        (2, "No EVE item has this name."),
        (3, "The amount is not a whole number."),
        (4, "Two EVE items share this name."),
        (5, "This line is not an item with an amount."),
    ]


def test_only_what_grew_is_loot(items):
    before = read_cargo("Occult L\t2000\nNanite Repair Paste\t120", items)
    after = read_cargo(
        "Occult L\t1400\nNanite Repair Paste\t120\nTriglavian Survey Database\t1250\n"
        "Damavik Blueprint\t1\nBurned Logic Circuit\t44",
        items,
    )
    change = compare(before, after, items)
    assert change.loot == {DATABASE: 1250, SALVAGE: 44}
    assert change.used == {OCCULT: 600}
    assert change.blueprints == {COPY: 1}


def test_same_cargo_and_empty_cargo_give_no_loot(items):
    hold = read_cargo("Occult L\t2000", items)
    assert compare(hold, hold, items).loot == {}
    assert compare(read_cargo("", items), hold, items).loot == {OCCULT: 2000}


def test_kinds_come_from_the_bundled_list_for_an_older_download():
    old = ItemCatalog([CatalogItem(COPY, "Damavik Blueprint", False)], "old")
    assert LootItems(old, catalog()).kind(COPY) == "blueprint"
    assert LootItems(old).kind(COPY) == ""


def test_bundled_list_knows_blueprints_ammo_and_salvage():
    kinds = {item.kind for item in ItemCatalog.read(BUNDLED_CATALOG).items}
    assert kinds == {"", "blueprint", "charge", "salvage"}


def test_sde_groups_tell_the_kind(tmp_path):
    import json
    import zipfile

    path = tmp_path / "sde.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "groups.jsonl",
            "\n".join(json.dumps(row) for row in [{"_key": 10, "categoryID": 9}, {"_key": 754, "categoryID": 4}, {"_key": 20, "categoryID": 7}]),
        )
        rows = [
            {"_key": 1, "groupID": 10, "name": {"en": "A Blueprint"}, "published": True},
            {"_key": 2, "groupID": 754, "name": {"en": "Scrap"}, "published": True},
            {"_key": 3, "groupID": 20, "name": {"en": "Module"}, "published": True},
        ]
        archive.writestr("types.jsonl", "\n".join(json.dumps(row) for row in rows))
    with zipfile.ZipFile(path) as archive:
        found = ItemCatalog.from_sde(archive)
    assert {item.name: item.kind for item in found.items} == {
        "A Blueprint": "blueprint",
        "Scrap": "salvage",
        "Module": "",
    }


def test_price_of_one_unit_falls_back_to_the_forge():
    quote = {"jita": {"sell": None, "buy": 5.0}, "forge": {"sell": 9.0, "buy": 4.0}}
    assert unit_prices(quote) == (9.0, 5.0)
    assert unit_prices(None) == (None, None)


def test_summary_of_ones_own_runs():
    def run(at, total, *rows):
        return {
            "at": at,
            "total": total,
            "items": [{"type_id": t, "name": n, "amount": a, "value": v} for t, n, a, v in rows],
        }

    runs = [
        run(30, 100.0, (1, "A", 2, 100.0)),
        run(20, 700.0, (1, "A", 4, 200.0), (2, "B", 1, 500.0)),
        run(10, 400.0, (2, "B", 1, 400.0)),
    ]
    figures = summary(runs)
    assert (figures["runs"], figures["total"], figures["median"], figures["average"]) == (3, 1200.0, 400.0, 400.0)
    assert figures["best"] == {"total": 700.0, "at": 20}
    assert figures["last"] == {"total": 100.0, "at": 30}
    assert figures["items"] == [
        {"type_id": 2, "name": "B", "runs": 2, "amount": 2, "value": 900.0},
        {"type_id": 1, "name": "A", "runs": 2, "amount": 6, "value": 300.0},
    ]
    assert summary([])["runs"] == 0 and summary([])["best"] is None
    assert median([1, 2, 3, 10]) == 2.5


# The price service -------------------------------------------------------------------


def side(price, orders=5):
    return {"percentile": str(price), "orderCount": str(orders)}


class FakeMarket:
    def __init__(self):
        self.urls = []
        self.jita = {DATABASE: (100.0, 90.0), SALVAGE: (10.0, 8.0)}
        self.forge = {MODULE: (5000.0, 0)}
        self.down = False

    async def __call__(self, url):
        self.urls.append(url)
        if self.down:
            raise TimeoutError
        prices = self.jita if "station=60003760" in url else self.forge
        answer = {}
        for type_id in map(int, url.split("types=")[1].split(",")):
            sell, buy = prices.get(type_id, (0, 0))
            answer[str(type_id)] = {"sell": side(sell, 5 if sell else 0), "buy": side(buy, 5 if buy else 0)}
        return answer


async def test_prices_are_asked_once_an_hour_for_jita_and_the_forge():
    market, now = FakeMarket(), [1000.0]
    prices = LootPrices(fetch=market, clock=lambda: now[0])
    quotes = await prices.quotes([DATABASE, MODULE])
    assert quotes[DATABASE]["jita"] == {"sell": 100.0, "buy": 90.0}
    assert quotes[MODULE] == {"jita": {"sell": None, "buy": None}, "forge": {"sell": 5000.0, "buy": None}}
    assert len(market.urls) == 2
    await prices.quotes([DATABASE, MODULE])
    assert len(market.urls) == 2
    now[0] += 3601
    await prices.quotes([DATABASE])
    assert len(market.urls) == 4


async def test_price_service_down_is_said():
    market = FakeMarket()
    market.down = True
    with pytest.raises(PricesDown):
        await LootPrices(fetch=market).quotes([DATABASE])


# The panel ---------------------------------------------------------------------------

BEFORE = "Occult L\t2000"
AFTER = "Occult L\t1400\nTriglavian Survey Database\t10\nBurned Logic Circuit\t4\nZorya's Entropic Radiation Sink\t\nDamavik Blueprint\t1"


@pytest.fixture
async def client(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": [], "servers": []}))
    store = store_at(tmp_path / "auth.json")
    set_user(store, "admin", "admin password 1", admin=True)
    set_user(store, "pilot", "pilot password 1")
    set_user(store, "other", "other password 1")
    set_user(store, "guest", "guest password 1")
    users = load_users(store)
    users["guest"]["roles"] = {}
    save_users(store, users)
    watch = MarketWatch(
        MarketSettings.from_config(None, environ={}), tmp_path / "watchlists.json", catalog=catalog()
    )
    now = [5000.0]
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "options.json",
        audit_path=tmp_path / "audit.log",
        market_watch=watch,
        clock=lambda: now[0],
    )
    panel.loot_prices = LootPrices(fetch=FakeMarket(), clock=lambda: now[0])
    test_client = TestClient(TestServer(create_app(panel)))
    await test_client.start_server()
    test_client.panel, test_client.now = panel, now
    yield test_client
    await test_client.close()


async def login(client, name):
    response = await client.post(
        "/api/login", json={"username": name, "password": f"{name} password 1"}, headers=HEADERS
    )
    assert response.status == 200


async def test_count_shows_loot_value_and_what_was_left_out(client):
    await login(client, "pilot")
    response = await client.post("/api/loot/count", json={"before": BEFORE, "after": AFTER}, headers=HEADERS)
    data = await response.json()
    assert data["ready"] is True
    assert [(row["name"], row["amount"], row["value"]) for row in data["items"]] == [
        ("Zorya's Entropic Radiation Sink", 1, 5000.0),
        ("Triglavian Survey Database", 10, 1000.0),
        ("Burned Logic Circuit", 4, 40.0),
    ]
    assert data["items"][2]["salvage"] is True
    assert (data["total_sell"], data["total_buy"]) == (6040.0, 932.0)
    assert data["used"] == [{"name": "Occult L", "amount": 600}]
    assert data["blueprints"] == [{"name": "Damavik Blueprint", "amount": 1}]
    assert (await (await client.get("/api/loot")).json())["summary"]["runs"] == 0


async def test_unread_lines_stop_the_count_until_they_are_left_out(client):
    await login(client, "pilot")
    body = {"before": "", "after": "Mystery Box\t3\nTriglavian Survey Database\t2"}
    data = await (await client.post("/api/loot/count", json=body, headers=HEADERS)).json()
    assert data == {
        "ready": False,
        "problems": [{"side": "after", "line": 1, "text": "Mystery Box\t3", "why": "No EVE item has this name."}],
    }
    assert (await client.post("/api/loot", json=body, headers=HEADERS)).status == 400
    data = await (await client.post("/api/loot/count", json={**body, "skip": True}, headers=HEADERS)).json()
    assert data["ready"] is True and data["total_sell"] == 200.0 and len(data["problems"]) == 1


async def test_runs_are_saved_for_the_account_and_private(client):
    await login(client, "pilot")
    body = {"before": BEFORE, "after": AFTER}
    saved = await (await client.post("/api/loot", json=body, headers=HEADERS)).json()
    client.now[0] += 60
    await client.post("/api/loot", json={"before": "", "after": "Triglavian Survey Database\t1"}, headers=HEADERS)
    mine = await (await client.get("/api/loot")).json()
    assert [run["total"] for run in mine["runs"]] == [100.0, 6040.0]
    assert mine["summary"]["runs"] == 2 and mine["summary"]["median"] == 3070.0
    assert mine["summary"]["best"] == {"total": 6040.0, "at": 5000.0}
    assert mine["runs"][1]["items"][0] == {
        "type_id": MODULE, "name": "Zorya's Entropic Radiation Sink", "amount": 1, "value": 5000.0,
    }

    await client.post("/api/logout", headers=HEADERS)
    await login(client, "other")
    theirs = await (await client.get("/api/loot")).json()
    assert theirs["runs"] == [] and theirs["summary"]["runs"] == 0
    assert (await client.delete(f"/api/loot/{saved['id']}", headers=HEADERS)).status == 404

    await client.post("/api/logout", headers=HEADERS)
    await login(client, "pilot")
    assert (await client.delete(f"/api/loot/{saved['id']}", headers=HEADERS)).status == 200
    assert [run["total"] for run in (await (await client.get("/api/loot")).json())["runs"]] == [100.0]


async def test_nothing_new_or_nothing_pasted_is_not_saved(client):
    await login(client, "pilot")
    for body in ({"before": BEFORE, "after": BEFORE}, {"before": BEFORE, "after": " "}, {"before": 1, "after": "x"}, {"before": "", "after": "x" * 25_001}):
        assert (await client.post("/api/loot", json=body, headers=HEADERS)).status == 400


async def test_prices_down_saves_nothing(client):
    await login(client, "pilot")
    client.panel.loot_prices.fetch.down = True
    response = await client.post("/api/loot", json={"before": BEFORE, "after": AFTER}, headers=HEADERS)
    assert response.status == 502
    assert (await (await client.get("/api/loot")).json())["runs"] == []


async def test_loot_needs_the_live_role(client):
    await login(client, "guest")
    assert (await client.get("/api/loot")).status == 403
    assert (await client.post("/api/loot/count", json={"before": "", "after": AFTER}, headers=HEADERS)).status == 403


async def test_a_removed_account_takes_its_runs_along(client):
    await login(client, "pilot")
    await client.post("/api/loot", json={"before": BEFORE, "after": AFTER}, headers=HEADERS)
    await client.post("/api/logout", headers=HEADERS)
    await login(client, "admin")
    assert (await client.delete("/api/users/pilot", headers=HEADERS)).status == 200
    rows = client.panel.store.db.execute("SELECT count(*) FROM loot_runs").fetchone()[0]
    assert rows == 0
    assert "pilot" not in client.panel._loot_counted


# 2.19.1 ------------------------------------------------------------------------------


async def test_a_price_that_is_not_the_jita_sell_price_is_named(client):
    await login(client, "pilot")
    client.panel.loot_prices.fetch.jita[PASTE] = (0, 7.0)
    after = AFTER + "\nNanite Repair Paste\t2\nCap Booster 25\t1"
    data = await (await client.post("/api/loot/count", json={"before": BEFORE, "after": after}, headers=HEADERS)).json()
    assert {row["name"]: row["priced"] for row in data["items"]} == {
        "Triglavian Survey Database": "",
        "Burned Logic Circuit": "",
        "Zorya's Entropic Radiation Sink": "forge",
        "Nanite Repair Paste": "buy",
        "Cap Booster 25": "",
    }
    assert data["unpriced"] == ["Cap Booster 25"]


async def test_an_item_without_a_price_is_asked_for_again_after_five_minutes():
    market, now = FakeMarket(), [1000.0]
    prices = LootPrices(fetch=market, clock=lambda: now[0])
    await prices.quotes([DATABASE, PASTE])
    now[0] += 299
    await prices.quotes([DATABASE, PASTE])
    assert len(market.urls) == 2
    now[0] += 2
    await prices.quotes([DATABASE, PASTE])
    assert [url.split("types=")[1] for url in market.urls[2:]] == [str(PASTE), str(PASTE)]


async def test_a_saved_run_is_the_count_that_was_shown(client):
    await login(client, "pilot")
    body = {"before": BEFORE, "after": AFTER}
    shown = await (await client.post("/api/loot/count", json=body, headers=HEADERS)).json()
    client.now[0] += 3601
    client.panel.loot_prices.fetch.jita[DATABASE] = (500.0, 90.0)
    await client.post("/api/loot", json=body, headers=HEADERS)
    await client.post("/api/loot", json={"before": "", "after": AFTER}, headers=HEADERS)
    runs = (await (await client.get("/api/loot")).json())["runs"]
    assert [run["total"] for run in runs] == [10040.0, shown["total_sell"]]


async def test_too_many_different_items_are_not_priced(client, monkeypatch):
    monkeypatch.setattr("wabot.panel_loot.MAX_LOOT_TYPES", 2)
    await login(client, "pilot")
    response = await client.post("/api/loot/count", json={"before": BEFORE, "after": AFTER}, headers=HEADERS)
    assert response.status == 400
    assert client.panel.loot_prices.fetch.urls == []


# The chats: one person's messages in a row -------------------------------------------


def test_messages_of_one_person_join_like_on_discord():
    import json
    import re
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    page = Path(__file__).parents[1] / "src/wabot/panel_static/tabs/chat"
    source = (page / "chat-view.js").read_text(encoding="utf-8")
    rule = re.search(r"const SAME_WRITER_SECONDS.*?\n}\n", source, re.DOTALL)[0]
    first = {"name": "Orzel", "avatar": "/a.png", "at": 1000}
    cases = [
        (first, {**first, "at": 1100}),  # joined
        (first, {**first, "at": 1000 + 7 * 60}),  # 7 minutes later
        (first, {**first, "name": "Wheezy", "at": 1100}),
        (first, {**first, "at": 1100, "reply": {"id": 1}}),
        (first, {**first, "at": 1100, "ping": {"kind": "fight"}}),
        ({**first, "discord": True}, {**first, "at": 1100}),
        ({**first, "at": 86390}, {**first, "at": 86410}),  # midnight between them
        (None, first),
    ]
    code = rule + "console.log(JSON.stringify(" + json.dumps(cases) + ".map(([a, b]) => sameWriter(a, b))));"
    done = subprocess.run([node], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [True, False, False, False, False, False, False, False]
    assert "(cont ? ' cont' : '')" in source and "if (!cont) row.append(avatarImg(m.avatar), head);" in source
    assert ".chatmsg.cont:hover > .conttime" in (page / "chat.css").read_text(encoding="utf-8")
