"""The panel's own database (2.0.0): accounts, logins, chats and the small panel-only
files are read in once from the old JSON files, which stay as they were."""

import json
import os
import sqlite3
import stat

import pytest
from aiohttp.test_utils import TestClient, TestServer
from panel_accounts import roles_of, set_user

from wabot import panel as panel_module
from wabot import panel_core
from wabot.desktop_support import json_bytes
from wabot.market_config import MarketSettings
from wabot.panel import Panel, create_app
from wabot.panel_core import check_password, hash_password, load_users, save_users
from wabot.panel_market import MarketWatch
from wabot.panel_ops import Ops
from wabot.panel_store import STORE_NAME, NewerDatabase, PanelStore

HEADERS = {"X-Wabot-Panel": "1"}


def make(tmp_path, clock=lambda: 1000.0):
    folder = tmp_path / "panel"
    return Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "panel-auth.json",
        store_path=folder / STORE_NAME,
        control_path=folder / "request",
        sessions_path=folder / "sessions.json",
        chat_path=folder / "chat.json",
        map_chat_path=folder / "map-chat.json",
        show_status=lambda service: None,
        clock=clock,
    )


def test_old_files_are_read_in_once_and_left_as_they_were(tmp_path):
    folder = tmp_path / "panel"
    folder.mkdir()
    (folder / "sessions.json").write_text(
        json.dumps({"abc": ["boss", 5000.0, True], "old": ["bob", 10.0, False]})
    )
    messages = [{"id": 1, "text": "o7", "user": "boss", "at": 900.0}]
    (folder / "chat.json").write_text(
        json.dumps({"version": 4, "next_id": 2, "messages": messages})
    )
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    panel = make(tmp_path)
    assert panel._sessions() == {"abc": ("boss", 5000.0, True)}
    assert panel.chat("live")["messages"] == messages
    assert panel.chat("live")["version"] == 4
    # Untouched, so 1.29.0 still finds them after a downgrade.
    assert {path.name: path.read_bytes() for path in folder.glob("*.json*")} == before
    # Never read again: also not once every login is gone and the chat was cleared.
    panel.end_sessions("boss")
    panel.chat("live")["messages"] = []
    panel._save_chat("live")
    again = make(tmp_path)
    assert again._sessions() == {}
    assert again.chat("live")["messages"] == []
    assert again.chat("live")["next_id"] == 2
    assert again.chat("map")["messages"] == []
    rows = sqlite3.connect(folder / STORE_NAME).execute("SELECT file, source FROM imports")
    assert sorted(rows) == [
        ("chat.json", str(folder / "chat.json")),
        ("sessions.json", str(folder / "sessions.json")),
    ]


def test_a_database_moved_aside_reads_the_old_files_again(tmp_path):
    """Restoring a backup of 1.29.0 onto 2.0.0: the files are read in again only into a
    database that has no record of them (docs/web-panel.md)."""
    folder = tmp_path / "panel"
    folder.mkdir()
    (folder / "sessions.json").write_text(json.dumps({"abc": ["boss", 5000.0, True]}))
    first = make(tmp_path)
    first._sessions()
    (folder / "sessions.json").write_text(json.dumps({"xyz": ["bob", 6000.0, False]}))
    second = make(tmp_path)
    assert second._sessions() == {"abc": ("boss", 5000.0, True)}
    first.store.close()  # Windows cannot move a file that is still open
    second.store.close()
    for path in folder.glob(STORE_NAME + "*"):
        path.rename(tmp_path / path.name)
    assert make(tmp_path)._sessions() == {"xyz": ("bob", 6000.0, False)}


def test_a_damaged_chat_file_is_read_from_its_last_good_copy(tmp_path, caplog):
    """As 1.29.0 read chat.json, map-chat.json and map-notes.json (`.bak`)."""
    folder = tmp_path / "panel"
    folder.mkdir()
    messages = [{"id": 3, "text": "o7", "user": "boss", "at": 900.0}]
    (folder / "map-chat.json").write_text('{"messages": [')
    (folder / "map-chat.json.bak").write_text(json.dumps({"version": 2, "messages": messages}))
    assert make(tmp_path).chat("map")["messages"] == messages
    assert "last good copy" in caplog.text
    assert (folder / "map-chat.json").read_text() == '{"messages": ['


def test_a_saved_chat_writes_only_the_changed_rows(tmp_path):
    panel = make(tmp_path)
    chat = panel.chat("map")
    chat["messages"] += [{"id": i, "text": f"m{i}", "at": float(i)} for i in (1, 2, 3)]
    chat["next_id"] = 4
    panel._save_chat("map")
    store = PanelStore(tmp_path / "panel" / STORE_NAME)
    changes = store.db.total_changes
    chat["messages"][1]["text"] = "edited"
    del chat["messages"][0]
    panel._save_chat("map")
    assert [m["text"] for m in store.chat("map")["messages"]] == ["edited", "m3"]
    assert store.chat("map")["version"] == 2
    assert store.db.total_changes == changes  # another connection's writes are not counted
    rows = store.db.execute("SELECT id FROM chat_messages WHERE room = 'map'").fetchall()
    assert rows == [(2,), (3,)]


def test_the_database_is_in_wal_mode_with_a_version(tmp_path):
    make(tmp_path)._sessions()
    db = sqlite3.connect(tmp_path / "panel" / STORE_NAME)
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA user_version").fetchone()[0] >= 1


def test_a_panel_without_a_store_path_keeps_its_database_next_to_the_accounts(tmp_path):
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "panel-auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    assert panel.store.path == tmp_path / STORE_NAME
    panel.chat("live")["messages"].append({"id": 1, "text": "hi", "at": 1.0})
    panel._save_chat("live")
    assert PanelStore(tmp_path / STORE_NAME).chat("live")["messages"][0]["text"] == "hi"


def test_a_database_in_memory_still_works():
    store = PanelStore(None)
    set_user(store, "boss", "long enough password")
    assert load_users(store)["boss"]["admin"] is True
    store.save_document("options", {"signup": "open"})
    assert store.document("options") == {"signup": "open"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_the_database_holds_password_hashes_so_only_its_owner_reads_it(tmp_path):
    previous = os.umask(0o022)  # the command line's umask, not the service's 077
    try:
        set_user(PanelStore(tmp_path / STORE_NAME), "boss", "long enough password")
    finally:
        os.umask(previous)
    assert stat.S_IMODE((tmp_path / STORE_NAME).stat().st_mode) == 0o600


# Accounts ----------------------------------------------------------------------------


def test_the_accounts_file_is_read_in_once(tmp_path):
    first = hash_password("long enough password")
    accounts = {"boss": {**first, "admin": True}, "pilot": {**first, "admin": False, "lang": "pl"}}
    (tmp_path / "panel-auth.json").write_bytes(json_bytes({"users": accounts}))
    panel = make(tmp_path)
    # The one role it had is now several (panel_old_roles).
    moved = load_users(panel.store)
    assert moved["boss"].pop("roles") == {}
    assert list(moved["pilot"].pop("roles")) == ["mapintel", "live", "stats"]
    assert moved == accounts
    # Left as it is: 1.29.0 (and its install.sh) still find it after a downgrade.
    assert (tmp_path / "panel-auth.json").read_bytes() == json_bytes({"users": accounts})
    assert not (tmp_path / "panel-auth.json.migrated").exists()
    # Kept in the database: a new panel process finds the accounts there.
    users = load_users(make(tmp_path).store)
    assert users == load_users(panel.store)
    del users["pilot"]
    save_users(panel.store, users)
    assert list(load_users(make(tmp_path).store)) == ["boss"]  # not read in again


def test_a_damaged_accounts_file_is_not_marked_as_read(tmp_path, caplog):
    """install.sh stops on it instead of making a new admin (docs/web-panel.md)."""
    (tmp_path / "panel-auth.json").write_text('{"users": {"boss"')
    store = make(tmp_path).store
    assert load_users(store) == {}
    assert "panel-auth.json not imported" in caplog.text
    assert not store.imported(tmp_path / "panel-auth.json")
    accounts = {"boss": {**hash_password("long enough password"), "admin": True}}
    (tmp_path / "panel-auth.json").write_bytes(json_bytes({"users": accounts}))  # repaired
    assert load_users(make(tmp_path).store) == {"boss": {**accounts["boss"], "roles": {}}}


def test_an_old_accounts_file_never_overwrites_the_accounts_in_the_database(tmp_path, caplog):
    set_user(make(tmp_path).store, "boss", "long enough password")
    stale = {"users": {"ghost": {**hash_password("long enough password"), "admin": True}}}
    (tmp_path / "panel-auth.json").write_bytes(json_bytes(stale))
    assert list(load_users(make(tmp_path).store)) == ["boss"]
    assert (tmp_path / "panel-auth.json").exists()  # left for a person to look at
    assert "has accounts already" in caplog.text


def test_saving_the_accounts_writes_only_the_changed_rows(tmp_path):
    store = make(tmp_path).store
    for name in ("boss", "pilot", "scout"):
        set_user(store, name, "long enough password")
    users = load_users(store)
    users["pilot"]["lang"] = "pl"
    del users["scout"]
    before = store.db.total_changes
    save_users(store, users)
    assert store.db.total_changes - before == 2  # one update, one delete
    rows = store.db.execute("SELECT name FROM accounts ORDER BY name").fetchall()
    assert rows == [("boss",), ("pilot",)]
    assert load_users(store)["pilot"]["lang"] == "pl"


def test_callers_get_copies_and_see_what_the_command_line_wrote(tmp_path):
    panel = make(tmp_path)
    set_user(panel.store, "boss", "long enough password")
    reads = []
    panel.store.db.set_trace_callback(
        lambda sql: reads.append(sql) if "FROM accounts" in sql else None
    )
    load_users(panel.store)["boss"]["admin"] = False  # a caller changing its copy
    assert load_users(panel.store)["boss"]["admin"] is True
    assert reads == []  # read from memory, also right after its own write
    # `wabot-cli panel-user` writes from another process (another connection).
    set_user(PanelStore(tmp_path / "panel" / STORE_NAME), "pilot", "another long password")
    users = load_users(panel.store)
    assert set(users) == {"boss", "pilot"}
    assert check_password(users["pilot"], "another long password")
    assert len(reads) == 1
    load_users(panel.store)
    assert len(reads) == 1


def test_one_account_is_read_without_copying_them_all(tmp_path):
    panel = make(tmp_path)
    for name in ("boss", "pilot"):
        set_user(panel.store, name, "long enough password")
    reads = []
    panel.store.db.set_trace_callback(
        lambda sql: reads.append(sql) if "FROM accounts" in sql else None
    )
    panel.store.account("boss")["admin"] = False  # a caller changing its copy
    assert panel.store.account("boss")["admin"] is True
    assert panel.store.account("nobody") is None
    assert reads == []  # from memory, also right after its own write
    users = load_users(panel.store)
    users["pilot"]["lang"] = "pl"
    save_users(panel.store, users)
    assert panel.store.account("pilot")["lang"] == "pl"
    assert len(reads) == 1  # only the one in save_users
    set_user(PanelStore(tmp_path / "panel" / STORE_NAME), "scout", "another long password")
    assert panel.store.account("scout") is not None  # the command line's write is seen
    assert len(reads) == 2


def test_the_generation_changes_with_every_write_and_only_then(tmp_path):
    store = make(tmp_path).store
    first = store.generation()
    load_users(store)
    store.account("boss")
    assert store.generation() == first  # reads change nothing
    set_user(store, "boss", "long enough password")
    second = store.generation()
    assert second != first
    set_user(PanelStore(tmp_path / "panel" / STORE_NAME), "pilot", "another long password")
    assert store.generation() != second  # also a write from another connection


def test_the_command_line_uses_the_panel_database(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    auth = tmp_path / "etc" / "panel-auth.json"
    auth.parent.mkdir()
    auth.write_bytes(json_bytes(hash_password("the old password")))  # the 1.13.0 beta form
    monkeypatch.setenv("DATABASE_PATH", str(data / "bot.sqlite3"))
    monkeypatch.setenv("CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("PANEL_AUTH_PATH", str(auth))
    panel_module.main(["users"])  # what install.sh asks to decide on the first admin
    assert capsys.readouterr().out == "admin  (admin)\n"
    assert auth.exists()
    monkeypatch.setattr(panel_module.getpass, "getpass", lambda prompt: "a new long password")
    panel_module.main(["user", "kolega"])
    capsys.readouterr()
    panel_module.main(["users"])
    assert capsys.readouterr().out == "admin  (admin)\nkolega\n"
    users = load_users(PanelStore(data / "panel" / STORE_NAME))
    assert check_password(users["kolega"], "a new long password")


def test_a_fresh_install_lists_no_account(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bot.sqlite3"))
    monkeypatch.setenv("CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("PANEL_AUTH_PATH", str(tmp_path / "panel-auth.json"))
    panel_module.main(["users"])
    assert capsys.readouterr().out == ""


# Small panel-only files --------------------------------------------------------------


def test_the_small_panel_files_move_into_the_database_once(tmp_path):
    folder = tmp_path / "panel"
    folder.mkdir()
    old = {
        "options.json": {"signup": "open", "klipy_key": "k" * 20},
        "login-blocks.json": {"ip:203.0.113.7": {"at": 900.0, "wrong": 20}},
        "gif-favourites.json": {"bob": [{"gif": "https://static.klipy.com/a.gif"}]},
        "map-notes.json": {
            "version": 3,
            "next_id": 2,
            "notes": [
                {
                    "id": 1,
                    "system": "Kino",
                    "text": "gate camp",
                    "kind": "info",
                    "user": "bob",
                    "at": 900.0,
                    "until": 0,
                },
            ],
        },
        "push.json": {"users": {"bob": [{"endpoint": "https://fcm.googleapis.com/x", "at": 1}]}},
        "watchlists.json": {"bob": {"items": [34], "window": 30}},
        "ops-stats.json": {"days": {"2026-12-17": {"visits": 5, "people": ["bob"]}}},
    }
    for name, value in old.items():
        (folder / name).write_text(json.dumps(value))

    def panel():
        made = make(tmp_path)
        made.options_path = folder / "options.json"
        made.link_folder = folder
        made.map_path = folder / "map-notes.json"
        return made

    first = panel()
    watch = MarketWatch(MarketSettings.from_config(None, environ={}), folder / "watchlists.json")
    for _ in range(2):  # the second time from the database alone
        roles = {"roles": {}, "roles_version": 5, "signup_code_roles": []}
        assert first.options() == {**old["options.json"], **roles}
        assert first.login_blocks() == old["login-blocks.json"]
        assert first._gif_favourites("bob") == old["gif-favourites.json"]["bob"]
        assert [n["text"] for n in first.map_notes()["notes"]] == ["gate camp"]
        assert first.push_center()._read() == old["push.json"]
        assert watch._all() == old["watchlists.json"]
        assert Ops(first).days == old["ops-stats.json"]["days"]
        assert {p.name: json.loads(p.read_text()) for p in folder.glob("*.json")} == old
        assert list(folder.glob("*.migrated")) == []
        first = panel()
        watch = MarketWatch(
            MarketSettings.from_config(None, environ={}), folder / "watchlists.json"
        )
    rows = sqlite3.connect(folder / STORE_NAME).execute("SELECT name FROM documents")
    assert {name for (name,) in rows} == {
        "options",
        "login-blocks",
        "gif-favourites",
        "map-notes",
        "push",
        "watchlists",
        "ops-stats",
    }


# A database error on the first read (review 2026-12-18) ------------------------------


def fail_once(monkeypatch, store, method):
    """`store.method` raises sqlite3.OperationalError the first time, then works."""
    real = getattr(store, method)
    calls = []

    def broken(*args, **kwargs):
        if not calls:
            calls.append(method)
            raise sqlite3.OperationalError("disk I/O error")
        return real(*args, **kwargs)

    monkeypatch.setattr(store, method, broken)
    return calls


async def serve(tmp_path, clock):
    panel = make(tmp_path, clock=lambda: clock[0])
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client, panel


async def test_a_failed_first_read_fails_the_request_and_never_saves_over_the_data(
    tmp_path, monkeypatch
):
    clock = [1000.0]
    set_user(PanelStore(tmp_path / "panel" / STORE_NAME), "boss", "long enough password")
    client, _ = await serve(tmp_path, clock)
    try:
        body = {"username": "boss", "password": "long enough password"}
        answer = await client.post("/api/login", json=body, headers=HEADERS)
        cookie = {"Cookie": f"wabot_session={answer.cookies['wabot_session'].value}", **HEADERS}
        sent = await client.post("/api/chat", json={"text": "first"}, headers=cookie)
        assert sent.status == 200
    finally:
        await client.close()
    clock[0] += 60
    client, panel = await serve(tmp_path, clock)  # the panel restarted
    try:
        # Logins: a 503, and the login still works afterwards (no empty list was kept).
        fail_once(monkeypatch, panel.store, "sessions")
        assert (await client.get("/api/chat", headers=cookie)).status == 503
        # Chat: a 500, and the post does not write an empty room over the stored one.
        fail_once(monkeypatch, panel.store, "chat")
        sent = await client.post("/api/chat", json={"text": "second"}, headers=cookie)
        assert sent.status == 500
        stored = PanelStore(tmp_path / "panel" / STORE_NAME).chat("live")
        assert [m["text"] for m in stored["messages"]] == ["first"]
        sent = await client.post("/api/chat", json={"text": "second"}, headers=cookie)
        assert sent.status == 200
        stored = PanelStore(tmp_path / "panel" / STORE_NAME).chat("live")
        assert [m["text"] for m in stored["messages"]] == ["first", "second"]
        assert stored["next_id"] == 3 and stored["version"] == 2
        assert len(PanelStore(tmp_path / "panel" / STORE_NAME).sessions()) == 1
    finally:
        await client.close()


def test_failed_reads_of_the_small_files_are_never_kept(tmp_path, monkeypatch):
    folder = tmp_path / "panel"
    store = PanelStore(folder / STORE_NAME)
    note = {"id": 1, "system": "Kino", "text": "camp", "kind": "info", "user": "bob"}
    store.save_document(
        "map-notes", {"version": 3, "next_id": 2, "notes": [{**note, "at": 900.0, "until": 0}]}
    )
    store.save_document("options", {"signup": "open", "klipy_key": "k" * 20})
    store.save_document("login-blocks", {"ip:203.0.113.7": {"at": 900.0, "wrong": 20}})
    panel = make(tmp_path)
    panel.options_path, panel.link_folder = folder / "options.json", folder
    panel.map_path = folder / "map-notes.json"
    reads = {
        "map notes": lambda: panel.map_notes()["notes"][0]["text"] == "camp",
        "options": lambda: panel.options()["signup"] == "open",
        "login blocks": lambda: "ip:203.0.113.7" in panel.login_blocks(),
    }
    for what, read in reads.items():
        fail_once(monkeypatch, panel.store, "document")
        with pytest.raises(sqlite3.Error):
            read()
        assert read(), what  # read again, not an empty state kept from the failure
    # A change that cannot read the stored value first is refused, not saved over it.
    other = make(tmp_path)
    other.link_folder = folder
    store.save_document("push", {"users": {"bob": [{"endpoint": "https://e/1", "at": 1}]}})
    center = other.push_center()
    fail_once(monkeypatch, center._store(), "document")
    with pytest.raises(sqlite3.Error):
        center.subscribe("ann", "https://e/2", None)
    assert list(store.document("push")["users"]) == ["bob"]
    watch = MarketWatch(MarketSettings.from_config(None, environ={}), folder / "watchlists.json")
    store.save_document("watchlists", {"bob": {"items": [34], "window": 30}})
    fail_once(monkeypatch, watch._lists(), "document")
    with pytest.raises(sqlite3.Error):
        watch.rename("bob", "robert")
    assert store.document("watchlists") == {"bob": {"items": [34], "window": 30}}
    # The Ops day counters are counted but not saved over the stored ones.
    store.save_document("ops-stats", {"days": {"2026-12-17": {"visits": 5, "people": []}}})
    ops_panel = make(tmp_path)
    ops_panel.link_folder = folder
    fail_once(monkeypatch, ops_panel.store, "document")
    ops = Ops(ops_panel)
    ops.count_visit()
    ops.save()
    assert store.document("ops-stats")["days"] == {"2026-12-17": {"visits": 5, "people": []}}


# Accounts changed at the same moment (review 2026-12-18) -----------------------------


def test_the_command_line_and_a_sign_up_at_the_same_moment_both_stay(tmp_path, monkeypatch):
    """`wabot-cli panel-user` used to save its whole copy of the accounts after scrypt:
    an account made meanwhile on the page was deleted."""
    path = tmp_path / "panel" / STORE_NAME
    set_user(PanelStore(path), "boss", "long enough password")
    page, command_line = PanelStore(path), PanelStore(path)
    real_hash = panel_core.hash_password
    signed_up = []

    def slow_hash(password, **kwargs):
        if not signed_up:  # a sign-up on the page while the command line hashes
            signed_up.append(True)
            set_user(page, "newbie", "another long password", create=True)
        return real_hash(password, **kwargs)

    monkeypatch.setattr(panel_core, "hash_password", slow_hash)
    set_user(command_line, "kolega", "a third long password")
    assert set(load_users(PanelStore(path))) == {"boss", "newbie", "kolega"}


def test_a_save_writes_only_what_the_caller_changed(tmp_path):
    path = tmp_path / "panel" / STORE_NAME
    for name in ("boss", "pilot"):
        set_user(PanelStore(path), name, "long enough password")
    panel, other = PanelStore(path), PanelStore(path)
    users = load_users(panel)
    set_user(other, "scout", "long enough password")  # added meanwhile
    removed = load_users(other)
    del removed["pilot"]
    save_users(other, removed)  # removed meanwhile
    users["boss"]["lang"] = "pl"
    save_users(panel, users)
    after = load_users(PanelStore(path))
    assert set(after) == {"boss", "scout"} and after["boss"]["lang"] == "pl"
    assert load_users(panel) == after
    assert panel.account("scout") is not None and panel.account("pilot") is None
    # The same account changed by both: the second save is refused, not saved over.
    mine, theirs = load_users(panel), load_users(other)
    mine["boss"]["roles"] = roles_of("editor")
    theirs["boss"]["lang"] = "ru"
    save_users(other, theirs)
    with pytest.raises(ValueError, match="at the same moment"):
        save_users(panel, mine)
    assert load_users(PanelStore(path))["boss"]["lang"] == "ru"
    assert load_users(panel)["boss"]["roles"] == {}
    users = load_users(panel)  # read again: works
    users["boss"]["roles"] = roles_of("editor")
    save_users(panel, users)
    users["boss"]["lang"] = "en"  # the same copy saved twice
    save_users(panel, users)
    assert load_users(PanelStore(path))["boss"]["lang"] == "en"


# A database of a newer version, the command line as root (review 2026-12-18) ---------


def test_a_newer_database_stops_the_panel_with_one_clear_line(tmp_path, monkeypatch):
    path = tmp_path / "panel" / STORE_NAME
    PanelStore(path).close()
    db = sqlite3.connect(path)
    db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(NewerDatabase, match="newer WaBotEve"):
        PanelStore(path)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bot.sqlite3"))
    monkeypatch.setenv("CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("PANEL_AUTH_PATH", str(tmp_path / "panel-auth.json"))
    monkeypatch.setattr(panel_module.web, "run_app", lambda *a, **k: pytest.fail("served"))
    for command in (["serve"], ["users"]):
        with pytest.raises(SystemExit) as stopped:
            panel_module.main(command)
        message = str(stopped.value.code)
        assert "version 99" in message and "docs/web-panel.md" in message
        assert "\n" not in message  # one line in the journal, exit code 1


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="POSIX users")
def test_the_command_line_refuses_root_in_the_service_users_folder(tmp_path, monkeypatch):
    folder = tmp_path / "panel"
    folder.mkdir()
    if os.geteuid() == 0:
        os.chown(folder, 12345, -1)  # the folder belongs to the service user
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "bot.sqlite3"))
    monkeypatch.setenv("CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setenv("PANEL_AUTH_PATH", str(tmp_path / "panel-auth.json"))
    with pytest.raises(SystemExit, match="Do not run this as root"):
        panel_module.main(["users"])
    assert not (folder / STORE_NAME).exists()
