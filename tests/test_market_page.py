"""The Market tab's page code: calculator, chart points and the watchlist's saves."""

import json
import re

from page_source import HTML, STATIC, _node, function_source, needs_node


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


CHART = "tabs/market/chart.js"
MARKET = "tabs/market/market.js"
WATCH = "tabs/watchlist/watchlist.js"


def sell(book, units):
    code = function_source(read(MARKET), "sellNow")
    return _node(code + f";console.log(JSON.stringify(sellNow({json.dumps(book)}, {units})));")


@needs_node
def test_the_calculator_walks_down_the_buy_orders():
    book = [[110, 1, 1], [100, 50, 20], [90, 15, 1]]  # price, units, smallest sale
    assert sell(book, 1) == {"sold": 1, "total": 110, "last": 110}
    # After one unit 9 are left: the order that wants at least 20 is skipped.
    assert sell(book, 10) == {"sold": 10, "total": 110 + 9 * 90, "last": 90}
    assert sell(book, 30) == {"sold": 30, "total": 110 + 29 * 100, "last": 100}
    # The buyers take only a part, and nothing at all from an empty book.
    assert sell(book, 1000)["sold"] == 66
    assert sell([], 5) == {"sold": 0, "total": 0, "last": None}


def points(data, range_):
    script = read(CHART)
    code = script[script.index("const RANGE_DAYS") : script.index("function ticks(")]
    return _node(
        code + f";console.log(JSON.stringify(chartPoints({json.dumps(data)}, '{range_}')));"
    )


@needs_node
def test_a_month_has_a_bar_per_day_and_a_year_a_bar_per_week():
    days = [[f"2026-10-{n:02d}", 100, 90, 110, 10] for n in range(1, 32)]
    days[-1] = ["2026-10-31", 200, 150, 260, 30]
    month = points({"history": days, "prices": []}, "1M")
    assert len(month) == 30
    assert month[-1] == {"t": 1793404800000, "v": 200, "lo": 150, "hi": 260, "units": 30}
    week = points({"history": days, "prices": []}, "1Y")
    assert len(week) == 5
    # 25 to 31 October: the average weighs each day by its units.
    assert week[-1]["v"] == (6 * 10 * 100 + 30 * 200) / 90
    assert (week[-1]["lo"], week[-1]["hi"], week[-1]["units"]) == (90, 260, 90)
    assert week[-1]["t"] - week[-2]["t"] == 7 * 86400000


@needs_node
def test_a_week_without_trades_has_no_bar():
    days = [["2026-09-01", 100, 90, 110, 10], ["2026-10-31", 100, 90, 110, 0]]
    week = points({"history": days, "prices": []}, "6M")
    assert [p["v"] for p in week] == [100, 100]


@needs_node
def test_one_day_and_one_week_use_the_recorded_prices():
    prices = [[1000000, 1, 2], [1000000 + 2 * 86400, 3, 4], [1000000 + 2 * 86400 + 1800, 5, None]]
    data = {"history": [], "prices": prices}
    assert len(points(data, "1W")) == 3
    assert points(data, "1D") == [
        {"t": (1000000 + 2 * 86400) * 1000, "buy": 3, "sell": 4},
        {"t": (1000000 + 2 * 86400 + 1800) * 1000, "buy": 5, "sell": None},
    ]


@needs_node
def test_a_gap_in_the_recorded_prices_breaks_the_line():
    script = read(CHART)
    code = re.search(r"^const GAP_MS.*$", script, re.M)[0] + function_source(script, "linePath")
    half_hour = 1800000
    at = [0, half_hour, 2 * half_hour, 10 * half_hour, 11 * half_hour]
    dots = [{"t": t, "sell": None if n == 1 else 5} for n, t in enumerate(at)]
    out = _node(
        f"{code};const dots = {json.dumps(dots)};"
        f"console.log(JSON.stringify(linePath(dots, 'sell', t => t / {half_hour}, v => v)));"
    )
    assert out == "M0.0 5.0M2.0 5.0M10.0 5.0L11.0 5.0"


@needs_node
def test_items_removed_quickly_one_after_another_do_not_come_back():
    script = read(WATCH)
    code = script[script.index("let watch = null") : script.index("function spark(")]
    render = function_source(script, "renderWatch") + function_source(script, "unfollow")
    out = _node(
        "let drawn = []; const box = {replaceChildren: (...k) => { drawn = k; }};"
        "const $ = () => ({...box, classList: {toggle() {}, remove() {}}}), el = () => 'none', notice = () => {};"
        "const keepFocus = (_, draw) => draw(), row = item => item.type_id, openItem = () => {};"
        "const wait = () => new Promise(r => setTimeout(r, 0));"
        "let server = [1, 2, 3], gates = [], sent = [];"
        "const list = () => ({window: 7, items: server.map(i => ({type_id: i, name: '' + i}))});"
        "const api = async (path, o) => { if (o) { sent.push(o.body); server = o.body.items;"
        " const answer = list(); await new Promise(r => gates.push(r)); return answer; }"
        " return list(); };"
        + code
        + render
        + "(async () => { await loadWatch(); const seen = [drawn];"
        "unfollow(1); await wait(); seen.push(drawn); unfollow(2); await wait(); seen.push(drawn);"
        "gates.shift()(); await wait(); await wait(); seen.push(drawn);"
        "gates.shift()(); await wait(); await wait(); seen.push(drawn);"
        "console.log(JSON.stringify([seen, sent.map(b => b.items), server]));"
        "})();"
    )
    assert out == [[[1, 2, 3], [2, 3], [3], [3], [3]], [[2, 3], [3]], [3]]


@needs_node
def test_a_lookup_told_to_slow_down_asks_again():
    script = read(WATCH)
    code = re.search(r"^const RETRY_MS.*$", script, re.M)[0].replace("10000", "1")
    out = _node(
        "let calls = 0; const api = async () => { calls++;"
        " if (calls < 3) throw Object.assign(new Error('Slow down'), {status: 429}); return 'ok'; };"
        + code
        + function_source(script, "lookup")
        + "(async () => { const seen = [await lookup('/x', () => true), calls]; calls = 0;"
        "await lookup('/x', () => false).catch(e => seen.push(e.status, calls));"
        "console.log(JSON.stringify(seen)); })();"
    )
    assert out == ["ok", 3, 429, 1]


def test_the_page_has_the_chosen_parts_and_no_period_chips():
    panel = HTML[HTML.index('data-panel="market"') :]
    panel = panel[: panel.index("</section>")]
    for part in (
        "watch",
        "itemHead",
        "itemVerdict",
        "itemChart",
        "itemHubs",
        "itemBook",
        "calcOut",
    ):
        assert f'id="{part}"' in panel, part
    assert "<details" in panel[: panel.index('id="market"')]  # the bot's report is folded
    assert 'id="windows"' not in panel


def test_up_and_down_never_depend_on_colour_alone():
    # Green and red look alike to many people: the arrow and the sign say it too.
    source = function_source(read("core/figures.js"), "percentChange")
    assert "▲ +" in source and "▼ −" in source


@needs_node
def test_amounts_and_the_months_volume():
    code = function_source(read("core/figures.js"), "units")
    values = [8, 32.03, 18.64, 980.4, 36300, 1.3e6, 6.38e9]
    out = _node(code + f";console.log(JSON.stringify({values}.map(units)));")
    assert out == ["8", "32", "18.6", "980", "36.3 k", "1.3 M", "6.4 B"]
    # The last 30 days, not the days with trades: an item sold twice a month is slow.
    rows = [["2026-09-01", 1, 1, 1, 900], ["2026-10-02", 1, 1, 1, 30], ["2026-10-31", 1, 1, 1, 30]]
    code = function_source(read(MARKET), "soldPerDay")
    assert _node(code + f";console.log(JSON.stringify(soldPerDay({json.dumps(rows)})));") == 2


@needs_node
def test_prices_that_failed_are_asked_for_again_after_a_minute():
    # The server keeps a failed answer for one minute, a good one for five.
    script = read(WATCH)
    code = "\n".join(re.findall(r"^const (?:LIVE|FAILED)_MS.*$", script, re.M)) + "\n"
    out = _node(
        "let now = 1e12, asked = 0, down = true; Date.now = () => now;"
        "const quotes = new Map(), watch = {items: [{type_id: 1}]}, ids = w => [1], $ = () => null;"
        "const lookup = async () => { asked++; if (down) throw new Error('ESI'); return 'data'; };"
        + code
        + function_source(script, "freshen")
        + "const at = async s => { now = 1e12 + s * 1000; freshen({type_id: 1});"
        " await new Promise(r => setTimeout(r, 0)); return asked; };"
        "(async () => { const seen = [await at(0), await at(50), await at(61)]; down = false;"
        "seen.push(await at(122), quotes.get(1).data, await at(183), await at(303));"
        "console.log(JSON.stringify(seen)); })();"
    )
    assert out == [1, 1, 2, 3, "data", 3, 4]
