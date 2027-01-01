"""Push keys, market file mode, killboard names, redirects."""

import os
import stat
import threading

from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from panel_accounts import store_at

from wabot.desktop_support import json_bytes
from wabot.item_catalog import CatalogItem, ItemCatalog
from wabot.market_config import MarketSettings
from wabot.panel import Panel, create_app
from wabot.panel_core import set_user
from wabot.panel_market import MarketWatch
from wabot.panel_names import NameCache, NamesNotFound
from wabot.panel_push import PushCenter, b64url, http_post, keys_ok
from wabot.panel_store import STORE_NAME, PanelStore

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"
ALICE = "https://fcm.googleapis.com/fcm/send/alice-" + "a" * 40
MALLORY = "https://fcm.googleapis.com/fcm/send/mallory-" + "b" * 40
GOOD = b64url(
    ec.generate_private_key(ec.SECP256R1())
    .public_key()
    .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
)
OFF_CURVE = b64url(b"\x04" + b"\x00" * 64)  # the right length, but not a point on P-256
AUTH = b64url(b"a" * 16)
PING = {"id": 1, "room": "map", "name": "x", "text": "t", "ping": {"kind": "fight"}}


# Push keys that are not valid ---------------------------------------------------------


def test_a_key_off_the_curve_is_refused():
    assert keys_ok(GOOD, AUTH)
    assert not keys_ok(OFF_CURVE, AUTH)


async def test_one_broken_key_does_not_stop_the_other_pushes(tmp_path):
    sent = []

    async def post(endpoint, headers, body=b""):
        sent.append((endpoint, body))
        return 201

    center = PushCenter(tmp_path, post=post)
    center.subscribe("alice", ALICE, None, {"p256dh": GOOD, "auth": AUTH})
    center.subscribe("mallory", MALLORY, None, {"p256dh": GOOD, "auth": AUTH})
    # Subscriptions saved before the check (or by hand) still hold a broken key.
    data = center.store.document("push")
    data["users"]["mallory"][0]["p256dh"] = OFF_CURVE
    PanelStore(tmp_path / STORE_NAME).save_document("push", data)

    await center.send(["alice", "mallory"], urgent=True, item=PING)
    assert [e for e, _ in sent] == [ALICE]
    assert sent[0][1]  # alice's push is encrypted, not empty


async def test_the_panel_does_not_keep_a_key_off_the_curve(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "pilot", PASSWORD, admin=True)
    (tmp_path / "panel").mkdir()
    sent = []

    async def post(endpoint, headers, body=b""):
        sent.append((endpoint, body))
        return 201

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        show_status=lambda service: None,
    )
    panel.push = PushCenter(tmp_path / "panel", post=post)
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    try:
        body = {"username": "pilot", "password": PASSWORD}
        assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200
        body = {"endpoint": ALICE, "keys": {"p256dh": OFF_CURVE, "auth": AUTH}}
        # The panel refuses the subscription outright (push_subscribe checks keys_ok).
        assert (await client.post("/api/push", json=body, headers=HEADERS)).status == 400
        assert panel.push._read()["users"].get("pilot", []) == []
        await panel.push.send(["pilot"], urgent=True, item=PING)
        assert sent == []
    finally:
        await client.close()


# Redirects ----------------------------------------------------------------------------


async def test_a_push_never_follows_a_redirect():
    calls = []

    class Response:
        status = 302

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Session:
        def post(self, url, **kwargs):
            calls.append(kwargs)
            return Response()

    assert await http_post(ALICE, {}, b"", Session()) == 302
    assert calls and calls[0].get("allow_redirects") is False


# The mode of the market files ---------------------------------------------------------


def test_saving_a_watchlist_leaves_the_umask_alone(tmp_path, monkeypatch):
    changes = []
    real_umask = os.umask

    def umask(mask):
        changes.append((threading.get_ident(), mask))
        return real_umask(mask)

    monkeypatch.setattr(os, "umask", umask)
    watch = MarketWatch(
        MarketSettings.from_config(None, environ={}),
        tmp_path / "watchlists.json",
        catalog=ItemCatalog([CatalogItem(1, "Datacaster", True)], "test"),
    )
    watch.save("pilot", [1], 30)
    assert changes == []
    saved = PanelStore(tmp_path / STORE_NAME).document("watchlists")
    assert saved["pilot"]["items"] == [1]
    if os.name != "nt":
        mode = stat.S_IMODE((tmp_path / STORE_NAME).stat().st_mode)
        assert mode == 0o600


# Names on the killboard ---------------------------------------------------------------


async def test_one_wrong_id_does_not_hide_every_name(tmp_path):
    bad = 99_000_001
    calls = []

    async def fetch(ids):
        calls.append(list(ids))
        if bad in ids:
            raise NamesNotFound("ESI names HTTP 404")
        return {i: f"name {i}" for i in ids}

    clock = [1000.0]
    cache = NameCache(tmp_path / "names.json", fetch=fetch, clock=lambda: clock[0])
    wanted = [1, 2, 3, bad, 5, 6, 7]
    found = await cache.resolve(wanted)
    assert found == {i: f"name {i}" for i in wanted if i != bad}
    assert [bad] in calls

    # The wrong ID is not asked again for a while; the others come from the cache.
    calls.clear()
    assert await cache.resolve(wanted) == found
    assert calls == []
    clock[0] += 3601
    await cache.resolve(wanted)
    assert calls == [[bad]]


async def test_other_esi_errors_still_wait_before_asking_again(tmp_path):
    calls = []

    async def fetch(ids):
        calls.append(list(ids))
        raise RuntimeError("ESI names HTTP 502")

    cache = NameCache(None, fetch=fetch, clock=lambda: 1000.0)
    assert await cache.resolve([1, 2, 3]) == {}
    assert calls == [[1, 2, 3]]  # no splitting on errors that are not 404
