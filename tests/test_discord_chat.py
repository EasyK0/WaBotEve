"""The Live chat shared with Discord channels (1.17.0)."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import set_user, store_at
from test_panel_chat import GPS, PNG
from test_panel_link import GUILD, HEADERS, login

from wabot import panel_chat, panel_link, panel_routes_media
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, save_users
from wabot.servers import SiteBoardSettings

CHAT = "444444444444444444"
OTHER = 555555555555555555
MAP = 666666666666666666


def test_chat_channel_cannot_be_the_board_channel():
    roles = {"kino_role_id": "1", "niarja_role_id": "2", "archee_role_id": "3"}
    with pytest.raises(ValueError):
        SiteBoardSettings(channel_id="222", chat_channel_id="222", **roles)
    board = SiteBoardSettings(channel_id="222", chat_channel_id=CHAT, **roles)
    assert SiteBoardSettings.from_json(board.to_json()) == board


async def chat_client(tmp_path, chat_channel=CHAT, map_channel=None):
    board = {
        "channel_id": "222222222222222222",
        "roles": {"kino": "441", "niarja": "442", "archee": "443"},
        "chat_channel_id": chat_channel,
        "map_chat_channel_id": map_channel,
    }
    config = {
        "guild_ids": [GUILD],
        "servers": [
            {
                "id": GUILD,
                "features": {"timers": True, "market": False, "pvp": False},
                "market": {"channel_id": None},
                "site_board": board,
            }
        ],
    }
    (tmp_path / "config.json").write_bytes(json_bytes(config))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    for name in ("kowal", "mira"):
        set_user(store_at(tmp_path / "auth.json"), name, "long enough password", admin=False)
    folder = tmp_path / "panel"
    folder.mkdir()
    panel_link.write_json(
        folder / panel_link.LINKS_FILE,
        {"mira": {"discord_id": "77"}, "kowal": {"discord_id": "88"}},
    )
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        link_folder=folder,
        chat_path=folder / "chat.json",
        map_chat_path=folder / "map-chat.json",
        show_status=lambda service: None,
        clock=lambda: 1200.0,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client, panel, folder


def out_events(folder):
    return [e for _, e in panel_chat.waiting_events(folder / panel_chat.OUT_DIR, lambda: 1200.0)]


async def test_a_hand_typed_discord_mention_from_the_web_pings_nobody(tmp_path):
    client, panel, folder = await chat_client(tmp_path)
    try:
        await login(client, "kowal")
        typed = "hi @mira and <@123> <@!456> <@&789>"
        sent = await client.post("/api/chat", json={"text": typed}, headers=HEADERS)
        assert (await sent.json())["messages"][-1]["text"] == typed  # the web shows it as typed
        (event,) = out_events(folder)
        assert event["text"] == "hi <@77> and <\u200b@123> <\u200b@!456> <\u200b@&789>"
        assert panel_chat.USER_MENTION.findall(event["text"]) == ["77"]
    finally:
        await client.close()


async def test_web_messages_go_out_and_discord_messages_come_in(tmp_path):
    client, panel, folder = await chat_client(tmp_path)
    try:
        await login(client, "kowal")
        sent = await client.post("/api/chat", json={"text": "hi @mira"}, headers=HEADERS)
        first = (await sent.json())["messages"][-1]
        (event,) = out_events(folder)
        assert event["op"] == "send" and event["user"] == "kowal"
        assert event["text"] == "hi <@77>" and event["origin"] is None

        # Mira (linked) answers on Discord, a stranger writes too.
        inbox = folder / panel_chat.IN_DIR
        reply = {"op": "send", "channel": CHAT, "message": "900", "reply_to": first["id"]}
        panel_chat.write_event(
            inbox, {**reply, "discord_id": "77", "name": "Mira D", "text": "ok <@88>"}
        )
        panel_chat.write_event(
            inbox,
            {"op": "send", "channel": CHAT, "message": "901", "discord_id": "5", "name": "Rook"},
            image=PNG,
        )
        panel.take_discord()
        live = panel.chat("live")["messages"]
        assert live[-2]["user"] == "mira" and live[-2]["text"] == "ok @kowal"
        assert live[-2]["mentions"] == ["kowal"] and live[-2]["reply_to"] == first["id"]
        assert live[-1]["user"] == "discord:5" and live[-1]["discord"] is True
        assert live[-1]["name"] == "Rook" and live[-1]["image"].endswith(".png")
        assert GPS not in (folder / "chat-images" / live[-1]["image"]).read_bytes()
        assert not list(inbox.iterdir())
        view = await (await client.get("/api/chat")).json()
        assert view["messages"][-1]["discord"] and view["messages"][-2]["mentions_me"]
        # Both go back out with their origin, for the other chat channels.
        events = out_events(folder)
        assert [e["origin"]["message"] for e in events[1:]] == ["900", "901"]
        assert events[1]["reply"]["name"] == "kowal"

        # Edits and removals on Discord follow.
        panel_chat.write_event(inbox, {"op": "edit", "id": live[-1]["id"], "text": "new"})
        panel_chat.write_event(inbox, {"op": "delete", "id": live[-2]["id"]})
        panel_chat.write_event(inbox, {"op": "delete", "id": first["id"]})  # a web message
        panel.take_discord()
        live = panel.chat("live")["messages"]
        assert [m["text"] for m in live] == ["hi @mira", "new"]
        assert [e["op"] for e in out_events(folder)[3:]] == ["edit", "delete"]

        # Removing on the web goes out too.
        await client.delete(f"/api/chat/{first['id']}", headers=HEADERS)
        assert out_events(folder)[-1] == {"op": "delete", "room": "live", "id": first["id"]}
    finally:
        await client.close()


async def test_nothing_goes_out_without_a_chat_channel(tmp_path):
    client, panel, folder = await chat_client(tmp_path, chat_channel=None)
    try:
        await login(client, "kowal")
        await client.post("/api/chat", json={"text": "hi"}, headers=HEADERS)
        assert out_events(folder) == []
    finally:
        await client.close()


async def test_map_chat_pings_go_out_as_a_card_and_discord_comes_in(tmp_path):
    client, panel, folder = await chat_client(tmp_path, map_channel=str(MAP))
    try:
        await login(client, "kowal")
        ping = {"kind": "gatecamp", "system": "Kino", "gate": "Otela", "count": 5}
        sent = await client.post("/api/map-chat", json={"text": "", "ping": ping}, headers=HEADERS)
        assert sent.status == 200, await sent.text()
        (event,) = out_events(folder)
        assert event["room"] == "map"
        assert event["text"] == "" and event["card"]["ping"] == ping
        # Clearing the pings in a system removes them on Discord too.
        await client.post(
            "/api/map-chat/clear", json={"system": "Kino", "gate": "Otela"}, headers=HEADERS
        )
        assert out_events(folder)[-1]["op"] == "delete"

        panel_chat.write_event(
            folder / panel_chat.IN_DIR,
            {
                "op": "send",
                "room": "map",
                "channel": str(MAP),
                "message": "9",
                "discord_id": "77",
                "name": "Mira",
                "text": "camp gone",
            },
        )
        panel.take_discord()
        assert panel.chat("map")["messages"][-1]["text"] == "camp gone"
        assert panel.chat("live")["messages"] == []
    finally:
        await client.close()


@pytest.mark.parametrize("kind", ["fight", "help"])
async def test_fight_and_help_ask_for_everyone_and_typed_everyone_does_not(tmp_path, kind):
    client, _, folder = await chat_client(tmp_path, map_channel=str(MAP))
    try:
        await login(client, "kowal")
        ping = {"kind": kind, "system": "Kino"}
        sent = await client.post("/api/map-chat", json={"text": "", "ping": ping}, headers=HEADERS)
        assert sent.status == 200, await sent.text()
        sent = await client.post("/api/map-chat", json={"text": "@everyone hi"}, headers=HEADERS)
        assert sent.status == 200, await sent.text()
        alarm, typed = out_events(folder)
        assert alarm["text"] == "@everyone" and alarm["everyone"] is True
        assert alarm["card"]["ping"] == ping
        assert "everyone" not in typed
    finally:
        await client.close()


async def test_bot_sends_map_events_to_the_map_channel_only(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    panel_chat.write_event(
        tmp_path / panel_chat.OUT_DIR,
        {"op": "send", "room": "map", "id": 3, "user": "x", "name": "X", "text": "hi"},
    )
    await chat.send_out()
    assert hook.send.await_count == 1
    assert chat.map == {"map:3": {str(MAP): 1001}}
    assert chat.panel_id(MAP, 1001) == 3


# The bot's side ---------------------------------------------------------------


def make_chat(folder, clock=1200.0):
    hook = Mock()
    hook.name = panel_chat.WEBHOOK_NAME
    hook.user = SimpleNamespace(id=1)
    hook.send = AsyncMock(side_effect=[SimpleNamespace(id=1001 + i) for i in range(4)])
    hook.edit_message = AsyncMock()
    hook.delete_message = AsyncMock()
    channel = Mock()
    channel.webhooks = AsyncMock(return_value=[hook])
    channel.get_partial_message.return_value.delete = AsyncMock()
    client = Mock()
    client.user = SimpleNamespace(id=1)
    client.get_channel.return_value = channel
    client.fetch_user = AsyncMock(side_effect=discord.NotFound(Mock(status=404), "x"))
    client.get_user.side_effect = lambda i: (
        SimpleNamespace(display_avatar=SimpleNamespace(url="https://cdn/77.png"))
        if i == 77
        else None
    )
    rooms = {int(CHAT): "live", OTHER: "live", MAP: "map"}
    chat = panel_chat.DiscordChat(client, folder, rooms, clock=lambda: clock)
    return chat, hook, channel


async def test_bot_posts_web_messages_with_names_and_follows_edits(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    panel_link.write_json(tmp_path / panel_link.LINKS_FILE, {"mira": {"discord_id": "77"}})
    out = tmp_path / panel_chat.OUT_DIR
    (tmp_path / "chat-images").mkdir()
    (tmp_path / "chat-images" / "a.png").write_bytes(PNG)
    panel_chat.write_event(
        out, {"op": "send", "id": 3, "user": "mira", "name": "Mira", "text": "hi <@88>"}
    )
    panel_chat.write_event(
        out,
        {
            "op": "send",
            "id": 4,
            "user": "ivan",
            "name": "Ivan Discord",
            "text": "",
            "image": "a.png",
            "reply": {"name": "Mira", "text": "hi"},
        },
    )
    await chat.send_out()
    first, _, second, _ = hook.send.await_args_list
    assert first.args == ("hi <@88>",) and first.kwargs["username"] == "Mira"
    assert first.kwargs["avatar_url"] == "https://cdn/77.png"
    assert [u.id for u in first.kwargs["allowed_mentions"].users] == [88]
    assert first.kwargs["allowed_mentions"].everyone is False
    assert second.kwargs["username"] == "Ivan" and second.kwargs["avatar_url"] is None
    assert second.args == ("> **Mira**: hi\n",) and isinstance(second.kwargs["file"], discord.File)
    saved = json.loads((tmp_path / panel_chat.MAP_FILE).read_text())
    assert saved["3"] == {CHAT: 1001, str(OTHER): 1002}

    panel_chat.write_event(out, {"op": "edit", "id": 3, "user": "mira", "text": "edited"})
    panel_chat.write_event(out, {"op": "delete", "id": 3})
    await chat.send_out()
    assert hook.edit_message.await_count == 2 and hook.delete_message.await_count == 2
    assert not list(out.glob("*.json"))


async def test_bot_copies_discord_messages_only_to_other_channels(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    hook.send = AsyncMock(return_value=SimpleNamespace(id=2001))
    origin = {"channel": CHAT, "message": "900"}
    panel_chat.write_event(
        tmp_path / panel_chat.OUT_DIR,
        {
            "op": "send",
            "id": 5,
            "user": "discord:5",
            "name": "Rook",
            "text": "yo",
            "origin": origin,
        },
    )
    await chat.send_out()
    assert hook.send.await_count == 1  # only the other channel
    assert chat.map["5"] == {"origin": CHAT, CHAT: 900, str(OTHER): 2001}
    assert chat.panel_id(int(CHAT), 900) == 5 and chat.panel_id(OTHER, 2001) == 5

    # Removed on the web: the bot removes the original as well.
    panel_chat.write_event(tmp_path / panel_chat.OUT_DIR, {"op": "delete", "id": 5})
    await chat.send_out()
    channel.get_partial_message.assert_called_with(900)
    assert hook.delete_message.await_args.args == (2001,)


def discord_message(**changes):
    avatar = Mock()
    avatar.replace.return_value.read = AsyncMock(return_value=PNG)
    author = SimpleNamespace(id=5, bot=False, display_name="Rook", display_avatar=avatar)
    message = SimpleNamespace(
        id=950,
        channel=SimpleNamespace(id=int(CHAT)),
        guild=object(),
        webhook_id=None,
        author=author,
        content="hey <@77> <:pog:123> <#9>",
        mentions=[SimpleNamespace(id=77, display_name="Mira")],
        role_mentions=[],
        channel_mentions=[SimpleNamespace(id=9, name="general")],
        attachments=[],
        reference=SimpleNamespace(message_id=1001),
    )
    for key, value in changes.items():
        setattr(message, key, value)
    return message


async def test_bot_reads_people_in_chat_channels_only(tmp_path):
    chat, _, _ = make_chat(tmp_path)
    chat.map = {"3": {CHAT: 1001}}
    await chat.on_message(discord_message(webhook_id=1))  # its own posts
    await chat.on_message(discord_message(author=SimpleNamespace(id=6, bot=True)))
    await chat.on_message(discord_message(channel=SimpleNamespace(id=1)))
    await chat.on_message(discord_message())
    (path,) = (tmp_path / panel_chat.IN_DIR).glob("*.json")
    event = json.loads(path.read_text())
    assert event["text"] == "hey <@77> :pog: #general"
    assert event["names"] == {"77": "Mira"} and event["reply_to"] == 3
    assert event["discord_id"] == "5" and event["message"] == "950"
    assert (tmp_path / panel_link.CHAT_AVATARS_DIR / "5.png").read_bytes() == PNG

    chat.map["7"] = {"origin": CHAT, CHAT: 950}
    edit = SimpleNamespace(
        channel_id=int(CHAT), message_id=950, data={"content": "fixed", "author": {"id": "5"}}
    )
    chat.on_edit(edit)
    chat.on_delete(int(CHAT), 1001)  # the bot's own copy: not a removal by the writer
    chat.on_delete(int(CHAT), 950)
    events = [json.loads(p.read_text()) for p in sorted((tmp_path / panel_chat.IN_DIR).glob("*"))]
    assert events[1:] == [
        {"op": "edit", "room": "live", "id": 7, "text": "fixed", "names": {}},
        {"op": "delete", "room": "live", "id": 7},
    ]


async def test_a_deleted_webhook_is_made_again(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    gone = discord.NotFound(Mock(status=404), "Unknown Webhook")
    hook.send = AsyncMock(side_effect=[gone, SimpleNamespace(id=1001)])
    chat.rooms = {int(CHAT): "live"}
    panel_chat.write_event(
        tmp_path / panel_chat.OUT_DIR,
        {"op": "send", "id": 3, "user": "x", "name": "X", "text": "hi"},
    )
    await chat.send_out()
    assert hook.send.await_count == 2 and channel.webhooks.await_count == 2
    assert chat.map["3"] == {CHAT: 1001}


def test_a_photo_waits_for_its_message(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "000000001200000-00000001.img").write_bytes(PNG)
    panel_chat.waiting_events(folder, lambda: 1200.5)
    assert (folder / "000000001200000-00000001.img").exists()
    panel_chat.waiting_events(folder, lambda: 1200 + panel_chat.ORPHAN_SECONDS + 1)
    assert not (folder / "000000001200000-00000001.img").exists()


def test_webhook_names_follow_discord_rules():
    assert panel_chat.webhook_name("Discord King") == "King"
    assert panel_chat.webhook_name("clyde") == "pilot"
    assert len(panel_chat.webhook_name("x" * 200)) == 80


def test_masked_links_show_their_address():
    assert panel_chat.plain_links("see [here](https://evil.example/x) now") == (
        "see here https://evil.example/x now"
    )
    assert panel_chat.plain_links("[a] (b) and [c]") == "[a] (b) and [c]"


def test_a_chat_channel_works_on_a_server_without_a_board(tmp_path, monkeypatch):
    from wabot.config import Settings

    roles = {"kino": "441", "niarja": "442", "archee": "443"}
    server = {"features": {"timers": True, "market": False, "pvp": False}}
    config = {
        "guild_ids": [GUILD, "999999999999999999"],
        "servers": [
            {
                **server,
                "id": GUILD,
                "site_board": {"channel_id": "222", "roles": roles, "chat_channel_id": CHAT},
            },
            {**server, "id": "999999999999999999", "site_board": {"map_chat_channel_id": str(MAP)}},
        ],
    }
    (tmp_path / "config.json").write_bytes(json_bytes(config))
    monkeypatch.setenv("CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bot.sqlite3"))
    settings = Settings.from_env(require_token=False)
    assert settings.chat_channels() == {int(CHAT): "live", MAP: "map"}


async def test_avatars_go_both_ways(tmp_path):
    client, panel, folder = await chat_client(tmp_path)
    try:
        # Not public: Discord could not load a picture from here.
        await login(client, "kowal")
        await client.post("/api/chat", json={"text": "a"}, headers=HEADERS)
        assert out_events(folder)[-1]["avatar_url"] is None

        panel.public_base = "https://panel.example"
        (folder / "avatars").mkdir()
        name = "ab" * 16 + ".png"
        (folder / "avatars" / name).write_bytes(PNG)
        users = load_users(store_at(tmp_path / "auth.json"))
        users["kowal"].update(avatar="upload", avatar_file=name)
        save_users(store_at(tmp_path / "auth.json"), users)
        await client.post("/api/chat", json={"text": "b"}, headers=HEADERS)
        assert out_events(folder)[-1]["avatar_url"] == f"https://panel.example/pub/avatars/{name}"
        await login(client, "mira")  # mira chose nothing and is linked: her Discord avatar
        await client.post("/api/chat", json={"text": "c"}, headers=HEADERS)
        assert out_events(folder)[-1]["avatar_url"] is None

        client.session.cookie_jar.clear()  # Discord loads it without logging in
        picture = await client.get(f"/pub/avatars/{name}")
        assert picture.status == 200 and await picture.read() == PNG
        assert (await client.get("/pub/avatars/" + "cd" * 16 + ".png")).status == 404
        assert (await client.get(f"/api/avatars/u/{name}")).status == 401

        # A Discord writer without a panel account gets their Discord picture on the panel.
        (folder / panel_link.CHAT_AVATARS_DIR).mkdir()
        (folder / panel_link.CHAT_AVATARS_DIR / "5.png").write_bytes(PNG)
        url = panel.avatar_urls(["discord:5"])["discord:5"]
        assert url.startswith("/api/avatars/c/5.png?v=")
        await login(client, "kowal")
        assert (await client.get(url)).status == 200
    finally:
        await client.close()


async def test_bot_uses_the_panel_picture_when_given(tmp_path):
    chat, hook, _ = make_chat(tmp_path)
    panel_chat.write_event(
        tmp_path / panel_chat.OUT_DIR,
        {
            "op": "send",
            "id": 3,
            "user": "mira",
            "name": "Mira",
            "text": "hi",
            "avatar_url": "https://panel.example/pub/avatars/x.png",
        },
    )
    await chat.send_out()
    assert hook.send.await_args.kwargs["avatar_url"] == "https://panel.example/pub/avatars/x.png"


async def test_bot_asks_discord_for_a_linked_avatar_it_has_not_seen(tmp_path):
    chat, hook, _ = make_chat(tmp_path)
    chat.client.get_user.side_effect = lambda i: None  # not in the bot's cache
    chat.client.fetch_user = AsyncMock(
        return_value=SimpleNamespace(display_avatar=SimpleNamespace(url="https://cdn/99.png"))
    )
    panel_link.write_json(tmp_path / panel_link.LINKS_FILE, {"wheezy": {"discord_id": "99"}})
    for panel_id in (3, 4):
        panel_chat.write_event(
            tmp_path / panel_chat.OUT_DIR,
            {"op": "send", "id": panel_id, "user": "wheezy", "name": "Wheezy", "text": "hi"},
        )
    await chat.send_out()
    sent = hook.send.await_args_list
    assert [c.kwargs["avatar_url"] for c in sent] == ["https://cdn/99.png"] * 4
    assert sent[0].kwargs["username"] == "Wheezy"
    assert chat.client.fetch_user.await_count == 1  # once a day, not per message


# A 1x1 GIF with a loop count, a comment and bytes hidden after its end mark.
GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff"
    b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    b"!\xfe\x06secret\x00"
    b"!\xf9\x04\x00\x05\x00\x00\x00"
    b",\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00"
    b";hidden"
)


def test_gif_links_are_only_fetched_from_known_sites():
    address = panel_chat.gif_address
    assert address("https://tenor.com/view/cat-jump-12345") == (
        "https://tenor.com/view/cat-jump-12345.gif"
    )
    assert address("https://giphy.com/gifs/cat-jump-AbC123") == (
        "https://media.giphy.com/media/AbC123/giphy-downsized.gif"
    )
    assert address("https://cdn.discordapp.com/attachments/1/2/a.GIF") is not None
    assert address("https://media.tenor.com/abc/cat.gif") is not None
    assert address("https://static2.klipy.com/ii/ab/cd/x.gif") is not None
    assert address("https://klipy.com/gifs/cat-kiss-93") is None  # read from Discord's preview
    for other in (
        "http://tenor.com/view/cat-1",
        "https://example.com/a.gif",
        "https://tenor.com.evil.example/a.gif",
        "https://127.0.0.1/a.gif",
        "https://tenor.com:8443/view/cat-1",
        "https://cdn.discordapp.com/attachments/1/2/a.png",
    ):
        assert address(other) is None


async def test_a_gif_from_discord_stays_a_gif_on_the_panel(tmp_path, monkeypatch):
    # The bot: a GIF file, and a GIF sent as a link, both travel as the picture.
    chat, _, _ = make_chat(tmp_path)
    file = SimpleNamespace(
        content_type="image/gif", size=len(GIF), read=AsyncMock(return_value=GIF), url="u"
    )
    await chat.on_message(discord_message(content="", attachments=[file], reference=None))
    monkeypatch.setattr(panel_chat, "fetch_gif", AsyncMock(return_value=GIF))
    link = "https://tenor.com/view/cat-jump-12345"
    await chat.on_message(discord_message(id=951, content=f"lol {link}", reference=None))
    monkeypatch.setattr(panel_chat, "fetch_gif", AsyncMock(return_value=None))  # too big, gone
    monkeypatch.setattr(panel_chat.asyncio, "sleep", AsyncMock())

    def previewed(*embeds):  # the message as Discord has it a moment later
        fetch = AsyncMock(return_value=SimpleNamespace(embeds=list(embeds)))
        return SimpleNamespace(id=int(CHAT), fetch_message=fetch)

    await chat.on_message(
        discord_message(id=952, content=link, reference=None, channel=previewed())
    )
    # Klipy (Discord's GIF search since 2026): the file is named by Discord's preview. Only its
    # address travels, so a big one is no problem.
    klipy = "https://klipy.com/gifs/cat-kiss-93"
    file = "https://static2.klipy.com/ii/925f/d5/bf/3wVb6J2Z.gif"
    fetched = AsyncMock(return_value=None)
    monkeypatch.setattr(panel_chat, "fetch_gif", fetched)
    embed = SimpleNamespace(
        url=klipy,
        type="gifv",
        thumbnail=SimpleNamespace(url=file),
        image=SimpleNamespace(url=None),
        video=SimpleNamespace(url="https://static2.klipy.com/ii/925f/d5/bf/VLSB6mhy.mp4"),
    )
    await chat.on_message(
        discord_message(id=953, content=klipy, reference=None, channel=previewed(embed))
    )
    await chat.on_message(discord_message(id=954, content=f"look {file}", reference=None))
    assert not fetched.called
    inbox = tmp_path / panel_chat.IN_DIR
    events = [json.loads(p.read_text()) for p in sorted(inbox.glob("*.json"))]
    assert [e.get("text") for e in events] == ["", "lol", link, "", "look"]
    assert [bool(e.get("image_file")) for e in events] == [True, True, False, False, False]
    assert [e["gif"] for e in events[2:]] == ["", file, file]
    assert (inbox / events[0]["image_file"]).read_bytes() == GIF

    # The panel: checked by its first bytes, cleaned, kept and served as image/gif.
    (tmp_path / "panel").mkdir()
    client, panel, folder = await chat_client(tmp_path / "panel")
    try:
        await login(client, "kowal")
        event = {"op": "send", "channel": CHAT, "message": "960", "discord_id": "5", "name": "R"}
        panel_chat.write_event(folder / panel_chat.IN_DIR, event, image=GIF)
        panel_chat.write_event(
            folder / panel_chat.IN_DIR, {**event, "message": "961"}, image=GIF[:40]
        )
        panel.take_discord()
        (message,) = panel.chat("live")["messages"]  # the cut-off file is not shown
        kept = (folder / "chat-images" / message["image"]).read_bytes()
        assert message["image"].endswith(".gif") and kept.startswith(b"GIF89a")
        assert b"NETSCAPE2.0" in kept and b"secret" not in kept and kept.endswith(b";")
        view = await (await client.get("/api/chat")).json()
        answer = await client.get(view["messages"][-1]["image"])
        assert answer.status == 200 and answer.content_type == "image/gif"
        assert await answer.read() == kept
    finally:
        await client.close()


async def test_reactions_go_both_ways(tmp_path):
    client, panel, folder = await chat_client(tmp_path)
    try:
        await login(client, "kowal")
        sent = await client.post("/api/chat", json={"text": "hero"}, headers=HEADERS)
        first = (await sent.json())["messages"][-1]["id"]
        react = f"/api/chat/{first}/react"

        # From the web: the bot is told to set, then to take back, its own reaction.
        assert (await client.post(react, json={"emoji": "o7"}, headers=HEADERS)).status == 200
        assert (await client.post(react, json={"emoji": "o7"}, headers=HEADERS)).status == 200
        events = [e for e in out_events(folder) if e["op"] == "react"]
        assert [(e["id"], e["emoji"], e["on"]) for e in events] == [
            (first, "o7", True),
            (first, "o7", False),
        ]

        # From Discord: Mira (linked), a stranger, and an emoji the panel does not offer.
        inbox = folder / panel_chat.IN_DIR
        base = {"op": "react", "room": "live", "id": first, "on": True}
        thumb = {**base, "emoji": "👍"}
        panel_chat.write_event(inbox, {**thumb, "discord_id": "77", "name": "Mira D"})
        panel_chat.write_event(inbox, {**thumb, "discord_id": "5", "name": "Rook"})
        panel_chat.write_event(inbox, {**base, "emoji": "🎉", "discord_id": "5", "name": "Rook"})
        panel_chat.write_event(inbox, {**base, "emoji": "<b>", "discord_id": "5"})
        panel.take_discord()
        seen = (await (await client.get("/api/chat")).json())["messages"][-1]["reactions"]
        assert [(r["emoji"], r["count"], r["names"]) for r in seen] == [
            ("👍", 2, ["mira", "Rook"]),
            ("🎉", 1, ["Rook"]),
        ]
        # Joining the Discord emoji on the web works; a Discord reaction alone tells the bot nothing.
        assert (await client.post(react, json={"emoji": "🎉"}, headers=HEADERS)).status == 200
        assert (await client.post(react, json={"emoji": "🍕"}, headers=HEADERS)).status == 400

        panel_chat.write_event(inbox, {**thumb, "on": False, "discord_id": "5"})
        panel.take_discord()
        seen = (await (await client.get("/api/chat")).json())["messages"][-1]["reactions"]
        assert [(r["emoji"], r["count"]) for r in seen] == [("👍", 1), ("🎉", 2)]
    finally:
        await client.close()


async def test_bot_passes_reactions(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    chat.map = {"3": {CHAT: 900, "origin": CHAT, str(OTHER): 1001}}
    message = channel.get_partial_message.return_value
    message.add_reaction = AsyncMock()
    message.remove_reaction = AsyncMock()
    out = tmp_path / panel_chat.OUT_DIR
    panel_chat.write_event(out, {"op": "react", "id": 3, "emoji": "o7", "on": True})
    await chat.send_out()
    assert message.add_reaction.await_count == 2  # the original and its copy
    message.add_reaction.assert_awaited_with(panel_chat.SALUTE)
    panel_chat.write_event(out, {"op": "react", "id": 3, "emoji": "👍", "on": False})
    await chat.send_out()
    message.remove_reaction.assert_awaited_with("👍", chat.client.user)

    def reaction(user_id, name, emoji_id=None):
        return SimpleNamespace(
            channel_id=int(CHAT),
            message_id=900,
            user_id=user_id,
            emoji=SimpleNamespace(id=emoji_id, name=name),
            member=SimpleNamespace(bot=False, display_name="Rook"),
        )

    chat.on_reaction(reaction(1, "👍"), True)  # the bot's own
    chat.on_reaction(reaction(5, "pepe", emoji_id=123), True)  # a server emoji
    chat.on_reaction(reaction(5, panel_chat.SALUTE), True)
    (event,) = [
        e for _, e in panel_chat.waiting_events(tmp_path / panel_chat.IN_DIR, lambda: 1200.0)
    ]
    assert event == {
        "op": "react",
        "room": "live",
        "id": 3,
        "emoji": "o7",
        "on": True,
        "discord_id": "5",
        "name": "Rook",
    }


async def test_the_gif_picker_searches_sends_and_keeps_favourites(tmp_path, monkeypatch):

    base = "https://static2.klipy.com/ii/abc/57/3e/"
    row = {
        "title": "Yes cat",
        "file": {
            "sm": {"webp": {"url": base + "small.webp", "width": 200, "height": 150}},
            "md": {"gif": {"url": base + "full.gif", "width": 498, "height": 373}},
        },
    }
    advert = {"type": "ad", "file": {"md": {"gif": {"url": "https://evil.example/x.gif"}}}}
    answer = {"result": True, "data": {"data": [row, advert, "junk"], "has_next": True}}
    asked = AsyncMock(return_value=answer)
    monkeypatch.setattr(panel_routes_media, "klipy_search", asked)
    fetched = AsyncMock(return_value=GIF)
    monkeypatch.setattr(panel_chat, "fetch_gif", fetched)
    client, panel, folder = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"
    try:
        await login(client, "kowal")
        off = await (await client.get("/api/chat/gifs")).json()
        assert off == {"on": False, "items": [], "more": False} and not asked.called
        refused = await client.put("/api/admin-gifs", json={"key": "k" * 20}, headers=HEADERS)
        assert refused.status == 403  # only an admin sets the key

        await login(client, "boss")
        assert (
            await client.put("/api/admin-gifs", json={"key": "bad key"}, headers=HEADERS)
        ).status == 400
        saved = await client.put("/api/admin-gifs", json={"key": "k" * 20}, headers=HEADERS)
        assert await saved.json() == {"set": True}
        assert "kkkk" not in await (await client.get("/api/admin-gifs")).text()

        await login(client, "kowal")
        found = await (await client.get("/api/chat/gifs", params={"q": "Cat"})).json()
        item = {"gif": base + "full.gif", "preview": base + "small.webp", "w": 200, "h": 150}
        assert found == {"on": True, "items": [{**item, "title": "Yes cat"}], "more": True}
        await client.get("/api/chat/gifs", params={"q": "cat"})  # the same words: no second call
        assert asked.await_count == 1 and asked.await_args.args[:3] == ("k" * 20, "Cat", 1)

        bad = await client.post(
            "/api/chat/gif", json={"url": "https://evil.example/x.gif"}, headers=HEADERS
        )
        assert bad.status == 400
        sent = await client.post("/api/chat/gif", json={"url": item["gif"]}, headers=HEADERS)
        (message,) = (await sent.json())["messages"]
        # The page loads it from Klipy: no copy here, and Discord gets the address.
        assert message["image"] is None and message["gif"] == item["gif"]
        assert not fetched.called and not (folder / "chat-images").exists()
        (event,) = out_events(folder)
        assert event["image"] is None and event["gif"] == item["gif"]

        starred = await client.put(
            "/api/chat/gif-favourites", json={**item, "on": True}, headers=HEADERS
        )
        assert (await starred.json())["items"] == [item]
        await client.put("/api/chat/gif-favourites", json={**item, "on": True}, headers=HEADERS)
        assert (await (await client.get("/api/chat/gif-favourites")).json())["items"] == [item]
        outside = {"gif": "https://evil.example/x.gif", "on": True}
        assert (
            await client.put("/api/chat/gif-favourites", json=outside, headers=HEADERS)
        ).status == 400
        gone = await client.put(
            "/api/chat/gif-favourites", json={"gif": item["gif"], "on": False}, headers=HEADERS
        )
        assert (await gone.json())["items"] == []

        # A Klipy GIF from Discord comes as its address; another site's address is not taken.
        event = {"op": "send", "channel": CHAT, "message": "970", "discord_id": "5", "name": "R"}
        inbox = folder / panel_chat.IN_DIR
        panel_chat.write_event(inbox, {**event, "gif": item["gif"]})
        panel_chat.write_event(inbox, {**event, "message": "971", "gif": "https://x.example/a.gif"})
        panel_chat.write_event(
            inbox, {**event, "message": "972", "gif": "https://x.example/a.gif"}, image=GIF
        )
        panel.take_discord()
        view = (await (await client.get("/api/chat")).json())["messages"]
        assert [(bool(m["image"]), m["gif"]) for m in view] == [
            (False, item["gif"]),
            (False, item["gif"]),
            (True, None),
        ]

        # An answer to it says that it was a picture, and its text can be emptied again.
        reply = {"text": "nice", "reply_to": view[0]["id"]}
        answered = await client.post("/api/chat", json=reply, headers=HEADERS)
        assert (await answered.json())["messages"][-1]["reply"]["image"] is True
        own = f"/api/chat/{view[0]['id']}"
        for text in ("cat", ""):
            edited = await client.put(own, json={"text": text}, headers=HEADERS)
            assert edited.status == 200
    finally:
        await client.close()


async def test_bot_posts_a_klipy_gif_as_its_address(tmp_path):
    chat, hook, _ = make_chat(tmp_path)
    gif = "https://static2.klipy.com/ii/abc/57/3e/full.gif"
    base = {"op": "send", "room": "map", "user": "mira", "name": "Mira"}
    out = tmp_path / panel_chat.OUT_DIR
    panel_chat.write_event(out, {**base, "id": 3, "text": "", "gif": gif})
    panel_chat.write_event(out, {**base, "id": 4, "text": "lol", "gif": gif})
    panel_chat.write_event(out, {**base, "op": "edit", "id": 4, "text": "haha", "gif": gif})
    await chat.send_out()
    assert [c.args[0] for c in hook.send.await_args_list] == [gif, f"lol\n{gif}"]
    assert hook.edit_message.await_args.kwargs["content"] == f"haha\n{gif}"


async def test_bot_pings_everyone_only_for_a_fight_and_answers_when_the_hook_cannot(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    hook.send = AsyncMock(
        side_effect=[
            SimpleNamespace(id=1001, mention_everyone=False),
            SimpleNamespace(id=1002, mention_everyone=True),
        ]
    )
    channel.permissions_for.return_value = SimpleNamespace(mention_everyone=True)
    channel.send = AsyncMock(return_value=SimpleNamespace(id=5001))
    out = tmp_path / panel_chat.OUT_DIR
    fight = {"op": "send", "room": "map", "user": "x", "name": "X", "everyone": True}
    panel_chat.write_event(out, fight | {"id": 3, "text": "@everyone **⚔️ Fight**"})
    panel_chat.write_event(out, fight | {"id": 4, "text": "@everyone **⚔️ Fight**"})
    await chat.send_out()
    first, second = hook.send.await_args_list
    assert first.kwargs["allowed_mentions"].everyone is True
    # The first hook message did not ping, so the bot answered it once with its own @everyone.
    assert channel.send.await_count == 1
    assert channel.send.await_args.kwargs["reference"].id == 1001
    assert chat.map["map:3"] == {str(MAP): 1001, f"everyone:{MAP}": 5001}
    assert chat.panel_id(MAP, 1001) == 3

    panel_chat.write_event(out, {"op": "delete", "room": "map", "id": 3})
    await chat.send_out()
    channel.get_partial_message.assert_called_with(5001)

    # The flag means nothing in the Live chat.
    hook.send = AsyncMock(return_value=SimpleNamespace(id=1003, mention_everyone=False))
    panel_chat.write_event(out, fight | {"id": 5, "room": "live", "text": "@everyone"})
    await chat.send_out()
    assert all(c.kwargs["allowed_mentions"].everyone is False for c in hook.send.await_args_list)
