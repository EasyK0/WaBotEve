"""Avatars (2026-12-01): own picture, else Discord, else a default; uploads locked down."""

import json
import struct
import zlib
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import roles_of, set_user, store_at

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_bridge import PanelBridge
from wabot.panel_core import AUTO_AVATARS, auto_avatar_number, load_users, save_users
from wabot.panel_link import DISCORD_AVATARS_DIR, LINKS_FILE
from wabot.panel_routes_media import image_size

HEADERS = {"X-Wabot-Panel": "1"}
UPLOAD = {**HEADERS, "Content-Type": "application/octet-stream"}
PASSWORD = "long enough password"


def png(width=256, height=256, extra=b"") -> bytes:
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + b"\x80\x10\x10" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"tEXt", b"GPS\x0050.06,19.94")
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
        + extra
    )


async def start(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    auth = tmp_path / "auth.json"
    set_user(store_at(auth), "boss", PASSWORD, admin=True)
    for name in ("mod", "pilot", "other"):
        set_user(store_at(auth), name, PASSWORD, admin=False)
    users = load_users(store_at(auth))
    users["mod"]["roles"] = roles_of("editor")
    users["other"]["roles"] = roles_of("user")
    save_users(store_at(auth), users)
    (tmp_path / "panel").mkdir()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=auth,
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        link_folder=tmp_path / "panel",
        chat_path=tmp_path / "panel" / "chat.json",
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def test_upload_is_checked_cleaned_and_served_only_as_a_picture(tmp_path):
    client = await start(tmp_path)
    try:
        await login(client, "pilot")
        me = await (await client.get("/api/me")).json()
        assert me["avatar"] == f"/avatars/{auto_avatar_number('pilot')}.png"
        assert me["avatar_mode"] == "" and not me["discord_avatar"]

        refused = {
            "svg": b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "html": b"<!doctype html><script>fetch('/api/users')</script>",
            "gif": b"GIF89a" + b"\x00" * 40,
            "huge": png(2000, 2000),
            "tiny": png(4, 4),
            "broken": png()[:60],
        }
        for what, body in refused.items():
            response = await client.post("/api/me/avatar", data=body, headers=UPLOAD)
            assert response.status in (400, 413), what
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (600 * 1024)
        assert (await client.post("/api/me/avatar", data=big, headers=UPLOAD)).status == 413
        assert not (tmp_path / "panel" / "avatars").exists()

        # A picture with metadata and an HTML page glued on after its end.
        sneaky = png(extra=b"<html><script>alert(document.cookie)</script></html>")
        saved = await client.post("/api/me/avatar", data=sneaky, headers=UPLOAD)
        assert saved.status == 200
        info = await saved.json()
        assert info["avatar_mode"] == "upload" and info["avatar"].startswith("/api/avatars/u/")
        picture = await client.get(info["avatar"])
        body = await picture.read()
        assert picture.content_type == "image/png"
        assert b"<script" not in body and b"GPS" not in body and body.endswith(b"IEND\xaeB`\x82")
        assert picture.headers["X-Content-Type-Options"] == "nosniff"
        assert "sandbox" in picture.headers["Content-Security-Policy"]
        assert "script-src" not in picture.headers["Content-Security-Policy"]
        assert picture.headers["Content-Disposition"].startswith("inline")

        # Only the files it saved, by their random names; nothing else on disk.
        for bad in ("../auth.json", "..%2Fauth.json", "x.png", "a" * 32 + ".svg"):
            assert (await client.get("/api/avatars/u/" + bad)).status == 404
        assert (await client.get("/api/avatars/x/" + info["avatar"][-36:])).status == 404
        # A file that is not what its name says is never served.
        fake = tmp_path / "panel" / "avatars" / ("b" * 32 + ".png")
        fake.write_bytes(b"<html>not a picture</html>")
        assert (await client.get("/api/avatars/u/" + fake.name)).status == 404

        # The chat and the online list show it; a new picture replaces the old file.
        await client.post("/api/chat", json={"text": "o7"}, headers=HEADERS)
        chat = await (await client.get("/api/chat?live=1")).json()
        assert chat["messages"][-1]["avatar"] == info["avatar"]
        assert chat["online_avatars"] == {"pilot": info["avatar"]}
        again = await (
            await client.post("/api/me/avatar", data=png(128, 128), headers=UPLOAD)
        ).json()
        files = {p.name for p in (tmp_path / "panel" / "avatars").iterdir()}
        assert files == {again["avatar"].rsplit("/", 1)[1], fake.name}

        # Logged out: no pictures.
        client.session.cookie_jar.clear()
        assert (await client.get(again["avatar"])).status == 401
    finally:
        await client.close()


async def test_discord_avatar_default_choice_and_limits(tmp_path):
    client = await start(tmp_path)
    try:
        folder = tmp_path / "panel"
        (folder / DISCORD_AVATARS_DIR).mkdir()
        name = "c" * 32 + ".png"
        (folder / DISCORD_AVATARS_DIR / name).write_bytes(png(128, 128))
        links = {"pilot": {"discord_id": "42", "name": "Pilot", "avatar": name}}
        (folder / LINKS_FILE).write_text(json.dumps(links))
        await login(client, "pilot")
        me = await (await client.get("/api/me")).json()
        assert me["avatar"] == "/api/avatars/d/" + name and me["discord_avatar"]
        assert (await client.get(me["avatar"])).status == 200

        auto = await client.put("/api/me/avatar", json={"use": "auto"}, headers=HEADERS)
        assert (await auto.json())["avatar"].startswith("/avatars/")
        back = await client.put("/api/me/avatar", json={"use": "discord"}, headers=HEADERS)
        assert (await back.json())["avatar"] == "/api/avatars/d/" + name
        bad = await client.put("/api/me/avatar", json={"use": "../x"}, headers=HEADERS)
        assert bad.status == 400

        for _ in range(8):  # 10 changes an hour
            await client.put("/api/me/avatar", json={"use": "auto"}, headers=HEADERS)
        slow = await client.post("/api/me/avatar", data=png(), headers=UPLOAD)
        assert slow.status == 429

        # Previewing another role changes nothing.
        await login(client, "boss")
        view = {**HEADERS, "X-Wabot-View-As": "-"}
        preview = await client.put("/api/me/avatar", json={"use": "auto"}, headers=view)
        assert preview.status == 403

        # Default pictures: public, fixed, 0-11 only.
        assert (await client.get("/avatars/0.png")).content_type == "image/png"
        assert (await client.get(f"/avatars/{AUTO_AVATARS}.png")).status == 404
        assert (await client.get("/avatars/..%2Fauth.png")).status == 404
    finally:
        await client.close()


async def test_moderators_reset_avatars_but_not_of_admins(tmp_path):
    client = await start(tmp_path)
    try:
        for name in ("other", "boss"):
            await login(client, name)
            assert (await client.post("/api/me/avatar", data=png(), headers=UPLOAD)).status == 200
        await login(client, "pilot")
        assert (await client.delete("/api/users/other/avatar", headers=HEADERS)).status == 403
        await login(client, "mod")
        users = (await (await client.get("/api/users")).json())["users"]
        assert {u["username"]: u["own_avatar"] for u in users}["other"] is True
        gone = await client.delete("/api/users/other/avatar", headers=HEADERS)
        assert gone.status == 200
        row = next(u for u in (await gone.json())["users"] if u["username"] == "other")
        assert row["avatar"].startswith("/avatars/") and not row["own_avatar"]
        refused = await client.delete("/api/users/boss/avatar", headers=HEADERS)
        assert refused.status == 403
        assert len(list((tmp_path / "panel" / "avatars").iterdir())) == 1  # boss's stays

        # Rename keeps the picture and the default; removing the account removes it.
        await login(client, "boss")
        await client.post("/api/me/avatar", data=png(), headers=UPLOAD)
        await login(client, "other")
        mine = await (await client.post("/api/me/avatar", data=png(), headers=UPLOAD)).json()
        await login(client, "boss")
        renamed = await client.put(
            "/api/users/other/name", json={"username": "other2"}, headers=HEADERS
        )
        row = next(u for u in (await renamed.json())["users"] if u["username"] == "other2")
        assert row["avatar"] == mine["avatar"]
        await client.delete("/api/users/other2", headers=HEADERS)
        assert (await client.get(mine["avatar"])).status == 404
    finally:
        await client.close()


def test_picture_sizes_come_from_the_file_itself():
    assert image_size(png(300, 200), "png") == (300, 200)
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08\x00\x64\x00\xc8\x03" + b"\x00" * 20
    assert image_size(jpeg, "jpg") == (200, 100)
    vp8x = b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00" + (
        (99).to_bytes(3, "little") + (49).to_bytes(3, "little")
    )
    assert image_size(vp8x, "webp") == (100, 50)
    assert image_size(b"\x89PNG\r\n\x1a\n", "png") is None
    assert auto_avatar_number("Pilot") == auto_avatar_number("pilot")


async def test_the_bot_saves_discord_avatars_once_a_day(tmp_path):
    picture = png(128, 128)

    class Asset:
        def replace(self, **_):
            return self

        async def read(self):
            return picture

    users = {42: SimpleNamespace(avatar=Asset()), 43: SimpleNamespace(avatar=None)}
    client = SimpleNamespace(get_user=users.get, fetch_user=None)
    clock = [100_000.0]
    bridge = PanelBridge(client, None, tmp_path, clock=lambda: clock[0])
    links = {
        "pilot": {"discord_id": "42", "name": "P"},
        "plain": {"discord_id": "43", "name": "Q"},
    }
    (tmp_path / LINKS_FILE).write_text(json.dumps(links))
    (tmp_path / DISCORD_AVATARS_DIR).mkdir()
    (tmp_path / DISCORD_AVATARS_DIR / "old.png").write_bytes(b"x")
    await bridge.refresh_avatars()
    saved = json.loads((tmp_path / LINKS_FILE).read_text())
    name = saved["pilot"]["avatar"]
    assert (tmp_path / DISCORD_AVATARS_DIR / name).read_bytes() == picture
    assert saved["plain"]["avatar"] is None and saved["plain"]["avatar_at"] == 100_000
    assert [p.name for p in (tmp_path / DISCORD_AVATARS_DIR).iterdir()] == [name]

    clock[0] += 3600  # not again within the day
    await bridge.refresh_avatars()
    assert json.loads((tmp_path / LINKS_FILE).read_text())["pilot"]["avatar"] == name
    clock[0] += 24 * 3600
    await bridge.refresh_avatars()
    newer = json.loads((tmp_path / LINKS_FILE).read_text())["pilot"]["avatar"]
    assert newer != name and [p.name for p in (tmp_path / DISCORD_AVATARS_DIR).iterdir()] == [newer]
