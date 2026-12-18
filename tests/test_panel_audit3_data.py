"""Audit 3, package 16: the bot heartbeat and remembered market failures."""

import asyncio
import json

import pytest

from wabot import panel_bridge
from wabot.market_config import MarketSettings
from wabot.panel_bridge import PanelBridge
from wabot.panel_link import HEARTBEAT_FILE
from wabot.panel_market import MarketWatch

HEADERS = {"X-Wabot-Panel": "1"}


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
