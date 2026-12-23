"""Audit 3, package 15: map notes of others, photos, mentions after edits and renames,
push limits and the push file."""

import struct
import zlib

from panel_accounts import roles_of, store_at
from test_panel_audit3_accounts import login, start

from wabot.panel_core import CLEARS_PER_MINUTE, load_users, save_users
from wabot.panel_push import REFUSALS_BEFORE_GONE, PushCenter
from wabot.panel_routes_chat import REACTIONS_PER_MINUTE
from wabot.panel_routes_media import _strip_jpeg
from wabot.panel_routes_push import MENTION_PUSHES_PER_MINUTE
from wabot.panel_store import STORE_NAME, PanelStore

HEADERS = {"X-Wabot-Panel": "1"}
PHONE = "https://fcm.googleapis.com/fcm/send/p" + "a" * 40


def png(width: int, height: int) -> bytes:
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress(b"\x00" * (width + 1))  # one row is enough for the header test
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


async def test_someone_elses_map_note_needs_an_unmuted_account_and_a_budget(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        users = load_users(store_at(client.auth))
        users["bob"]["roles"] = users["mod"]["roles"] = roles_of("editor")  # map notes for both
        save_users(store_at(client.auth), users)
        await login(client, "bob")
        ids = []
        for n in range(CLEARS_PER_MINUTE + 2):
            body = {"system": "Kino", "kind": "info", "text": f"note {n}"}
            response = await client.post("/api/map/notes", json=body, headers=HEADERS)
            assert response.status == 200, await response.text()
            ids.append(max(n["id"] for n in (await response.json())["notes"]))
            client.clock[0] += 7  # under the note limit of audit 5 (5A-2)
        users = load_users(store_at(client.auth))
        users["mod"]["chat_muted"] = True
        save_users(store_at(client.auth), users)
        await login(client, "mod")
        refused = await client.delete(f"/api/map/notes/{ids[0]}", headers=HEADERS)
        assert refused.status == 403
        users = load_users(store_at(client.auth))  # the login changed the account meanwhile
        users["mod"].pop("chat_muted")
        save_users(store_at(client.auth), users)
        codes = [
            (await client.delete(f"/api/map/notes/{i}", headers=HEADERS)).status
            for i in ids[: CLEARS_PER_MINUTE + 1]
        ]
        assert codes == [200] * CLEARS_PER_MINUTE + [429]
        # One's own notes are not counted.
        await login(client, "bob")
        assert (await client.delete(f"/api/map/notes/{ids[-1]}", headers=HEADERS)).status == 200
    finally:
        await client.close()


async def test_photos_with_huge_sides_are_refused_and_bytes_are_booked(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "bob")
        big = await client.post("/api/chat/image", data=png(9000, 1), headers=HEADERS)
        assert big.status == 400 and "8000" in (await big.json())["error"]
        ok = await client.post("/api/chat/image", data=png(16, 16), headers=HEADERS)
        assert ok.status == 200, await ok.text()
        sizes = [n for _, n in client.panel.image_bytes["bob"]]
        assert sizes and max(sizes) < 2 * 1024 * 1024  # the booking was replaced by the size
    finally:
        await client.close()


def test_a_jpeg_ends_at_its_end_marker():
    jpeg = (
        b"\xff\xd8"
        + b"\xff\xdb\x00\x04\x00\x00"  # a tiny table
        + b"\xff\xda\x00\x04\x00\x00"  # start of scan
        + b"\x12\xff\x00\x34\xff\xd0\x56"  # scan data with stuffing and a restart marker
        + b"\xff\xd9"
    )
    assert _strip_jpeg(jpeg + b"<html>hidden</html>") == jpeg
    assert _strip_jpeg(jpeg) == jpeg


async def test_an_edit_changes_who_is_mentioned_and_a_rename_keeps_it(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        sent = await (await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS)).json()
        message_id = sent["messages"][-1]["id"]
        await client.put(f"/api/chat/{message_id}", json={"text": "hi @bob"}, headers=HEADERS)
        stored = store_at(tmp_path / "auth.json").chat("live")["messages"][-1]
        assert stored["mentions"] == ["bob"]
        rename = await client.put(
            "/api/users/bob/name", json={"name": "Robert Vex"}, headers=HEADERS
        )
        assert rename.status == 200
        stored = store_at(tmp_path / "auth.json").chat("live")["messages"][-1]
        assert stored["mentions"] == ["bob"]
        text = {"text": "hi @Robert Vex"}
        await client.put(f"/api/chat/{message_id}", json=text, headers=HEADERS)
        stored = store_at(tmp_path / "auth.json").chat("live")["messages"][-1]
        assert stored["mentions"] == ["bob"]
        await client.put(f"/api/chat/{message_id}", json={"text": "hi all"}, headers=HEADERS)
        stored = store_at(tmp_path / "auth.json").chat("live")["messages"][-1]
        assert "mentions" not in stored
    finally:
        await client.close()


async def test_reactions_have_a_budget(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    try:
        await login(client, "boss")
        sent = await (await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS)).json()
        message_id = sent["messages"][-1]["id"]
        codes = [
            (
                await client.post(
                    f"/api/chat/{message_id}/react", json={"emoji": "👍"}, headers=HEADERS
                )
            ).status
            for _ in range(REACTIONS_PER_MINUTE + 1)
        ]
        assert codes[:-1] == [200] * REACTIONS_PER_MINUTE and codes[-1] == 429
        # A missing message after the body: 404, never an error.
        gone = await client.post("/api/chat/99999/react", json={"emoji": "👍"}, headers=HEADERS)
        assert gone.status == 404
    finally:
        await client.close()


async def test_mentions_wake_one_person_at_most_twice_a_minute(tmp_path, monkeypatch):
    client = await start(tmp_path, monkeypatch)
    woken = []

    class Center:
        enabled = True

        def subscribed(self):
            return {"bob"}

        def notify(self, users, item):
            woken.extend(users)

    client.panel.push_center = lambda: Center()
    try:
        await login(client, "boss")
        for _ in range(5):
            await client.post("/api/chat", json={"text": "@bob"}, headers=HEADERS)
        assert woken == ["bob"] * MENTION_PUSHES_PER_MINUTE
        client.clock[0] += 61
        await client.post("/api/chat", json={"text": "@bob"}, headers=HEADERS)
        assert len(woken) == MENTION_PUSHES_PER_MINUTE + 1
    finally:
        await client.close()


async def test_one_403_does_not_drop_a_browser(tmp_path):
    answers = []

    async def post(endpoint, headers, body=b""):
        return answers.pop(0)

    center = PushCenter(tmp_path, lambda: 1000.0, post=post)
    assert center.enabled
    center.subscribe("bob", PHONE, None)
    center.user_alive = lambda user: True
    for status in [403] * (REFUSALS_BEFORE_GONE - 1) + [201, 403]:
        answers.append(status)
        await center.send(["bob"])
        assert "bob" in center.subscribed(), status
    for _ in range(REFUSALS_BEFORE_GONE - 1):
        answers.append(403)
        await center.send(["bob"])
    assert "bob" not in center.subscribed()
    assert "bob" not in PanelStore(tmp_path / STORE_NAME).document("push")["users"]


def test_the_push_subscriptions_are_read_once_until_they_change(tmp_path):
    center = PushCenter(tmp_path, lambda: 1000.0)
    center.subscribe("bob", PHONE, None)
    reads = []
    center.store.db.set_trace_callback(
        lambda sql: reads.append(sql) if "FROM documents" in sql else None
    )
    first = center._read()
    center._read()["users"].clear()  # a caller changing its copy changes nothing kept
    assert center._read() == first
    center.subscribe("ann", PHONE + "x", None)
    assert center.subscribed() == {"bob", "ann"}
    assert reads == []  # kept since it was saved, its own writes included
    PanelStore(tmp_path / STORE_NAME).save_document("push", {"users": {}})  # another process
    assert center.subscribed() == set()
    assert len(reads) == 1
