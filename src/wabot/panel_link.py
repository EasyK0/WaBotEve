"""Discord accounts for the web panel and site-board actions from the panel (1.14.0).

The panel cannot reach Discord, and the bot cannot read panel passwords, so
they meet in files of the panel folder (`/var/lib/wabot/panel`):

- `link-codes.json` (panel writes): one short-lived code per panel account, as
  a SHA-256 hash. The person types `/link CODE` on Discord; the bot sees who
  typed it, so nobody can claim another pilot's Discord account.
- `discord-links.json`: panel account -> Discord user. The bot adds an entry (/link),
  refreshes avatars and unlinks; the panel moves or drops an entry when an account is
  renamed or removed. Both sides change it only under `links_lock` (audit 4).
- `actions/<id>.json` (panel writes, bot deletes): a board button pressed on the
  web page. The bot looks the Discord user up in its own links file and does
  exactly what the Discord button does.
- `action-results/<id>.json` (bot writes, panel deletes): the answer.
- `site-bug-rights.json` (panel writes, bot reads): {"users": [...]}, the panel accounts
  that are Trusted or higher, who may press Site bugged on Discord.
- `site-bugs.json` (bot writes, panel reads): the latest site marked bugged per server,
  for the notice on the Live tab.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from pathlib import Path

from filelock import FileLock

from wabot.desktop_support import atomic_write

CODES_FILE = "link-codes.json"
LINKS_FILE = "discord-links.json"
ACTIONS_DIR = "actions"
RESULTS_DIR = "action-results"
# Messages for the bot's admin from the web panel (e.g. a blocked login), one file each.
ALERTS_DIR = "admin-alerts"
# Avatars: pictures people upload on the panel, and Discord avatars the bot saves
# (named in the link entry as "avatar", refreshed once a day).
AVATARS_DIR = "avatars"
DISCORD_AVATARS_DIR = "discord-avatars"
DISCORD_AVATAR_SECONDS = 24 * 3600
# Avatars of people who write in a Discord chat channel without a panel account (1.17.3):
# `<Discord user ID>.png`, saved by the bot at most once a day, gone after 30 days unused.
CHAT_AVATARS_DIR = "discord-chat-avatars"
CODE_SECONDS = 10 * 60
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
# The 7.62 list on a Discord forum: the panel names the forum, the bot copies its posts.
ROSTER_SOURCE_FILE = "roster-source.json"  # panel writes: {"channel_id", "requested_at"}
ROSTER_FORUM_FILE = "roster-forum.json"  # bot writes: {"fetched_at", "threads", "error"}
ROSTER_SYNC_SECONDS = 15 * 60
ACTION_ID = re.compile(r"[0-9a-f]{16}")
# Trusted+ accounts act without Discord under this name (`as_name` in an action):
# like an EVE pilot name, 2-37 characters. Their board ID is "web:<login>".
BOARD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 '._-]{1,36}")
WEB_ID_PREFIX = "web:"
ACTIONS = ("report", "claim", "release", "done", "gone", "bugged", "unlink")
# The latest site marked bugged, per server (2026-12-03): {guild_id: {"site_id", "system",
# "by", "at"}}. Only the bot writes it.
BUGS_FILE = "site-bugs.json"
BUG_RIGHTS_FILE = "site-bug-rights.json"
# The Live tab shows the notice this long (or until the next site is reported or done).
BUG_NOTICE_SECONDS = 3 * 3600
# A request the bot has not picked up by then is dropped (the bot is off).
ACTION_SECONDS = 2 * 60
# The bot writes this file while it runs (fix plan, package 5): the panel sends no site
# action to a bot that stopped, and a "checking now" from a bot that died is not shown.
HEARTBEAT_FILE = "bot-alive.json"
HEARTBEAT_SECONDS = 30
HEARTBEAT_STALE_SECONDS = 120
RESULT_SECONDS = 10 * 60


def codes_lock(folder: Path) -> FileLock:
    """The panel (new codes) and the bot (/link) both rewrite link-codes.json: an flock
    around each read-change-write, so neither loses the other's change (audit 3)."""
    return FileLock(str(folder / (CODES_FILE + ".lock")), timeout=5)


def links_lock(folder: Path) -> FileLock:
    """The bot (/link, avatars, unlink) and the panel (rename, remove an account) both
    rewrite discord-links.json: the same kind of flock as `codes_lock` (audit 4, B-2).
    Taken after `codes_lock` when both are needed, never the other way round."""
    return FileLock(str(folder / (LINKS_FILE + ".lock")), timeout=5)


def new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return raw[:4] + "-" + raw[4:]


def normalize_code(code: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]", "", str(code)).upper()
    return text[:4] + "-" + text[4:] if len(text) == CODE_LENGTH else ""


def code_hash(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode()).hexdigest()


def _load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


def backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def read_json(path: Path) -> dict:
    """The file's object; {} when it does not exist. A damaged or unreadable file falls
    back to its last good copy (`.bak`), so one bad write does not wipe the map notes or
    the 7.62 check's own list (audit 2)."""
    try:
        return _load(path)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        try:
            return _load(backup_path(path))
        except (OSError, ValueError):
            return {}


def save_kept(path: Path, data: bytes) -> None:
    """Write `data` and keep the previous good file as `.bak`. A damaged file is kept
    aside as `.broken` instead of being lost."""
    try:
        old = path.read_bytes()
    except FileNotFoundError:
        old = None
    if old is not None:
        try:
            good = isinstance(json.loads(old), dict)
        except ValueError:
            good = False
        if good:
            atomic_write(backup_path(path), old)
        elif old.strip():
            atomic_write(path.with_name(path.name + ".broken"), old)
    atomic_write(path, data)


def write_json(path: Path, data: dict) -> None:
    save_kept(path, json.dumps(data, indent=1).encode())


def link_of(folder: Path, user: str) -> dict | None:
    entry = read_json(folder / LINKS_FILE).get(user)
    if not isinstance(entry, dict) or not str(entry.get("discord_id", "")).isdigit():
        return None
    return entry


def is_valid_request(data: dict) -> bool:
    return (
        isinstance(data, dict)
        and data.get("action") in ACTIONS
        and isinstance(data.get("user"), str)
        and isinstance(data.get("guild_id"), str)
        and data["guild_id"].isdigit()
        and isinstance(data.get("created_at"), (int, float))
    )
