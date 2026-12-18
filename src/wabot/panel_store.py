"""The web panel's own SQLite database, data/panel/panel.sqlite3 (ADR 0002).

The panel keeps what only it uses here: logins and the chat rooms (1.30.0). The bot's
database stays the bot's; the files the panel and the bot exchange stay files.

One connection, used from the event loop: every query is small (one login, one chat
message). WAL lets readers go on while a write runs, and every write starts with
BEGIN IMMEDIATE so it never fails half way with "database is locked".
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

LOG = logging.getLogger(__name__)

STORE_NAME = "panel.sqlite3"


def _migrations() -> list:
    found = sorted(
        (
            entry
            for entry in files("wabot.panel_migrations").iterdir()
            if entry.name.endswith(".sql")
        ),
        key=lambda entry: entry.name,
    )
    if [int(entry.name.split("_", 1)[0]) for entry in found] != list(range(1, len(found) + 1)):
        raise RuntimeError("Panel database migrations must be numbered consecutively.")
    return found


class PanelStore:
    def __init__(self, path: Path | None) -> None:
        """`path` None: a database in memory (tests, a panel without a data folder)."""
        self.path = path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(
            ":memory:" if path is None else str(path), timeout=10, isolation_level=None
        )
        self.db.execute("PRAGMA busy_timeout = 10000")
        if path is not None:
            self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA synchronous = NORMAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def write(self):
        """One write transaction; rolled back when the block raises."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def _migrate(self) -> None:
        migrations = _migrations()
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(migrations):
                raise RuntimeError(
                    f"Panel database version {version} is newer than this panel ({len(migrations)})."
                )
            for number, migration in enumerate(migrations, start=1):
                if number <= version:
                    continue
                statement = ""
                for line in migration.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        db.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError(f"Incomplete SQL in {migration.name}.")
                db.execute(f"PRAGMA user_version = {number}")

    # Logins ------------------------------------------------------------------------

    def sessions(self) -> dict:
        """{token hash: (account, expires at, remember)}."""
        return {
            key: (name, expires, bool(remember))
            for key, name, expires, remember in self.db.execute(
                "SELECT token_hash, account, expires_at, remember FROM sessions"
            )
        }

    def save_sessions(self, sessions: dict, now: float) -> None:
        """Make the table hold exactly `sessions` (without the expired ones)."""
        with self.write() as db:
            db.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            stored = {key for (key,) in db.execute("SELECT token_hash FROM sessions")}
            for key in stored - sessions.keys():
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (key,))
            db.executemany(
                "INSERT INTO sessions (token_hash, account, expires_at, remember) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (token_hash) DO UPDATE SET account = excluded.account,"
                " expires_at = excluded.expires_at, remember = excluded.remember",
                [
                    (key, name, expires, int(remember))
                    for key, (name, expires, remember) in sessions.items()
                    if expires >= now
                ],
            )

    # Chat --------------------------------------------------------------------------

    def chat(self, room: str) -> dict | None:
        """{"version", "next_id", "messages"} of a room, oldest message first; None when the
        room was never saved."""
        row = self.db.execute(
            "SELECT version, next_id FROM chat_rooms WHERE room = ?", (room,)
        ).fetchone()
        if row is None:
            return None
        messages = [
            json.loads(data)
            for (data,) in self.db.execute(
                "SELECT data FROM chat_messages WHERE room = ? ORDER BY id", (room,)
            )
        ]
        return {"version": row[0], "next_id": row[1], "messages": messages}

    def save_chat(self, room: str, chat: dict, saved: dict) -> None:
        """Write what changed since the last save. `saved` is {id: JSON text} of the rows
        in the table; it is updated in place."""
        rows = {m["id"]: json.dumps(m, ensure_ascii=False) for m in chat["messages"]}
        with self.write() as db:
            db.execute(
                "INSERT INTO chat_rooms (room, version, next_id) VALUES (?, ?, ?)"
                " ON CONFLICT (room) DO UPDATE SET version = excluded.version,"
                " next_id = excluded.next_id",
                (room, chat["version"], chat["next_id"]),
            )
            for gone in saved.keys() - rows.keys():
                db.execute("DELETE FROM chat_messages WHERE room = ? AND id = ?", (room, gone))
            changed = [
                (room, message["id"], float(message.get("at") or 0), rows[message["id"]])
                for message in chat["messages"]
                if saved.get(message["id"]) != rows[message["id"]]
            ]
            db.executemany(
                "INSERT INTO chat_messages (room, id, at, data) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (room, id) DO UPDATE SET at = excluded.at, data = excluded.data",
                changed,
            )
        saved.clear()
        saved.update(rows)


def import_json(path: Path | None):
    """The object of an old JSON file and a function that sets the file aside once its
    content is safely in the database (renamed to `*.migrated`, never deleted)."""
    if path is None or not path.is_file():
        return None, lambda: None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        LOG.warning("%s not imported: %s", path, exc)
        return None, lambda: None

    def done() -> None:
        try:
            path.replace(path.with_name(path.name + ".migrated"))
        except OSError as exc:
            LOG.warning("%s imported but not renamed: %s", path, exc)

    return data, done
