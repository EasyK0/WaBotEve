"""An owner's next pack (2026-12-04): characters that attack together without a listed pack
are a possible new pack, not alts of the owner's old pack. Plus taking a character back out
of a wrong pack ("Undo"), removing an empty pack from the site, and forum replies of other
people left out of the pack list."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at
from test_audit6_frontend import SCRIPT, _function, _translate, needs_node
from test_roster_watch import (
    CORP_ONE,
    DAY,
    ENEMY,
    FLEET,
    HEADERS,
    NOW,
    REVIEW_FILE,
    WATCH_FILE,
    kill,
    setup,
)

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import set_user
from wabot.roster_watch import RosterWatch, new_pack

PASSWORD = "long enough password"
CREW = (901, 902, 903)  # the owner's next pack: three new characters in the pack's ship


def crew_kills(world, first=200, count=6, ship=17918):
    for n in range(count):
        kill_id = first + n
        world["kills"][CORP_ONE].append(kill_id)
        world["mails"][kill_id] = kill(
            NOW - 3600 + n, ENEMY, *FLEET, *((c, CORP_ONE, ship) for c in CREW)
        )
    world["names"].update({901: "Next One", 902: "Next Two", 903: "Next Three"})


async def panel_client(tmp_path, folder, clock):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    set_user(store_at(tmp_path / "auth.json"), "viewer", PASSWORD, admin=False)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    panel.link_folder = folder
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


URL = "/api/roster-new"


async def post(client, body, status=200):
    answer = await client.post(URL, json=body, headers=HEADERS)
    assert answer.status == status, await answer.text()
    return await answer.json()


async def pilots(client):
    return {p["name"]: p for p in (await (await client.get("/api/list762")).json())["pilots"]}


# The bot ------------------------------------------------------------------------------------


def test_new_pack_needs_own_killmails_at_least_as_many_as_with_the_pack():
    label = "Alpha01 (Varek)"
    assert not new_pack({"guess": label, "same": {label: 5}, "own": 1})
    assert not new_pack({"guess": label, "same": {label: 5}, "own": 4})
    assert new_pack({"guess": label, "same": {label: 5}, "own": 5})
    assert new_pack({"own": 3})  # never with a listed pack at all
    assert not new_pack({})


async def test_a_group_flying_with_a_few_listed_pilots_is_a_new_pack_not_auto_added(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    crew_kills(world)
    state = await watch.check()
    # Before: 6 killmails in the pack's ship with Alpha01 would add all three to it.
    assert state["auto"] == {}
    for char in ("901", "902", "903"):
        entry = state["new"][str(char)]
        assert entry["same"] == {"Alpha01 (Varek)": 6} and entry["own"] == 6
        assert new_pack(entry)
    assert state["new"]["901"]["crew"] == {"902": 6, "903": 6}
    # 999 flew once with the pack alone (forum fleet only): an ordinary guess.
    assert state["new"]["999"].get("own", 0) == 0 and not new_pack(state["new"]["999"])


async def test_an_alt_among_a_bigger_listed_fleet_is_still_added_automatically(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    world["corps"].update({4: CORP_ONE, 5: CORP_ONE, 6: CORP_ONE})
    # Two unlisted next to the pack: fewer than NEW_PACK_MEMBERS, so alts as before.
    for n in range(6):
        world["kills"][CORP_ONE].append(200 + n)
        world["mails"][200 + n] = kill(
            NOW - 3600 + n, ENEMY, *FLEET, (999, CORP_ONE, 17918), (998, CORP_ONE, 17918)
        )
    world["names"][998] = "Second"
    state = await watch.check()
    assert set(state["auto"]) == {"999", "998"}


# The panel ----------------------------------------------------------------------------------


async def test_panel_groups_a_new_pack_and_adds_it_under_its_own_name(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    crew_kills(world)
    await watch.check()
    client = await panel_client(tmp_path, folder, clock)
    try:
        await login(client, "boss")
        data = await (await client.get(URL)).json()
        rows = {c["name"]: c for c in data["new"]}
        for name in ("Next One", "Next Two", "Next Three"):
            assert rows[name]["new_pack"] is True and rows[name]["likely"] is False
            assert rows[name]["group"] == "901"
        assert rows["Newbie"]["new_pack"] is False and rows["Newbie"]["guess"]
        assert data["owners"] == ["Varek"]

        # "Add all to the suggested packs" leaves the possible new pack alone.
        done = await post(client, {"action": "add_many", "ids": ["901", "999"]})
        assert {c["name"] for c in done["new"]} == {"Next One", "Next Two", "Next Three"}

        for bad in (
            {"owner": "", "pack": "Next"},
            {"owner": "Varek", "pack": ""},
            {"owner": "Den|tro", "pack": "Next"},
            {"owner": "Varek", "pack": "x" * 61},
            {"owner": "Varek", "pack": "Ne\nxt"},
        ):
            await post(client, {"action": "new_pack", "ids": ["901"], **bad}, status=400)
        await post(client, {"action": "new_pack", "ids": ["1"], "owner": "Varek", "pack": "N"}, 404)
        made = await post(
            client,
            {"action": "new_pack", "ids": ["901", "902", "903"], "owner": "Varek", "pack": "Next"},
        )
        assert made["new"] == []
        assert ("Varek", "Next") in {(p["owner"], p["pack"]) for p in made["packs"]}
        assert sorted(c["pack"] for c in made["added"]) == ["Alpha01", "Next", "Next", "Next"]
        listed = await pilots(client)
        assert listed["Next Two"]["pack"] == "Next" and listed["Next Two"]["added"] == "hand"
        assert listed["Alpha01"]["pack"] == "Alpha01"  # the old pack is untouched

        # The bot counts the new pack as a pack of its own from the next check on.
        clock[0] = NOW + DAY
        state = await watch.check()
        assert state["pilots"]["902"]["pack"] == "Next" and "Varek|Next" in state["packs"]

        # Only roles with the 7.62 list right decide.
        await login(client, "viewer")
        body = {"action": "new_pack", "ids": ["901"], "owner": "Varek", "pack": "X"}
        assert (await client.post(URL, json=body, headers=HEADERS)).status == 403
    finally:
        await client.close()


async def test_one_character_goes_into_a_new_pack_from_its_own_row(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    client = await panel_client(tmp_path, folder, clock)
    try:
        await login(client, "boss")
        await post(client, {"action": "new_pack", "ids": ["999"], "owner": "Fresh", "pack": "P1"})
        row = (await pilots(client))["Newbie"]
        assert (row["owner"], row["pack"]) == ("Fresh", "P1")
    finally:
        await client.close()


async def test_undo_takes_a_hand_added_character_back_to_the_waiting_list(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    client = await panel_client(tmp_path, folder, clock)
    try:
        await login(client, "boss")
        await post(client, {"action": "add", "id": "999", "owner": "Varek", "pack": "Delta D11"})
        assert (await pilots(client))["Newbie"]["pack"] == "Delta D11"
        # The bot's check forgets it as a new character: it is listed now.
        clock[0] = NOW + DAY
        state = await watch.check()
        assert "999" not in state["new"] and state["pilots"]["999"]["pack"] == "Delta D11"
        # Dragged on as well, then the whole thing is undone.
        await post(client, {"action": "move", "name": "Newbie", "pack": "Alpha01"})

        await post(client, {"action": "undo", "id": "12345"}, status=404)
        await post(client, {"action": "undo", "id": "abc"}, status=404)
        back = await post(client, {"action": "undo", "id": "999"})
        assert "Newbie" not in await pilots(client)
        row = next(c for c in back["new"] if c["id"] == "999")
        assert row["returned"] is True and row["guess"] == "Alpha01 (Varek)"
        assert row["same"] == 1 and back["added"] == []
        review = json.loads((folder / REVIEW_FILE).read_text())
        assert review["moved"] == {} and "999" in review["returned"]

        # The next check does not list it; a new decision clears the "Undone" mark.
        clock[0] = NOW + 2 * DAY
        state = await watch.check()
        assert "999" not in state["pilots"]
        again = await post(
            client, {"action": "add", "id": "999", "owner": "Varek", "pack": "Alpha01"}
        )
        assert again["new"] == [] and (await pilots(client))["Newbie"]["pack"] == "Alpha01"
        assert json.loads((folder / REVIEW_FILE).read_text())["returned"] == {}
    finally:
        await client.close()


async def test_undo_of_an_automatic_one_is_not_added_again_by_the_bot(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    for n in range(6):
        world["kills"][CORP_ONE].append(200 + n)
        world["mails"][200 + n] = kill(NOW - 3600 + n, ENEMY, *FLEET, (999, CORP_ONE, 17918))
    state = await watch.check()
    assert "999" in state["auto"]
    client = await panel_client(tmp_path, folder, clock)
    try:
        await login(client, "boss")
        back = await post(client, {"action": "undo", "id": "999"})
        assert back["auto"] == [] and [c["id"] for c in back["new"]] == ["999"]
        assert back["new"][0]["returned"] and back["new"][0]["same"] == 7
        assert "Newbie" not in await pilots(client)
        # More killmails with the pack: it stays on the waiting list for a person.
        for n in range(3):
            world["kills"][CORP_ONE].append(300 + n)
            world["mails"][300 + n] = kill(NOW + n, ENEMY, *FLEET, (999, CORP_ONE, 17918))
        clock[0] = NOW + DAY
        state = await watch.check()
        assert state["auto"] == {} and "999" in state["new"]
        assert "999" not in state["pilots"]
        data = await (await client.get(URL)).json()
        assert [c["id"] for c in data["new"]] == ["999"]
    finally:
        await client.close()


async def test_an_empty_pack_is_removed_from_the_site_and_shown_again(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    client = await panel_client(tmp_path, folder, clock)
    hide = {"action": "hide_pack", "owner": "Varek", "pack": "Delta D11"}
    try:
        await login(client, "viewer")
        assert (await client.post(URL, json=hide, headers=HEADERS)).status == 403
        await login(client, "boss")
        answer = await client.post(URL, json=hide, headers=HEADERS)
        assert answer.status == 400 and "empty" in (await answer.json())["error"]
        await post(client, {"action": "move", "name": "Delta D13", "pack": "Alpha01"})
        await post(client, hide)
        await post(client, hide)  # twice is once
        data = await (await client.get("/api/list762")).json()
        assert data["hidden_packs"] == ["Varek|Delta D11"]
        # Back in the pack: shown again without asking.
        await post(client, {"action": "move", "name": "Delta D13", "pack": "Delta D11"})
        data = await (await client.get("/api/list762")).json()
        assert data["hidden_packs"] == []
        await post(client, {"action": "move", "name": "Delta D13", "pack": "Alpha01"})
        await post(client, {"action": "show_pack", "owner": "Varek"})
        data = await (await client.get("/api/list762")).json()
        assert data["hidden_packs"] == []
        await post(client, {"action": "hide_pack", "owner": "", "pack": "x"}, status=400)
        await post(client, {"action": "hide_pack", "owner": "Varek", "pack": ""}, status=400)
    finally:
        await client.close()


# A whole corporation as a pack ----------------------------------------------------------------

EMMA = 98770056  # Highway 80: all of it one player's alts


async def test_every_character_of_a_corp_pack_is_added_even_with_auto_off(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    world["kills"][EMMA] = [400, 401]
    world["mails"][400] = kill(NOW - 3600, ENEMY, (701, EMMA, 638), (702, EMMA, 638))
    # 401 is not returned by ESI: read again next time, with its corporation kept.
    world["names"].update({EMMA: "Highway 80", 701: "Emma Roids1", 702: "Emma Roids2"})
    corps = {str(EMMA): {"owner": "Varek", "pack": "Emma Roids", "at": NOW}}
    (folder / REVIEW_FILE).write_text(json.dumps({"auto": False, "corps": corps}))

    class Api(type(watch.api_factory())):
        async def killmail(self, kill_id, hash_):
            if kill_id == 401:
                raise RuntimeError("HTTP 502")
            return await super().killmail(kill_id, hash_)

    watch = RosterWatch(folder, api_factory=lambda: Api(world), clock=lambda: clock[0])
    state = await watch.check()
    assert set(state["auto"]) == {"701", "702"} and "701" not in state["new"]
    entry = state["auto"]["701"]
    assert (entry["owner"], entry["pack"], entry["corp_id"], entry["corp"]) == (
        "Varek",
        "Emma Roids",
        EMMA,
        "Highway 80",
    )
    texts = [c["text"] for c in state["changes"]]
    assert "Added with the corporation: Emma Roids1 to Emma Roids (Varek)" in texts
    assert str(EMMA) in state["kill_retry"]
    rows = {r["name"]: r for r in watch.members()}
    assert rows["Emma Roids2"]["pack"] == "Emma Roids"
    clock[0] = NOW + DAY
    state = await watch.check()
    assert state["pilots"]["701"]["pack"] == "Emma Roids" and "Varek|Emma Roids" in state["packs"]


async def test_panel_adds_and_removes_a_corporation_as_a_pack(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    await watch.check()
    state = json.loads((folder / WATCH_FILE).read_text())
    state["new"]["701"] = {"name": "Emma Roids1", "corp": EMMA, "kills": 3}
    state["corp_names"][str(EMMA)] = "Highway 80"
    (folder / WATCH_FILE).write_text(json.dumps(state))
    review = {"hidden_packs": ["Varek|Emma Roids"]}
    (folder / REVIEW_FILE).write_text(json.dumps(review))
    client = await panel_client(tmp_path, folder, clock)
    link = f"https://zkillboard.com/corporation/{EMMA}/"
    body = {"action": "add_corp", "corp_id": link, "owner": "Varek", "pack": "Emma Roids"}
    try:
        await login(client, "viewer")
        assert (await client.post(URL, json=body, headers=HEADERS)).status == 403
        await login(client, "boss")
        for bad in (
            {"corp_id": "abc"},
            {"corp_id": "0"},
            {"corp_id": ""},
            {"owner": "Nobody"},
            {"pack": ""},
            {"pack": "Em|ma"},
            {"pack": "x" * 61},
        ):
            await post(client, {**body, **bad}, status=400)
        clock[0] = NOW + 60
        done = await post(client, body)
        assert done["corps"] == [
            {"corp_id": EMMA, "corp": "Highway 80", "owner": "Varek", "pack": "Emma Roids"}
        ]
        # Waiting characters of the corporation go into the pack at once.
        assert all(c["id"] != "701" for c in done["new"])
        assert [(c["name"], c["pack"]) for c in done["added"]] == [("Emma Roids1", "Emma Roids")]
        assert (await pilots(client))["Emma Roids1"]["pack"] == "Emma Roids"
        review = json.loads((folder / REVIEW_FILE).read_text())
        assert review["corps"][str(EMMA)]["owner"] == "Varek"
        assert review["check_at"] == NOW + 60 and review["hidden_packs"] == []
        assert watch.due()

        # A plain ID works too; at most 50 corporations.
        review["corps"] = {str(n): {"owner": "Varek", "pack": "P"} for n in range(1, 51)}
        (folder / REVIEW_FILE).write_text(json.dumps(review))
        await post(client, {**body, "corp_id": str(EMMA)}, status=400)
        await post(client, {**body, "corp_id": "7"})  # one of the 50: changed, not added

        await post(client, {"action": "remove_corp", "corp_id": "12345"}, status=404)
        gone = await post(client, {"action": "remove_corp", "corp_id": "7"})
        assert all(c["corp_id"] != 7 for c in gone["corps"]) and len(gone["corps"]) == 49
    finally:
        await client.close()


def test_the_corp_pack_form_posts_to_the_list():
    assert "action: 'add_corp'" in SCRIPT and "action: 'remove_corp'" in SCRIPT
    assert "renderCorpPacks(data.corps || [], data.owners || []);" in SCRIPT


CORP_TEXTS = [
    "Add a corporation as a pack",
    "Pack name",
    "Corporation ID or zKillboard link",
    "No corporations yet.",
    "Give the corporation's ID or its zKillboard link.",
    "That corporation is not a pack here.",
]


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_corp_pack_words_are_translated(lang):
    for text, done in zip(CORP_TEXTS, _translate(lang, CORP_TEXTS), strict=True):
        assert done != text, (lang, text)


# The forum ----------------------------------------------------------------------------------


def message(text, author):
    return SimpleNamespace(
        content=text, embeds=[], attachments=[], author=SimpleNamespace(id=author)
    )


@pytest.mark.parametrize("owner", [11, None])
async def test_replies_of_other_people_are_not_part_of_the_post(owner):
    from wabot.panel_bridge import read_forum

    channel = Mock(spec=discord.ForumChannel)
    channel.id = 77
    thread = Mock()
    thread.id, thread.parent_id, thread.name, thread.owner_id = 1, 77, "Delta Hall", owner

    async def history(*args, **kwargs):
        for item in (
            message("## Pack Delta (1 accounts)", 11),
            message("- **Oracle** (1): Delta One", 11),
            message("nice ships", 22),
            message("https://klipy.com/gifs/stalking-spying", 22),
            message("- **Naga** (1): Delta Two", 11),
        ):
            yield item

    thread.history = history
    channel.threads = [thread]
    channel.guild = Mock()
    channel.guild.active_threads = AsyncMock(return_value=[])

    async def none(*args, **kwargs):
        return
        yield

    channel.archived_threads = none
    client = Mock()
    client.get_channel.return_value = channel
    data = await read_forum(client, 77, 100.0)
    text = data["threads"][0]["text"]
    assert "nice ships" not in text and "klipy" not in text
    assert text.splitlines() == [
        "## Pack Delta (1 accounts)",
        "- **Oracle** (1): Delta One",
        "- **Naga** (1): Delta Two",
    ]


async def test_a_text_channel_list_keeps_everybodys_lines():
    from wabot.panel_bridge import read_forum

    channel = Mock(spec=discord.TextChannel)

    async def history(*args, **kwargs):
        yield message("Kowal", 11)
        yield message("Nowak", 22)

    channel.history = history
    client = Mock()
    client.get_channel.return_value = channel
    data = await read_forum(client, 5, 100.0)
    assert data["threads"][0]["text"] == "Kowal\nNowak"


# The page -----------------------------------------------------------------------------------


def test_a_possible_new_pack_gets_no_suggested_pack():
    row = _function("rosterRow")
    assert "select.value = guess && !c.new_pack ? value(guess) : '';" in row
    assert "action: 'new_pack'" in row and "NEW_PACK" in row
    assert "renderNewPacks(fresh, packs, data.owners || []);" in SCRIPT
    assert "likely = all.filter(c => c.likely && !c.new_pack)" in SCRIPT
    assert "rosterPost({action: 'undo', id: c.id})" in SCRIPT
    view = _function("openPost")
    assert "action: 'hide_pack'" in view and "if (!total && canEdit)" in view


NEW_TEXTS = [
    "Possible new packs",
    "Possible new packs · 2",
    "New pack…",
    "New pack?",
    "Undone",
    "Add as new pack",
    "3 characters",
    "1 character",
    "sometimes with Varek · Alpha01",
    "Undo",
    "Added on the site · 4",
    "Remove empty pack",
    "Show removed packs · 1",
    "Only on the site: not in the forum post yet",
    "New pack name",
    "Owner",
    "Only an empty pack can be removed. Move its pilots first.",
    "Mark banned",
    "Not banned",
    "🚫 Banned",
    " · only on the site",
    "Mark player banned",
    "Player not banned",
]


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_new_pack_words_are_translated(lang):
    out = _translate(lang, NEW_TEXTS)
    for text, done in zip(NEW_TEXTS, out, strict=True):
        assert done != text, (lang, text)
    assert "Varek · Alpha01" in out[8]


async def test_admins_and_editors_mark_a_pack_banned_on_the_site(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    client = await panel_client(tmp_path, folder, clock)
    ban = {"action": "ban_pack", "owner": "Varek", "pack": "Alpha01"}
    try:
        await login(client, "viewer")
        assert (await client.post(URL, json=ban, headers=HEADERS)).status == 403
        await login(client, "boss")
        await post(client, {**ban, "pack": "Nope"}, status=400)
        await post(client, ban)
        rows = await pilots(client)
        assert rows["Alpha01"]["status"] == "banned" and rows["Alpha01"]["banned_here"]
        assert rows["Delta D13"]["status"] == "active"
        await post(client, {**ban, "action": "unban_pack"})
        rows = await pilots(client)
        assert rows["Alpha01"]["status"] == "active" and "banned_here" not in rows["Alpha01"]
    finally:
        await client.close()


def test_a_site_pack_with_a_dragged_forum_pilot_stays_on_the_post():
    # It vanished when one forum pilot was dragged into it (2026-12-04).
    view = _function("openPost")
    assert "(headings.size || mine.every(p => p.pack !== n || p.added))" in view
    assert "action: here ? 'unban_pack' : 'ban_pack'" in view
    # The post's pack list, counts and favourite ships follow the pilots on the site.
    assert "line = item[1] + packLine(item[2].trim())" in view
    assert "addSiteOnlyToList();" in view and "'Favorite ships: '" in view


async def test_a_whole_player_is_marked_banned_with_every_pack(tmp_path):
    folder, world, clock, alerts, watch = setup(tmp_path)
    client = await panel_client(tmp_path, folder, clock)
    ban = {"action": "ban_owner", "owner": "Varek"}
    try:
        await login(client, "viewer")
        assert (await client.post(URL, json=ban, headers=HEADERS)).status == 403
        await login(client, "boss")
        await post(client, {**ban, "owner": "Nobody"}, status=400)
        await post(client, {"action": "ban_pack", "owner": "Varek", "pack": "Alpha01"})
        await post(client, ban)
        rows = await pilots(client)
        assert all(r["status"] == "banned" and r["owner_banned"] for r in rows.values())
        await post(client, {**ban, "action": "unban_owner"})
        rows = await pilots(client)
        assert all(r["status"] == "active" for r in rows.values())
        review = json.loads((folder / REVIEW_FILE).read_text())
        assert review["banned_owners"] == [] and review["banned_packs"] == []
    finally:
        await client.close()
