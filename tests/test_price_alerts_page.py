"""Price alerts on the page: the typed price, the lines on the chart, the notification."""

import json
import re

from page_source import STATIC, _node, _translate, function_source, needs_node


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


ALERTS = "tabs/market/alerts.js"
CHART = "tabs/market/chart.js"


@needs_node
def test_a_price_can_be_typed_like_people_write_it():
    code = function_source(read(ALERTS), "parsePrice")
    typed = {
        "1.25b": 1.25e9,
        "1,25 B": 1.25e9,
        "1,250b": 1.25e9,  # with a letter a comma is never a thousand
        "450m": 450e6,
        "12k": 12000,
        "1,250,000": 1250000,
        "1 250 000": 1250000,
        "1,250,000.50": 1250000.5,
        "1,250": 1250,
        "0,15": 0.15,
        "1.255b": 1255000000,
        "": None,
        "abc": None,
        "-5": None,
        "1.2.3": None,
    }
    out = _node(code + f";console.log(JSON.stringify({json.dumps(list(typed))}.map(parsePrice)));")
    assert out == list(typed.values())


def scaled(prices, lines):
    return _node(
        function_source(read(CHART), "priceScale")
        + f";console.log(JSON.stringify(priceScale({json.dumps(prices)}, {json.dumps(lines)})));"
    )


@needs_node
def test_a_near_alert_line_is_on_the_chart_and_a_far_one_does_not_flatten_it():
    plain = scaled([100, 120], [])
    assert plain[0] < 100 and plain[1] > 120
    near = scaled([100, 120], [{"price": 128}])
    assert near[0] < 100 and near[1] > 128
    assert scaled([100, 120], [{"price": 900}, {"price": 1}]) == plain
    low, high = scaled([0.5, 0.5], [])  # one price only, and never below zero
    assert 0 <= low < 0.5 < high


@needs_node
def test_the_direction_follows_the_price_now():
    code = function_source(read(ALERTS), "directionOf")
    cases = [[120, 100], [80, 100], [100, 100], [120, None]]
    out = _node(
        code + f";console.log(JSON.stringify({json.dumps(cases)}.map(c => directionOf(...c))));"
    )
    assert out == ["above", "below", "below", None]  # nobody sells: the player chooses


@needs_node
def test_the_notification_says_the_item_and_both_prices():
    worker = read("sw.js")
    code = function_source(worker, "show")
    out = _node(
        "const shown = []; const ANSWERS = {}, PINGS = {};"
        "const words = async () => ({'Best sell is now {0} ISK. Your alert: {1} ISK.': 'RU {0} / {1}'});"
        "const systems = async () => name => name;"
        "const self = {registration: {showNotification: async (t, o) => shown.push([t, o.body, o.tag, o.data.url, o.timestamp]),"
        " getNotifications: async () => []}};"
        + code
        + "(async () => { const alert = {side: 'sell', above: true, price: 1200000000, now: 1250000000.5, at: 1000};"
        "await show({lang: 'ru', items: [{id: 'ab', room: 'market', name: 'PLEX', text: '', alert}]});"
        "await show({lang: 'en', items: [{id: 'cd', room: 'market', name: 'PLEX', text: '', alert: {...alert, side: 'buy'}}]});"
        "console.log(JSON.stringify(shown)); })();"
    )
    assert out == [
        ["🔔 PLEX", "RU 1,250,000,000.5 / 1,200,000,000", "wabot-alert-ab", "/#market", 1000000],
        [
            "🔔 PLEX",
            "Best buy is now 1,250,000,000.5 ISK. Your alert: 1,200,000,000 ISK.",
            "wabot-alert-cd",
            "/#market",
            1000000,
        ],
    ]


def test_a_tapped_notification_opens_its_tab_in_an_open_page():
    worker, page = read("sw.js"), read("tabs/chat/push.js")
    assert "#(map|market)$" in worker
    assert "['map', 'market'].includes(event.data.open)" in page


@needs_node
def test_the_words_exist_in_both_languages():
    source = read(ALERTS) + read("sw.js")
    words = [
        "Best sell rises to 1,200",
        "Best sell falls to 1,200",
        "Best buy rises to 1,200",
        "Best buy falls to 1,200",
        "Rang 12:05 at 1,250",
        "Best sell is now 5 ISK. Your alert: 4 ISK.",
        "Best buy is now 5 ISK. Your alert: 4 ISK.",
        "+ Alert line",
        "Click the chart or type a price, e.g. 1.25b.",
        "Follow the item first.",
        "This alert is gone.",
        "Type a price, e.g. 1.25b or 450m.",
        "You can have at most 20 price alerts.",
        "The price is already there. Choose one it has not reached yet.",
    ]
    for name in re.findall(r"text: '([A-Z][^']+)'", source):
        words.append(name)
    for lang in ("ru", "zh"):
        for word, out in zip(words, _translate(lang, words), strict=True):
            assert out != word and not re.search(r"\b(rises|falls|alert|price)\b", out), (
                lang,
                word,
            )


@needs_node
def test_the_page_says_that_notifications_are_being_turned_on():
    # A new browser waits up to half a minute for its push service.
    script = read(ALERTS)
    out = _node(
        "const shown = [], chat = {pushOn: false}; let pushAsked = false, pushBusy = false, done, asked = 0;"
        "const window = {Notification: 1}, Notification = {permission: 'granted'};"
        "const box = {replaceChildren: (...k) => shown.push(k.map(x => x.text || x).join(' '))}, $ = () => box;"
        "const el = (tag, attrs) => attrs, keepFocus = (_, draw) => draw();"
        "const drawAlerts = () => drawPushState(true);"
        "const enablePush = () => { asked++; return new Promise(r => { done = r; }); };"
        + function_source(script, "turnPushOn")
        + function_source(script, "drawPushState")
        + "(async () => { drawAlerts(); drawAlerts(); chat.pushOn = true; done(); await 0; await 0;"
        "console.log(JSON.stringify([asked, [...new Set(shown)]])); })();"
    )
    assert out == [
        1,
        ["Turning on notifications…", "This device rings also when the page is closed."],
    ]
