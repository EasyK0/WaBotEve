"""Audit 3, package 16: amounts, the ISK form, the bot heartbeat and remembered market
failures."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_panel_audit3_accounts import login, start

from wabot import panel_bridge
from wabot.market_config import MarketSettings
from wabot.panel import parse_amount
from wabot.panel_bridge import PanelBridge
from wabot.panel_link import HEARTBEAT_FILE
from wabot.panel_market import MarketWatch

HEADERS = {"X-Wabot-Panel": "1"}
APP_JS = Path(__file__).resolve().parents[1] / "src" / "wabot" / "panel_static" / "app.js"
SAMPLES = [
    "1.500",
    "1.5",
    "1.5e9",
    "1,5e9",
    "1,608,750,000",
    "1 608 750 000",
    "1.608.750.000",
    "1,500",
    "1,5",
    "12.345",
    "0.125",
    "0,125",
    "1234.567",
    "-1.500",
    "2500000 ISK",
    "300 lp",
]


def test_amounts_as_people_type_them():
    assert parse_amount("1.500") == 1500
    assert parse_amount("1.5e9") == 1.5e9  # was 15e9: the dot was taken for thousands
    assert parse_amount("1,5e9") == 1.5e9
    assert parse_amount("12.345") == 12345
    assert parse_amount("0.125") == 0.125  # thousands never start with 0
    assert parse_amount("0,125") == 0.125
    assert parse_amount("1234.567") == 1234.567  # 1234 is no thousands group
    assert parse_amount("1,608,750,000") == 1608750000


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_reads_amounts_like_the_server():
    script = APP_JS.read_text(encoding="utf-8")
    start_at = script.index("function amount(text) {")
    end_at = script.index("\n}\n", start_at) + 3
    program = (
        script[start_at:end_at] + f"console.log(JSON.stringify({json.dumps(SAMPLES)}.map(amount)));"
    )
    out = subprocess.run(
        ["node", "-e", program], capture_output=True, text=True, timeout=30, check=True
    )
    page = json.loads(out.stdout)
    server = [parse_amount(text) for text in SAMPLES]
    assert page == server, list(zip(SAMPLES, page, server, strict=True))


async def test_an_isk_form_without_isk_or_lp_changes_nothing(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        saved = await client.put("/api/isk", json={"isk": {"kino": "100,000,000"}}, headers=HEADERS)
        assert saved.status == 200
        for body in ({}, {"anything": 1}, {"kino": 5, "x": 1}):
            response = await client.put("/api/isk", json=body, headers=HEADERS)
            assert response.status == 400, body
        options = json.loads((tmp_path / "panel" / "options.json").read_text())
        assert options["isk_per_site"] == {"kino": 100000000}
        # The older form {system: isk} still works.
        old = await client.put("/api/isk", json={"kino": "2.500"}, headers=HEADERS)
        assert old.status == 200
        options = json.loads((tmp_path / "panel" / "options.json").read_text())
        assert options["isk_per_site"] == {"kino": 2500}
    finally:
        await client.close()


async def test_the_heartbeat_goes_on_while_the_bridge_is_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(panel_bridge, "HEARTBEAT_SECONDS", 0.3)
    clock = [1000.0]
    bridge = PanelBridge(None, None, tmp_path, clock=lambda: clock[0])
    stuck = asyncio.Event()

    async def slow_process():
        stuck.set()
        await asyncio.sleep(30)  # a forum sync that hangs

    bridge.process = slow_process
    task = asyncio.create_task(bridge.run())
    try:
        await asyncio.wait_for(stuck.wait(), 5)
        first = json.loads((tmp_path / HEARTBEAT_FILE).read_text())["at"]
        clock[0] += 60
        for _ in range(40):
            await asyncio.sleep(0.05)
            if json.loads((tmp_path / HEARTBEAT_FILE).read_text())["at"] != first:
                break
        assert json.loads((tmp_path / HEARTBEAT_FILE).read_text())["at"] == 1060
    finally:
        bridge.stop()
        task.cancel()
        with pytest.raises((asyncio.CancelledError, Exception)):
            await task


async def test_a_remembered_market_failure_is_raised_fresh_each_time(tmp_path):
    watch = MarketWatch(
        MarketSettings.from_config(None, environ={}),
        tmp_path / "watchlists.json",
        clock=lambda: 1000.0,
    )
    calls = []

    async def fetch():
        calls.append(1)
        raise RuntimeError("ESI 502")

    store: dict = {}
    seen = []
    for _ in range(3):
        with pytest.raises(RuntimeError, match="ESI 502") as caught:
            await watch._cached(store, 1, 300, fetch)
        seen.append(caught.value)
    assert len(calls) == 1  # asked once, the failure is kept for a minute
    assert seen[1] is not seen[2]  # a new exception: no traceback that keeps growing
    assert seen[2].__traceback__ is not None and seen[2].__context__ is None
