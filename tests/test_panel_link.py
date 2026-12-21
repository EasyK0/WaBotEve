import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from aiohttp.test_utils import TestClient, TestServer
from page_source import STATIC, page_script, page_styles
from panel_accounts import store_at

from wabot import panel_link
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_bridge import LINK_TRIES, PanelBridge
from wabot.panel_core import PANEL, set_user
from wabot.panel_routes_site import ACTIONS_PER_MINUTE
from wabot.repository import Repository

GUILD = "111111111111111111"
HEADERS = {"X-Wabot-Panel": "1"}


# The bot's side --------------------------------------------------------------


def make_bridge(folder, clock, member=None):
    guild = Mock()
    guild.id = int(GUILD)
    guild.get_member.return_value = member
    guild.fetch_member = AsyncMock(side_effect=discord.NotFound(Mock(status=404), "x"))
    client = Mock()
    client.get_guild.side_effect = lambda gid: guild if gid == int(GUILD) else None
    board = Mock()
    board.web_action = AsyncMock(return_value=(True, "Reported Kino."))
    return PanelBridge(client, board, folder, clock=lambda: clock[0]), board


def write_code(folder, code, user, expires):
    codes = panel_link.read_json(folder / panel_link.CODES_FILE)
    codes[panel_link.code_hash(code)] = {"user": user, "expires": expires}
    panel_link.write_json(folder / panel_link.CODES_FILE, codes)


def test_codes_are_readable_and_normalized():
    code = panel_link.new_code()
    assert len(code) == 9 and code[4] == "-"
    assert panel_link.normalize_code(" " + code.lower().replace("-", "") + " ") == code
    assert panel_link.code_hash(code.lower()) == panel_link.code_hash(code)
    assert panel_link.normalize_code("ABC") == ""


def test_link_only_with_a_fresh_code_and_once(tmp_path):
    clock = [1000.0]
    bridge, _ = make_bridge(tmp_path, clock)
    write_code(tmp_path, "ABCD-2345", "kowal", 1600)
    write_code(tmp_path, "WXYZ-6789", "mira", 900)  # expired
    assert "wrong or expired" in bridge.link(5, "Mira", GUILD, "WXYZ-6789")
    text = bridge.link(7, "Kowal", GUILD, "abcd2345")
    assert "Linked" in text and "kowal" in text
    link = panel_link.link_of(tmp_path, "kowal")
    assert link["discord_id"] == "7" and link["name"] == "Kowal"
    # The code cannot be used again, not even by someone else.
    assert "wrong or expired" in bridge.link(8, "Thief", GUILD, "ABCD-2345")
    assert panel_link.link_of(tmp_path, "kowal")["discord_id"] == "7"
    # One Discord user belongs to one panel account.
    write_code(tmp_path, "QQQQ-2222", "second", 1600)
    bridge.link(7, "Kowal", GUILD, "QQQQ-2222")
    assert panel_link.link_of(tmp_path, "kowal") is None
    assert panel_link.link_of(tmp_path, "second")["discord_id"] == "7"


def test_too_many_wrong_codes_stop_link_for_a_while(tmp_path):
    clock = [1000.0]
    bridge, _ = make_bridge(tmp_path, clock)
    write_code(tmp_path, "ABCD-2345", "kowal", 5000)
    for _ in range(LINK_TRIES):
        bridge.link(9, "Guess", GUILD, "AAAA-AAAA")
    assert "Too many" in bridge.link(9, "Guess", GUILD, "ABCD-2345")
    clock[0] += 16 * 60
    assert "Linked" in bridge.link(9, "Guess", GUILD, "ABCD-2345")


async def test_requests_run_as_the_linked_member_only(tmp_path):
    clock = [1000.0]
    member = SimpleNamespace(id=7, display_name="Kowal")
    bridge, board = make_bridge(tmp_path, clock, member)
    actions = tmp_path / panel_link.ACTIONS_DIR
    results = tmp_path / panel_link.RESULTS_DIR

    def request(request_id, user, **body):
        panel_link.write_json(
            actions / f"{request_id}.json",
            {"user": user, "guild_id": GUILD, "created_at": clock[0], **body},
        )

    def result(request_id):
        return json.loads((results / f"{request_id}.json").read_text())

    request("a" * 16, "kowal", action="report", system="kino")
    await bridge.process()
    assert result("a" * 16) == {"ok": False, "message": result("a" * 16)["message"], "at": 1000}
    assert "Link your Discord" in result("a" * 16)["message"]
    board.web_action.assert_not_awaited()

    write_code(tmp_path, "ABCD-2345", "kowal", 1600)
    bridge.link(7, "Kowal", GUILD, "ABCD-2345")
    request("b" * 16, "kowal", action="report", system="kino")
    request("../../evil", "kowal", action="report", system="kino")
    await bridge.process()
    assert result("b" * 16)["ok"] is True
    guild_id, used_member, sent = board.web_action.call_args.args
    assert guild_id == GUILD and used_member is member and sent["system"] == "kino"
    assert list(actions.glob("*.json")) == []

    # Stale requests (bot was off) are not acted on.
    request("c" * 16, "kowal", action="claim", site_id=1)
    clock[0] += 600
    await bridge.process()
    assert "not running" in result("c" * 16)["message"]
    assert board.web_action.await_count == 1

    # A member who left the server cannot act.
    bridge.client.get_guild(int(GUILD)).get_member.return_value = None
    request("d" * 16, "kowal", action="claim", site_id=1)
    await bridge.process()
    assert "not a member" in result("d" * 16)["message"]

    request("e" * 16, "kowal", action="unlink")
    await bridge.process()
    assert result("e" * 16)["ok"] and panel_link.link_of(tmp_path, "kowal") is None

    clock[0] += 3600
    bridge._prune()
    assert list(results.glob("*.json")) == [] or all(
        clock[0] - path.stat().st_mtime <= panel_link.RESULT_SECONDS
        for path in results.glob("*.json")
    )


# The panel's side --------------------------------------------------------------


async def panel_client(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    site, _ = await repo.report_board_site(
        guild_id=GUILD,
        channel_id="6",
        system="kino",
        finder_id="1",
        finder_name="Finder",
        now=1000,
        cooldown=0,
    )
    await repo.claim_board_site(site.id, "7", "Kowal", 1100)
    await repo.close()
    config = {
        "guild_ids": [GUILD],
        "servers": [
            {
                "id": GUILD,
                "name": "Test",
                "features": {"timers": True, "market": False, "pvp": False},
                "market": {"channel_id": None},
                "site_board": {
                    "channel_id": "222222222222222222",
                    "timer_channel_id": "333333333333333333",
                    "roles": {"kino": "441", "niarja": "442", "archee": "443"},
                },
            }
        ],
    }
    (tmp_path / "config.json").write_bytes(json_bytes(config))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    set_user(store_at(tmp_path / "auth.json"), "kowal", "long enough password", admin=False)
    set_user(store_at(tmp_path / "auth.json"), "mira", "long enough password", admin=False)
    folder = tmp_path / "panel"
    folder.mkdir()
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        database_path=tmp_path / "bot.sqlite3",
        link_folder=folder,
        roster_path=folder / "roster.txt",
        show_status=lambda service: None,
        clock=lambda: 1200.0,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client, folder, site.id


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": "long enough password"}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def test_a_late_bot_answer_is_not_reported_as_a_failure(tmp_path):
    client, folder, site_id = await panel_client(tmp_path)
    panel = client.server.app[PANEL]
    clock = [1200.0]
    panel.clock = lambda: clock[0]
    panel_link.write_json(
        folder / panel_link.LINKS_FILE, {"kowal": {"discord_id": "7", "name": "Kowal"}}
    )
    try:
        await login(client, "kowal")
        body = {"action": "gone", "site_id": site_id}
        request_id = (await (await client.post("/api/site", json=body, headers=HEADERS)).json())[
            "id"
        ]
        clock[0] += panel_link.ACTION_SECONDS + 11
        result = await (await client.get(f"/api/site/{request_id}")).json()
        # The bot may still finish an action it picked up just in time.
        assert result["done"] and "did not answer" not in result["message"]
        assert result["message"] == "The bot has not answered yet. Check Discord in a moment."
    finally:
        await client.close()


async def test_panel_codes_actions_and_results(tmp_path):
    client, folder, site_id = await panel_client(tmp_path)
    try:
        await login(client, "kowal")
        status = await (await client.get("/api/discord")).json()
        assert status == {
            "available": True,
            "bot": True,
            "linked": None,
            "nolink": False,
            "board_name": "kowal",
        }
        # Not linked: no buttons, and actions are refused.
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["board"] and not live["linked"] and not live["actions"]
        response = await client.post(
            "/api/site", json={"action": "report", "system": "kino"}, headers=HEADERS
        )
        assert response.status == 403

        code = (await (await client.post("/api/discord/code", headers=HEADERS)).json())["code"]
        stored = panel_link.read_json(folder / panel_link.CODES_FILE)
        assert code not in json.dumps(stored)
        assert stored[panel_link.code_hash(code)]["user"] == "kowal"
        # The bot links it (it writes the links file).
        panel_link.write_json(
            folder / panel_link.LINKS_FILE, {"kowal": {"discord_id": "7", "name": "Kowal"}}
        )
        assert (await (await client.get("/api/discord")).json())["linked"]["name"] == "Kowal"

        live = (await (await client.get("/api/overview")).json())["data"]
        active = live["site"]["active"]
        assert live["actions"] and active["id"] == site_id and active["mine"] is True
        assert active["found_mine"] is False  # reported by Discord user 1
        assert "claimer_id" not in json.dumps(live) and "finder_id" not in json.dumps(live)

        bad = [
            {"action": "launch"},
            {"action": "report", "system": "jita"},
            {"action": "claim", "site_id": "1"},
            {"action": "done", "site_id": site_id, "payout": "soon"},
        ]
        for body in bad:
            assert (await client.post("/api/site", json=body, headers=HEADERS)).status == 400
        body = {"action": "done", "site_id": site_id, "payout": "20:20"}
        request_id = (await (await client.post("/api/site", json=body, headers=HEADERS)).json())[
            "id"
        ]
        queued = panel_link.read_json(folder / panel_link.ACTIONS_DIR / f"{request_id}.json")
        assert queued == {**body, "guild_id": GUILD, "user": "kowal", "created_at": 1200.0}
        assert live["admin"] is False
        assert (await (await client.get(f"/api/site/{request_id}")).json()) == {"done": False}
        panel_link.write_json(
            folder / panel_link.RESULTS_DIR / f"{request_id}.json",
            {"ok": True, "message": "Recorded."},
        )

        # Another account cannot read someone else's result.
        await login(client, "mira")
        assert (await client.get(f"/api/site/{request_id}")).status == 404
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["site"]["active"]["mine"] is False
        await login(client, "kowal")
        result = await (await client.get(f"/api/site/{request_id}")).json()
        assert result == {"done": True, "ok": True, "message": "Recorded."}
        assert (await client.get("/api/site/../../etc")).status == 404

        unlink = await (await client.post("/api/discord/unlink", headers=HEADERS)).json()
        queued = panel_link.read_json(folder / panel_link.ACTIONS_DIR / f"{unlink['id']}.json")
        assert queued["action"] == "unlink" and queued["user"] == "kowal"

        for _ in range(ACTIONS_PER_MINUTE - 2):
            await client.post(
                "/api/site", json={"action": "report", "system": "kino"}, headers=HEADERS
            )
        response = await client.post(
            "/api/site", json={"action": "report", "system": "kino"}, headers=HEADERS
        )
        assert response.status == 429

    finally:
        await client.close()


async def test_panel_without_a_bot_folder_offers_nothing(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        folder.rmdir()
        await login(client, "kowal")
        assert (await (await client.get("/api/discord")).json())["available"] is False
        assert (await client.post("/api/discord/code", headers=HEADERS)).status == 503
    finally:
        await client.close()


# The 7.62 forum ------------------------------------------------------------------


def aiter(items):
    async def gen(*args, **kwargs):
        for item in items:
            yield item

    return gen


def forum(posts, archived=(), cached=True):
    channel = Mock(spec=discord.ForumChannel)
    channel.id = 77
    threads = []
    for title, texts in posts:
        thread = Mock()
        thread.id = len(threads) + 1
        thread.parent_id = 77
        thread.name = title
        thread.history = aiter(
            [SimpleNamespace(content=t, embeds=[], attachments=[]) for t in texts]
            + [
                SimpleNamespace(
                    content=title + " (renamed)",
                    embeds=[],
                    attachments=[],
                    type=discord.MessageType.channel_name_change,
                )
            ]
        )
        threads.append(thread)
    other = Mock(id=99, parent_id=5)
    channel.threads = threads if cached else []
    channel.guild = Mock()
    channel.guild.active_threads = AsyncMock(return_value=([] if cached else threads) + [other])
    channel.archived_threads = aiter(list(archived))
    return channel


async def test_read_forum_collects_posts_and_spots_missing_text():
    from wabot.panel_bridge import read_forum
    from wabot.panel_data import names_in_text

    client = Mock()
    client.get_channel.return_value = forum(
        [("7.62 roster", ["**Members**\n- Example Pilot\n- Mr Toad lIllllIlll", "Second Pilot"])]
    )
    data = await read_forum(client, 5, 100.0)
    assert data["error"] is None and data["threads"][0]["title"] == "7.62 roster"
    assert names_in_text(data["threads"][0]["text"]) == [
        "Members",
        "Example Pilot",
        "Mr Toad lIllllIlll",
        "Second Pilot",
    ]
    # Without a gateway (wabot-cli) the open posts come from the guild's active threads.
    client.get_channel.return_value = forum([("roster", ["Kowal"])], cached=False)
    data = await read_forum(client, 5, 100.0)
    assert [t["text"] for t in data["threads"]] == ["Kowal"] and data["error"] is None
    client.get_channel.return_value = forum([])
    assert "no posts" in (await read_forum(client, 5, 100.0))["error"]
    client.get_channel.return_value = forum([("roster", ["", ""])])
    data = await read_forum(client, 5, 100.0)
    assert "Message Content Intent" in data["error"]
    client.get_channel.return_value = None
    client.fetch_channel = AsyncMock(side_effect=discord.NotFound(Mock(status=404), "x"))
    assert "cannot find" in (await read_forum(client, 5, 100.0))["error"]


async def test_bridge_syncs_the_forum_when_asked_and_every_15_minutes(tmp_path):
    clock = [1000.0]
    bridge, _ = make_bridge(tmp_path, clock)
    bridge.client.get_channel = Mock(return_value=forum([("roster", ["Kowal"])]))
    await bridge.sync_roster()
    assert not (tmp_path / panel_link.ROSTER_FORUM_FILE).exists()  # no forum chosen
    panel_link.write_json(
        tmp_path / panel_link.ROSTER_SOURCE_FILE, {"channel_id": "123", "requested_at": 999}
    )
    await bridge.sync_roster()
    data = panel_link.read_json(tmp_path / panel_link.ROSTER_FORUM_FILE)
    assert data["threads"] == [{"id": "1", "title": "roster", "text": "Kowal"}]
    assert data["channel_id"] == "123"
    bridge.client.get_channel.return_value = forum([("roster", ["Kowal\nMira"])])
    await bridge.sync_roster()
    assert "Mira" not in json.dumps(panel_link.read_json(tmp_path / panel_link.ROSTER_FORUM_FILE))
    panel_link.write_json(
        tmp_path / panel_link.ROSTER_SOURCE_FILE, {"channel_id": "123", "requested_at": 1001}
    )
    clock[0] = 1002
    await bridge.sync_roster()
    assert "Mira" in json.dumps(panel_link.read_json(tmp_path / panel_link.ROSTER_FORUM_FILE))


async def test_panel_merges_the_forum_list_with_extra_names(tmp_path):
    client, folder, _ = await panel_client(tmp_path)
    try:
        await login(client, "boss")
        bad = await client.put(
            "/api/admin-roster-forum", json={"channel_id": "abc"}, headers=HEADERS
        )
        assert bad.status == 400
        ok = await client.put(
            "/api/admin-roster-forum", json={"channel_id": "123456789012345678"}, headers=HEADERS
        )
        assert ok.status == 200
        source = panel_link.read_json(folder / panel_link.ROSTER_SOURCE_FILE)
        assert source["channel_id"] == "123456789012345678"
        panel_link.write_json(
            folder / panel_link.ROSTER_FORUM_FILE,
            {
                "fetched_at": 1100,
                "error": None,
                "threads": [{"title": "7.62", "text": "Members\nKowal\nMira"}],
            },
        )
        await client.put("/api/admin-roster", json={"text": "Extra Pilot"}, headers=HEADERS)
        data = await (await client.get("/api/roster")).json()
        names = [p["name"] for p in data["pilots"]]
        # Without ESI here no forum name has an ID, so only the typed name shows.
        assert names == ["Extra Pilot"] and data["manual"] == ["Extra Pilot"]
        assert data["forum"]["posts"][0]["title"] == "7.62" and data["forum"]["fetched_at"] == 1100
    finally:
        await client.close()


def test_forum_names_reads_multibox_pack_lines():
    from wabot.panel_data import forum_names, pack_names

    post = (
        "# Stripe\n**Accounts: 12 | Packs: 1**\n**Pack list:**\n"
        "- stripe IllIIlll: 12 accounts, Corp, peak 14–20 EVE time\n"
        "## Pack stripe IllIIlll (12 accounts)\n"
        "- **Barghest** (10), also **Raven**: Stripe IIIIillI, stripe IIllIllI\n"
        "- **Loki** (1): stripeIIllIIll\n"
        "- **Example Pack V** (<#123456789012345679>): 17 accounts, last killmail 2026-08-05\n"
    )
    summary = "# Summary of all packs\n- Each owner has one thread\nInactive packs\n"
    assert pack_names(post) == ["Stripe IIIIillI", "stripe IIllIllI", "stripeIIllIIll"]
    # With pack posts on the forum, the other posts add no stray lines as names.
    assert forum_names([summary, post, post]) == pack_names(post)
    # A plain list (one name per line) still works.
    assert forum_names(["- Example Pilot\n- Second Pilot"]) == ["Example Pilot", "Second Pilot"]


async def test_a_code_links_once_even_after_unlink(tmp_path):
    """Audit B8."""
    clock = [1000.0]
    bridge, _ = make_bridge(tmp_path, clock)
    write_code(tmp_path, "ABCD-2345", "kowal", 1600)
    assert "Linked" in bridge.link(7, "Kowal", GUILD, "ABCD-2345")
    await bridge.handle({"action": "unlink", "user": "kowal", "guild_id": GUILD})
    assert "wrong or expired" in bridge.link(7, "Kowal", GUILD, "ABCD-2345")


def test_the_bot_writes_a_heartbeat_the_panel_reads(tmp_path):
    """Fix plan, package 5: no site actions pile up for a bot that is off."""
    clock = [1000.0]
    bridge, _ = make_bridge(tmp_path, clock)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        link_folder=tmp_path,
        clock=lambda: clock[0],
    )
    assert panel.bot_alive()  # a bot from before the heartbeat
    bridge.heartbeat()
    assert panel.bot_alive()
    clock[0] += panel_link.HEARTBEAT_STALE_SECONDS + 1
    assert not panel.bot_alive()
    bridge.heartbeat()
    assert panel.bot_alive()


# Site bugged (2026-12-03) ---------------------------------------------------


def test_bridge_keeps_the_latest_bug_per_server(tmp_path):
    clock = [20000.0]
    bridge, board = make_bridge(tmp_path, clock)
    assert board.on_bug == bridge.record_bug
    old = {"site_id": 1, "system": "kino", "by": "Old", "at": 1}
    panel_link.write_json(tmp_path / panel_link.BUGS_FILE, {"999": old, "5": "junk"})
    bridge.record_bug(SimpleNamespace(id=3, guild_id=GUILD, system="archee"), "Scout")
    saved = panel_link.read_json(tmp_path / panel_link.BUGS_FILE)
    assert saved == {GUILD: {"site_id": 3, "system": "archee", "by": "Scout", "at": 20000}}


def test_bridge_knows_who_is_trusted_on_the_panel(tmp_path):
    bridge, board = make_bridge(tmp_path, [1000.0])
    assert board.trusted == bridge.trusted
    assert bridge.trusted("7") is False  # no file yet
    panel_link.write_json(
        tmp_path / panel_link.LINKS_FILE,
        {"kowal": {"discord_id": "7"}, "mira": {"discord_id": "8"}},
    )
    panel_link.write_json(tmp_path / panel_link.BUG_RIGHTS_FILE, {"users": ["kowal"]})
    assert bridge.trusted("7") is True
    assert bridge.trusted("8") is False and bridge.trusted("9") is False
    panel_link.write_json(tmp_path / panel_link.BUG_RIGHTS_FILE, {"users": "kowal"})
    assert bridge.trusted("7") is False


async def test_panel_accepts_bugged_and_live_shows_the_notice(tmp_path):
    client, folder, site_id = await panel_client(tmp_path)
    try:
        panel_link.write_json(
            folder / panel_link.LINKS_FILE, {"kowal": {"discord_id": "7", "name": "Kowal"}}
        )
        await login(client, "kowal")
        body = {"action": "bugged", "site_id": site_id}
        response = await client.post("/api/site", json=body, headers=HEADERS)
        assert response.status == 200
        request_id = (await response.json())["id"]
        queued = panel_link.read_json(folder / panel_link.ACTIONS_DIR / f"{request_id}.json")
        assert queued["action"] == "bugged" and queued["trusted"] is True
        assert panel_link.is_valid_request(queued)

        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["site"]["bugged"] is None and live["can_bug"] is True
        # The bot wrote the file at 1150 (the panel's clock says 1200).
        bug = {"site_id": site_id, "system": "kino", "by": "Kowal", "at": 1150}
        panel_link.write_json(folder / panel_link.BUGS_FILE, {GUILD: bug})
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["site"]["bugged"] == {"system": "kino", "by": "Kowal", "at": 1150}
        # A site reported after the bug (found at 1000 > 900) hides the notice.
        bug["at"] = 900
        panel_link.write_json(folder / panel_link.BUGS_FILE, {GUILD: bug})
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["site"]["bugged"] is None
        # So does age, and junk in the file is ignored.
        for entry in (
            {**bug, "at": 1200 - panel_link.BUG_NOTICE_SECONDS},
            {"system": "jita", "by": "x", "at": 1150},
            {"system": "kino", "by": 5, "at": 1150},
            "junk",
        ):
            panel_link.write_json(folder / panel_link.BUGS_FILE, {GUILD: entry})
            live = (await (await client.get("/api/overview")).json())["data"]
            assert live["site"]["bugged"] is None
    finally:
        await client.close()


def test_page_has_a_separate_confirmed_bug_button_and_translations():
    script = page_script()
    assert "function bugZone(active)" in script and ".sitebug {" in page_styles()
    assert "if (live.can_bug && active" in script  # only Trusted and higher see it
    # The first click only asks; the action goes out from the Yes button.
    zone = script.split("function bugZone(active)")[1].split("\n}\n")[0]
    before, after = zone.split("const asking")
    assert "siteAction" not in before
    assert "siteAction({action: 'bugged'" in after and "setTimeout(closed, 15000)" in after
    for lang in ("ru", "zh"):
        words = json.loads((STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        for key in (
            "⚠️ Site bugged",
            "Yes, it is bugged",
            "Cancel",
            "Is the {0} site bugged? It is taken off the board, nothing is recorded, and "
            "Discord is told.",
            "Site bugged · {0}",
            "Bugged",
            "marked at {0} by {1} · report the next site when it spawns",
            "Marked the {0} site as bugged and took it off the board. Nothing was recorded; "
            "the channel was told.",
            "{0} is running this site. Only they or a moderator can mark it bugged.",
            "Only Trusted and higher can mark a site bugged.",
        ):
            assert key in words, (lang, key)
            assert words[key].count("{") == key.count("{")


async def test_only_trusted_and_higher_mark_a_site_bugged(tmp_path, monkeypatch):
    from wabot.panel_core import ROLE_TABS, load_users, save_users

    # A role that sees Live but not every tab, like User with Live added: not Trusted.
    real_roles = Panel.roles
    monkeypatch.setattr(
        Panel, "roles", lambda self: {**real_roles(self), "scout": {"tabs": ["live", "kills"]}}
    )
    client, folder, site_id = await panel_client(tmp_path)
    try:
        users = load_users(store_at(tmp_path / "auth.json"))
        users["mira"]["role"] = "scout"
        save_users(store_at(tmp_path / "auth.json"), users)
        await login(client, "boss")
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["can_bug"] is True  # an admin
        saved = panel_link.read_json(folder / panel_link.BUG_RIGHTS_FILE)
        assert saved == {"users": ["boss", "kowal"]}  # kowal: Trusted by default

        panel_link.write_json(
            folder / panel_link.LINKS_FILE, {"mira": {"discord_id": "8", "name": "Mira"}}
        )
        await login(client, "mira")
        live = (await (await client.get("/api/overview")).json())["data"]
        assert live["can_bug"] is False
        body = {"action": "bugged", "site_id": site_id}
        response = await client.post("/api/site", json=body, headers=HEADERS)
        assert response.status == 403
        assert "Trusted" in (await response.json())["error"]
        assert not list((folder / panel_link.ACTIONS_DIR).glob("*.json"))
        # Other buttons still work for her.
        body = {"action": "gone", "site_id": site_id}
        assert (await client.post("/api/site", json=body, headers=HEADERS)).status == 200
    finally:
        await client.close()
    assert Panel.trusted_up((None, ()))
    assert Panel.trusted_up(("trusted+", ROLE_TABS + ("nolink",)))


async def test_the_bug_rights_follow_a_role_change_or_removal_at_once(tmp_path):
    """Nobody needs to open Live first: a demoted or removed account loses Site bugged."""
    client, folder, _ = await panel_client(tmp_path)
    path = folder / panel_link.BUG_RIGHTS_FILE
    try:
        await login(client, "boss")
        put = await client.put("/api/users/kowal/role", json={"role": "user"}, headers=HEADERS)
        assert put.status == 200
        assert panel_link.read_json(path) == {"users": ["boss", "mira"]}
        assert (await client.delete("/api/users/mira", headers=HEADERS)).status == 200
        assert panel_link.read_json(path) == {"users": ["boss"]}
    finally:
        await client.close()


async def test_the_bug_rights_are_worked_out_again_only_after_a_change(tmp_path, monkeypatch):
    """Every Live overview checks site-bug-rights.json; it reads all accounts only when
    the panel database changed since the last check (load test 2026-12-18)."""
    from wabot.panel_core import load_users, save_users

    client, folder, _ = await panel_client(tmp_path)
    counted = []
    real = Panel.bug_rights
    monkeypatch.setattr(Panel, "bug_rights", lambda self: counted.append(1) or real(self))
    try:
        await login(client, "boss")
        for _ in range(3):
            assert (await client.get("/api/overview")).status == 200
        assert len(counted) == 1
        users = load_users(store_at(tmp_path / "auth.json"))
        users["kowal"]["role"] = "user"
        save_users(store_at(tmp_path / "auth.json"), users)
        assert (await client.get("/api/overview")).status == 200
        assert len(counted) == 2
        saved = panel_link.read_json(folder / panel_link.BUG_RIGHTS_FILE)
        assert saved == {"users": ["boss", "mira"]}  # kowal is a User now
    finally:
        await client.close()
    assert not Panel.trusted_up(("user", ("kills", "list762", "map")))
