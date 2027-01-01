"""Map pings on Discord as cards with answer buttons (2026-12-20)."""

import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from page_source import STATIC
from test_discord_chat import MAP, chat_client, make_chat, out_events
from test_panel_link import HEADERS, login

from wabot import panel_chat, panel_link, panel_map


def test_every_ping_kind_has_its_colour():
    assert set(panel_map.PING_COLOURS) == set(panel_map.PINGS)
    colours = panel_map.PING_COLOURS
    assert {k for k, c in colours.items() if c == 0xE0262E} == panel_map.LOUD_PINGS
    assert {k for k, c in colours.items() if c == 0xF2A93B} == {
        "scout",
        "fleet",
        "comehere",
        "site",
        "retreat",
        "dockup",
    }
    assert {k for k, c in colours.items() if c == 0x23A55A} == {"clear", "left", "kill"}
    assert {k for k, c in colours.items() if c == 0x5865F2} == set(panel_map.GENERAL_PINGS)


def test_answer_words_are_the_same_on_the_page():
    answers = {answer for given in panel_map.ANSWERS_BY_KIND.values() for answer in given}
    assert set(panel_map.ANSWER_LABELS) == answers == set(panel_map.ANSWER_EMOJI)
    for name in ("tabs/chat/pings.js", "sw.js"):
        source = (STATIC / name).read_text(encoding="utf-8")
        pairs = re.findall(r"(\w+): \['([^']+)', (?:'([^']+)'|\"([^\"]+)\")\]", source)
        found = {k: (e, a or b) for k, e, a, b in pairs if k in panel_map.ANSWER_LABELS}
        assert found == {k: (panel_map.ANSWER_EMOJI[k], panel_map.ANSWER_LABELS[k]) for k in found}
        assert set(found) == set(panel_map.ANSWER_LABELS), name


def test_the_card_shows_the_ping_its_note_and_the_answers():
    card = {
        "ping": {"kind": "gatecamp", "system": "Kino", "gate": "Otela", "count": 5},
        "note": "smartbombs <@77>",
        "answers": [
            {"key": "omw", "count": 2, "names": ["kowal", "Rook"]},
            {"key": "nonsense", "count": 1, "names": ["x"]},
        ],
        "at": 1766232000,  # 12:00 UTC
    }
    embed = panel_chat.ping_embed(card)
    assert embed.title == "🚧 GATE CAMP · Kino"
    assert embed.description == "smartbombs <@77>"
    assert embed.colour.value == 0xE0262E
    assert [(f.name, f.value) for f in embed.fields] == [
        ("Gate", "→ Otela"),
        ("Hostiles", "×5"),
        ("🚀 On my way (2)", "kowal, Rook"),
    ]
    assert embed.footer.text == "Cartel Pochven map · 12:00 EVE"

    general = panel_chat.ping_embed({"ping": {"kind": "forming"}, "at": 0})
    assert general.title == "🚩 FLEET FORMING" and general.description is None
    assert general.colour.value == 0x5865F2 and not general.fields
    fight = panel_chat.ping_embed({"ping": {"kind": "fight", "system": "Kino"}, "at": 0})
    assert fight.title == "⚔️ FIGHT · Kino"


async def test_the_buttons_follow_the_answers_of_the_ping():
    view = panel_chat.ping_view("map", 123, {"kind": "fight"}, "https://site/#map")
    (row,) = view.to_components()
    buttons = row["components"]
    assert [(b.get("custom_id"), b["label"], b["style"]) for b in buttons] == [
        ("wabot:ping:map:123:omw", "On my way", discord.ButtonStyle.success.value),
        ("wabot:ping:map:123:tackle", "Sending tackle", discord.ButtonStyle.secondary.value),
        ("wabot:ping:map:123:cant", "Can't come", discord.ButtonStyle.danger.value),
        (None, "Map", discord.ButtonStyle.link.value),
    ]
    assert buttons[-1]["url"] == "https://site/#map"
    assert view.is_finished()  # PingButton answers the clicks, the view is not stored
    zkill = panel_chat.ping_view("map", 10**12 - 1, {"kind": "zkill"}, None)
    ids = [b["custom_id"] for b in zkill.to_components()[0]["components"]]
    assert len(ids) == 4 and all(len(i) <= 100 for i in ids)
    match = re.fullmatch(panel_chat.PingButton.__discord_ui_compiled_template__, ids[0])
    assert match and match["id"] == str(10**12 - 1) and match["answer"] == "omw"


def interaction(chat, channel_id=MAP, user_id=5):
    return SimpleNamespace(
        client=SimpleNamespace(_chat=lambda: chat),
        channel_id=channel_id,
        user=SimpleNamespace(id=user_id, display_name="Rook"),
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
    )


async def test_a_click_on_discord_goes_to_the_panel(tmp_path):
    chat, _, _ = make_chat(tmp_path)
    button = await panel_chat.PingButton.from_custom_id(
        None, None, {"room": "map", "id": "7", "answer": "omw"}
    )
    click = interaction(chat)
    await button.callback(click)
    click.response.defer.assert_not_awaited()  # a short note at once, not nothing
    note = click.response.send_message.await_args
    assert note.args == ("Sent: On my way. The card updates in a few seconds.",)
    assert note.kwargs == {"ephemeral": True}
    inbox = tmp_path / panel_chat.IN_DIR
    (event,) = [e for _, e in panel_chat.waiting_events(inbox, lambda: 1200.0)]
    assert event == {
        "op": "answer",
        "room": "map",
        "id": 7,
        "answer": "omw",
        "discord_id": "5",
        "name": "Rook",
    }
    # In a channel that is not the map chat, or with the bridge off: a note only for them.
    for wrong in (interaction(chat, channel_id=12345), interaction(None)):
        await button.callback(wrong)
        wrong.response.defer.assert_not_awaited()
        assert wrong.response.send_message.await_args.kwargs["ephemeral"] is True


async def test_bot_sends_and_edits_the_card_with_its_buttons(tmp_path):
    chat, hook, channel = make_chat(tmp_path)
    hook.send = AsyncMock(return_value=SimpleNamespace(id=1001, mention_everyone=True))
    out = tmp_path / panel_chat.OUT_DIR
    card = {"ping": {"kind": "fight", "system": "Kino"}, "note": "", "answers": [], "at": 0}
    base = {"room": "map", "id": 3, "user": "x", "name": "X", "card": card}
    panel_chat.write_event(out, base | {"op": "send", "everyone": True, "text": "@everyone"})
    await chat.send_out()
    sent = hook.send.await_args
    assert sent.args == ("@everyone",) and sent.kwargs["allowed_mentions"].everyone is True
    assert sent.kwargs["embed"].title == "⚔️ FIGHT · Kino"
    assert isinstance(sent.kwargs["view"], discord.ui.View)
    answered = card | {"answers": [{"key": "omw", "count": 1, "names": ["Rook"]}]}
    panel_chat.write_event(out, base | {"op": "edit", "card": answered, "text": "@everyone"})
    await chat.send_out()
    edit = hook.edit_message.await_args
    assert edit.args == (1001,) and edit.kwargs["embed"].fields[0].name == "🚀 On my way (1)"
    assert "view" in edit.kwargs
    # A card in the Live chat, or an odd one, goes as plain text.
    assert panel_chat.DiscordChat._ping_card(base | {"room": "live"}, "live") == {}
    assert panel_chat.DiscordChat._ping_card(base | {"card": {"x": 1}}, "map") == {}


async def test_discord_answers_count_like_web_answers(tmp_path):
    client, panel, folder = await chat_client(tmp_path, map_channel=str(MAP))
    try:
        await login(client, "kowal")
        ping = {"kind": "fight", "system": "Kino"}
        sent = await client.post(
            "/api/map-chat", json={"text": "hi @mira", "ping": ping}, headers=HEADERS
        )
        message = (await sent.json())["messages"][-1]
        (event,) = out_events(folder)
        assert event["text"] == "@everyone <@77>" and event["card"]["note"] == "hi <@77>"
        assert event["card"]["answers"] == []
        inbox = folder / panel_chat.IN_DIR
        base = {"op": "answer", "room": "map", "id": message["id"]}

        # Mira is linked: she counts as her account; Rook is not and still counts.
        panel_chat.write_event(inbox, base | {"answer": "omw", "discord_id": "77", "name": "M"})
        panel_chat.write_event(inbox, base | {"answer": "cant", "discord_id": "5", "name": "Rook"})
        panel_chat.write_event(inbox, base | {"answer": "nope", "discord_id": "5", "name": "R"})
        panel.take_discord()
        assert panel.chat("map")["messages"][-1]["answers"] == {"mira": "omw", "discord:5": "cant"}
        view = (await (await client.get("/api/map-chat")).json())["messages"][-1]
        assert [(a["key"], a["names"], a["mine"]) for a in view["answers"]] == [
            ("omw", ["mira"], False),
            ("cant", ["Rook"], False),
        ]
        # The bot had sent neither edit yet: only the newest waits.
        edits = [e for e in out_events(folder) if e["op"] == "edit"]
        assert len(edits) == 1 and edits[-1]["card"]["answers"][1]["names"] == ["Rook"]
        assert not [e for e in out_events(folder) if e["op"] == "react"]

        # One answer per person. The same click again within 15 s is a double click and
        # changes nothing; later it takes the answer back.
        panel_chat.write_event(inbox, base | {"answer": "tackle", "discord_id": "77"})
        panel_chat.write_event(inbox, base | {"answer": "cant", "discord_id": "5"})
        panel.take_discord()
        assert panel.chat("map")["messages"][-1]["answers"] == {
            "mira": "tackle",
            "discord:5": "cant",
        }
        panel.clock = lambda: 1215.0
        panel_chat.write_event(inbox, base | {"answer": "cant", "discord_id": "5"})
        panel.take_discord()
        assert panel.chat("map")["messages"][-1]["answers"] == {"mira": "tackle"}

        # A web answer edits the card too (no bot reaction for a card).
        url = f"/api/map-chat/{message['id']}/answer"
        assert (await client.post(url, json={"answer": "omw"}, headers=HEADERS)).status == 200
        last = out_events(folder)[-1]
        assert last["op"] == "edit" and last["card"]["answers"][0]["names"] == ["kowal"]
        assert not [e for e in out_events(folder) if e["op"] == "react"]

        # Someone who links their Discord account later is not counted twice.
        panel_chat.write_event(inbox, base | {"answer": "cant", "discord_id": "9", "name": "Ze"})
        panel.take_discord()
        links = panel_link.read_json(folder / panel_link.LINKS_FILE)
        panel_link.write_json(folder / panel_link.LINKS_FILE, links | {"boss": {"discord_id": "9"}})
        panel_chat.write_event(inbox, base | {"answer": "omw", "discord_id": "9"})
        panel.take_discord()
        answers = panel.chat("map")["messages"][-1]["answers"]
        assert answers == {"mira": "tackle", "kowal": "omw", "boss": "omw"}

        # The web's limit of answers a minute holds for Discord people too.
        for i in range(12):
            answer = ("omw", "cant")[i % 2]
            panel_chat.write_event(inbox, base | {"answer": answer, "discord_id": "6"})
        panel.take_discord()
        assert panel.chat("map")["messages"][-1]["answers"]["discord:6"] == "cant"
        assert len([t for t in panel.budgets[("answer", "discord:6")]]) == 10

        # Removing the ping on the web still removes it on Discord.
        removed = await client.delete(f"/api/map-chat/{message['id']}", headers=HEADERS)
        assert removed.status == 200
        assert out_events(folder)[-1] == {"op": "delete", "room": "map", "id": message["id"]}
    finally:
        await client.close()


async def test_old_pings_keep_their_line_and_reactions(tmp_path):
    client, panel, folder = await chat_client(tmp_path, map_channel=str(MAP))
    try:
        chat = panel.chat("map")
        old = {"id": 50, "at": 1200, "user": "mira", "name": "mira", "text": ""}
        chat["messages"].append(old | {"ping": {"kind": "scout", "system": "Kino"}})
        panel._to_discord("edit", chat["messages"][-1], "map")
        (event,) = out_events(folder)
        assert "card" not in event and event["text"] == "**👁️ Need a scout** · Kino"
        await login(client, "kowal")
        url = "/api/map-chat/50/answer"
        assert (await client.post(url, json={"answer": "scouting"}, headers=HEADERS)).status == 200
        assert out_events(folder)[-1]["op"] == "react"
        assert json.dumps(chat["messages"][-1]).count("discord_card") == 0
    finally:
        await client.close()


def test_the_card_never_hides_where_a_link_goes():
    card = {
        "ping": {"kind": "fight", "system": "Kino"},
        "note": "fit [here](https://evil.example/x)",
        "answers": [{"key": "omw", "count": 1, "names": ["[Rook](https://evil.example)"]}],
        "at": 0,
    }
    embed = panel_chat.ping_embed(card)
    assert embed.description == "fit here https://evil.example/x"
    assert "](" not in embed.fields[0].value and "https://evil.example" in embed.fields[0].value


async def test_answer_reactions_follow_the_button_rules(tmp_path):
    client, panel, folder = await chat_client(tmp_path, map_channel=str(MAP))
    try:
        await login(client, "kowal")
        ping = {"kind": "fight", "system": "Kino"}
        sent = await client.post("/api/map-chat", json={"text": "", "ping": ping}, headers=HEADERS)
        message = (await sent.json())["messages"][-1]
        inbox = folder / panel_chat.IN_DIR
        base = {"op": "react", "room": "map", "id": message["id"], "emoji": "🚀"}

        def edits():
            return [e for e in out_events(folder) if e["op"] == "edit"]

        # The same reaction twice, or taking back an answer not given: no card edit.
        panel_chat.write_event(inbox, base | {"on": True, "discord_id": "5", "name": "Rook"})
        panel.take_discord()
        assert panel.chat("map")["messages"][-1]["answers"] == {"discord:5": "omw"}
        first = edits()
        assert len(first) == 1
        panel_chat.write_event(inbox, base | {"on": True, "discord_id": "5"})
        panel_chat.write_event(inbox, base | {"emoji": "❌", "on": False, "discord_id": "5"})
        panel.take_discord()
        assert edits() == first

        # Someone muted on the panel does not answer by reaction either.
        panel.chat_muted = lambda name: name == "mira"
        panel_chat.write_event(inbox, base | {"on": True, "discord_id": "77"})
        panel.take_discord()
        assert "mira" not in panel.chat("map")["messages"][-1]["answers"]

        # At most 10 answers a minute, as with the buttons.
        for i in range(12):
            panel_chat.write_event(inbox, base | {"on": i % 2 == 0, "discord_id": "6"})
        panel.take_discord()
        assert len(panel.budgets[("answer", "discord:6")]) == 10
        assert "discord:6" not in panel.chat("map")["messages"][-1]["answers"]
        assert len(edits()) == 1  # the bot gets only the newest card
    finally:
        await client.close()


async def test_old_cards_stay_editable(tmp_path):
    chat, hook, _ = make_chat(tmp_path)
    chat.map = {f"map:{i}": {str(MAP): 5000 + i, "card": True} for i in range(10)}
    chat.map.update({str(i): {str(MAP): i} for i in range(100, 105 + panel_chat.MAP_KEEP)})
    chat._save_map()
    assert "map:0" in chat.map and "100" not in chat.map
    assert len(chat.map) == panel_chat.MAP_KEEP + 10
    card = {"ping": {"kind": "fight", "system": "Kino"}, "note": "", "answers": [], "at": 0}
    event = {"op": "edit", "room": "map", "id": 0, "user": "x", "name": "X", "card": card}
    panel_chat.write_event(tmp_path / panel_chat.OUT_DIR, event | {"text": ""})
    await chat.send_out()
    assert hook.edit_message.await_args.args == (5000,)
    # A new card is marked; more than CARD_KEEP cards: the oldest go.
    hook.send = AsyncMock(return_value=SimpleNamespace(id=9000, mention_everyone=False))
    panel_chat.write_event(tmp_path / panel_chat.OUT_DIR, event | {"op": "send", "id": 77})
    await chat.send_out()
    assert chat.map["map:77"] == {str(MAP): 9000, "card": True}
    chat.map = {f"map:{i}": {"card": True} for i in range(panel_chat.CARD_KEEP + 5)}
    chat.map.update({str(i): {} for i in range(panel_chat.MAP_KEEP)})
    chat._save_map()
    assert len(chat.map) == panel_chat.MAP_KEEP + panel_chat.CARD_KEEP
    assert "map:4" not in chat.map and "map:5" in chat.map
