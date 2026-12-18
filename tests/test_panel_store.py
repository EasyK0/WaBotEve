"""The panel's own database (1.30.0): accounts, logins, chats and the small panel-only
files move in from the old JSON files."""

import json
import os
import sqlite3
import stat

import pytest

from wabot import panel as panel_module
from wabot.desktop_support import json_bytes
from wabot.market_config import MarketSettings
from wabot.panel import Panel
from wabot.panel_core import check_password, hash_password, load_users, save_users, set_user
from wabot.panel_market import MarketWatch
from wabot.panel_ops import Ops
from wabot.panel_store import STORE_NAME, PanelStore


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


def test_old_files_move_into_the_database_once(tmp_path):
    folder = tmp_path / "panel"
    folder.mkdir()
    (folder / "sessions.json").write_text(
        json.dumps({"abc": ["boss", 5000.0, True], "old": ["bob", 10.0, False]})
    )
    messages = [{"id": 1, "text": "o7", "user": "boss", "at": 900.0}]
    (folder / "chat.json").write_text(
        json.dumps({"version": 4, "next_id": 2, "messages": messages})
    )
    panel = make(tmp_path)
    assert panel._sessions() == {"abc": ("boss", 5000.0, True)}
    assert panel.chat("live")["messages"] == messages
    assert panel.chat("live")["version"] == 4
    # The files are set aside, not deleted, and not read again.
    assert not (folder / "sessions.json").exists() and (folder / "sessions.json.migrated").exists()
    assert not (folder / "chat.json").exists() and (folder / "chat.json.migrated").exists()
    again = make(tmp_path)
    assert again._sessions() == {"abc": ("boss", 5000.0, True)}
    assert again.chat("live")["next_id"] == 2
    assert again.chat("map")["messages"] == []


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


def test_the_accounts_file_moves_into_the_database_once(tmp_path):
    first = hash_password("long enough password")
    accounts = {"boss": {**first, "admin": True}, "pilot": {**first, "admin": False, "lang": "pl"}}
    (tmp_path / "panel-auth.json").write_bytes(json_bytes({"users": accounts}))
    panel = make(tmp_path)
    assert load_users(panel.store) == accounts
    assert not (tmp_path / "panel-auth.json").exists()
    assert (tmp_path / "panel-auth.json.migrated").exists()
    # Kept in the database: a new panel process finds the accounts there.
    assert load_users(make(tmp_path).store) == accounts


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
    assert not auth.exists()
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
        assert first.options() == old["options.json"]
        assert first.login_blocks() == old["login-blocks.json"]
        assert first._gif_favourites("bob") == old["gif-favourites.json"]["bob"]
        assert [n["text"] for n in first.map_notes()["notes"]] == ["gate camp"]
        assert first.push_center()._read() == old["push.json"]
        assert watch._all() == old["watchlists.json"]
        assert Ops(first).days == old["ops-stats.json"]["days"]
        assert sorted(p.name for p in folder.glob("*.json")) == []
        assert len(list(folder.glob("*.json.migrated"))) == len(old)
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
