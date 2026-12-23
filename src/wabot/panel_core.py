"""Shared by the panel's modules: constants, accounts, error() and the request helpers."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web

from wabot import panel_link
from wabot.panel_store import PanelStore

if TYPE_CHECKING:
    from wabot.panel import Panel

SESSION_COOKIE = "wabot_session"
# "Remember me": the login lasts 30 days and renews itself while the account is used.
REMEMBER_SECONDS = 30 * 24 * 60 * 60
# The name a "nolink" account uses on the site board instead of a Discord name.
BOARD_NAME = panel_link.BOARD_NAME
LOG = logging.getLogger("wabot.panel")  # one name for all panel modules
WEB_ID_PREFIX = panel_link.WEB_ID_PREFIX
CHAT_MAX_TEXT = 500
# Someone who had the chat open this recently hears it on the page; no push then.
PUSH_QUIET_SECONDS = 15
CLEARS_PER_MINUTE = 10
KLIPY_FILE = re.compile(r"https://static\d*\.klipy\.com/[\w./-]{1,200}\.(?:gif|webp)")
AUTO_AVATARS = 12
# Board name and page language changes one account may make (audit 5, 5A-3).
PROFILE_CHANGES_PER_HOUR = 20
MAX_USERS = 200
# Sign-up: "approval" (an admin approves new accounts), "code" (an invite code is
# needed), "open" (anyone, at once) or "off".
SIGNUP_MODES = ("approval", "code", "open", "off")
# Capital letters are fine since 2026-12-01 ("Kowal77"); two logins may not differ only in case.
USERNAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,31}")
LEGACY_USER = "admin"
# OWASP's minimum for scrypt (audit 2026-12-16; it was 2**14 with p=1). 64 MiB and about
# a quarter of a second per check; an older hash is replaced at the next good login.
SCRYPT = {"n": 2**16, "r": 8, "p": 2}
SCRYPT_MAXMEM = 256 * 1024 * 1024
MIN_PASSWORD_LENGTH = 10
# The Panel an application serves: middlewares and background work read it from the app.
PANEL: web.AppKey[Panel] = web.AppKey("panel")
PANEL_USER = web.RequestKey("panel_user", str)
PANEL_ACCESS = web.RequestKey("panel_access", tuple)
PANEL_PREVIEW = web.RequestKey("panel_preview", str)
AVATAR_RESPONSE = web.ResponseKey("wabot_avatar", bool)  # the response is an avatar picture
# Page languages (2026-12-01). English is the page as written; the others come from
# panel_static/i18n/<code>.json. Names are shown in their own language.
LANGUAGES = {"en": "English", "zh": "中文", "ru": "Русский"}
DEFAULT_LANG = "en"
# What an account may open: BASE_TABS, plus what each of its roles adds (2.16.0, ADR 0010).
ROLE_TABS = ("live", "map", "ranking", "history", "kills", "list762", "intel", "market")
# Rights on top of the tabs.
# roster: edit the 7.62 list (the daily check's new characters, packs, bans).
# nolink: the site buttons on Live work without linking Discord; the bot posts under the
# account's board name instead of a Discord name.
# mapnotes: see and pin the notes on the Pochven map, its chat and pings.
# users (a moderator): approve, rename and remove accounts, give and take roles. Never admin
# accounts, never the bot, sign-up or invite codes.
# bug: mark a site bugged, here and on Discord.
# approved: see the other players on the map and be seen by them.
# fc: see every player on the map, and the Activity page.
ROLE_RIGHTS = ("roster", "nolink", "mapnotes", "users", "bug", "approved", "fc")
ROLE_CHOICES = ROLE_TABS + ROLE_RIGHTS
# Everybody, also without a role.
BASE_TABS = ("map", "kills", "list762")
# Only an admin gives or takes a role with one of these.
ADMIN_ONLY_RIGHTS = ("roster", "users", "fc")
# The built-in roles never change, so their texts are always true; an admin makes others.
BUILT_IN_ROLES = {
    "mapintel": {
        "name": "Map intel",
        "text": "Notes, pings and the chat on the map.",
        "tabs": ("mapnotes",),
    },
    "live": {
        "name": "Live",
        "text": "Where the site is, the Live chat, and marking a site bugged.",
        "tabs": ("live", "bug"),
    },
    "stats": {
        "name": "Statistics",
        "text": "Ranking, History, Statistics and Market.",
        "tabs": ("ranking", "history", "intel", "market"),
    },
    "runner": {
        "name": "Site runner",
        "text": "Site buttons on Live without linking Discord.",
        "tabs": ("live", "nolink"),
    },
    "fleet": {
        "name": "Fleet map",
        "text": "Sees other players on the map and is seen by them.",
        "tabs": ("approved",),
    },
    "fc": {
        "name": "FC",
        "text": "Sees every player on the map, and the Activity page.",
        "tabs": ("fc",),
    },
    "editor762": {
        "name": "7.62 editor",
        "text": "Edits the 7.62 list: new characters, packs, bans.",
        "tabs": ("roster",),
    },
    "moderator": {
        "name": "Moderator",
        "text": "Approves, renames and removes accounts, and gives roles.",
        "tabs": ("users",),
    },
}


# Password ------------------------------------------------------------------


# A new password may not be one of these runs (or a piece of one), read either way.
SIMPLE_RUNS = ("01234567890123456789", "abcdefghijklmnopqrstuvwxyz", "qwertyuiopasdfghjklzxcvbnm")


def password_problem(password: str, login: str = "") -> str | None:
    """Why a new password is refused, or None (tester report 2026-12-21: only the length
    was checked). Kept small: no word lists."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"The password needs at least {MIN_PASSWORD_LENGTH} characters."
    # A lone surrogate ("\ud800" in the JSON) cannot be encoded: it was a raw Python error.
    if any(0xD800 <= ord(c) <= 0xDFFF for c in password):
        return "The password has a character that cannot be used. Choose another one."
    if not password.strip():
        return "The password cannot be only spaces."
    folded = password.strip().casefold()
    if login and folded == login.strip().casefold():
        return "The password cannot be the same as the login."
    if len(set(folded)) == 1 or any(folded in run or folded in run[::-1] for run in SIMPLE_RUNS):
        return "This password is too simple (like 1234567890 or aaaaaaaaaa). Choose another one."
    return None


def hash_password(password: str, *, salt: bytes | None = None) -> dict:
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, dklen=32, maxmem=SCRYPT_MAXMEM, **SCRYPT
    )
    return {"scrypt": {**SCRYPT, "salt": salt.hex(), "hash": digest.hex()}}


_DUMMY_HASH: list = []


def dummy_hash() -> dict:
    """A stored password nobody knows: an unknown login is checked against it, so it
    takes as long as a known one and the answer time does not tell which logins exist
    (audit 6, 6A-1)."""
    if not _DUMMY_HASH:
        _DUMMY_HASH.append(hash_password(secrets.token_urlsafe(24)))
    return _DUMMY_HASH[0]


def check_password(stored: dict, password: str) -> bool:
    try:
        params = stored["scrypt"]
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(params["salt"]),
            dklen=32,
            n=int(params["n"]),
            r=int(params["r"]),
            p=int(params["p"]),
            maxmem=SCRYPT_MAXMEM,
        )
        return hmac.compare_digest(digest.hex(), params["hash"])
    except (KeyError, TypeError, ValueError):
        return False


def needs_rehash(stored: dict) -> bool:
    """A hash made with weaker settings than SCRYPT, to be replaced at the next login."""
    params = stored.get("scrypt") if isinstance(stored, dict) else None
    if not isinstance(params, dict):
        return False
    return any(params.get(key) != value for key, value in SCRYPT.items())


def load_users(store: PanelStore) -> dict:
    """Panel accounts: {name: {"scrypt": ..., "admin": bool}}, in the panel database since
    2.0.0. The result is the caller's own copy."""
    return store.accounts()


def save_users(store: PanelStore, users: dict, imported: Path | None = None) -> None:
    """Writes only what the caller changed in what load_users gave it (save_accounts)."""
    store.save_accounts(users, imported)


def import_users(store: PanelStore, path: Path) -> None:
    """panel-auth.json (before 2.0.0) is read into the database once and left as it is. A
    single-password file from the first 1.13.0 beta becomes the admin account `admin`.
    Never into a database that has accounts: an old file would bring removed ones back.
    A file that cannot be read is not marked as read: install.sh stops on it."""
    data = store.old_file(path)
    if data is None:
        return
    if isinstance(data, dict) and "scrypt" in data:
        users = {LEGACY_USER: {"scrypt": data["scrypt"], "admin": True}}
    else:
        users = data.get("users") if isinstance(data, dict) else None
    if not isinstance(users, dict):
        LOG.warning("%s not imported: not a panel accounts file", path)
    elif load_users(store):
        LOG.warning("%s not imported: the panel database has accounts already", path)
    else:
        save_users(store, users, imported=path)


def valid_username(name) -> bool:
    return isinstance(name, str) and USERNAME_PATTERN.fullmatch(name) is not None


def choice(value, allowed):
    """`value` when it is one of `allowed` (a list or object sent instead gives None)."""
    return value if isinstance(value, str) and value in allowed else None


def printable(text, limit: int = 300) -> str:
    """One line for the audit log: no line breaks or control characters."""
    text = text if isinstance(text, str) else repr(text)
    return "".join(c if c.isprintable() else " " for c in text)[:limit]


def squash_name(text) -> str:
    """A name without case, spaces, dots, _ - and ': "Big.Boss" and "big boss" are one name
    on the site board and in the chat (audit 3, M8)."""
    return re.sub(r"[\s._\-']+", "", text).casefold() if isinstance(text, str) else ""


def name_in_use(users: dict, name: str) -> bool:
    """A login is taken while an account has it, or still uses it as its board ID
    (`web_id`, the first login of a renamed account), or someone else shows it as their
    board name (audit 3, M8). Look-alikes count too: "B.o.b" is taken while "bob" exists,
    like a board name (audit 6, 6A-3)."""
    wanted = name.lower() if isinstance(name, str) else name
    squashed = squash_name(name)
    return any(
        other.lower() == wanted
        or str(entry.get("web_id", "")).lower() == wanted
        or (
            bool(squashed)
            and squashed
            in {
                squash_name(other),
                squash_name(entry.get("web_id")),
                squash_name(entry.get("board_name")),
            }
        )
        for other, entry in users.items()
    )


def account_key(users: dict, name: str) -> str | None:
    """The account a typed login means: exact, else the one that differs only in case."""
    if name in users:
        return name
    wanted = name.lower()
    return next((key for key in users if key.lower() == wanted), None)


def _typo(a: str, b: str, left: int) -> bool:
    """Is `a` the same as `b` with at most `left` characters wrong, missing or too many?"""
    if abs(len(a) - len(b)) > left:
        return False
    while a and b and a[0] == b[0]:
        a, b = a[1:], b[1:]
    if not a or not b:
        return True
    return left > 0 and (
        _typo(a[1:], b[1:], left - 1) or _typo(a[1:], b, left - 1) or _typo(a, b[1:], left - 1)
    )


def meant_accounts(users: dict, typed: str) -> list[str]:
    """The accounts an unknown login may have meant: the one with this shown name or first
    login, else up to three with the closest login, at most two characters away. For the
    activity log, which never says what was typed: it may be a password in the wrong field."""
    squashed = squash_name(typed)
    found = [
        login
        for login, entry in users.items()
        if squashed
        and squashed
        in {
            squash_name(login),
            squash_name(entry.get("board_name")),
            squash_name(entry.get("web_id")),
        }
    ]
    wanted = typed.casefold()
    for left in (1, 2):  # a login of two or three characters: only one may be wrong
        found = found or [
            login
            for login in users
            if len(login) >= 2 * left and _typo(wanted, login.casefold(), left)
        ]
    return found[:3]


def set_user(
    store: PanelStore,
    name: str,
    password: str,
    *,
    admin: bool | None = None,
    pending: bool | None = None,
    hashed: dict | None = None,
    forget_devices: bool = False,
    create: bool | None = None,
) -> None:
    """Create an account or change its password (and its admin right when `admin` is given).

    `create=True` only makes a new account (a taken name is refused), `create=False` only
    changes one that exists, so a request that waited for scrypt never brings back an
    account removed meanwhile (audit 3, M1). None (the command line) does either."""
    if not valid_username(name):
        raise ValueError(
            "A login name has 2-32 characters: letters, digits, dot, dash or underscore."
        )
    problem = password_problem(password, name) if hashed is None else None  # async: checked
    if problem:
        raise ValueError(problem)
    # scrypt before the accounts are read: the read and the save stay a moment apart.
    hashed = hashed or hash_password(password)
    users = load_users(store)
    if create is False and name not in users:
        raise ValueError("No such account.")
    if create and (name in users or name_in_use(users, name)):
        raise ValueError("That login name is taken.")
    if name not in users and len(users) >= MAX_USERS:
        raise ValueError(f"The panel can have at most {MAX_USERS} accounts.")
    if name not in users and name_in_use(users, name):
        raise ValueError("That login name is taken.")
    entry = {**users.get(name, {}), **hashed}
    if forget_devices:  # a new password: browsers that knew the old one start over
        entry.pop("devices", None)
        entry.pop("places", None)
    if admin is not None:
        entry["admin"] = admin
    entry.setdefault("admin", not users)  # the first account is an admin
    if name not in users:
        entry["roles"] = {}  # {role: since when}
    if pending:
        entry["pending"] = True
    elif pending is False:
        entry.pop("pending", None)
    users[name] = entry
    if not any(user.get("admin") for user in users.values()):
        raise ValueError("At least one account must be an admin.")
    save_users(store, users)


async def set_user_async(
    store: PanelStore, name: str, password: str, *, still=None, **options
) -> None:
    """set_user with scrypt (~40 ms) in a thread; the account is still saved here. still():
    is who asked for it still logged in, once it is their turn? Many wait behind each other."""
    if not valid_username(name) or password_problem(password, name):
        set_user(store, name, password, **options)  # raises the usual message
    hashed = await asyncio.to_thread(hash_password, password)
    if still is not None and not still():
        raise ValueError("Please log in.")
    set_user(store, name, password, hashed=hashed, **options)


def save_password(store: PanelStore, password: str) -> None:
    """Older single-password form: sets the password of the `admin` account."""
    set_user(store, LEGACY_USER, password, admin=True)


# Web application -----------------------------------------------------------


def shown_name(users: dict, user: str) -> str:
    """board_name() from accounts already read: one read of the file for a whole chat
    view, not one per reaction (audit 5, 5A-1)."""
    entry = users.get(user)
    name = entry.get("board_name") if isinstance(entry, dict) else None
    return name if isinstance(name, str) and BOARD_NAME.fullmatch(name) else user


def error(message: str, status: int) -> web.Response:
    return web.json_response({"ok": False, "error": message}, status=status)


def plain_number(text: str) -> bool:
    """Digits 0-9 only: "²".isdigit() is true but int("²") fails (audit 2)."""
    return re.fullmatch(r"[0-9]{1,18}", text or "") is not None


async def json_body(request: web.Request) -> dict:
    try:
        body = await request.json()
    # LookupError: a Content-Type with a charset Python does not know ("charset=foo")
    # was a 500 with a stack trace in the log, also before logging in (audit 6, 6A-4).
    except (ValueError, UnicodeDecodeError, RecursionError, LookupError):  # deep nesting
        return {}
    return body if isinstance(body, dict) else {}


def clean_chat_text(value) -> str:
    text = value if isinstance(value, str) else ""
    # Invisible characters go first, so a message of only those is empty (audit 2).
    text = "".join(c for c in text if c == "\n" or c.isprintable()).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def auto_avatar_number(key: str) -> int:
    """The same default picture for the same account, from its (first) login."""
    value = 2166136261
    for char in key.lower():
        value ^= ord(char)
        value = (value * 16777619) & 0xFFFFFFFF
    return value % AUTO_AVATARS


def auto_avatar_url(key: str) -> str:
    return f"/avatars/{auto_avatar_number(key)}.png"
