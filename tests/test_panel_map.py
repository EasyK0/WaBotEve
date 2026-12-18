"""The Pochven map tab and the notes people pin on its systems (2026-12-01)."""

from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import store_at
from test_panel_chat import give_role
from test_panel_link import GUILD, HEADERS, login

from wabot import panel_map
from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import load_users, set_user


def test_the_map_has_27_systems_joined_in_one_piece():
    names = [name for _, name, *_ in panel_map.SYSTEMS]
    assert len(names) == len(set(names)) == 27
    assert {krai for *_, krai, _, _ in panel_map.SYSTEMS} == set(panel_map.KRAI)
    for krai in panel_map.KRAI:
        assert sum(s[2] == krai for s in panel_map.SYSTEMS) == 9
    assert all(a in names and b in names for a, b in panel_map.GATES)
    assert len({frozenset(g) for g in panel_map.GATES}) == len(panel_map.GATES) == 30
    seen, todo = set(), ["Kino"]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo += [b if a == name else a for a, b in panel_map.GATES if name in (a, b)]
    assert seen == set(names)


async def map_client(tmp_path, clock):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": [GUILD]}))
    if not load_users(store_at(tmp_path / "auth.json")):
        for name, admin in (("boss", True), ("kowal", False), ("mira", False), ("viewer", False)):
            set_user(store_at(tmp_path / "auth.json"), name, "long enough password", admin=admin)
        give_role(tmp_path, "viewer", "user")  # killboards, 7.62 list, map without notes
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        options_path=tmp_path / "panel" / "options.json",
        map_path=tmp_path / "panel" / "map-notes.json",
        show_status=lambda service: None,
        clock=lambda: clock[0],
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client


async def test_map_notes_are_shared_checked_and_expire(tmp_path):
    clock = [10_000.0]
    client = await map_client(tmp_path, clock)
    try:
        await login(client, "kowal")
        first = await (await client.get("/api/map?layout=1")).json()
        assert first["notes"] == [] and first["can_write"] is True
        assert len(first["layout"]["systems"]) == 27
        assert "layout" not in await (await client.get("/api/map")).json()

        bad = (
            {"system": "Jita", "text": "x"},
            {"system": "kino", "text": "   "},
            {"system": "kino", "text": "x" * 201},
            {"system": "kino", "text": "x", "kind": "spam"},
            {"system": "kino", "text": "x", "hours": 5},
            {"system": "kino", "text": "x", "hours": True},
        )
        for body in bad:
            response = await client.post("/api/map/notes", json=body, headers=HEADERS)
            assert response.status == 400, body
        posted = await (
            await client.post(
                "/api/map/notes",
                json={
                    "system": " kino ",
                    "kind": "hostile",
                    "text": " 2x\nLoki\t gate ",
                    "hours": 1,
                },
                headers=HEADERS,
            )
        ).json()
        note = posted["notes"][0]
        assert note["system"] == "Kino" and note["text"] == "2x Loki gate"
        assert note["until"] == 10_000 + 3600 and note["mine"] and note["can_delete"]
        version = posted["version"]
        same = await (await client.get(f"/api/map?since={version}")).json()
        assert same == {"version": version, "same": True}
        await client.post(
            "/api/map/notes",
            json={"system": "Niarja", "text": "tackle on the Raravoss gate", "hours": 0},
            headers=HEADERS,
        )

        # Everyone with the map notes removes any note (2026-12-01).
        await login(client, "mira")
        notes = (await (await client.get("/api/map")).json())["notes"]
        assert [(n["system"], n["mine"], n["can_delete"]) for n in notes] == [
            ("Kino", False, True),
            ("Niarja", False, True),
        ]
        left = await (await client.delete(f"/api/map/notes/{note['id']}", headers=HEADERS)).json()
        assert [n["system"] for n in left["notes"]] == ["Niarja"]

        # "user" sees the bare map: no notes, cannot pin or remove; "user+" sees them.
        await login(client, "viewer")
        bare = await (await client.get("/api/map?layout=1")).json()
        assert bare["notes"] == [] and bare["notes_hidden"] is True and bare["can_write"] is False
        assert len(bare["layout"]["systems"]) == 27
        response = await client.post(
            "/api/map/notes", json={"system": "Kino", "text": "x"}, headers=HEADERS
        )
        assert response.status == 403
        assert (await client.delete(f"/api/map/notes/{note['id']}", headers=HEADERS)).status == 403
        give_role(tmp_path, "viewer", "user+")
        assert len((await (await client.get("/api/map")).json())["notes"]) == 1
        give_role(tmp_path, "viewer", "user")

        # An admin previewing a role cannot write.
        await login(client, "boss")
        view = {**HEADERS, "X-Wabot-View-As": "trusted"}
        response = await client.post(
            "/api/map/notes", json={"system": "Kino", "text": "x"}, headers=view
        )
        assert response.status == 403
        gone = await client.delete(f"/api/map/notes/{note['id']}", headers=HEADERS)
        assert gone.status == 404  # already removed by mira
        assert (await client.delete("/api/map/notes/abc", headers=HEADERS)).status == 404
    finally:
        await client.close()

    # Kept on the server; a timed note is gone after its time, a kept one stays.
    saved = store_at(tmp_path / "auth.json").document("map-notes")
    assert [n["system"] for n in saved["notes"]] == ["Niarja"] and saved["next_id"] == 3
    clock[0] += 10 * 86400
    client = await map_client(tmp_path, clock)
    try:
        await login(client, "kowal")
        data = await (await client.get("/api/map")).json()
        assert [n["text"] for n in data["notes"]] == ["tackle on the Raravoss gate"]
        await client.post(
            "/api/map/notes", json={"system": "Archee", "text": "site", "hours": 6}, headers=HEADERS
        )
        clock[0] += 6 * 3600
        data = await (await client.get("/api/map")).json()
        assert [n["system"] for n in data["notes"]] == ["Niarja"]
    finally:
        await client.close()


async def test_a_system_holds_a_limited_number_of_notes(tmp_path):
    clock = [10_000.0]
    client = await map_client(tmp_path, clock)
    try:
        await login(client, "kowal")
        for i in range(panel_map.NOTES_PER_SYSTEM):
            response = await client.post(
                "/api/map/notes", json={"system": "Vale", "text": f"n{i}"}, headers=HEADERS
            )
            assert response.status == 200
            clock[0] += 7  # under the note limit of audit 5 (5A-2)
        response = await client.post(
            "/api/map/notes", json={"system": "Vale", "text": "one more"}, headers=HEADERS
        )
        assert response.status == 400
    finally:
        await client.close()


async def test_roles_saved_before_the_map_get_it_once(tmp_path):
    client = await map_client(tmp_path, [10_000.0])
    options = {"roles": {"user": {"tabs": ["kills"]}, "scout": {"tabs": ["live"]}}}
    (tmp_path / "panel").mkdir(exist_ok=True)
    (tmp_path / "panel" / "options.json").write_bytes(json_bytes(options))
    try:
        await login(client, "boss")
        roles = (await (await client.get("/api/roles")).json())["roles"]
        assert roles["user"]["tabs"] == ["map", "kills"]
        assert roles["scout"]["tabs"] == ["live", "map", "mapnotes"]
        # Once saved, an admin's choice stays, even without the map.
        body = {"roles": {"user": {"tabs": ["kills"]}, "scout": {"tabs": ["live"]}}}
        saved = (await (await client.put("/api/roles", json=body, headers=HEADERS)).json())["roles"]
        assert saved["user"]["tabs"] == ["kills"] and saved["scout"]["tabs"] == ["live"]
    finally:
        await client.close()
