"""Kills on the Pochven map (1.29.0): the shared card, its Discord embed, answers as reactions."""

from test_discord_chat import MAP, chat_client, out_events
from test_panel_link import HEADERS, login

from wabot import panel_chat, panel_data, panel_map

NOW = 1200


def kill(kid, minutes_ago, *, system="Konola", attackers=3, value=1e8, party=()):
    return {
        "id": kid,
        "system": system,
        "system_id": 30001372,
        "time": NOW - minutes_ago * 60,
        "value": value,
        "attackers": attackers,
        "victim": {"character": 900 + kid, "corporation": 800, "ship": 17738},
        "party": [
            {"character": c, "corporation": 70, "alliance": a, "ship": s} for c, a, s in party
        ],
    }


GANG = [
    kill(1, 2, party=[(1, 10, 29990), (2, 10, 29990), (3, 11, 12005)]),
    kill(2, 4, value=1.1e9, party=[(1, 10, 29990), (4, 10, 11978)]),
    kill(3, 8, party=[(5, 11, 12005)]),
    kill(4, 3, system="Kino"),
    kill(5, 90),  # older than the hour
]


def test_kill_share_counts_one_system():
    card = panel_data.kill_share(GANG, "Konola", 60, NOW)
    assert card["kills"] == 3 and card["gang"] is True
    assert card["pilots"] == 5  # five different pilots on the three kills
    assert card["ships"][0] == [29990, 2]  # pilot 1 counts once
    assert card["groups"][0] == [10, 3]
    assert card["top"]["value"] == 1.1e9
    assert card["first"] == NOW - 480 and card["last"] == NOW - 120
    assert panel_data.kill_share(GANG, "Konola", 15, NOW + 1000) is None
    lone = panel_data.kill_share(GANG, "Kino", 60, NOW)
    assert lone["kills"] == 1 and lone["gang"] is False
    named = panel_data.kill_share_names(card, {29990: "Loki", 10: "Holesale"})
    assert named["ships"][0] == ["Loki", 2] and named["groups"][0] == ["Holesale", 3]
    assert named["top"]["victim"] == "#902"


def test_eight_pilots_on_one_kill_is_a_gang():
    card = panel_data.kill_share([kill(1, 5, attackers=9)], "Konola", 60, NOW)
    assert card["gang"] is True and card["pilots"] == 9


def test_answer_emoji_match_the_answers():
    zkill = {"kind": "zkill", "system": "Konola"}
    assert panel_map.answer_for_emoji(zkill, "🚀") == "omw"
    assert panel_map.answer_for_emoji(zkill, "👀") == "checking"
    assert panel_map.answer_for_emoji({"kind": "fleet"}, "🛡") is None  # not an answer there
    assert panel_map.answer_for_emoji({"kind": "site"}, "🛡") == "helping"  # no FE0F on Discord
    assert panel_map.clean_ping(zkill) is None  # only Share makes one


def test_kill_embed():
    card = panel_data.kill_share_names(
        panel_data.kill_share(GANG, "Konola", 60, NOW), {29990: "Loki", 10: "Holesale"}
    )
    embed = panel_chat.kill_embed(card, "https://wabot.example/#map", NOW)
    assert embed.title == "⚔️ GANG · KONOLA"
    assert "3 kills · ~5 pilots" in embed.description and "last kill 2 min ago" in embed.description
    fields = {f.name: f.value for f in embed.fields}
    assert fields["What they fly"].startswith("2× Loki")
    assert "zkillboard.com/related/30001372/" in fields["\u200b"]
    assert "Show on the map" in fields["\u200b"]
    assert panel_chat.short_isk(1.1e9) == "1.1B" and panel_chat.short_isk(2.35e9) == "2.35B"


async def test_share_in_the_map_chat_and_answers_both_ways(tmp_path):
    client, panel, folder = await chat_client(tmp_path, map_channel=str(MAP))
    real = panel._query

    async def query(fn, *args):
        return GANG if fn is panel_data.killfeed else await real(fn, *args)

    panel._query = query
    try:
        await login(client, "kowal")
        post = {"text": "Heading to Kino?", "kill": {"system": "konola", "minutes": 60}}
        sent = await client.post("/api/map-chat", json=post, headers=HEADERS)
        assert sent.status == 200
        message = (await sent.json())["messages"][-1]
        assert message["ping"] == {"kind": "zkill", "system": "Konola"}
        assert message["kill"]["kills"] == 3 and message["kill"]["ships"][0][1] == 2
        assert message["answer_keys"] == ["omw", "tackle", "checking", "cant"]
        event = [e for e in out_events(folder) if e["op"] == "send"][-1]
        assert event["text"] == "Heading to Kino?" and event["kill"]["system"] == "Konola"

        bad = {"kill": {"system": "Konola", "minutes": 45}}
        assert (await client.post("/api/map-chat", json=bad, headers=HEADERS)).status == 400
        gone = {"kill": {"system": "Otela", "minutes": 60}}
        assert (await client.post("/api/map-chat", json=gone, headers=HEADERS)).status == 404

        # A web answer sets the bot's reaction; a Discord reaction is an answer.
        url = f"/api/map-chat/{message['id']}/answer"
        assert (await client.post(url, json={"answer": "omw"}, headers=HEADERS)).status == 200
        reacts = [e for e in out_events(folder) if e["op"] == "react"]
        assert [(e["emoji"], e["on"]) for e in reacts] == [("🚀", True)]
        inbox = folder / panel_chat.IN_DIR
        base = {"op": "react", "room": "map", "id": message["id"], "on": True}
        panel_chat.write_event(inbox, {**base, "emoji": "🎯", "discord_id": "5", "name": "Rook"})
        panel_chat.write_event(inbox, {**base, "emoji": "🚀", "discord_id": "77", "name": "M"})
        panel.take_discord()
        seen = (await (await client.get("/api/map-chat")).json())["messages"][-1]
        assert [(a["key"], a["names"]) for a in seen["answers"]] == [
            ("omw", ["kowal", "mira"]),
            ("tackle", ["Rook"]),
        ]
        assert not seen["reactions"]
    finally:
        await client.close()
