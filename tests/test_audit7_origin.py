"""Audit 7 (6A-6): the VAPID `sub` comes from PANEL_ORIGIN set by install.sh, not from headers."""

from test_panel_push import PHONE
from test_panel_push import login as push_login
from test_panel_push import start as push_start

HEADERS = {"X-Wabot-Panel": "1"}


def saved_origin(client):
    data = client.panel.push._read()
    return data.get("origin")


async def test_panel_origin_wins_over_request_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("PANEL_ORIGIN", "https://panel.example.com")
    client = await push_start(tmp_path, [1000.0], [])
    try:
        await push_login(client, "pilot")
        headers = {**HEADERS, "Origin": "https://evil.example.net"}
        response = await client.post("/api/push", json={"endpoint": PHONE}, headers=headers)
        assert response.status == 200
        assert saved_origin(client) == "https://panel.example.com"
    finally:
        await client.close()


async def test_without_panel_origin_a_foreign_origin_is_not_kept(tmp_path, monkeypatch):
    monkeypatch.delenv("PANEL_ORIGIN", raising=False)
    client = await push_start(tmp_path, [1000.0], [])
    try:
        await push_login(client, "pilot")
        headers = {**HEADERS, "Origin": "https://evil.example.net"}
        response = await client.post("/api/push", json={"endpoint": PHONE}, headers=headers)
        assert response.status == 200
        assert saved_origin(client) in (None, "")
    finally:
        await client.close()
