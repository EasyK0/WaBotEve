"""The panel's own database (1.30.0): logins and chats move in from the old JSON files."""

import json
import sqlite3

from wabot.panel import Panel
from wabot.panel_store import STORE_NAME, PanelStore


def make(tmp_path, clock=lambda: 1000.0):
    folder = tmp_path / "panel"
    return Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "panel-auth.json",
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


def test_a_panel_without_a_data_folder_keeps_its_database_in_memory(tmp_path):
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "panel-auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    assert panel.store.path is None
    panel.chat("live")["messages"].append({"id": 1, "text": "hi", "at": 1.0})
    panel._save_chat("live")
    assert panel.store.chat("live")["messages"][0]["text"] == "hi"
