"""Role Trusted+ (site buttons without Discord) and the chat on Live (2026-11-30)."""

import json
import zlib
from types import SimpleNamespace
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at
from test_panel_link import GUILD, HEADERS, login, make_bridge, panel_client

from wabot import panel_link, panel_routes_media
from wabot.desktop_support import json_bytes
from wabot.formatting import rank_message
from wabot.panel import Panel, create_app
from wabot.panel_bridge import WebMember
from wabot.panel_core import CHAT_MAX_TEXT, load_users, save_users, set_user
from wabot.panel_routes_media import strip_metadata
from wabot.repository import Repository


def give_role(tmp_path, name, role):
    users = load_users(store_at(tmp_path / "auth.json"))
    users[name]["role"] = role
    save_users(store_at(tmp_path / "auth.json"), users)


# Trusted+ on the panel ----------------------------------------------------------


async def test_trusted_plus_uses_the_site_buttons_without_discord(tmp_path):
    client, folder, site_id = await panel_client(tmp_path)
    try:
        give_role(tmp_path, "mira", "trusted+")
        await login(client, "mira")
        me = await (await client.get("/api/me")).json()
        assert me["role"] == "trusted+" and "nolink" in me["tabs"] and "roster" not in me["tabs"]
        status = await (await client.get("/api/discord")).json()
        assert status["nolink"] is True and status["linked"] is None
        assert status["board_name"] == "mira"
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["linked"] and live["actions"]
        assert live["site"]["active"]["mine"] is False  # Kowal (Discord 7) runs it

        bad = await client.put(
            "/api/me/board-name", json={"board_name": "<b>x</b>"}, headers=HEADERS
        )
        assert bad.status == 400
        saved = await client.put(
            "/api/me/board-name", json={"board_name": "  Mira   Vex  "}, headers=HEADERS
        )
        assert (await saved.json())["board_name"] == "Mira Vex"

        body = {"action": "report", "system": "niarja"}
        request_id = (await (await client.post("/api/site", json=body, headers=HEADERS)).json())[
            "id"
        ]
        queued = panel_link.read_json(folder / panel_link.ACTIONS_DIR / f"{request_id}.json")
        assert queued["as_name"] == "Mira Vex" and queued["user"] == "mira"

        # A plain trusted account still has to link Discord.
        await login(client, "kowal")
        response = await client.post("/api/site", json=body, headers=HEADERS)
        assert response.status == 403
        assert (await (await client.get("/api/discord")).json())["nolink"] is False

        # An admin previewing Trusted+ sees the buttons but cannot press them.
        await login(client, "boss")
        # A real admin's site actions say so; the bot then lets them release anyone's site.
        boss = await (await client.post("/api/site", json=body, headers=HEADERS)).json()
        queued = panel_link.read_json(folder / panel_link.ACTIONS_DIR / f"{boss['id']}.json")
        assert queued["admin"] is True
        assert (await (await client.get("/api/overview")).json())["data"]["admin"] is True
        view = {**HEADERS, "X-Wabot-View-As": "trusted+"}
        response = await client.post("/api/site", json=body, headers=view)
        assert response.status == 403
    finally:
        await client.close()


async def test_trusted_plus_sees_its_own_running_site(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        repo = Repository(tmp_path / "bot.sqlite3")
        await repo.initialize()
        for old in await repo.active_board_sites(GUILD):
            await repo.drop_board_site(old.id)
        site, _ = await repo.report_board_site(
            guild_id=GUILD,
            channel_id="6",
            system="archee",
            finder_id="web:mira",
            finder_name="Mira",
            now=1150,
            cooldown=0,
        )
        await repo.claim_board_site(site.id, "web:mira", "Mira", 1160)
        await repo.close()
        give_role(tmp_path, "mira", "trusted+")
        await login(client, "mira")
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["site"]["active"]["mine"] is True
        assert "web:mira" not in json.dumps(live)
    finally:
        await client.close()


# Trusted+ on the bot's side -------------------------------------------------------


async def test_bridge_acts_under_the_profile_name_without_a_link(tmp_path):
    clock = [1000.0]
    bridge, board = make_bridge(tmp_path, clock)
    actions = tmp_path / panel_link.ACTIONS_DIR
    results = tmp_path / panel_link.RESULTS_DIR

    def request(request_id, **body):
        panel_link.write_json(
            actions / f"{request_id}.json",
            {"user": "mira", "guild_id": GUILD, "created_at": clock[0], **body},
        )

    request("a" * 16, action="report", system="kino", as_name="Mira Vex")
    request("b" * 16, action="report", system="kino", as_name="<@&1> everyone")
    await bridge.process()
    first = json.loads((results / ("a" * 16 + ".json")).read_text())
    second = json.loads((results / ("b" * 16 + ".json")).read_text())
    assert first["ok"] is True
    assert second["ok"] is False and "Link your Discord" in second["message"]
    assert board.web_action.await_count == 1
    _, member, _ = board.web_action.call_args.args
    assert member == WebMember(id="web:mira", display_name="Mira Vex")
    # Such an ID can never be taken for a Discord user ID.
    assert not str(member.id).isdigit()


async def test_web_pilots_count_in_the_ranking_without_a_discord_member():
    guild = Mock()
    guild.get_member.side_effect = AssertionError("no Discord lookup for web pilots")
    entry = SimpleNamespace(rank=1, author_id="web:mira", author_name="Mira Vex", count=3)
    result = SimpleNamespace(entries=[entry], page=1, total_pages=1)
    assert "1. Mira Vex — 3" in rank_message(result, guild)


# Chat on Live ---------------------------------------------------------------------


async def chat_client(tmp_path, clock=None):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": [GUILD]}))
    if not load_users(store_at(tmp_path / "auth.json")):
        for name, admin in (("boss", True), ("kowal", False), ("mira", False), ("viewer", False)):
            set_user(store_at(tmp_path / "auth.json"), name, "long enough password", admin=admin)
        give_role(tmp_path, "viewer", "user")  # killboard and 7.62 list only
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        chat_path=tmp_path / "panel" / "chat.json",
        show_status=lambda service: None,
        clock=clock or (lambda: 5000.0),
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client


async def test_chat_is_kept_on_the_server_and_only_for_live(tmp_path):
    client = await chat_client(tmp_path)
    try:
        await login(client, "kowal")
        empty = await (await client.get("/api/chat")).json()
        assert empty["messages"] == [] and empty["can_delete"] is False
        for text in ("", "   ", "x" * (CHAT_MAX_TEXT + 1)):
            response = await client.post("/api/chat", json={"text": text}, headers=HEADERS)
            assert response.status == 400
        posted = await (
            await client.post(
                "/api/chat", json={"text": " o7 <b>site</b> in\n\n\n\nKino "}, headers=HEADERS
            )
        ).json()
        message = posted["messages"][-1]
        assert message["text"] == "o7 <b>site</b> in\n\nKino"
        assert message["name"] == "kowal" and message["mine"] is True and message["at"] == 5000
        version = posted["version"]
        same = await (await client.get(f"/api/chat?since={version}")).json()
        assert same.pop("mine")["status"] == "online"
        assert same == {
            "version": version,
            "same": True,
            "online": ["kowal"],
            "online_avatars": {"kowal": "/avatars/1.png"},
        }

        await login(client, "mira")
        seen = await (await client.get(f"/api/chat?since={version - 1}")).json()
        assert [m["mine"] for m in seen["messages"]] == [False]
        await client.post("/api/chat", json={"text": "on my way"}, headers=HEADERS)

        # A role without Live sees no chat.
        await login(client, "viewer")
        assert (await client.get("/api/chat")).status == 403
        response = await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS)
        assert response.status == 403
    finally:
        await client.close()

    # A restarted panel (or a refreshed page) still has the history.
    assert store_at(tmp_path / "auth.json").chat("live")["next_id"] == 3
    client = await chat_client(tmp_path)
    try:
        await login(client, "boss")
        data = await (await client.get("/api/chat")).json()
        assert [m["text"] for m in data["messages"]] == ["o7 <b>site</b> in\n\nKino", "on my way"]
        assert data["can_delete"] is True
        first = data["messages"][0]["id"]

        second = data["messages"][1]["id"]
        await login(client, "kowal")  # wrote the first one, not the second
        assert (await client.delete(f"/api/chat/{second}", headers=HEADERS)).status == 403
        await login(client, "boss")
        view = {**HEADERS, "X-Wabot-View-As": "trusted"}
        assert (await client.delete(f"/api/chat/{first}", headers=view)).status == 403
        left = await (await client.delete(f"/api/chat/{first}", headers=HEADERS)).json()
        assert [m["text"] for m in left["messages"]] == ["on my way"]
        assert left["version"] > data["version"]
        assert (await client.delete(f"/api/chat/{first}", headers=HEADERS)).status == 404
        assert (await client.delete("/api/chat/abc", headers=HEADERS)).status == 404
        # New messages never reuse a removed message's number.
        posted = await (
            await client.post("/api/chat", json={"text": "cleaned"}, headers=HEADERS)
        ).json()
        assert posted["messages"][-1]["id"] == 3
    finally:
        await client.close()


async def test_chat_allows_twenty_messages_a_minute(tmp_path):
    """the owner removed the limit on 2026-11-30; the fix plan he accepted on 2026-12-01 brought
    back a loose one: 20 messages a minute per person."""
    client = await chat_client(tmp_path)
    try:
        await login(client, "kowal")
        for number in range(20):
            response = await client.post("/api/chat", json={"text": str(number)}, headers=HEADERS)
            assert response.status == 200
        assert (await client.post("/api/chat", json={"text": "x"}, headers=HEADERS)).status == 429
    finally:
        await client.close()


async def test_chat_shows_the_profile_name(tmp_path):
    client = await chat_client(tmp_path)
    try:
        give_role(tmp_path, "mira", "trusted+")
        await login(client, "mira")
        await client.put("/api/me/board-name", json={"board_name": "Mira Vex"}, headers=HEADERS)
        data = await (await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS)).json()
        assert data["messages"][-1]["name"] == "Mira Vex"
    finally:
        await client.close()


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")


GPS = b"GPS 52.2297N 21.0122E"
PNG_CLEAN = (
    b"\x89PNG\r\n\x1a\n"
    + png_chunk(b"IHDR", (1).to_bytes(4, "big") * 2 + b"\x08\x02\0\0\0")
    + png_chunk(b"IDAT", zlib.compress(b"\0\xff\0\0") + bytes(range(256)) * 400)
    + png_chunk(b"IEND", b"")
)  # larger than one read
PNG = (
    PNG_CLEAN[:-12]
    + png_chunk(b"eXIf", GPS)
    + png_chunk(b"tEXt", b"Comment\0" + GPS)
    + PNG_CLEAN[-12:]
)


def webp(*chunks: bytes) -> bytes:
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def riff_chunk(kind: bytes, body: bytes) -> bytes:
    return kind + len(body).to_bytes(4, "little") + body + (b"\0" if len(body) & 1 else b"")


WEBP = webp(
    riff_chunk(b"VP8X", bytes([0x08 | 0x04]) + b"\0" * 9),
    riff_chunk(b"VP8L", b"\x2f" + b"\0" * 20),
    riff_chunk(b"EXIF", GPS),
    riff_chunk(b"XMP ", b"<x>" + GPS + b"</x>"),
)
JPEG_PICTURE = b"\xff\xdb\x00\x04\x00\x01" + b"\xff\xda\x00\x02" + b"pixels" + b"\xff\xd9"
JPEG = (
    b"\xff\xd8"
    + b"\xff\xe0\x00\x07JFIF\0"
    + b"\xff\xe1"
    + (len(GPS) + 8).to_bytes(2, "big")
    + b"Exif\0\0"
    + GPS
    + b"\xff\xfe"
    + (len(GPS) + 2).to_bytes(2, "big")
    + GPS
    + JPEG_PICTURE
)


def test_photo_metadata_is_removed():
    jpeg = strip_metadata(JPEG, "jpg")
    assert GPS not in jpeg and jpeg == b"\xff\xd8\xff\xe0\x00\x07JFIF\0" + JPEG_PICTURE
    assert strip_metadata(PNG, "png") == PNG_CLEAN
    clean = strip_metadata(WEBP, "webp")
    assert GPS not in clean and clean.startswith(b"RIFF") and clean[8:12] == b"WEBP"
    assert int.from_bytes(clean[4:8], "little") == len(clean) - 8
    assert clean[20] & 0x0C == 0  # VP8X no longer says it has EXIF or XMP
    # Broken files are refused instead of stored as they are.
    assert strip_metadata(b"\xff\xd8\xff\xe1\xff\xff", "jpg") is None
    assert strip_metadata(PNG_CLEAN[:-12], "png") is None
    assert strip_metadata(b"RIFF\0\0\0\0WEBPVP8 \xff\xff\xff\x00", "webp") is None


async def test_chat_photos_are_checked_kept_and_removed(tmp_path):
    clock = [5000.0]
    client = await chat_client(tmp_path, clock=lambda: clock[0])
    images = tmp_path / "panel" / "chat-images"
    try:
        await login(client, "kowal")
        send = {**HEADERS, "Content-Type": "image/png"}
        # Not a photo, whatever the browser claims.
        response = await client.post("/api/chat/image", data=b"<svg onload=x>", headers=send)
        assert response.status == 400
        response = await client.post(
            "/api/chat/image", data=b"\xff\xd8\xff" + b"0" * (2 * 1024 * 1024), headers=send
        )
        assert response.status == 413
        # Without the panel header (a form on another site) nothing is taken.
        response = await client.post("/api/chat/image", data=PNG)
        assert response.status == 403

        data = await (
            await client.post("/api/chat/image?text=look%20%F0%9F%94%A5", data=PNG, headers=send)
        ).json()
        message = data["messages"][-1]
        assert message["text"] == "look 🔥" and message["image"].endswith(".png")
        photo = await client.get(message["image"])
        assert photo.status == 200 and await photo.read() == PNG_CLEAN  # no GPS
        assert photo.headers["Content-Type"] == "image/png"
        assert "max-age" in photo.headers["Cache-Control"]
        assert (await client.get("/api/chat/image/../../auth.json")).status == 404
        assert (await client.get("/api/chat/image/" + "0" * 32 + ".png")).status == 404

        # A role without Live cannot see the photos either.
        await login(client, "viewer")
        assert (await client.get(message["image"])).status == 403
        assert (await client.post("/api/chat/image", data=PNG, headers=send)).status == 403

        # After 30 days the file goes; the message says so.
        clock[0] += 31 * 86400
        await login(client, "mira")
        data = await (await client.post("/api/chat/image", data=WEBP, headers=send)).json()
        old, new = data["messages"]
        assert old["image"] is None and old["image_gone"] is True and old["text"] == "look 🔥"
        assert new["image"].endswith(".webp") and new["text"] == ""
        assert [p.suffix for p in images.iterdir()] == [".webp"]

        # An admin removing the message removes its photo.
        await login(client, "boss")
        await client.delete(f"/api/chat/{new['id']}", headers=HEADERS)
        assert list(images.iterdir()) == []
    finally:
        await client.close()


def test_chat_photo_folder_keeps_under_its_cap(tmp_path, monkeypatch):

    monkeypatch.setattr(panel_routes_media, "CHAT_IMAGES_MAX_BYTES", len(PNG) * 5 // 2)
    panel = Panel(
        config_path=tmp_path / "c.json",
        log_path=tmp_path / "l",
        auth_path=tmp_path / "a.json",
        control_path=tmp_path / "r",
        chat_path=tmp_path / "panel" / "chat.json",
        clock=lambda: 5000.0,
    )
    panel.chat_images.mkdir(parents=True)
    for number in range(3):
        name = f"{number:032x}.png"
        (panel.chat_images / name).write_bytes(PNG)
        panel._add_chat("kowal", "", name)
    kept = [m["image"] for m in panel.chat()["messages"]]
    assert kept == [None, f"{1:032x}.png", f"{2:032x}.png"]
    assert sorted(p.name for p in panel.chat_images.iterdir()) == kept[1:]


async def test_chat_reply_react_edit_mentions_online_and_mute(tmp_path):
    clock = [5000.0]
    client = await chat_client(tmp_path, clock=lambda: clock[0])
    try:
        give_role(tmp_path, "mira", "trusted+")
        await login(client, "mira")
        await client.put("/api/me/board-name", json={"board_name": "Mira Vex"}, headers=HEADERS)
        first = (
            await (await client.post("/api/chat", json={"text": "site?"}, headers=HEADERS)).json()
        )["messages"][-1]

        await login(client, "kowal")
        await client.get("/api/chat?live=1")
        bad = await client.post("/api/chat", json={"text": "x", "reply_to": 999}, headers=HEADERS)
        assert bad.status == 400
        data = await (
            await client.post(
                "/api/chat",
                json={"text": "@mira vex Niarja, @novak no", "reply_to": first["id"]},
                headers=HEADERS,
            )
        ).json()
        reply = data["messages"][-1]
        assert reply["reply"] == {
            "id": first["id"],
            "name": "Mira Vex",
            "text": "site?",
            "ping": None,
            "image": False,
            "gone": False,
        }
        assert data["online"] == ["kowal"]
        # Reactions: a fixed set, pressed again = taken back.
        bad = await client.post(
            f"/api/chat/{first['id']}/react", json={"emoji": "🍆"}, headers=HEADERS
        )
        assert bad.status == 400
        data = await (
            await client.post(
                f"/api/chat/{first['id']}/react", json={"emoji": "o7"}, headers=HEADERS
            )
        ).json()
        assert data["messages"][0]["reactions"] == [
            {"emoji": "o7", "count": 1, "mine": True, "names": ["kowal"]}
        ]
        # Edit own message for 5 minutes, never someone else's.
        assert (
            await client.put(f"/api/chat/{first['id']}", json={"text": "x"}, headers=HEADERS)
        ).status == 403
        data = await (
            await client.put(
                f"/api/chat/{reply['id']}", json={"text": "@Mira Vex Niarja!"}, headers=HEADERS
            )
        ).json()
        assert data["messages"][-1]["text"] == "@Mira Vex Niarja!"
        assert data["messages"][-1]["edited"] is True and data["messages"][-1]["can_edit"]

        await login(client, "mira")
        data = await (await client.get("/api/chat")).json()
        assert [m["mentions_me"] for m in data["messages"]] == [False, True]
        assert data["messages"][0]["reactions"][0]["mine"] is False
        assert "author" not in data["messages"][1]  # only admins see logins

        clock[0] += 301
        await login(client, "kowal")
        assert (
            await client.put(f"/api/chat/{reply['id']}", json={"text": "late"}, headers=HEADERS)
        ).status == 403
        assert (await client.delete(f"/api/chat/{reply['id']}", headers=HEADERS)).status == 403
        # Mira left long ago; kowal is on the page (any tab counts).
        assert (await (await client.get("/api/map-chat")).json())["online"] == ["kowal"]

        # Mute: admins only; a muted account reads but cannot write or react.
        assert (
            await client.put("/api/chat-mute/mira", json={"muted": True}, headers=HEADERS)
        ).status == 403
        await login(client, "boss")
        view = {**HEADERS, "X-Wabot-View-As": "trusted"}
        assert (
            await client.put("/api/chat-mute/kowal", json={"muted": True}, headers=view)
        ).status == 403
        data = await (
            await client.put("/api/chat-mute/kowal", json={"muted": True}, headers=HEADERS)
        ).json()
        assert data["messages"][-1]["author"] == "kowal"
        assert data["messages"][-1]["author_muted"] is True
        await login(client, "kowal")
        data = await (await client.get("/api/chat")).json()
        assert data["muted"] is True and len(data["messages"]) == 2
        for response in (
            await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS),
            await client.post(
                f"/api/chat/{first['id']}/react", json={"emoji": "👍"}, headers=HEADERS
            ),
            await client.post(
                "/api/chat/image", data=PNG, headers={**HEADERS, "Content-Type": "image/png"}
            ),
        ):
            assert response.status == 403
        seen = {
            room: (await (await client.get(f"/api/{room}", headers=HEADERS)).json())["version"]
            for room in ("chat", "map-chat")
        }
        await login(client, "boss")
        await client.put("/api/chat-mute/kowal", json={"muted": False}, headers=HEADERS)
        await login(client, "kowal")
        for room, version in seen.items():  # an open page is told at its next question (2.14.11)
            data = await (await client.get(f"/api/{room}?since={version}", headers=HEADERS)).json()
            assert not data.get("same") and data["muted"] is False
        assert (
            await client.post("/api/chat", json={"text": "back"}, headers=HEADERS)
        ).status == 200
    finally:
        await client.close()


async def test_own_message_can_be_removed_early(tmp_path):
    client = await chat_client(tmp_path)
    try:
        await login(client, "kowal")
        data = await (await client.post("/api/chat", json={"text": "oops"}, headers=HEADERS)).json()
        message = data["messages"][-1]
        assert message["can_delete"] is True
        left = await (await client.delete(f"/api/chat/{message['id']}", headers=HEADERS)).json()
        assert left["messages"] == []
    finally:
        await client.close()


async def test_tab_icon_is_the_red_triangle(tmp_path):
    client = await chat_client(tmp_path)
    try:
        icon = await client.get("/favicon.svg")  # no login needed
        assert icon.status == 200 and icon.headers["Content-Type"] == "image/svg+xml"
        assert b"#e0262e" in await icon.read()
    finally:
        await client.close()
