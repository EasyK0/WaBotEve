"""The web panel's own SQLite database, data/panel/panel.sqlite3 (ADR 0002).

The panel keeps what only it uses here (2.0.0): accounts, logins, the chat rooms and
its small settings files. The bot's database stays the bot's; the files the panel and the
bot exchange stay files. The JSON files of 1.29.0 and older are read in once and left as
they were (table `imports`), so a downgrade to 1.29.0 still finds them.

One connection, used from the event loop and a few worker threads: every query is small
(one login, one chat message), and a lock keeps one thread's query out of another's
transaction. WAL lets readers go on while a write runs, and every write starts with
BEGIN IMMEDIATE so it never fails half way with "database is locked". The command line
(`wabot.panel user`) writes from another process.
"""

from __future__ import annotations

import json
import logging
import os
import pickle
import sqlite3
import threading
import time
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

LOG = logging.getLogger(__name__)

STORE_NAME = "panel.sqlite3"
CONFLICT = "This account was changed at the same moment somewhere else. Try again."


class NewerDatabase(RuntimeError):
    """The database was made by a newer panel (after going back to an older version)."""


class Accounts(dict):
    """{login: account} as accounts() reads it. It remembers the stored rows it was read
    from (`read`), so save_accounts writes only the accounts the caller changed."""

    read: dict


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
        """`path` None: a database in memory (tests)."""
        self.path = path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Password hashes live here: the file is the panel user's alone, also when the
            # command line makes it (its umask is not the service's 077).
            os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        self.lock = threading.RLock()
        self.db = sqlite3.connect(
            ":memory:" if path is None else str(path),
            timeout=10,
            isolation_level=None,
            check_same_thread=False,
        )
        # What was read, as pickled copies, until another connection commits (_fresh).
        self._cache: dict = {}
        self._version = None
        self._generation = 0  # see generation()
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
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")
            self._generation += 1

    def _fresh(self) -> None:
        """Forget what was read once another connection (the command line) has written:
        PRAGMA data_version changes only for commits of other connections, so this
        connection's own writes update the cache themselves."""
        version = self.db.execute("PRAGMA data_version").fetchone()[0]
        if version != self._version:
            self._version = version
            self._cache.clear()
            self._generation += 1

    def generation(self) -> int:
        """Changes with every write, here or from another connection: work that depends only
        on what is stored (the Site bugged rights) is done again only after a change."""
        with self.lock:
            self._fresh()
            return self._generation

    def _migrate(self) -> None:
        migrations = _migrations()
        with self.write() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(migrations):
                raise NewerDatabase(
                    f"The panel database {self.path} has version {version}, made by a newer"
                    f" WaBotEve than this one (which knows up to {len(migrations)}). Install the"
                    " newer version again; docs/web-panel.md says how to go back."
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

    # Files of 1.29.0 and older -------------------------------------------------------

    def imported(self, path: Path) -> bool:
        with self.lock:
            row = self.db.execute("SELECT 1 FROM imports WHERE file = ?", (path.name,))
            return row.fetchone() is not None

    def old_file(self, path: Path | None, *, backup: bool = False):
        """The value of a JSON file of 1.29.0 or older that was never read in, else None.
        The caller saves it with `imported=path`, which records it in the same write."""
        if path is None or not path.is_file() or self.imported(path):
            return None
        return import_json(path, backup=backup)

    @staticmethod
    def _mark(db, path: Path | None) -> None:
        if path is not None:
            db.execute(
                "INSERT INTO imports (file, source, imported_at) VALUES (?, ?, ?)"
                " ON CONFLICT (file) DO NOTHING",
                (path.name, str(path), time.time()),
            )

    # Logins ------------------------------------------------------------------------

    def sessions(self) -> dict:
        """{token hash: (account, expires at, remember)}."""
        with self.lock:
            return {
                key: (name, expires, bool(remember))
                for key, name, expires, remember in self.db.execute(
                    "SELECT token_hash, account, expires_at, remember FROM sessions"
                )
            }

    def save_sessions(self, sessions: dict, now: float, imported: Path | None = None) -> None:
        """Make the table hold exactly `sessions` (without the expired ones)."""
        with self.write() as db:
            self._mark(db, imported)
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
        with self.lock:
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

    def save_chat(self, room: str, chat: dict, saved: dict, imported: Path | None = None) -> None:
        """Write what changed since the last save. `saved` is {id: JSON text} of the rows
        in the table; it is updated in place."""
        rows = {m["id"]: json.dumps(m, ensure_ascii=False) for m in chat["messages"]}
        with self.write() as db:
            self._mark(db, imported)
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

    # Accounts ----------------------------------------------------------------------

    def _account_rows(self) -> dict:
        """{login: stored JSON text}, kept until the next write; never changed in place."""
        self._fresh()
        if "account_rows" not in self._cache:
            rows = self.db.execute("SELECT name, data FROM accounts")
            self._cache["account_rows"] = dict(rows)
        return self._cache["account_rows"]

    def accounts(self) -> Accounts:
        """{login: account}. Asked for up to 9 times per request (load test 2026-12-16),
        so it is kept in memory; every caller gets its own copy to change."""
        with self.lock:
            rows = self._account_rows()
            if "accounts" not in self._cache:
                users = {name: json.loads(data) for name, data in rows.items()}
                self._cache["accounts"] = pickle.dumps(users, pickle.HIGHEST_PROTOCOL)
            users = Accounts(pickle.loads(self._cache["accounts"]))
            users.read = rows
        return users

    def account(self, name: str) -> dict | None:
        """One account, the caller's own copy. The checks on every request need only the
        one: copying all of them three to nine times per request was half of the panel's
        time at 200 users (load test 2026-12-18)."""
        with self.lock:
            data = self._account_rows().get(name)
        return None if data is None else json.loads(data)

    def save_accounts(self, users: dict, imported: Path | None = None) -> None:
        """Write the accounts the caller added, changed or removed since it read them with
        accounts(). The command line and the panel each read, change one account and save:
        what the other one did meanwhile stays, and a change to the same account at the
        same moment is refused (ValueError). A plain dict makes the table hold exactly it."""
        rows = {name: json.dumps(entry, ensure_ascii=False) for name, entry in users.items()}
        read = getattr(users, "read", None)
        with self.write() as db:
            stored = dict(db.execute("SELECT name, data FROM accounts"))
            if read is None:
                read = stored
            changed = {name: data for name, data in rows.items() if read.get(name) != data}
            gone = read.keys() - rows.keys()
            if any(stored.get(name) != read.get(name) for name in (*changed, *gone)):
                raise ValueError(CONFLICT)
            for name in gone:
                db.execute("DELETE FROM accounts WHERE name = ?", (name,))
            db.executemany(
                "INSERT INTO accounts (name, data) VALUES (?, ?)"
                " ON CONFLICT (name) DO UPDATE SET data = excluded.data",
                list(changed.items()),
            )
            self._mark(db, imported)
            now = {name: data for name, data in stored.items() if name not in gone}
            now.update(changed)
            self._cache.pop("accounts", None)
            self._cache["account_rows"] = now
        if isinstance(users, Accounts):
            users.read = rows

    # Small files, one JSON value each --------------------------------------------------

    def document(self, name: str, old: Path | None = None, *, backup: bool = False):
        """The value saved under `name`, None when there is none. `old` is the file it was
        kept in before 2.0.0: read in once, while nothing is saved under `name` (old_file)."""
        key = ("document", name)
        with self.lock:
            self._fresh()
            if key not in self._cache:
                row = self.db.execute(
                    "SELECT data FROM documents WHERE name = ?", (name,)
                ).fetchone()
                if row is None:
                    data = self.old_file(old, backup=backup)
                    if data is not None:
                        self.save_document(name, data, imported=old)
                        return pickle.loads(self._cache[key])
                value = json.loads(row[0]) if row is not None else None
                self._cache[key] = pickle.dumps(value, pickle.HIGHEST_PROTOCOL)
            return pickle.loads(self._cache[key])

    def save_document(self, name: str, value, imported: Path | None = None) -> None:
        data = json.dumps(value, ensure_ascii=False)
        with self.write() as db:
            self._mark(db, imported)
            db.execute(
                "INSERT INTO documents (name, data, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT (name) DO UPDATE SET data = excluded.data,"
                " updated_at = excluded.updated_at",
                (name, data, time.time()),
            )
            value = json.loads(data)
            self._cache[("document", name)] = pickle.dumps(value, pickle.HIGHEST_PROTOCOL)


def import_json(path: Path | None, *, backup: bool = False):
    """The value of a JSON file of 1.29.0 or older; None when there is none or it cannot be
    read. The file is only read, never changed. `backup`: a damaged file falls back to its
    last good copy (`.bak`), as 1.29.0 read the chats, map notes, login blocks and GIF
    favourites."""
    if path is None or not path.is_file():
        return None
    copies = (path, path.with_name(path.name + ".bak")) if backup else (path,)
    for copy in copies:
        if copy is not path and not copy.is_file():
            break
        try:
            data = json.loads(copy.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            LOG.warning("%s not imported: %s", copy, exc)
            continue
        if backup and not isinstance(data, dict):
            LOG.warning("%s not imported: not a JSON object", copy)
            continue
        if copy is not path:
            LOG.warning("%s is damaged: its last good copy %s was imported", path, copy)
        return data
    return None
