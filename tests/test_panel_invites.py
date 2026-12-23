from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import set_user, store_at

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users
from wabot.panel_routes_auth import LOCKOUT_SECONDS
from wabot.panel_routes_users import INVITE_SECONDS

HEADERS = {"X-Wabot-Panel": "1"}
PASSWORD = "long enough password"


async def start(tmp_path, clock):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", PASSWORD, admin=True)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    (tmp_path / "panel").mkdir()
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    client.clock = clock
    return client


async def login(client, name):
    client.session.cookie_jar.clear()
    body = {"username": name, "password": PASSWORD}
    assert (await client.post("/api/login", json=body, headers=HEADERS)).status == 200


async def register(client, name, code=""):
    client.session.cookie_jar.clear()
    client.clock[0] += LOCKOUT_SECONDS  # sign-ups per address are limited
    body = {"username": name, "password": PASSWORD, "code": code}
    return await client.post("/api/register", json=body, headers=HEADERS)


async def test_invite_codes_make_one_account_each_with_their_roles(tmp_path):
    clock = [1000.0]
    client = await start(tmp_path, clock)
    try:
        await login(client, "boss")
        for wrong in (["nope"], ["live", "nope"], "live", [["live"]]):
            bad = await client.post("/api/users-invites", json={"roles": wrong}, headers=HEADERS)
            assert bad.status == 400
        made = await (
            await client.post(
                "/api/users-invites",
                json={"roles": ["fleet", "live"], "note": "Kowal"},
                headers=HEADERS,
            )
        ).json()
        code = made["code"]
        assert (
            made["invites"][0]["roles"] == ["live", "fleet"]
            and made["invites"][0]["note"] == "Kowal"
        )
        # Admins see the whole code in the list to copy it again.
        assert made["invites"][0]["code"] == code

        # Default mode is approval: a code skips it and gives the roles.
        response = await register(client, "kowal", code.lower().replace("-", ""))
        assert response.status == 200
        me = await (await client.get("/api/me")).json()
        assert me["username"] == "kowal" and [r["id"] for r in me["roles"]] == ["live", "fleet"]
        assert load_users(store_at(tmp_path / "auth.json"))["kowal"]["roles"].keys() == {
            "live",
            "fleet",
        }
        # The code works once.
        assert (await register(client, "mira", code)).status == 403
        # Without a code the account waits for approval.
        assert (await (await register(client, "mira")).json())["pending"] is True

        # "Only with an invite code": no code, no account.
        await login(client, "boss")
        body = {"mode": "code", "code": "", "code_roles": []}
        assert (await client.put("/api/users-signup", json=body, headers=HEADERS)).status == 200
        assert (await register(client, "zorya")).status == 403
        await login(client, "boss")
        second = await (
            await client.post("/api/users-invites", json={"roles": []}, headers=HEADERS)
        ).json()
        assert second["invites"][0]["roles"] == []
        # A taken login does not spend the code.
        assert (await register(client, "kowal", second["code"])).status == 409
        await login(client, "boss")
        invite_id = second["invites"][0]["id"]
        gone = await client.delete("/api/users-invites/" + invite_id, headers=HEADERS)
        assert (await gone.json())["invites"] == []
        assert (await register(client, "zorya", second["code"])).status == 403

        # Codes expire after 7 days.
        await login(client, "boss")
        third = await (
            await client.post("/api/users-invites", json={"roles": []}, headers=HEADERS)
        ).json()
        clock[0] += INVITE_SECONDS - LOCKOUT_SECONDS + 1
        assert (await register(client, "veles", third["code"])).status == 403
        options = store_at(tmp_path / "auth.json").document("options")
        assert len(options["invites"]) == 1  # expired, left out from now on

        # A shared code works many times and gives its roles, also when approval is on.
        await login(client, "boss")
        body = {"mode": "approval", "code": "cartel762", "code_roles": ["mapintel"]}
        assert (await client.put("/api/users-signup", json=body, headers=HEADERS)).status == 200
        bad = {"mode": "approval", "code": "cartel762", "code_roles": ["nope"]}
        assert (await client.put("/api/users-signup", json=bad, headers=HEADERS)).status == 400
        for name in ("perun", "dazh"):
            assert (await register(client, name, "cartel762")).status == 200
            assert load_users(store_at(tmp_path / "auth.json"))[name]["roles"].keys() == {
                "mapintel"
            }
            assert "pending" not in load_users(store_at(tmp_path / "auth.json"))[name]

        # Closed sign-up still takes a one-time code, nothing else.
        await login(client, "boss")
        body = {"mode": "off", "code": "cartel762", "code_roles": ["mapintel"]}
        assert (await client.put("/api/users-signup", json=body, headers=HEADERS)).status == 200
        closed = await (
            await client.post("/api/users-invites", json={"roles": []}, headers=HEADERS)
        ).json()
        assert (await register(client, "svarog", "cartel762")).status == 403
        assert (await register(client, "svarog")).status == 403
        assert (await register(client, "svarog", closed["code"])).status == 200

        # A code can make several accounts, then it stops.
        await login(client, "boss")
        bad = await client.post(
            "/api/users-invites", json={"roles": [], "uses": -1}, headers=HEADERS
        )
        assert bad.status == 400
        bad = await client.post(
            "/api/users-invites", json={"roles": [], "days": 400}, headers=HEADERS
        )
        assert bad.status == 400
        multi = await (
            await client.post(
                "/api/users-invites",
                json={"roles": ["mapintel"], "uses": 2, "days": 30},
                headers=HEADERS,
            )
        ).json()
        assert multi["invites"][0]["uses"] == 2 and multi["invites"][0]["used"] == 0
        assert multi["invites"][0]["expires"] - multi["invites"][0]["created"] == 30 * 86400
        for name in ("mokosh", "stribog"):
            assert (await register(client, name, multi["code"])).status == 200
            assert load_users(store_at(tmp_path / "auth.json"))[name]["roles"].keys() == {
                "mapintel"
            }
        assert (await register(client, "jarilo", multi["code"])).status == 403
        # No limit: works until it expires or an admin deletes it.
        await login(client, "boss")
        endless = await (
            await client.post("/api/users-invites", json={"roles": [], "uses": 0}, headers=HEADERS)
        ).json()
        for name in ("rod1", "rod2", "rod3"):
            assert (await register(client, name, endless["code"])).status == 200
        await login(client, "boss")
        listed = (await (await client.get("/api/users")).json())["invites"]
        assert [i["used"] for i in listed if i["code"] == endless["code"]] == [3]

        # Only admins make codes.
        await login(client, "kowal")
        assert (
            await client.post("/api/users-invites", json={"roles": []}, headers=HEADERS)
        ).status == 403
    finally:
        await client.close()
