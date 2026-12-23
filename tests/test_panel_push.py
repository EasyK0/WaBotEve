"""Web push (2026-12-01): @name and Fight / Need help pings ring on a minimized page."""

import asyncio
import base64
import json
import os
import stat

from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from panel_accounts import roles_of, set_user, store_at

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import PUSH_QUIET_SECONDS, load_users, save_users
from wabot.panel_push import VAPID_FILE, PushCenter, endpoint_ok
from wabot.panel_store import STORE_NAME, PanelStore

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"
PHONE = "https://fcm.googleapis.com/fcm/send/phone-" + "a" * 40
PC = "https://updates.push.services.mozilla.com/wpush/v2/pc-" + "b" * 40


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


async def start(tmp_path, clock, sent, status=201):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    for name in ("pilot", "other"):
        set_user(store_at(auth), name, PASSWORD, admin=False)
    users = load_users(store_at(auth))
    users["other"]["roles"] = roles_of("user")  # the map but not the map chat
    save_users(store_at(auth), users)
    (tmp_path / "panel").mkdir()

    async def post(endpoint, headers, body=b""):
        sent.append((endpoint, headers))
        client_bodies.append(body)
        return status

    client_bodies = []

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=auth,
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        chat_path=tmp_path / "panel" / "chat.json",
        map_chat_path=tmp_path / "panel" / "map-chat.json",
        map_path=tmp_path / "panel" / "map-notes.json",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.push = PushCenter(tmp_path / "panel", lambda: clock[0], post=post)
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.panel = panel
    client.bodies = client_bodies
    return client


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def sent_out(client):
    for _ in range(5):
        await asyncio.sleep(0)
    if client.panel.push._tasks:
        await asyncio.gather(*client.panel.push._tasks)


async def pending(client, endpoint):
    response = await client.post("/api/push/pending", json={"endpoint": endpoint}, headers=HEADERS)
    assert response.status == 200
    return await response.json()


def test_only_browser_push_services_are_used():
    assert endpoint_ok(PHONE) and endpoint_ok(PC)
    assert endpoint_ok("https://web.push.apple.com/QGx" + "c" * 30)
    assert endpoint_ok("https://wns2-db5p.notify.windows.com/w/?token=" + "d" * 30)
    for bad in (
        "http://fcm.googleapis.com/fcm/send/" + "a" * 30,
        "https://fcm.googleapis.com.evil.example/fcm/" + "a" * 30,
        "https://evil.example/?fcm.googleapis.com" + "a" * 30,
        "https://user@fcm.googleapis.com/fcm/send/" + "a" * 30,
        "https://fcm.googleapis.com:8443/fcm/send/" + "a" * 30,
        "https://127.0.0.1/fcm/send/" + "a" * 30,
        "https://fcm.googleapis.com/" + "a" * 2000,
        None,
        42,
    ):
        assert not endpoint_ok(bad), bad


async def test_mentions_and_fight_pings_wake_the_browsers(tmp_path):
    clock, sent = [1000.0], []
    client = await start(tmp_path, clock, sent)
    try:
        await login(client, "pilot")
        info = await (await client.get("/api/push")).json()
        assert info["enabled"] and len(unb64(info["key"])) == 65
        key_file = tmp_path / "panel" / VAPID_FILE
        if os.name != "nt":  # Windows has no POSIX file modes
            assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
        for endpoint in (PHONE, PC):
            body = {"endpoint": endpoint}
            assert (await client.post("/api/push", json=body, headers=HEADERS)).status == 200
        refused = await client.post(
            "/api/push", json={"endpoint": "https://evil.example/x" + "a" * 30}, headers=HEADERS
        )
        assert refused.status == 400
        await login(client, "other")
        await client.post(
            "/api/push",
            json={"endpoint": "https://fcm.googleapis.com/fcm/send/o" + "e" * 40},
            headers=HEADERS,
        )

        # A plain message wakes nobody; @pilot wakes pilot's phone and PC.
        await login(client, "boss")
        await client.post("/api/chat", json={"text": "o7 all"}, headers=HEADERS)
        await sent_out(client)
        assert sent == []
        await client.post("/api/chat", json={"text": "@Pilot form up"}, headers=HEADERS)
        await sent_out(client)
        assert sorted(e for e, _ in sent) == sorted([PHONE, PC])

        # The signature is the panel's own key, for that push service.
        endpoint, headers = sent[0]
        token = headers["Authorization"].split("t=", 1)[1].split(",", 1)[0]
        head, claims, signature = token.split(".")
        assert (
            json.loads(unb64(claims))["aud"]
            == endpoint.split("/", 3)[0] + "//" + endpoint.split("/", 3)[2]
        )
        raw = unb64(signature)
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(info["key"]))
        public.verify(
            encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
            f"{head}.{claims}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        assert "k=" + info["key"] in headers["Authorization"] and headers["TTL"] == "900"

        # Each of pilot's browsers reads it once; nobody else can.
        assert (await pending(client, PHONE))["items"] == []
        await login(client, "pilot")
        items = (await pending(client, PHONE))["items"]
        assert [(i["name"], i["text"], i["ping"]) for i in items] == [
            ("boss", "@Pilot form up", None)
        ]
        assert (await pending(client, PHONE))["items"] == []
        assert len((await pending(client, PC))["items"]) == 1

        # Fight on the map: everyone with the map chat; "Need a scout" only rings on the page.
        sent.clear()
        await login(client, "boss")
        ping = {"ping": {"kind": "fight", "system": "Kino"}}
        assert (await client.post("/api/map-chat", json=ping, headers=HEADERS)).status == 200
        await sent_out(client)
        assert sorted(e for e, _ in sent) == sorted([PHONE, PC])
        assert sent[0][1]["Urgency"] == "high"
        sent.clear()
        await client.post("/api/map-chat", json={"ping": {"kind": "scout"}}, headers=HEADERS)
        await sent_out(client)
        assert sent == []
        await login(client, "pilot")
        items = (await pending(client, PHONE))["items"]
        assert (
            items[-1]["ping"] == {"kind": "fight", "system": "Kino"} and items[-1]["room"] == "map"
        )

        # Looking at the page: it rings by itself, no push.
        await client.get("/api/chat?seen=1")
        await login(client, "boss")
        await client.post("/api/chat", json={"text": "@pilot here?"}, headers=HEADERS)
        await sent_out(client)
        assert sent == []
        clock[0] += PUSH_QUIET_SECONDS + 1
        await client.post("/api/chat", json={"text": "@pilot here?"}, headers=HEADERS)
        await sent_out(client)
        assert len(sent) == 2

        # Logging out of one browser takes it off the list.
        await login(client, "pilot")
        await client.post("/api/push/remove", json={"endpoint": PC}, headers=HEADERS)
        saved = PanelStore(tmp_path / "panel" / STORE_NAME).document("push")
        assert [s["endpoint"] for s in saved["users"]["pilot"]] == [PHONE]
    finally:
        await client.close()


async def test_dead_subscriptions_rename_and_removal(tmp_path):
    clock, sent = [1000.0], []
    client = await start(tmp_path, clock, sent, status=410)
    try:
        await login(client, "pilot")
        await client.post("/api/push", json={"endpoint": PHONE}, headers=HEADERS)
        await login(client, "boss")
        await client.post("/api/chat", json={"text": "@pilot"}, headers=HEADERS)
        await sent_out(client)
        assert len(sent) == 1
        assert "pilot" not in PanelStore(tmp_path / "panel" / STORE_NAME).document("push")["users"]

        # The same browser logs in as another account: it moves there.
        await login(client, "pilot")
        await client.post("/api/push", json={"endpoint": PHONE}, headers=HEADERS)
        await login(client, "boss")
        await client.post("/api/push", json={"endpoint": PHONE}, headers=HEADERS)
        users = PanelStore(tmp_path / "panel" / STORE_NAME).document("push")["users"]
        assert list(users) == ["boss"]

        # Preview of another role cannot sign up a browser.
        view = {**HEADERS, "X-Wabot-View-As": "-"}
        assert (await client.post("/api/push", json={"endpoint": PC}, headers=view)).status == 403

        client.panel.push.subscribe("pilot", PC, None)
        await client.put("/api/users/pilot/name", json={"username": "pilot2"}, headers=HEADERS)
        assert "pilot2" in client.panel.push.subscribed()
        await client.delete("/api/users/pilot2", headers=HEADERS)
        assert client.panel.push.subscribed() == {"boss"}
    finally:
        await client.close()


async def test_worker_and_manifest_are_served(tmp_path):
    client = await start(tmp_path, [1000.0], [])
    try:
        worker = await client.get("/sw.js")
        assert worker.status == 200 and worker.content_type == "text/javascript"
        assert "showNotification" in await worker.text()
        manifest = await client.get("/manifest.webmanifest")
        assert (await manifest.json())["start_url"] == "/"
        assert (await client.get("/api/push")).status == 401
    finally:
        await client.close()


async def test_a_test_push_goes_only_to_your_own_browsers(tmp_path):
    clock, sent = [1000.0], []
    client = await start(tmp_path, clock, sent)
    try:
        await login(client, "boss")
        await client.post("/api/push", json={"endpoint": PC}, headers=HEADERS)
        await login(client, "pilot")
        await client.post("/api/push", json={"endpoint": PHONE}, headers=HEADERS)
        assert (await client.post("/api/push/test", headers=HEADERS)).status == 200
        await sent_out(client)
        assert [e for e, _ in sent] == [PHONE]
        assert (await client.post("/api/push/test", headers=HEADERS)).status == 429
        items = (await pending(client, PHONE))["items"]
        assert items[0]["ping"]["kind"] == "fight" and items[0]["text"] == "Test"
    finally:
        await client.close()


def browser_keys():
    private = ec.generate_private_key(ec.SECP256R1())
    raw = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return private, base64.urlsafe_b64encode(raw).rstrip(b"=").decode(), b"0123456789abcdef"


def browser_decrypt(private, p256dh, auth, body):
    """What the browser does with an aes128gcm push (RFC 8291), written out for the test."""
    import hashlib
    import hmac

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    def mac(key, data):
        return hmac.new(key, data, hashlib.sha256).digest()

    salt, size, server_raw = body[:16], body[16:20], body[21 : 21 + body[20]]
    assert int.from_bytes(size, "big") == 4096
    server = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), server_raw)
    shared = private.exchange(ec.ECDH(), server)
    ikm = mac(mac(auth, shared), b"WebPush: info\x00" + unb64(p256dh) + server_raw + b"\x01")
    prk = mac(salt, ikm)
    key = mac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = mac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    plain = AESGCM(key).decrypt(nonce, body[21 + body[20] :], None)
    assert plain.endswith(b"\x02")
    return json.loads(plain[:-1])


async def test_pushes_carry_the_ping_encrypted_and_end_with_the_login(tmp_path):
    """Fix plan 2026-12-01: every push shows something, only that browser can read it,
    and a browser that logged out gets nothing."""
    clock, sent = [1000.0], []
    client = await start(tmp_path, clock, sent)
    try:
        private, p256dh, auth = browser_keys()
        keys = {"p256dh": p256dh, "auth": base64.urlsafe_b64encode(auth).rstrip(b"=").decode()}
        await login(client, "pilot")
        body = {"endpoint": PHONE, "keys": keys}
        assert (await client.post("/api/push", json=body, headers=HEADERS)).status == 200
        await login(client, "boss")
        ping = {"ping": {"kind": "fight", "system": "Kino"}, "text": "on the Otela gate"}
        await client.post("/api/map-chat", json=ping, headers=HEADERS)
        await sent_out(client)
        endpoint, headers = sent[0]
        assert headers["Content-Encoding"] == "aes128gcm"
        data = browser_decrypt(private, p256dh, auth, client.bodies[0])
        item = data["items"][0]
        assert data["lang"] == "en" and item["ping"]["kind"] == "fight"
        assert item["text"] == "on the Otela gate" and item["name"] == "boss"

        # The same alarm about one system, from one person, at most every 10 s.
        again = await client.post("/api/map-chat", json=ping, headers=HEADERS)
        assert again.status == 429
        clock[0] += 11
        assert (await client.post("/api/map-chat", json=ping, headers=HEADERS)).status == 200

        # pilot's login ends (here: password reset by the admin): that browser goes quiet.
        sent.clear()
        reset = {"username": "pilot", "password": "a new long password", "admin": False}
        assert (await client.post("/api/users", json=reset, headers=HEADERS)).status == 200
        clock[0] += 11
        await client.post("/api/map-chat", json=ping, headers=HEADERS)
        await sent_out(client)
        assert sent == []
    finally:
        await client.close()


async def test_a_message_flood_is_slowed_down(tmp_path):
    clock, sent = [1000.0], []
    client = await start(tmp_path, clock, sent)
    try:
        await login(client, "boss")
        statuses = []
        for number in range(25):
            body = {"text": f"spam {number}"}
            statuses.append((await client.post("/api/chat", json=body, headers=HEADERS)).status)
        assert statuses.count(200) == 20 and statuses[-1] == 429
        clock[0] += 61
        assert (await client.post("/api/chat", json={"text": "ok"}, headers=HEADERS)).status == 200
    finally:
        await client.close()


def test_a_key_file_that_cannot_be_read_is_never_replaced(tmp_path):
    center = PushCenter(tmp_path, lambda: 1000.0)
    key = center.public_key()
    (tmp_path / VAPID_FILE).write_bytes(b"not a key")  # e.g. half written by a backup
    again = PushCenter(tmp_path, lambda: 1000.0)
    assert again.public_key() is None
    assert (tmp_path / VAPID_FILE).read_bytes() == b"not a key"
    assert key
