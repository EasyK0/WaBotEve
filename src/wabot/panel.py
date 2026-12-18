"""Web panel for a bot running on a Linux server (1.13.0, stage 1).

By default the panel is reached only through Tailscale: requests from other
addresses are refused. In public mode (PANEL_PUBLIC=1) it sits behind an HTTPS
proxy on the same server and anyone may open the login page. Every person has
their own login, every change is written to an audit log and the bot token is
never read or shown. It runs as its own service next to the bot and talks to it only
through files: the configuration, the log file and a control request that a small
root service turns into `systemctl start|stop|restart`.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import copy
import getpass
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
from aiohttp import web
from filelock import Timeout

from wabot import __version__, panel_chat, panel_data, panel_link, panel_map
from wabot.desktop_support import (
    atomic_write,
    json_bytes,
    read_config,
    validate_config,
)
from wabot.panel_names import NameCache
from wabot.panel_ops import Ops
from wabot.panel_push import PUSH_PINGS, PushCenter, endpoint_ok, keys_ok
from wabot.panel_store import STORE_NAME, PanelStore, import_json
from wabot.roster_watch import (
    AUTO_ADD_KILLS,
    LIKELY_KILLS,
    NEW_PACK_KILLS,
    REVIEW_FILE,
    WATCH_FILE,
    new_pack,
    peaks_fit,
)
from wabot.servers import FEATURES, ServerSettings, SiteBoardSettings

SESSION_COOKIE = "wabot_session"
SESSION_SECONDS = 12 * 60 * 60
# "Remember me": the login lasts 30 days and renews itself while the account is used.
REMEMBER_SECONDS = 30 * 24 * 60 * 60
RENEW_BELOW_SECONDS = 15 * 24 * 60 * 60
# Each account keeps at most this many logins (its oldest go first), so nobody can push
# other people out by logging in again and again (audit 2026-12-01).
MAX_USER_SESSIONS = 20
MAX_SESSIONS = 200 * MAX_USER_SESSIONS
MAX_LINK_CODES = 50
ACTIONS_PER_MINUTE = 12
# The name a "nolink" account uses on the site board instead of a Discord name.
BOARD_NAME = panel_link.BOARD_NAME
LOG = logging.getLogger(__name__)
WEB_ID_PREFIX = panel_link.WEB_ID_PREFIX
# Chat on Live (2026-11-30): kept on the server, so a refresh or another device shows it.
SHARED_DATA_SECONDS = 5  # Ranking and History answers are shared this long
CHAT_KEEP = 500
CHAT_SHOWN = 150
CHAT_MAX_TEXT = 500
# 2026-12-01: own messages can be edited or removed for 5 minutes; a fixed set of
# reactions. "Online" (2026-12-01, later): everyone with the page open, on any tab;
# the page checks the chat every 5 s (a background tab less often, hence the minute).
CHAT_EDIT_SECONDS = 5 * 60
CHAT_REACTIONS = ("👍", "🔥", "o7", "😂", "❤️", "👀", "💀", "✅")
CHAT_ONLINE_SECONDS = 75
# Someone who had the chat open this recently hears it on the page; no push then.
PUSH_QUIET_SECONDS = 15
# Fix plan 2026-12-01: at most this many chat messages a minute per person (both chats).
CHAT_PER_MINUTE = 20  # messages and photos together
# Audit 2: the other chat actions have their own limits per person.
ANSWERS_PER_MINUTE = 10
ANSWER_PUSH_SECONDS = 60  # one push a minute per ping and answerer
ANSWER_PUSH_MAX_AGE = 6 * 3600  # no pushes for answers to old pings
CLEARS_PER_MINUTE = 10
LOUD_PINGS_PER_WINDOW = 5  # red pings, any system or kind, per LOUD_WINDOW_SECONDS
LOUD_WINDOW_SECONDS = 30
IMAGE_BYTES_PER_DAY = 100 * 1024 * 1024  # photos one account sends a day
CHAT_IMAGE_MAX_SIDE = 8000  # pixels: a small file can still claim a huge picture (audit 3)
REACTIONS_PER_MINUTE = 30  # reactions one account gives or takes back (audit 3)
EDITS_PER_MINUTE = 10  # edits of one's own messages (audit 3)
MENTION_PUSHES_PER_MINUTE = 2  # @name pushes from one author to one person (audit 3)
INTEL_CACHE_SECONDS = 60
WATCH_PER_MINUTE = 60  # market lookups per person (the page asks one per item)
ROSTER_CHECK_SECONDS = 30 * 60  # 7.62 "Check now" by someone who is not an admin
CONTROL_SECONDS = 10  # start / stop / restart: one request at a time, 10 s apart
# A request the root helper has not taken after this long is stale (helper stopped or broken):
# it no longer blocks new requests and admins see it (audit 3).
CONTROL_STALE_SECONDS = 60
SESSION_TAG = 24  # characters of a login's key kept with a push subscription
CHAT_QUOTE = 90
# Photos in the chat (2026-12-01): the browser shrinks them first (about 1600 px,
# 150-400 KB); the server only checks and stores the file. Old photos go after 30 days,
# and the folder never grows past CHAT_IMAGES_MAX_BYTES (the oldest go first).
CHAT_IMAGE_MAX_BYTES = 2 * 1024 * 1024
CHAT_IMAGE_DAYS = 30
CHAT_IMAGES_MAX_BYTES = 2 * 1024 * 1024 * 1024
CHAT_IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.(jpg|png|webp|gif)")
CHAT_IMAGE_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
}
CHAT_GIF_MAX_BYTES = 6 * 1024 * 1024  # GIFs from Discord and the picker (panel_chat.GIF_MAX_BYTES)
# GIF picker (1.26.0): the search goes through the panel, the key never reaches a browser.
KLIPY_API = "https://api.klipy.com/api/v1"
KLIPY_KEY = re.compile(r"[A-Za-z0-9_-]{8,200}")
KLIPY_FILE = re.compile(r"https://static\d*\.klipy\.com/[\w./-]{1,200}\.(?:gif|webp)")
GIF_CACHE_SECONDS = 600
GIF_FAVOURITES_MAX = 100
GIF_FAVOURITES_FILE = "gif-favourites.json"
# Avatars (2026-12-01): an uploaded picture, else the Discord avatar the bot saved, else
# one of the AUTO_AVATARS pictures in panel_static/avatars, always the same per account.
AVATAR_MAX_BYTES = 512 * 1024
AVATAR_MAX_SIDE = 1024
AVATAR_CHANGES_PER_HOUR = 10
AVATAR_NAME = re.compile(r"[0-9a-f]{32}\.(jpg|png|webp)")
DISCORD_AVATAR_NAME = re.compile(r"[0-9a-f]{32}\.png")
CHAT_AVATAR_NAME = re.compile(r"[0-9]{1,20}\.png")
AUTO_AVATARS = 12
# An avatar file is only ever shown as a picture: no scripts, no page, no frame.
AVATAR_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
LOGIN_FAILURES = 5
USER_LOGIN_FAILURES = 10
# Sign-ups per address are counted in this window.
LOCKOUT_SECONDS = 60 * 60
# Wrong passwords (2026-12-01): the first few are free; then each one makes the address
# (or the account) wait longer: 30 s, 1, 3, 5, 10, 15 min. After that an address is blocked
# for a day (the admin gets a Discord message); an account only ever waits 15 minutes, so
# nobody can lock someone else out (fix plan, 2026-12-01). A browser that logged in to the
# account before skips the account's waits. A login that works resets it.
LOGIN_STEPS = (30, 60, 3 * 60, 5 * 60, 10 * 60, 15 * 60)
ADDRESS_BLOCK_SECONDS = 24 * 60 * 60
DEVICE_COOKIE = "wabot_device"
MAX_DEVICES = 10
# A removed account's login cannot be taken by someone signing up for this long.
RETIRED_NAME_SECONDS = 30 * 24 * 60 * 60
DELETED_PREFIX = "deleted:"
AUDIT_MAX_BYTES = 2 * 1024 * 1024
# Old audit files kept: audit.log.1 … audit.log.5, so one busy account does not push an
# admin's entries out of the files within an evening (audit 5, 5A-3).
AUDIT_FILES = 5
# Board name and page language changes one account may make (audit 5, 5A-3).
PROFILE_CHANGES_PER_HOUR = 20
# Map notes one account may add (audit 5, 5A-2).
NOTES_PER_MINUTE = 10
PASSWORD_CHECKS = 2  # at once; scrypt runs off the event loop (64 MiB each)
PASSWORD_QUEUE = 16  # more checks than this waiting: "busy, try again" (audit 2, M1)
LOGIN_FORGET_SECONDS = 24 * 60 * 60  # a day without a wrong password starts over
# An account's wrong passwords are forgotten sooner, so a stranger cannot keep it waiting
# for days with one guess now and then (audit 2, M2).
USER_FORGET_SECONDS = 60 * 60
ALERT_EVERY_SECONDS = 60 * 60  # login alerts to the admin: one an hour per kind and account
# Counters of wrong passwords and sign-ups live in memory: old entries are swept away and
# there is a hard cap, so a flood of addresses cannot grow them without end (audit 3).
MAX_LIMIT_ENTRIES = 5000
LIMIT_SWEEP_SECONDS = 60
STATUS_CACHE_SECONDS = 5  # systemctl show: one call every 5 s for everyone (audit 3, M11)
LINK_CODES_PER_MINUTE = 5  # Discord link codes one account may make (audit 3)
MAX_PLACES = 10  # address groups an account logged in from (they skip the account's waits)
BLOCKS_FILE = "login-blocks.json"
AUDIT_LINES = 200
MAX_USERS = 200
# Sign-up: "approval" (an admin approves new accounts), "code" (an invite code is
# needed), "open" (anyone, at once) or "off".
SIGNUP_MODES = ("approval", "code", "open", "off")
DEFAULT_SIGNUP = "approval"
MAX_PENDING = 20
# One-time invite codes an admin generates: each makes one account, active at once.
INVITE_SECONDS = 7 * 24 * 3600
MAX_INVITE_DAYS = 90
MAX_INVITE_USES = 1000  # 0 = no limit
MAX_INVITES = 50
SIGNUPS_PER_ADDRESS = 3
SIGNUPS_PER_HOUR = 20  # from all addresses together (audit 2, M3)
# Sign-ups refused for a taken login, per address per hour: nobody lists the accounts
# by trying names (audit 4, A-2).
TAKEN_NAMES_PER_ADDRESS = 20
# ...and from all addresses together: many small networks do not add up to a list of the
# accounts either (audit 5, 5A-5).
TAKEN_NAMES_PER_HOUR = 100
WRONG_CODES_PER_HOUR = 50  # then codes are refused for the hour and the admin is told (M4)
SIGNUP_WINDOW_SECONDS = 60 * 60
# Capital letters are fine since 2026-12-01 ("Kowal77"); two logins may not differ only in case.
USERNAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,31}")
LEGACY_USER = "admin"
LOG_TAIL_BYTES = 64 * 1024
LOG_CHUNK_BYTES = 256 * 1024
CONTROL_ACTIONS = ("start", "stop", "restart")
# OWASP's minimum for scrypt (audit 2026-12-16; it was 2**14 with p=1). 64 MiB and about
# a quarter of a second per check; an older hash is replaced at the next good login.
SCRYPT = {"n": 2**16, "r": 8, "p": 2}
SCRYPT_MAXMEM = 256 * 1024 * 1024
MIN_PASSWORD_LENGTH = 10
# Tailscale addresses and the server itself; every other address is refused.
ALLOWED_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("100.64.0.0/10", "fd7a:115c:a1e0::/48", "127.0.0.0/8", "::1/128")
)
PANEL_USER = web.RequestKey("panel_user", str)
PANEL_ACCESS = web.RequestKey("panel_access", tuple)
PANEL_PREVIEW = web.RequestKey("panel_preview", str)
AVATAR_RESPONSE = web.ResponseKey("wabot_avatar", bool)  # the response is an avatar picture
# Everything that changes the bot or shows its internals; other accounts only look.
ADMIN_PATHS = (
    "/api/users",
    "/api/roles",
    "/api/audit",
    "/api/control",
    "/api/logs",
    "/api/settings",
    "/api/servers",
    "/api/admin",
    "/api/isk",
    "/api/chat-mute",
    "/api/ops",
)
# The admin paths a role with the "users" right (a moderator) may use, by method.
MODERATOR_PATHS = (
    ("GET", re.compile(r"/api/users")),
    ("GET", re.compile(r"/api/roles")),
    ("PUT", re.compile(r"/api/roles")),
    ("POST", re.compile(r"/api/users/[^/]+/approve")),
    ("PUT", re.compile(r"/api/users/[^/]+/(?:role|name|lang)")),
    ("DELETE", re.compile(r"/api/users/[^/]+")),
    ("DELETE", re.compile(r"/api/users/[^/]+/avatar")),
)


def moderator_path(method: str, path: str) -> bool:
    return any(method == m and pattern.fullmatch(path) for m, pattern in MODERATOR_PATHS)


PANEL_STATIC = Path(__file__).with_name("panel_static")
# The page's own scripts and styles (1.28.0): one folder per tab, shared code in core/.
PAGE_FILE = re.compile(
    r"main\.js|core/[a-z0-9-]{1,40}\.(?:js|css)|tabs/[a-z0-9]{1,20}/[a-z0-9-]{1,40}\.(?:js|css)"
)
PAGE_LINK = re.compile(r'(src|href)="/(main\.js|(?:core|tabs)/[^"?]+)"')

# Files of the Ops dashboard build (panel_static/ops): no folders but assets/, no dot files.
OPS_FILE = re.compile(r"(?:assets/)?[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}")
OPS_TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
MAX_ISK_PER_SITE = 10_000_000_000
# Page languages (2026-12-01). English is the page as written; the others come from
# panel_static/i18n/<code>.json. Names are shown in their own language.
LANGUAGES = {"en": "English", "zh": "中文", "ru": "Русский"}
DEFAULT_LANG = "en"
# Roles decide which tabs a non-admin account sees. "trusted" always exists and sees all.
ROLE_TABS = ("live", "map", "ranking", "history", "kills", "list762", "intel", "market")
# Rights a role can get on top of its tabs. "trusted" does not have them by itself.
# roster: add or ignore the daily check's new 7.62 characters.
# nolink (2026-11-30): the site buttons on Live work without linking Discord; the bot
# posts under the account's board name instead of a Discord name.
# mapnotes (2026-12-01): see and pin the notes on the Pochven map; without it the map is bare.
# users (2026-12-01, "a moderator"): approve, rename and remove accounts, give them roles and
# change what each role can do. Never admin accounts, never the bot, sign-up or invite codes.
ROLE_RIGHTS = ("roster", "nolink", "mapnotes", "users")
ROLE_CHOICES = ROLE_TABS + ROLE_RIGHTS
ADMIN_ONLY_RIGHTS = ("nolink", "roster")  # a moderator cannot give or take these
DEFAULT_ROLE = "trusted"
# Built-in roles an admin can change but not delete (2026-11-12: "user" sees the killboards).
# "editor" (2026-11-14): everything trusted sees, plus editing the 7.62 list.
# "trusted+" (2026-11-30): everything trusted sees, plus the site buttons without Discord.
# "user+" (2026-12-01): everything "user" sees, plus the notes on the map.
STARTER_ROLES = {
    "user": ("kills", "list762", "map"),
    "user+": ("kills", "list762", "map", "mapnotes"),
    "editor": ROLE_TABS + ("roster", "mapnotes", "users"),
    "trusted+": ROLE_TABS + ("nolink", "mapnotes"),
}
# Trusted sees every tab and the map notes, but not the other rights.
DEFAULT_TABS = ROLE_TABS + ("mapnotes",)
# Roles saved before the map (2026-12-01) get it once: the map for all, notes for all but "user".
# Version 3 (2026-12-01): the saved "editor" role gets "users" (moderator) once.
ROLES_VERSION = 3
MAX_ROLES = 20
ROLE_NAME = re.compile(r"[a-z0-9][a-z0-9 ._+-]{0,23}")
# The API behind each tab; a role without the tab gets 403 there.
TAB_PATHS = {
    # Linking Discord only serves the site buttons on Live.
    # The chat on Live is for everyone who sees Live.
    "live": (
        "/api/overview",
        "/api/site",
        "/api/site/",
        "/api/discord",
        "/api/discord/",
        "/api/chat",
        "/api/chat/",
    ),
    # The Pochven map and the notes people pin on its systems (2026-12-01).
    # The map chat needs the map too (audit 2), not only the map notes right.
    "map": ("/api/map", "/api/map/", "/api/map-chat", "/api/map-chat/"),
    # The chat on the map with its intel pings goes with the map notes.
    "mapnotes": ("/api/map-chat", "/api/map-chat/"),
    "ranking": ("/api/ranking",),
    "history": ("/api/history",),
    "kills": ("/api/kills", "/api/roster"),
    "list762": ("/api/list762",),
    "roster": ("/api/roster-new",),
    "intel": ("/api/intel",),
    "market": ("/api/market", "/api/items", "/api/watchlist", "/api/watch/"),
}
# An admin previews a role with this header; the request then gets exactly that role's rights.
VIEW_AS_HEADER = "X-Wabot-View-As"
# One finished site, measured from a wallet before and after (2026-11-12).
DEFAULT_PAYOUT = {"isk_per_site": 1_608_750_000, "lp_per_site": 128_704}
STATUS_PROPERTIES = (
    "ActiveState",
    "SubState",
    "ActiveEnterTimestamp",
    "NRestarts",
    "MainPID",
    "LoadState",
)


# Password ------------------------------------------------------------------


def hash_password(password: str, *, salt: bytes | None = None) -> dict:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters.")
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
    1.30.0. The result is the caller's own copy."""
    return store.accounts()


def save_users(store: PanelStore, users: dict) -> None:
    store.save_accounts(users)


def import_users(store: PanelStore, path: Path) -> None:
    """panel-auth.json (before 1.30.0) moves into the database once and is set aside. A
    single-password file from the first 1.13.0 beta becomes the admin account `admin`.
    Never into a database that has accounts: an old file would bring removed ones back."""
    data, imported = import_json(path)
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
        save_users(store, users)
        imported()


def valid_username(name) -> bool:
    return isinstance(name, str) and USERNAME_PATTERN.fullmatch(name) is not None


def choice(value, allowed):
    """`value` when it is one of `allowed` (a list or object sent instead gives None)."""
    return value if isinstance(value, str) and value in allowed else None


def address_group(address: str) -> str:
    """IPv6 addresses count per /64 (one home or phone has a whole /64)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def printable(text, limit: int = 300) -> str:
    """One line for the audit log: no line breaks or control characters."""
    text = text if isinstance(text, str) else repr(text)
    return "".join(c if c.isprintable() else " " for c in text)[:limit]


def squash_name(text) -> str:
    """A name without case, spaces, dots, _ - and ': "Big.Boss" and "big boss" are one name
    on the site board and in the chat (audit 3, M8)."""
    return re.sub(r"[\s._\-']+", "", text).casefold() if isinstance(text, str) else ""


def name_in_use(users: dict, name: str, *, by: str | None = None) -> bool:
    """A login is taken while an account has it, or still uses it as its board ID
    (`web_id`, the first login of a renamed account), or someone else shows it as their
    board name (audit 3, M8); `by` may reuse its own. Look-alikes count too: "B.o.b" is
    taken while "bob" exists, like a board name (audit 6, 6A-3)."""
    wanted = name.lower() if isinstance(name, str) else name
    squashed = squash_name(name)
    return any(
        other != by
        and (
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
        )
        for other, entry in users.items()
    )


def account_key(users: dict, name: str) -> str | None:
    """The account a typed login means: exact, else the one that differs only in case."""
    if name in users:
        return name
    wanted = name.lower()
    return next((key for key in users if key.lower() == wanted), None)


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
    """Create an account or change its password (and role when `admin` is given).

    `create=True` only makes a new account (a taken name is refused), `create=False` only
    changes one that exists, so a request that waited for scrypt never brings back an
    account removed meanwhile (audit 3, M1). None (the command line) does either."""
    if not valid_username(name):
        raise ValueError(
            "A login name has 2-32 characters: letters, digits, dot, dash or underscore."
        )
    users = load_users(store)
    if create is False and name not in users:
        raise ValueError("No such account.")
    if create and (name in users or name_in_use(users, name)):
        raise ValueError("That login name is taken.")
    if name not in users and len(users) >= MAX_USERS:
        raise ValueError(f"The panel can have at most {MAX_USERS} accounts.")
    if name not in users and name_in_use(users, name):
        raise ValueError("That login name is taken.")
    entry = {**users.get(name, {}), **(hashed or hash_password(password))}
    if forget_devices:  # a new password: browsers that knew the old one start over
        entry.pop("devices", None)
        entry.pop("places", None)
    if admin is not None:
        entry["admin"] = admin
    entry.setdefault("admin", not users)  # the first account is an admin
    if pending:
        entry["pending"] = True
    elif pending is False:
        entry.pop("pending", None)
    users[name] = entry
    if not any(user.get("admin") for user in users.values()):
        raise ValueError("At least one account must be an admin.")
    save_users(store, users)


async def set_user_async(store: PanelStore, name: str, password: str, **options) -> None:
    """set_user with scrypt (~40 ms) in a thread; the account is still saved here."""
    if not valid_username(name):
        set_user(store, name, password, **options)  # raises the usual message
    hashed = await asyncio.to_thread(hash_password, password)
    set_user(store, name, password, hashed=hashed, **options)


def forget_seconds(key: str) -> int:
    """How long wrong passwords are remembered: an account's for an hour, an address's
    for a day."""
    return LOGIN_FORGET_SECONDS if key.startswith("ip:") else USER_FORGET_SECONDS


def place_tag(address: str) -> str:
    """A short tag of the address group (home /64 or IPv4) an account logged in from."""
    return hashlib.sha256(address_group(address).encode()).hexdigest()[:16]


def save_password(store: PanelStore, password: str) -> None:
    """Older single-password form: sets the password of the `admin` account."""
    set_user(store, LEGACY_USER, password, admin=True)


# Settings view -------------------------------------------------------------


def board_view(board: SiteBoardSettings) -> dict:
    return {
        "channel_id": board.channel_id or "",
        # The board channel is stored when everything shares one channel; show it empty.
        "timer_channel_id": "" if board.one_channel else (board.timer_channel_id or ""),
        "kino_role_id": board.kino_role_id or "",
        "niarja_role_id": board.niarja_role_id or "",
        "archee_role_id": board.archee_role_id or "",
        "keep_timer_command": board.keep_timer_command,
        "chat_channel_id": board.chat_channel_id or "",
        "map_chat_channel_id": board.map_chat_channel_id or "",
    }


def settings_view(config: dict) -> dict:
    """What the panel shows: no token, nothing that is not edited here."""
    servers = []
    for item in config.get("servers", []):
        server = ServerSettings.from_json(item)
        servers.append(
            {
                "id": server.guild_id,
                "name": server.name,
                "features": {name: getattr(server, name) for name in FEATURES},
                "site_board": board_view(server.site_board),
            }
        )
    alerts = config.get("alerts") or {}
    return {"servers": servers, "admin_user_id": alerts.get("admin_user_id") or ""}


def _id(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("IDs must be text.")
    return value.strip() or None


def apply_server(config: dict, guild_id: str, changes: dict) -> dict:
    """Name, feature switches and site board of one server; everything else is kept."""
    if not isinstance(changes, dict):
        raise ValueError("Invalid request.")
    result = copy.deepcopy(config)
    for item in result.get("servers", []):
        if item.get("id") == guild_id:
            break
    else:
        raise ValueError("This server is not in the configuration.")
    if "name" in changes:
        if not isinstance(changes["name"], str):
            raise ValueError("The server name must be text.")
        item["name"] = changes["name"].strip()
    if "features" in changes:
        features = changes["features"]
        if not isinstance(features, dict) or set(features) - set(FEATURES):
            raise ValueError("Unknown feature.")
        if any(type(value) is not bool for value in features.values()):
            raise ValueError("Feature switches must be on or off.")
        item["features"] = {**item.get("features", {}), **features}
    if "site_board" in changes:
        board = changes["site_board"]
        if not isinstance(board, dict):
            raise ValueError("Invalid site board settings.")
        keep = board.get("keep_timer_command", False)
        if type(keep) is not bool:
            raise ValueError("The /timer switch must be on or off.")
        settings = SiteBoardSettings(
            channel_id=_id(board.get("channel_id")),
            timer_channel_id=_id(board.get("timer_channel_id")),
            kino_role_id=_id(board.get("kino_role_id")),
            niarja_role_id=_id(board.get("niarja_role_id")),
            archee_role_id=_id(board.get("archee_role_id")),
            keep_timer_command=keep,
            chat_channel_id=_id(board.get("chat_channel_id")),
            map_chat_channel_id=_id(board.get("map_chat_channel_id")),
        )
        item["site_board"] = settings.to_json()
    return validate_config(result)


def apply_admin(config: dict, admin_user_id) -> dict:
    result = copy.deepcopy(config)
    result["alerts"] = {"admin_user_id": _id(admin_user_id)}
    return validate_config(result)


# Bot service ---------------------------------------------------------------


async def systemctl_show(service: str) -> dict:
    process = await asyncio.create_subprocess_exec(
        "systemctl",
        "show",
        service,
        "--property=" + ",".join(STATUS_PROPERTIES),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=10)
    except (TimeoutError, asyncio.CancelledError):
        # A hung systemctl must not stay behind, one per status call (audit 3, M11).
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(process.wait(), timeout=2)
        raise
    values = {}
    for line in output.decode("utf-8", "replace").splitlines():
        key, _, value = line.partition("=")
        values[key] = value
    return values


def read_log(path: Path, offset: int | None, file: str | None = None) -> dict:
    """New log text after `offset`, or the end of the log when `offset` is None."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return {"text": "", "offset": 0, "reset": True}
    size, same = info.st_size, f"{info.st_dev}-{info.st_ino}"
    # First call, or the log was rotated (a new file, even one that grew past the offset).
    reset = offset is None or offset > size or (file is not None and file != same)
    start = max(0, size - LOG_TAIL_BYTES) if reset else offset
    with path.open("rb") as stream:
        stream.seek(start)
        data = stream.read(min(size - start, LOG_CHUNK_BYTES))
    if reset and start > 0:
        # Start at a whole line.
        newline = data.find(b"\n")
        data = data[newline + 1 :] if newline >= 0 else b""
    return {
        "text": data.decode("utf-8", "replace"),
        "offset": start + len(data),
        "reset": reset,
        "file": same,
    }


# Web application -----------------------------------------------------------


def shown_name(users: dict, user: str) -> str:
    """board_name() from accounts already read: one read of the file for a whole chat
    view, not one per reaction (audit 5, 5A-1)."""
    entry = users.get(user)
    name = entry.get("board_name") if isinstance(entry, dict) else None
    return name if isinstance(name, str) and BOARD_NAME.fullmatch(name) else user


@dataclass
class Panel:
    config_path: Path
    log_path: Path
    auth_path: Path
    control_path: Path
    audit_path: Path | None = None
    # The panel's own database (ADR 0002); None: panel.sqlite3 next to the accounts file.
    store_path: Path | None = None
    database_path: Path | None = None
    market_path: Path | None = None
    options_path: Path | None = None
    sessions_path: Path | None = None
    link_folder: Path | None = None
    roster_path: Path | None = None
    chat_path: Path | None = None
    map_path: Path | None = None
    market_watch: object = None
    names: object = None
    service: str = "wabot"
    public: bool = False
    # "https://<domain>" of the public panel, from the requests it gets (1.17.3): Discord
    # loads the pictures of web pilots from here.
    public_base: str | None = None
    show_status: object = systemctl_show
    clock: object = time.time
    sessions: dict = field(default_factory=dict)
    failures: dict = field(default_factory=dict)
    login_tries: dict = field(default_factory=dict)  # "ip:…"/"user:…" -> (wrong, until, last)
    login_targets: dict = field(default_factory=dict)  # "ip:…" -> logins it guessed
    checking: set = field(default_factory=set)  # login keys with a password check running
    _sessions_loaded: bool = False
    action_times: dict = field(default_factory=dict)
    pending_actions: dict = field(default_factory=dict)
    # What site-bug-rights.json last got from this panel (None: not written yet).
    _bug_rights_saved: list | None = field(default=None, repr=False)
    map_chat_path: Path | None = None
    _chats: dict = field(default_factory=dict)
    _chat_saved: dict = field(default_factory=dict)  # room -> {id: JSON text in the database}
    _store: PanelStore | None = field(default=None, repr=False)
    chat_seen: dict = field(default_factory=dict)  # room -> {login: (seen at, shown name)}
    _map: dict | None = None
    avatar_times: dict = field(default_factory=dict)  # login -> recent avatar changes
    push: object = None  # PushCenter, made on first use
    push_tests: dict = field(default_factory=dict)  # login -> last test push
    chat_times: dict = field(default_factory=dict)  # login -> recent message times
    loud_pings: dict = field(default_factory=dict)  # (login, system, gate, kind) -> last
    budgets: dict = field(default_factory=dict)  # (what, login) -> recent times
    answer_pushes: dict = field(default_factory=dict)  # (message id, login) -> last push
    image_bytes: dict = field(default_factory=dict)  # login -> [(time, bytes)]
    page_seen: dict = field(default_factory=dict)  # login -> last chat check from a visible page
    crabs: dict = field(default_factory=dict)  # chat user -> place among the week's top three
    crabs_at: float = 0.0
    gif_cache: dict = field(default_factory=dict)  # (words, page) -> (time, answer)
    ops: Ops | None = field(default=None, repr=False)  # admin Ops dashboard, made by create_app

    # The panel's own database (1.30.0, ADR 0002): data/panel/panel.sqlite3 on a server.
    # The accounts file older versions kept moves in when it is first opened.

    @property
    def store(self) -> PanelStore:
        if self._store is None:
            self._store = PanelStore(self.store_path or self.auth_path.parent / STORE_NAME)
            import_users(self._store, self.auth_path)
        return self._store

    # Sessions and login. Only a hash of each token is kept, in memory and in the
    # database, so logins survive a panel restart or update.

    def _sessions(self) -> dict:
        if not self._sessions_loaded:
            self._sessions_loaded = True
            now = self.clock()
            try:
                stored = self.store.sessions()
            except sqlite3.Error as exc:
                LOG.warning("Logins not read: %s", exc)
                stored = {}
            self.sessions.update((key, value) for key, value in stored.items() if value[1] > now)
            data, imported = import_json(self.sessions_path)  # sessions.json before 1.30.0
            if isinstance(data, dict):
                for key, value in data.items():
                    try:
                        name, expires, remember = value
                        if isinstance(name, str) and float(expires) > now:
                            self.sessions.setdefault(key, (name, float(expires), bool(remember)))
                    except (ValueError, TypeError):
                        pass
                self._save_sessions()
                imported()
        return self.sessions

    def _save_sessions(self) -> None:
        now = self.clock()
        for key, (_, expires, _) in list(self.sessions.items()):
            if expires < now:
                del self.sessions[key]
        try:
            self.store.save_sessions(self.sessions, now)
        except sqlite3.Error as exc:
            LOG.warning("Logins not saved: %s", exc)

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def _drop(self, key: str) -> None:
        if self._sessions().pop(key, None) is not None:
            self._save_sessions()

    def user(self, request: web.Request) -> str | None:
        """The logged-in account of a request, or None. Removed accounts lose access at once."""
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            return None
        key = self._key(token)
        session = self._sessions().get(key)
        if session is None:
            return None
        name, expires, _ = session
        if expires < self.clock():
            self._drop(key)
            return None
        try:
            entry = load_users(self.store).get(name)
            if entry is None or entry.get("pending"):
                self._drop(key)
                return None
        except sqlite3.Error:
            return None
        return name

    def renew(self, request: web.Request, response: web.StreamResponse) -> None:
        """Push a remembered login another 30 days out once half of it has passed."""
        if SESSION_COOKIE in response.cookies:
            # The answer already sets a new login (or ends one): the old cookie the browser
            # sent must not overwrite it (audit 5, 5A-6).
            return
        token = request.cookies.get(SESSION_COOKIE, "")
        key = self._key(token)
        session = self._sessions().get(key)
        if session is None or not session[2] or session[1] - self.clock() > RENEW_BELOW_SECONDS:
            return
        self.sessions[key] = (session[0], self.clock() + REMEMBER_SECONDS, True)
        self._save_sessions()
        self._set_cookie(response, token, REMEMBER_SECONDS)

    def _set_cookie(self, response: web.StreamResponse, token: str, max_age: int | None) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=max_age,
            httponly=True,
            secure=self.public,
            samesite="Strict",
            path="/",
        )

    def is_admin(self, name: str) -> bool:
        try:
            return bool(load_users(self.store).get(name, {}).get("admin"))
        except sqlite3.Error:
            return False

    def end_sessions(self, name: str, keep: str | None = None) -> None:
        kept = self._key(keep) if keep else None
        for key, (owner, _, _) in list(self._sessions().items()):
            if owner == name and key != kept:
                del self.sessions[key]
        self._save_sessions()

    def client_address(self, request: web.Request) -> str:
        address = request.remote or ""
        if self.public and is_loopback(address):
            # Behind the HTTPS proxy on this server: the proxy adds the real address last.
            forwarded = request.headers.get("X-Forwarded-For", "")
            last = forwarded.rsplit(",", 1)[-1].strip()
            if last:
                return last
        return address

    def audit(self, request: web.Request, action: str) -> None:
        if self.audit_path is None:
            return
        stamp = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(self.clock()))
        name = printable(request.get(PANEL_USER) or "-", 40)
        address = printable(self.client_address(request), 64)
        line = f"{stamp}  {name}  {address}  {printable(action)}\n"
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            if self.audit_path.exists() and self.audit_path.stat().st_size > AUDIT_MAX_BYTES:
                # .4 -> .5, …, the file itself -> .1 (audit 5, 5A-3).
                for number in range(AUDIT_FILES, 0, -1):
                    older = self.audit_path.with_name(f"{self.audit_path.name}.{number - 1}")
                    if number == 1:
                        older = self.audit_path
                    if older.exists():
                        os.replace(
                            older, self.audit_path.with_name(f"{self.audit_path.name}.{number}")
                        )
            with self.audit_path.open("a", encoding="utf-8") as stream:
                stream.write(line)
        except OSError:
            pass

    def _sweep_limits(self, force: bool = False) -> None:
        """Forget old wrong-password and sign-up counters; never keep more than
        MAX_LIMIT_ENTRIES of each (audit 3)."""
        now = self.clock()
        if not force and now - getattr(self, "_swept_at", -1e9) < LIMIT_SWEEP_SECONDS:
            if max(len(self.login_tries), len(self.failures)) <= MAX_LIMIT_ENTRIES:
                return
        self._swept_at = now
        self.login_tries = {
            key: entry
            for key, entry in self.login_tries.items()
            if now - entry[2] < forget_seconds(key) or entry[1] > now
        }
        self.failures = {
            key: entry
            for key, entry in self.failures.items()
            if now - entry[1] < max(LOCKOUT_SECONDS, SIGNUP_WINDOW_SECONDS)
        }
        self.login_targets = {
            key: names for key, names in self.login_targets.items() if key in self.login_tries
        }
        for store, when in ((self.login_tries, 2), (self.failures, 1)):
            if len(store) > MAX_LIMIT_ENTRIES:
                # Keep the newest; the global counters ("…:*") always stay.
                keep = sorted(store, key=lambda k: (k.endswith(":*"), store[k][when]))
                for key in keep[: len(store) - MAX_LIMIT_ENTRIES]:
                    if not key.endswith(":*"):
                        del store[key]
        if len(self.login_targets) > MAX_LIMIT_ENTRIES:
            self.login_targets = dict(list(self.login_targets.items())[-MAX_LIMIT_ENTRIES:])

    def _locked(self, key: str, limit: int) -> bool:  # sign-ups per address per hour
        count, since = self.failures.get(key, (0, 0.0))
        if self.clock() - since >= LOCKOUT_SECONDS:
            self.failures.pop(key, None)
            return False
        return count >= limit

    def _fail(self, key: str) -> None:
        count, since = self.failures.get(key, (0, self.clock()))
        if self.clock() - since >= LOCKOUT_SECONDS:
            count, since = 0, self.clock()
        self.failures[key] = (count + 1, since)

    def _wrong_code(self, key: str, given: object) -> None:
        """A wrong invite code counts for the address and for everyone together."""
        self._fail(key)
        if isinstance(given, str) and given.strip():
            self._fail("badcode:*")
            if self.failures["badcode:*"][0] == WRONG_CODES_PER_HOUR:
                self._login_alert(
                    f"🎟️ Web panel: {WRONG_CODES_PER_HOUR} wrong invite codes in an hour. "
                    "The shared sign-up code is paused for the hour (one-time codes still "
                    "work); consider a new code.",
                    kind="codes",
                )

    # Wrong passwords: growing waits, then a block an admin lifts --------------------

    def _blocks_path(self) -> Path | None:
        return self.link_folder / BLOCKS_FILE if self.link_folder is not None else None

    def login_blocks(self) -> dict:
        """{"ip:…" or "user:…": {"at", "wrong"}}; kept in the database, so a restart keeps
        them (login-blocks.json before 1.30.0)."""
        if not hasattr(self, "_blocks"):
            path = self._blocks_path()
            try:
                data = self.store.document("login-blocks", path) if path is not None else None
            except sqlite3.Error:
                data = None
            data = data if isinstance(data, dict) else {}
            self._blocks = {k: v for k, v in data.items() if isinstance(v, dict)}
        return self._blocks

    def _save_blocks(self) -> None:
        if self._blocks_path() is not None:
            try:
                self.store.save_document("login-blocks", self._blocks)
            except sqlite3.Error:
                pass

    def login_wait(
        self, address: str, name: str = "", known: bool = False, place: bool = False
    ) -> tuple[str, int] | None:
        """("blocked", 0) or ("wait", seconds) when this login may not be tried now.
        `known`: this browser logged in to the account before, so the account's own
        waits (someone else guessing its password) do not stop it, nor an address block.
        `place`: the account logged in from this address group before: no account waits."""
        address = address_group(address)
        skip = known or place
        keys = ["ip:" + address] + (["user:" + name] if name and not skip else [])
        blocks = self.login_blocks()
        now = self.clock()
        block = blocks.get("ip:" + address)
        if block is not None and now - (block.get("at") or 0) >= ADDRESS_BLOCK_SECONDS:
            del blocks["ip:" + address]  # an address block lasts a day
            self._save_blocks()
            block = None
        if block is not None and not known:
            return "blocked", 0
        wait = 0.0
        for key in keys:
            wrong, until, last = self.login_tries.get(key, (0, 0.0, 0.0))
            if now - last >= forget_seconds(key):
                self.login_tries.pop(key, None)
                continue
            wait = max(wait, until - now)
        return ("wait", math.ceil(wait)) if wait > 0 else None

    def _login_wrong(self, request: web.Request, key: str, free: int, quiet: bool = False) -> None:
        now = self.clock()
        wrong, until, last = self.login_tries.get(key, (0, 0.0, 0.0))
        if now - last >= forget_seconds(key):
            wrong = 0
        wrong += 1
        step = wrong - free  # 0 = the first wrong password that locks
        if step >= len(LOGIN_STEPS) and not key.startswith("ip:"):
            step = len(LOGIN_STEPS) - 1  # an account only waits, it is never blocked
            account = key.split(":", 1)[1]
            if quiet:
                pass
            elif wrong == free + len(LOGIN_STEPS) and key.startswith("pw:"):
                # Wrong *current* passwords while logged in: someone has the session.
                self.audit(
                    request, f"password change waits for {account} after {wrong} wrong tries"
                )
                self._login_alert(
                    f"🔑 Web panel: the logged-in account {account} entered a wrong current "
                    f"password {wrong} times when changing it. Changing the password waits "
                    "15 minutes; you can end the wait under Account → Blocked logins.",
                    kind="pw",
                    who=account,
                )
            elif wrong == free + len(LOGIN_STEPS):
                self.audit(request, f"login waits for account {account} after {wrong} wrong tries")
                self._login_alert(
                    f"🔑 Web panel: someone keeps guessing the password of {account} "
                    f"({wrong} wrong tries). New browsers wait 15 minutes; you can end the "
                    "wait under Account → Blocked logins.",
                    kind="user",
                    who=account,
                )
        if step >= len(LOGIN_STEPS):
            self.login_tries.pop(key, None)
            self.login_targets.pop(key, None)
            self.login_blocks()[key] = {"at": int(now), "wrong": wrong}
            self._save_blocks()
            what = "address " + key[3:]
            self.audit(request, f"login blocked for {what} after {wrong} wrong passwords")
            self._login_alert(
                f"🔒 Web panel: logging in is blocked for a day for the {what} after {wrong} "
                "wrong passwords. Unblock it under Account → Blocked logins (or run "
                "ODBLOKUJ_LOGOWANIE.bat).",
                kind="ip",
                who=key,
            )
            return
        until = now + LOGIN_STEPS[step] if step >= 0 else 0.0
        self.login_tries[key] = (wrong, until, now)

    def _login_alert(self, text: str, kind: str = "other", who: str = "") -> None:
        """At most one alert an hour per kind and account (or address): one noisy guesser
        does not hide the alert about another (audit 3). The next one says how many were
        held back."""
        now = self.clock()
        if not isinstance(getattr(self, "_alerted", None), dict):
            self._alerted = {}
        key = (kind, who)
        last, held = self._alerted.get(key, (None, 0))
        if last is not None and now - last < ALERT_EVERY_SECONDS:
            self._alerted[key] = (last, held + 1)
            return
        if held:
            text += f" ({held} more such alert(s) in the last hour were not sent.)"
        self._alerted[key] = (now, 0)
        if len(self._alerted) > 500:  # forget alerts older than the hour
            self._alerted = {
                k: v for k, v in self._alerted.items() if now - v[0] < ALERT_EVERY_SECONDS
            }
        self.alert_admin(text)

    def known_place(self, users: dict, name: str, address: str) -> bool:
        entry = users.get(name)
        if not isinstance(entry, dict):
            return False
        return place_tag(address) in (entry.get("places") or [])

    def known_device(self, request: web.Request, users: dict, name: str) -> bool:
        token = request.cookies.get(DEVICE_COOKIE, "")
        entry = users.get(name)
        if not token or not isinstance(entry, dict):
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        return digest in (entry.get("devices") or [])

    def _remember_device(
        self, request: web.Request, response: web.StreamResponse, name: str
    ) -> None:
        users = load_users(self.store)
        if name not in users:
            return
        changed = False
        place = place_tag(self.client_address(request))
        places = [p for p in users[name].get("places") or [] if isinstance(p, str)]
        if place not in places:
            users[name]["places"] = (places + [place])[-MAX_PLACES:]
            changed = True
        token = request.cookies.get(DEVICE_COOKIE, "")
        # One cookie per browser: a second account on the same browser adds the same one,
        # so the first account's browser stays known (audit 2).
        if not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", token):
            token = secrets.token_urlsafe(24)
        if not self.known_device(request, users, name) or token != request.cookies.get(
            DEVICE_COOKIE
        ):
            devices = [d for d in users[name].get("devices") or [] if isinstance(d, str)]
            digest = hashlib.sha256(token.encode()).hexdigest()
            if digest not in devices:
                users[name]["devices"] = (devices + [digest])[-MAX_DEVICES:]
                changed = True
        if changed:
            save_users(self.store, users)
        response.set_cookie(
            DEVICE_COOKIE,
            token,
            max_age=365 * 24 * 3600,
            httponly=True,
            secure=self.public,
            samesite="Strict",
            path="/",
        )

    def password_busy(self) -> bool:
        return getattr(self, "_password_waiting", 0) >= PASSWORD_QUEUE

    async def password_ok(self, stored: dict, password: str) -> bool:
        """scrypt takes ~40 ms: run it in a thread so the page stays quick for everyone."""
        if not hasattr(self, "_password_checks"):
            self._password_checks = asyncio.Semaphore(PASSWORD_CHECKS)
        self._password_waiting = getattr(self, "_password_waiting", 0) + 1
        try:
            async with self._password_checks:
                return await asyncio.to_thread(check_password, stored, password)
        finally:
            self._password_waiting -= 1

    def alert_admin(self, text: str) -> None:
        """A Discord message to the bot's admin: the bot picks the file up within seconds."""
        if self.link_folder is None:
            return
        folder = self.link_folder / panel_link.ALERTS_DIR
        try:
            folder.mkdir(parents=True, exist_ok=True)
            body = {"text": text[:900], "created_at": int(self.clock())}
            atomic_write(folder / f"{secrets.token_hex(8)}.json", json.dumps(body).encode())
        except OSError:
            pass

    async def blocks_view(self, request: web.Request) -> web.Response:
        rows = [
            {"key": key, "at": entry.get("at"), "wrong": entry.get("wrong")}
            for key, entry in sorted(self.login_blocks().items())
        ]
        now = self.clock()
        for key, (wrong, until, last) in sorted(self.login_tries.items()):
            # An account someone is guessing: new browsers wait. The admin can end that.
            # "pw:": wrong current passwords when changing it (audit 3).
            if key.startswith(("user:", "pw:")) and until > now:
                rows.append({"key": key, "at": int(last), "wrong": wrong, "until": int(until)})
        return web.json_response({"blocks": rows})

    async def unblock(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        blocks = self.login_blocks()
        if key not in blocks and key not in self.login_tries:
            return error("Nothing is blocked there.", 404)
        if key in blocks:
            del blocks[key]
            self._save_blocks()
        self.login_tries.pop(key, None)
        self.login_targets.pop(key, None)
        self.audit(request, f"unblocked logging in for {key}")
        return await self.blocks_view(request)

    async def login(self, request: web.Request) -> web.Response:
        self._sweep_limits()
        address = self.client_address(request)
        body = await json_body(request)
        name = body.get("username")
        name = name.strip() if isinstance(name, str) else ""
        password = body.get("password")
        try:
            users = load_users(self.store)
        except sqlite3.Error:
            users = {}
        if not users:
            return error("No panel account exists. Run: wabot-cli panel-user NAME", 503)
        name = account_key(users, name) or name
        known = self.known_device(request, users, name)
        place = self.known_place(users, name, address)
        refused = self.login_wait(address, name.lower(), known, place)
        if refused is not None:
            kind, seconds = refused
            if kind == "blocked":
                return error(
                    "Logging in is blocked after too many wrong passwords. "
                    "An admin can unblock it.",
                    403,
                )
            if seconds <= 90:
                return error(f"Too many wrong passwords. Try again in {seconds} seconds.", 429)
            minutes = math.ceil(seconds / 60)
            return error(f"Too many wrong passwords. Try again in {minutes} minutes.", 429)
        stored = users.get(name)
        ip_key, user_key = "ip:" + address_group(address), "user:" + name.lower()
        # One check at a time per address and per account: a burst of parallel requests
        # cannot slip past the counter while scrypt runs (audit 2, H1).
        keys = {ip_key, user_key}
        if keys & self.checking:
            return error("Too many tries at once. Try again in a second.", 429)
        if self.password_busy():
            return error("The panel is busy. Try again in a few seconds.", 503)
        self.checking |= keys
        try:
            # An unknown login runs scrypt too (against a hash nobody knows): the time of
            # the answer does not tell which logins exist (audit 6, 6A-1).
            right = (
                isinstance(password, str)
                and await self.password_ok(stored if stored is not None else dummy_hash(), password)
                and stored is not None
            )
            if not right:
                request[PANEL_USER] = name if name in users else "?"
                self.audit(request, "login failed" + ("" if name in users else " (unknown login)"))
                self._login_wrong(request, ip_key, LOGIN_FAILURES)
                targets = self.login_targets.setdefault(ip_key, set())
                if len(targets) < 50:
                    targets.add(name.lower() if name in users else "?")
                if name in users:
                    self._login_wrong(request, user_key, USER_LOGIN_FAILURES)
                elif valid_username(name):
                    # A login that does not exist waits like one that does, or a "try again
                    # in 30 seconds" would tell which logins exist (audit 6, 6A-2). No audit
                    # line or alert for it.
                    self._login_wrong(request, user_key, USER_LOGIN_FAILURES, quiet=True)
                await asyncio.sleep(0.5)
                return error("Wrong login or password.", 401)
        finally:
            self.checking -= keys
        # The address starts over only when all its wrong tries were for this account:
        # a good login to one's own account does not clear guesses at someone else's.
        if self.login_targets.get(ip_key, set()) <= {name.lower()}:
            self.login_tries.pop(ip_key, None)
            self.login_targets.pop(ip_key, None)
        if not known:  # someone else may still be guessing from elsewhere
            self.login_tries.pop(user_key, None)
        # scrypt ran in a thread: the account may have been removed or its password changed
        # meanwhile. Only the account as it is now counts (audit 3, M1).
        try:
            current = load_users(self.store).get(name)
        except sqlite3.Error:
            current = None
        if current is None or current.get("scrypt") != stored.get("scrypt"):
            return error("Wrong login or password.", 401)
        if current.get("pending"):
            return error("Your account is waiting for an admin to approve it.", 403)
        if needs_rehash(current):
            # The password is known right now: its hash moves to the current settings.
            # Nothing else in the account changes; a failure leaves the old hash working.
            try:
                await set_user_async(self.store, name, password, create=False)
            except (ValueError, sqlite3.Error):
                pass
        request[PANEL_USER] = name
        self.audit(
            request, "login" + (" (remember me)" if body.get("remember", True) is not False else "")
        )
        return self._start_session(request, name, body.get("remember", True) is not False)

    def _start_session(self, request: web.Request, name: str, remember: bool) -> web.Response:
        """A new login session (no await: the account was checked just before)."""
        token = secrets.token_urlsafe(32)
        sessions = self._sessions()
        own = sorted((k for k, v in sessions.items() if v[0] == name), key=lambda k: sessions[k][1])
        for key in own[: max(0, len(own) - MAX_USER_SESSIONS + 1)]:
            del sessions[key]
        if len(sessions) >= MAX_SESSIONS:
            # Forget the logins that end soonest.
            for key in sorted(sessions, key=lambda k: sessions[k][1])[
                : len(sessions) - MAX_SESSIONS + 1
            ]:
                del sessions[key]
        lifetime = REMEMBER_SECONDS if remember else SESSION_SECONDS
        sessions[self._key(token)] = (name, self.clock() + lifetime, remember)
        self._save_sessions()
        response = web.json_response({"ok": True})
        # Without "remember me" the cookie ends when the browser closes.
        self._set_cookie(response, token, REMEMBER_SECONDS if remember else None)
        self._remember_device(request, response, name)
        return response

    async def logout(self, request: web.Request) -> web.Response:
        token = request.cookies.get(SESSION_COOKIE, "")
        if token:
            self._drop(self._key(token))
        response = web.json_response({"ok": True})
        response.del_cookie(SESSION_COOKIE, path="/")
        return response

    async def me(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        role, tabs = request[PANEL_ACCESS]
        return web.json_response(
            {
                "username": name,
                "admin": role is None,
                "moderator": role is None or "users" in tabs,
                "role": role,
                "tabs": list(tabs),
                "preview": request.get(PANEL_PREVIEW),
                "lang": self.user_lang(name),
                "languages": LANGUAGES,
                "version": __version__,
                **self.avatar_info(name),
            }
        )

    # Roles: which tabs an account sees

    def roles(self) -> dict:
        options = self.options()
        saved = options.get("roles")
        version = options.get("roles_version")
        version = version if type(version) is int else 1
        roles = {DEFAULT_ROLE: {"tabs": list(DEFAULT_TABS)}}
        if isinstance(saved, dict):
            for name, entry in saved.items():
                if name == DEFAULT_ROLE or not isinstance(entry, dict):
                    continue
                tabs = set(entry.get("tabs") or [])
                if version < 2:
                    tabs |= {"map"} if name == "user" else {"map", "mapnotes"}
                if version < 3 and name == "editor":
                    tabs.add("users")
                roles[name] = {"tabs": [tab for tab in ROLE_CHOICES if tab in tabs]}
        for name, tabs in STARTER_ROLES.items():
            roles.setdefault(name, {"tabs": [tab for tab in ROLE_CHOICES if tab in tabs]})
        return roles

    def access(self, request: web.Request, name: str) -> tuple[str | None, tuple]:
        """(role, tabs) for this request; role None = full admin access."""
        roles = self.roles()
        if self.is_admin(name):
            preview = request.headers.get(VIEW_AS_HEADER, "")
            if preview not in roles:
                return None, ROLE_CHOICES
            request[PANEL_PREVIEW] = preview
            return preview, tuple(roles[preview]["tabs"])
        try:
            role = load_users(self.store).get(name, {}).get("role")
        except sqlite3.Error:
            return DEFAULT_ROLE, ()
        if role is None:
            role = DEFAULT_ROLE
        if not isinstance(role, str) or role not in roles:
            return str(role), ()  # a role that is gone opens nothing (never Trusted)
        return role, tuple(roles[role]["tabs"])

    async def get_roles(self, request: web.Request) -> web.Response:
        return web.json_response(
            {"roles": self.roles(), "tabs": list(ROLE_TABS), "rights": list(ROLE_RIGHTS)}
        )

    async def save_roles(self, request: web.Request) -> web.Response:
        body = (await json_body(request)).get("roles")
        if not isinstance(body, dict) or len(body) > MAX_ROLES:
            return error(f"Send up to {MAX_ROLES} roles.", 400)
        roles = {}
        for name, entry in body.items():
            if not isinstance(name, str) or not ROLE_NAME.fullmatch(name):
                return error(
                    "A role name has 1-24 characters: small letters, digits, space, . - _ +", 400
                )
            tabs = entry.get("tabs") if isinstance(entry, dict) else None
            if not isinstance(tabs, list) or any(tab not in ROLE_CHOICES for tab in tabs):
                return error("Unknown tab in a role.", 400)
            if name != DEFAULT_ROLE:
                roles[name] = {"tabs": [tab for tab in ROLE_CHOICES if tab in tabs]}
        if self.options_path is None:
            return error("Panel settings cannot be saved here.", 500)
        if request[PANEL_ACCESS][0] is not None:
            # A moderator cannot make more moderators or take the right away (audit 3, M12).
            # Compared with what the roles become: a starter role left out comes back with
            # its default tabs, "users" too (audit 5, 5A-4).
            before = self.roles()
            after = dict(roles)
            for role, tabs in STARTER_ROLES.items():
                after.setdefault(role, {"tabs": [tab for tab in ROLE_CHOICES if tab in tabs]})
            for role in set(after) | set(before):
                had = "users" in before.get(role, {}).get("tabs", ())
                has = "users" in after.get(role, {}).get("tabs", ())
                if role != DEFAULT_ROLE and had != has:
                    return error("Only a panel admin can give or take the Moderator right.", 403)
                # The site-board and 7.62 rights stay with the admins too (audit 2026-12-16):
                # a moderator could give them to any role, their own included.
                for right in ADMIN_ONLY_RIGHTS:
                    had = right in before.get(role, {}).get("tabs", ())
                    has = right in after.get(role, {}).get("tabs", ())
                    if had != has:
                        return error(
                            "Only a panel admin can change the 7.62 list and no-Discord rights.",
                            403,
                        )
        kept = set(roles) | {DEFAULT_ROLE}
        users = load_users(self.store)
        holders = sorted(n for n, e in users.items() if e.get("role") and e["role"] not in kept)
        codes = [i for i in self.invite_list() if i["role"] not in kept]
        shared = self.options().get("signup_code_role")
        if (
            holders
            or codes
            or (shared and shared not in kept and self.options().get("signup_code"))
        ):
            who = holders[:8] + [f"code {i['hint']}-…" for i in codes[:4]]
            who += ["the shared sign-up code"] if shared and shared not in kept else []
            return error(
                "A role still in use cannot be removed. Give these another role first: "
                + ", ".join(who),
                400,
            )
        options = self.options()
        options["roles"] = roles
        options["roles_version"] = ROLES_VERSION
        self.store.save_document("options", options)
        self.audit(request, "saved roles: " + ", ".join(sorted(roles)) if roles else "saved roles")
        return await self.get_roles(request)

    def _moderator_role(self, role) -> bool:
        """The role has the "users" right (a moderator); None is the default role."""
        role = role or DEFAULT_ROLE
        if not isinstance(role, str):
            return False
        return "users" in self.roles().get(role, {}).get("tabs", ())

    def _admin_only_target(
        self, request: web.Request, users: dict, name: str, new_role: str | None = None
    ) -> web.Response | None:
        """A moderator (not an admin) cannot change, rename or remove an admin account, nor
        another moderator, and cannot give an account a role with the Moderator right
        (audit 4, A-1): only an admin makes or removes moderators."""
        if request[PANEL_ACCESS][0] is None:
            return None
        if users.get(name, {}).get("admin"):
            return error("Only a panel admin can change an admin account.", 403)
        if self._moderator_role(users.get(name, {}).get("role")) or (
            new_role is not None and self._moderator_role(new_role)
        ):
            return error("Only a panel admin can give or take the Moderator right.", 403)
        return None

    async def set_role(self, request: web.Request) -> web.Response:
        name = request.match_info["username"]
        role = choice((await json_body(request)).get("role"), self.roles())
        if role is None:
            return error("Unknown role.", 400)
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        refused = self._admin_only_target(request, users, name, role)
        if refused:
            return refused
        if role == DEFAULT_ROLE:
            users[name].pop("role", None)
        else:
            users[name]["role"] = role
        save_users(self.store, users)
        self.audit(request, f"gave {name} the role {role}")
        return await self.users(request)

    async def rename_user(self, request: web.Request) -> web.Response:
        """An admin changes a login name; everything kept under the old name moves along."""
        old = request.match_info["username"]
        new = (await json_body(request)).get("username")
        new = new.strip() if isinstance(new, str) else new
        if not valid_username(new):
            return error(
                "A login name has 2-32 characters: letters, digits, dot, dash or underscore.",
                400,
            )
        users = load_users(self.store)
        if old not in users:
            return error("No such account.", 404)
        refused = self._admin_only_target(request, users, old)
        if refused:
            return refused
        if new == old:
            return await self.users(request)
        if name_in_use(users, new, by=old) or (
            self.name_retired(new) and new.lower() != old.lower()
        ):
            return error("That login name is taken.", 400)
        entry = users.pop(old)
        # The site board knows a Trusted+ pilot as "web:<first login>"; keep it.
        entry.setdefault("web_id", old)
        users[new] = entry
        save_users(self.store, users)
        self._forget_links(new)  # nothing left over under the new name
        for key, (owner, expires, remember) in list(self._sessions().items()):
            if owner == old:
                self.sessions[key] = (new, expires, remember)
        self._save_sessions()
        self._rename_in_links(old, new)
        self._rename_in_chat(old, new)
        self._move_gif_favourites(old, new)
        self.push_center().rename(old, new)
        for store in (self.action_times, self.page_seen, *self.chat_seen.values()):
            if old in store:
                store[new] = store.pop(old)
        for key, (owner, since) in list(self.pending_actions.items()):
            if owner == old:
                self.pending_actions[key] = (new, since)
        if request[PANEL_USER] == old:
            request[PANEL_USER] = new
        self.audit(request, f"renamed account {old} to {new}")
        # Last: the only wait, after everything else has moved (audit 3, M1).
        if self.market_watch is not None:
            await asyncio.to_thread(self.market_watch.rename, old, new)
        return await self.users(request)

    def _rename_in_links(self, old: str, new: str) -> None:
        """The Discord link moves to the new name; an unused /link code is dropped."""
        if self.link_folder is None or not self.link_folder.is_dir():
            return

        def move(links: dict) -> bool:
            if old not in links:
                return False
            links[new] = links.pop(old)
            return True

        self._change_links(move)
        path = self.link_folder / panel_link.CODES_FILE
        with contextlib.suppress(Timeout), panel_link.codes_lock(self.link_folder):
            codes = panel_link.read_json(path)
            kept = {
                key: entry
                for key, entry in codes.items()
                if not (isinstance(entry, dict) and entry.get("user") == old)
            }
            if kept != codes:
                panel_link.write_json(path, kept)

    def _change_links(self, change) -> None:
        """Read-change-write of discord-links.json under the lock the bot uses too
        (audit 4, B-2). `change` edits the dict and says whether to save it. A lock that
        stays taken does not keep a removed account's link: it is changed anyway."""
        path = self.link_folder / panel_link.LINKS_FILE
        try:
            with panel_link.links_lock(self.link_folder):
                links = panel_link.read_json(path)
                if change(links):
                    panel_link.write_json(path, links)
                return
        except Timeout:
            pass
        links = panel_link.read_json(path)
        if change(links):
            panel_link.write_json(path, links)

    def _rename_in_chat(self, old: str, new: str, keep_name: bool = False) -> None:
        for room in ("live", "map"):
            self._rename_in_room(room, old, new, keep_name)
        notes = self.map_notes()["notes"]
        if any(n.get("user") == old for n in notes):
            for n in notes:
                if n.get("user") == old:
                    n["user"] = new
                    if n.get("name") == old and not keep_name:
                        n["name"] = new
            self._save_map()

    def _rename_in_room(self, room: str, old: str, new: str, keep_name: bool = False) -> None:
        changed = False
        for message in self.chat(room)["messages"]:
            if message.get("user") == old:
                message["user"] = new
                if message.get("name") == old and not keep_name:
                    message["name"] = new
                changed = True
            mentions = message.get("mentions")
            if isinstance(mentions, list) and old in mentions:
                message["mentions"] = [new if u == old else u for u in mentions]
                changed = True
            answers = message.get("answers")
            if isinstance(answers, dict) and old in answers:
                message["answers"] = {(new if u == old else u): a for u, a in answers.items()}
                changed = True
            for users in (message.get("reactions") or {}).values():
                if isinstance(users, list) and old in users:
                    users[users.index(old)] = new
                    changed = True
        if changed:
            self._save_chat(room)

    # Removed accounts (fix plan 2026-12-01): their login is kept from sign-ups for 30 days,
    # and a new account with that login gets its own board ID, so it never takes over the
    # old account's Discord link, stats or chat messages.

    def retired(self) -> dict:
        found = self.options().get("retired")
        return found if isinstance(found, dict) else {}

    def name_retired(self, name) -> bool:
        entry = self.retired().get(name.lower()) if isinstance(name, str) else None
        return isinstance(entry, dict) and (entry.get("until") or 0) > self.clock()

    def _retire(self, name: str, entry: dict) -> None:
        if self.options_path is None:
            return
        options = self.options()
        retired = self.retired()
        ids = {name.lower(), str(entry.get("web_id") or name).lower()}
        for key in ids:
            retired[key] = {"until": self.clock() + RETIRED_NAME_SECONDS}
        options["retired"] = retired
        self.store.save_document("options", options)

    def _fresh_board_id(self, users: dict, name: str) -> None:
        """A login that a removed account had gets a board ID of its own."""
        if name not in users or name.lower() not in self.retired():
            return
        for number in range(2, 1000):
            candidate = f"{name[:28]}.{number}"
            if not name_in_use(users, candidate) and candidate.lower() not in self.retired():
                users[name]["web_id"] = candidate
                return

    def _forget_links(self, name: str) -> None:
        """The removed account's Discord link and unused /link codes go."""
        if self.link_folder is None or not self.link_folder.is_dir():
            return
        self._change_links(lambda links: links.pop(name, None) is not None)
        path = self.link_folder / panel_link.CODES_FILE
        with contextlib.suppress(Timeout), panel_link.codes_lock(self.link_folder):
            codes = panel_link.read_json(path)
            kept = {
                key: entry
                for key, entry in codes.items()
                if not (isinstance(entry, dict) and entry.get("user") == name)
            }
            if kept != codes:
                panel_link.write_json(path, kept)

    # Page language (2026-12-01): set by the invite code an account signs up with,
    # changeable under Account; an admin can change it in the account list.

    def user_lang(self, name: str) -> str:
        try:
            lang = load_users(self.store).get(name, {}).get("lang")
        except sqlite3.Error:
            return DEFAULT_LANG
        return lang if lang in LANGUAGES else DEFAULT_LANG

    def _set_lang(self, name: str, lang) -> web.Response | None:
        if choice(lang, LANGUAGES) is None:
            return error("Unknown language.", 400)
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        if lang == DEFAULT_LANG:
            users[name].pop("lang", None)
        else:
            users[name]["lang"] = lang
        save_users(self.store, users)
        return None

    async def save_own_lang(self, request: web.Request) -> web.Response:
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        lang = (await json_body(request)).get("lang")
        name = request[PANEL_USER]
        if choice(lang, LANGUAGES) is not None and lang == self.user_lang(name):
            return web.json_response({"ok": True, "lang": lang})  # no change, no audit (5A-3)
        if choice(lang, LANGUAGES) is not None and not self._spend(
            "profile", name, PROFILE_CHANGES_PER_HOUR, 3600
        ):
            return error("Slow down a little and try again.", 429)
        refused = self._set_lang(name, lang)
        if refused:
            return refused
        self.audit(request, f"set the page language to {lang}")
        return web.json_response({"ok": True, "lang": lang})

    async def set_user_lang(self, request: web.Request) -> web.Response:
        name = request.match_info["username"]
        lang = (await json_body(request)).get("lang")
        refused = self._admin_only_target(request, load_users(self.store), name)
        if refused:
            return refused
        refused = self._set_lang(name, lang)
        if refused:
            return refused
        self.audit(request, f"set the page language of {name} to {lang}")
        return await self.users(request)

    async def i18n(self, request: web.Request) -> web.Response:
        """The page's words in one language (no login needed: the login page uses it)."""
        lang = request.match_info["lang"]
        if lang == "systems":  # system and Krai names as the EVE client shows them per language
            body = json.dumps(panel_map.LOCAL_NAMES, ensure_ascii=False).encode()
            response = web.Response(body=body, content_type="application/json")
            response.headers["Cache-Control"] = "public, max-age=3600"
            return response
        if lang not in LANGUAGES or lang == DEFAULT_LANG:
            return error("Unknown language.", 404)
        path = Path(__file__).with_name("panel_static") / "i18n" / f"{lang}.json"
        response = web.Response(body=path.read_bytes(), content_type="application/json")
        # The page asks with ?v=<build>: kept for good, and new words come with a new build.
        if request.query.get("v") == page_build():
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    async def change_own_password(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        body = await json_body(request)
        users = load_users(self.store)
        old, new = body.get("old_password"), body.get("new_password")
        # Wrong current passwords count for this account, one check at a time (audit 2, M20).
        key = "pw:" + name.lower()
        if key in self.checking:
            return error("Too many tries at once. Try again in a second.", 429)
        wrong, until, last = self.login_tries.get(key, (0, 0.0, 0.0))
        if until > self.clock():
            return error("Too many wrong passwords. Try again later.", 429)
        self.checking.add(key)
        try:
            if not isinstance(old, str) or not await self.password_ok(users.get(name, {}), old):
                self._login_wrong(request, key, LOGIN_FAILURES)
                await asyncio.sleep(0.5)
                return error("The current password is wrong.", 400)
        finally:
            self.checking.discard(key)
        self.login_tries.pop(key, None)
        if not isinstance(new, str):
            return error("Enter a new password.", 400)
        try:
            await set_user_async(self.store, name, new, forget_devices=True, create=False)
        except ValueError as exc:
            return error(str(exc), 400)
        self.end_sessions(name, keep=request.cookies.get(SESSION_COOKIE))
        self.audit(request, "changed own password")
        return web.json_response({"ok": True})

    # Accounts (admins only)

    async def users(self, request: web.Request) -> web.Response:
        users = load_users(self.store)
        admin = request[PANEL_ACCESS][0] is None
        avatars = self.avatar_urls(users, users=users)
        return web.json_response(
            {
                "users": [
                    {
                        "username": name,
                        "admin": bool(entry.get("admin")),
                        "pending": bool(entry.get("pending")),
                        "avatar": avatars[name],
                        "own_avatar": entry.get("avatar") == "upload",
                        "role": entry.get("role") or DEFAULT_ROLE,
                        "lang": entry.get("lang")
                        if entry.get("lang") in LANGUAGES
                        else DEFAULT_LANG,
                    }
                    for name, entry in sorted(users.items())
                ],
                "signup": self.signup_mode(),
                "signup_code": (self.options().get("signup_code") or "") if admin else "",
                "signup_code_role": self.options().get("signup_code_role") or DEFAULT_ROLE,
                "signup_code_lang": self.options().get("signup_code_lang") or DEFAULT_LANG,
                "invites": self.invite_list() if admin else [],
            }
        )

    async def approve_user(self, request: web.Request) -> web.Response:
        name = request.match_info["username"]
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        refused = self._admin_only_target(request, users, name)
        if refused:
            return refused
        users[name].pop("pending", None)
        save_users(self.store, users)
        self.audit(request, f"approved account {name}")
        return await self.users(request)

    async def save_signup(self, request: web.Request) -> web.Response:
        body = await json_body(request)
        mode, code = body.get("mode"), body.get("code", "")
        if mode not in SIGNUP_MODES:
            return error("Unknown sign-up mode.", 400)
        if not isinstance(code, str) or len(code) > 64:
            return error("The invite code can have at most 64 characters.", 400)
        code = code.strip()
        if code and len(code) < 6:
            return error("Choose an invite code of at least 6 characters.", 400)
        code_role = choice(body.get("code_role") or DEFAULT_ROLE, self.roles())
        if code_role is None:
            return error("Unknown role.", 400)
        code_lang = choice(body.get("code_lang") or DEFAULT_LANG, LANGUAGES)
        if code_lang is None:
            return error("Unknown language.", 400)
        options = self.options()
        options["signup"], options["signup_code"] = mode, code
        options["signup_code_role"] = code_role
        options["signup_code_lang"] = code_lang
        self.store.save_document("options", options)
        self.audit(request, f"sign-up set to {mode}")
        return await self.users(request)

    # One-time invite codes

    def invites(self) -> dict:
        """Active invite codes by SHA-256 hash; expired ones are left out."""
        now = self.clock()
        found = self.options().get("invites")
        return {
            key: entry
            for key, entry in (found.items() if isinstance(found, dict) else [])
            if isinstance(entry, dict) and (entry.get("expires") or 0) > now
        }

    def invite_list(self) -> list[dict]:
        return sorted(
            (
                {
                    "id": key[:12],
                    "hint": entry.get("hint", ""),
                    "code": entry.get("code", ""),
                    "note": entry.get("note", ""),
                    "role": entry.get("role") or DEFAULT_ROLE,
                    "lang": entry.get("lang") if entry.get("lang") in LANGUAGES else DEFAULT_LANG,
                    "uses": entry.get("uses", 1),
                    "used": entry.get("used", 0),
                    "by": entry.get("by", ""),
                    "created": entry.get("created"),
                    "expires": entry.get("expires"),
                }
                for key, entry in self.invites().items()
            ),
            key=lambda item: item["created"] or 0,
            reverse=True,
        )

    def _save_invites(self, invites: dict) -> None:
        options = self.options()
        options["invites"] = invites
        self.store.save_document("options", options)

    async def create_invite(self, request: web.Request) -> web.Response:
        if self.options_path is None:
            return error("The panel cannot save settings.", 503)
        body = await json_body(request)
        note = body.get("note", "")
        note = " ".join(note.split())[:40] if isinstance(note, str) else ""
        role = choice(body.get("role") or DEFAULT_ROLE, self.roles())
        if role is None:
            return error("Unknown role.", 400)
        lang = choice(body.get("lang") or DEFAULT_LANG, LANGUAGES)
        if lang is None:
            return error("Unknown language.", 400)
        uses, days = body.get("uses", 1), body.get("days", INVITE_SECONDS // 86400)
        if type(uses) is not int or not 0 <= uses <= MAX_INVITE_USES:
            return error(f"Uses: 1 to {MAX_INVITE_USES}, or 0 for no limit.", 400)
        if type(days) is not int or not 1 <= days <= MAX_INVITE_DAYS:
            return error(f"A code can work 1 to {MAX_INVITE_DAYS} days.", 400)
        invites = self.invites()
        if len(invites) >= MAX_INVITES:
            return error(f"At most {MAX_INVITES} codes can wait at once. Delete some first.", 400)
        code = panel_link.new_code()
        now = self.clock()
        invites[hashlib.sha256(code.encode()).hexdigest()] = {
            "hint": code[:4],
            "code": code,  # admins see it in the list to copy it again
            "note": note,
            "role": role,
            "lang": lang,
            "by": request.get(PANEL_USER, ""),
            "created": now,
            "expires": now + days * 86400,
            "uses": uses,
            "used": 0,
        }
        self._save_invites(invites)
        self.audit(
            request,
            f"made invite code {code[:4]}-… for role {role}, language {lang}, "
            + (f"{uses} uses" if uses else "no use limit")
            + f", {days} days"
            + (f" ({note})" if note else ""),
        )
        return web.json_response({"code": code, "invites": self.invite_list()})

    async def delete_invite(self, request: web.Request) -> web.Response:
        wanted = request.match_info["invite"]
        invites = self.invites()
        kept = {key: entry for key, entry in invites.items() if key[:12] != wanted}
        if len(kept) == len(invites):
            return error("No such code.", 404)
        self._save_invites(kept)
        self.audit(request, "deleted an invite code")
        return web.json_response({"invites": self.invite_list()})

    def _find_invite(self, given) -> str | None:
        """The key of the active one-time invite `given` names, or None (nothing spent)."""
        if not isinstance(given, str) or not given.strip() or self.options_path is None:
            return None
        code = panel_link.normalize_code(given)
        if not code:
            return None
        key = hashlib.sha256(code.encode()).hexdigest()
        return key if key in self.invites() else None

    def _use_invite(self, given) -> dict | None:
        """The invite, with one use counted, when `given` is an active invite code."""
        key = self._find_invite(given)
        if key is None:
            return None
        invites = self.invites()
        entry = invites.get(key)
        if entry is None:
            return None
        entry["used"] = entry.get("used", 0) + 1
        limit = entry.get("uses", 1)
        if limit and entry["used"] >= limit:
            del invites[key]  # last use
        self._save_invites(invites)
        return {**entry, "key": key}

    # Sign-up (no login)

    def signup_mode(self) -> str:
        mode = self.options().get("signup")
        return mode if mode in SIGNUP_MODES else DEFAULT_SIGNUP

    async def signup_info(self, request: web.Request) -> web.Response:
        return web.json_response({"signup": self.signup_mode()})

    async def register(self, request: web.Request) -> web.Response:
        self._sweep_limits()
        mode = self.signup_mode()
        if self.options_path is None:
            return error("Sign-up is closed. Ask an admin for an account.", 403)
        body = await json_body(request)
        given = body.get("code")
        if mode == "off" and not (isinstance(given, str) and given.strip()):
            return error("Sign-up needs an invite code from an admin.", 403)
        address = self.client_address(request)
        key = "signup:" + address_group(address)
        if self._locked(key, SIGNUPS_PER_ADDRESS):
            return error("Too many sign-ups from this address. Try again later.", 429)
        if self._locked("signup:*", SIGNUPS_PER_HOUR):
            return error("Too many sign-ups right now. Try again in an hour.", 429)
        taken_key = "taken:" + address_group(address)
        if self._locked(taken_key, TAKEN_NAMES_PER_ADDRESS):
            return error("Too many sign-ups from this address. Try again later.", 429)
        if self._locked("taken:*", TAKEN_NAMES_PER_HOUR):
            return error("Too many sign-ups right now. Try again in an hour.", 429)
        # A one-time code an admin made still works while wrong codes pause the shared
        # code for everyone: one guesser does not stop real invites (audit 3, M2).
        if (
            isinstance(given, str)
            and given.strip()
            and self._locked("badcode:*", WRONG_CODES_PER_HOUR)
            and self._find_invite(given) is None
        ):
            return error("Too many wrong invite codes. Codes work again in an hour.", 429)
        name = body.get("username")
        name = name.strip() if isinstance(name, str) else ""
        password = body.get("password")
        if not isinstance(password, str):
            return error("Enter a login and a password.", 400)
        if not valid_username(name):
            return error(
                "A login name has 2-32 characters: letters, digits, dot, dash or underscore.",
                400,
            )
        if len(password) < MIN_PASSWORD_LENGTH:
            return error(f"The password needs at least {MIN_PASSWORD_LENGTH} characters.", 400)
        shared = self.options().get("signup_code") or ""
        shared_ok = (
            bool(shared)
            and isinstance(given, str)
            and hmac.compare_digest(given.strip().encode(), shared.encode())
        )
        users = load_users(self.store)
        # Without a working code the answer is the same for any login: a taken one is
        # not told apart (audit 4, A-2). The code is only looked at here, not spent.
        found = self._find_invite(given) is not None
        if mode == "off" and not found:
            self._wrong_code(key, given)
            await asyncio.sleep(0.5)
            return error("Sign-up needs an invite code from an admin.", 403)
        if mode == "code" and not (shared_ok or found):
            self._wrong_code(key, given)
            await asyncio.sleep(0.5)
            return error("Wrong invite code.", 403)
        if name_in_use(users, name) or self.name_retired(name):
            self._fail(taken_key)
            self._fail("taken:*")
            return error("This login is taken. Choose another one.", 409)
        if (
            shared_ok
            and choice(self.options().get("signup_code_role") or DEFAULT_ROLE, self.roles()) is None
        ):
            return error("This invite code gives a role that no longer exists. Ask an admin.", 403)
        # A one-time code is checked last, so a taken login does not spend it.
        invite = (
            self._use_invite(given)
            if not shared_ok and name and len(password) >= MIN_PASSWORD_LENGTH
            else None
        )
        invited = invite is not None
        if mode == "off" and not invited:
            # Closed sign-up still takes one-time codes: an admin made them.
            self._wrong_code(key, given)
            await asyncio.sleep(0.5)
            return error("Sign-up needs an invite code from an admin.", 403)
        if mode == "code" and not (shared_ok or invited):
            self._wrong_code(key, given)
            await asyncio.sleep(0.5)
            return error("Wrong invite code.", 403)
        if (
            mode == "approval"
            and isinstance(given, str)
            and given.strip()
            and not (invited or shared_ok)
        ):
            self._wrong_code(key, given)
            await asyncio.sleep(0.5)
            return error("Wrong or used invite code. Leave it empty to wait for approval.", 403)
        if invite and choice(invite.get("role") or DEFAULT_ROLE, self.roles()) is None:
            return error("This invite code gives a role that no longer exists. Ask an admin.", 403)
        pending = mode == "approval" and not (invited or shared_ok)
        if pending and sum(bool(u.get("pending")) for u in users.values()) >= MAX_PENDING:
            return error("Too many accounts are waiting for approval. Try again later.", 429)
        if not users:
            return error("The panel has no admin yet.", 503)
        self._fail(key)  # counts sign-ups per address, before anything is written
        if not pending:  # waiting accounts have their own limit (MAX_PENDING), audit 3 M2
            self._fail("signup:*")
        try:
            # create=True: two sign-ups with one login at once make one account (audit 3).
            await set_user_async(
                self.store, name, password, admin=False, pending=pending, create=True
            )
        except (ValueError, sqlite3.Error) as exc:
            if invite:  # the account was not made: give the use back
                invites = self.invites()
                key = invite.pop("key")
                entry = invites.get(key, invite)
                entry["used"] = max(0, entry.get("used", 1) - 1)
                invites[key] = entry
                self._save_invites(invites)
            if isinstance(exc, sqlite3.Error):
                LOG.exception("sign-up could not save the account")
                return error("Server error. Try again in a moment.", 500)
            if str(exc) == "That login name is taken.":
                return error("This login is taken. Choose another one.", 409)
            return error(str(exc), 400)
        # Nothing waits from here on: the new account is set up and logged in in one go.
        self.end_sessions(name)  # a session left from a removed account of this name
        role = invite.get("role") if invite else None
        lang = invite.get("lang") if invite else None
        if shared_ok:
            role = self.options().get("signup_code_role")
            lang = self.options().get("signup_code_lang")
        if choice(lang, LANGUAGES) is None:  # no code: the language the page was shown in
            lang = choice(body.get("lang"), LANGUAGES) or DEFAULT_LANG
        users = load_users(self.store)
        if role and role != DEFAULT_ROLE and choice(role, self.roles()):
            users[name]["role"] = role
        if lang != DEFAULT_LANG:
            users[name]["lang"] = lang
        self._fresh_board_id(users, name)
        save_users(self.store, users)
        request[PANEL_USER] = name
        how = f" with an invite code ({invite.get('hint', '')}-…)" if invite else ""
        how = " with the shared code" if shared_ok else how
        self.audit(request, "signed up" + how + (" (waiting for approval)" if pending else ""))
        if pending:
            return web.json_response({"ok": True, "pending": True})
        response = self._start_session(request, name, body.get("remember", True) is not False)
        return response

    async def save_user(self, request: web.Request) -> web.Response:
        """Add an account, or reset its password and role."""
        body = await json_body(request)
        name = body.get("username")
        name = name.strip() if isinstance(name, str) else name
        if isinstance(name, str):  # a reset keeps the account's own spelling
            name = account_key(load_users(self.store), name) or name
        admin = body.get("admin", False)
        password = body.get("password")
        if type(admin) is not bool or not isinstance(password, str):
            return error("Enter a login name and a password.", 400)
        if name == request[PANEL_USER] and not admin:
            return error("You cannot take admin rights from yourself.", 400)
        existed = name in load_users(self.store)
        try:
            # create: a reset never brings back an account removed meanwhile, and an add
            # never overwrites one made meanwhile (audit 3, M1).
            await set_user_async(
                self.store,
                name,
                password,
                admin=admin,
                pending=False,
                forget_devices=True,
                create=not existed,
            )
        except ValueError as exc:
            return error(str(exc), 400)
        if not existed:
            users = load_users(self.store)
            if name in users and name.lower() in self.retired():
                self._fresh_board_id(users, name)
                save_users(self.store, users)
            self._forget_links(name)
            self.end_sessions(name)  # a session left from a removed account of this name
        if existed:  # your own reset keeps only this browser logged in
            keep = request.cookies.get(SESSION_COOKIE) if name == request[PANEL_USER] else None
            self.end_sessions(name, keep=keep)
        role = "admin" if admin else "user"
        self.audit(request, f"{'reset' if existed else 'added'} account {name} ({role})")
        return await self.users(request)

    async def delete_user(self, request: web.Request) -> web.Response:
        name = request.match_info["username"]
        if name == request[PANEL_USER]:
            return error("You cannot remove your own account.", 400)
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        refused = self._admin_only_target(request, users, name)
        if refused:
            return refused
        gone = users.pop(name)
        if not any(user.get("admin") for user in users.values()):
            return error("At least one account must be an admin.", 400)
        save_users(self.store, users)
        # The name is retired before anything waits: a sign-up cannot take it in between
        # (audit 3, M1).
        self._retire(name, gone)
        self.end_sessions(name)
        self._drop_avatar_file(gone)
        self.push_center().unsubscribe(name)
        self._forget_links(name)
        self._move_gif_favourites(name, None)
        # Old chat messages and map notes stay, but belong to nobody who can log in.
        self._rename_in_chat(name, DELETED_PREFIX + name, keep_name=True)
        self.audit(request, f"removed account {name}")
        if self.market_watch is not None:
            await asyncio.to_thread(self.market_watch.forget, name)
        return await self.users(request)

    async def audit_log(self, request: web.Request) -> web.Response:
        lines: list[str] = []
        if self.audit_path is not None:
            try:
                with self.audit_path.open(encoding="utf-8", errors="replace") as stream:
                    lines = stream.readlines()[-AUDIT_LINES:]
            except OSError:
                pass
        return web.json_response({"lines": [line.rstrip("\n") for line in reversed(lines)]})

    # Status, control and logs

    async def _service_status(self) -> dict:
        """systemctl show, at most once every STATUS_CACHE_SECONDS for everyone together;
        requests that come while it runs wait for the same call (audit 3, M11)."""
        cached = getattr(self, "_status_cache", None)
        if cached is not None and self.clock() - cached[0] < STATUS_CACHE_SECONDS:
            return cached[1]
        running = getattr(self, "_status_task", None)
        if running is None or running.done():

            async def ask() -> dict:
                try:
                    values = await self.show_status(self.service)
                except Exception:
                    values = {}
                values = values if isinstance(values, dict) else {}
                self._status_cache = (self.clock(), values)
                return values

            running = self._status_task = asyncio.ensure_future(ask())
        return await asyncio.shield(running)

    async def status(self, request: web.Request) -> web.Response:
        if request[PANEL_ACCESS][0] is not None and getattr(self, "_status_cache", None):
            # Everyone but admins only needs the state: the last known one is enough while
            # a fresh one is fetched in the background.
            values = self._status_cache[1]
            if self.clock() - self._status_cache[0] >= STATUS_CACHE_SECONDS:
                running = getattr(self, "_status_task", None)
                if running is None or running.done():
                    self._status_refresh = asyncio.ensure_future(self._service_status())
        else:
            values = await self._service_status()
        requested, stale = self._control_request()
        body = {
            "version": __version__,
            "page": page_build(),
            "state": values.get("ActiveState", "unknown"),
        }
        if request[PANEL_ACCESS][0] is None:  # the service details are for admins (audit 2)
            body.update(
                substate=values.get("SubState", ""),
                since=values.get("ActiveEnterTimestamp", ""),
                restarts=values.get("NRestarts", ""),
                pending=requested,
                pending_stale=stale,
            )
        return web.json_response(body)

    def _control_request(self) -> tuple[str | None, bool]:
        """(the waiting start/stop/restart request or None, whether it waited too long)."""
        try:
            info = self.control_path.stat()
            with self.control_path.open("rb") as stream:
                text = stream.read(32).decode("utf-8", "replace").strip()
        except OSError:
            return None, False
        stale = time.time() - info.st_mtime > CONTROL_STALE_SECONDS
        return (text if text in CONTROL_ACTIONS else "?"), stale

    async def control(self, request: web.Request) -> web.Response:
        action = (await json_body(request)).get("action")
        if action not in CONTROL_ACTIONS:
            return error("Unknown action.", 400)
        # One at a time: a request still waiting, or one sent seconds ago, is not
        # overwritten by quick clicks (audit 2; systemd stops after 5 starts in 10 s).
        # A request nobody took for a minute is stale: it is replaced, not a 429 forever.
        waiting, stale = self._control_request()
        if waiting is not None and stale:
            self.audit(request, f"dropped a stale bot {waiting} request (not taken in time)")
            with contextlib.suppress(OSError):
                self.control_path.unlink()
            waiting = None
        if waiting is not None or self.clock() - getattr(self, "_control_at", -1e9) < (
            CONTROL_SECONDS
        ):
            return error("The bot is still handling the last request. Wait a few seconds.", 429)
        self._control_at = self.clock()
        # A root service watches this file and runs systemctl for the bot service only.
        atomic_write(self.control_path, f"{action}\n".encode())
        self.audit(request, f"bot {action}")
        return web.json_response({"ok": True, "requested": action})

    async def logs(self, request: web.Request) -> web.Response:
        raw = request.query.get("offset")
        try:
            offset = int(raw) if raw not in (None, "") else None
        except ValueError:
            return error("Invalid offset.", 400)
        if offset is not None and offset < 0:
            return error("Invalid offset.", 400)
        file = request.query.get("file") or None
        return web.json_response(await asyncio.to_thread(read_log, self.log_path, offset, file))

    # Live data (every account)

    def _guilds(self) -> list[dict]:
        try:
            servers = read_config(self.config_path).get("servers", [])
        except (OSError, ValueError):
            return []
        return [
            {"id": item.get("id"), "name": item.get("name") or str(item.get("id"))}
            for item in servers
            if isinstance(item, dict) and (item.get("features") or {}).get("timers")
        ]

    def _guild(self, request: web.Request) -> str | None:
        guilds = [guild["id"] for guild in self._guilds()]
        wanted = request.query.get("guild")
        if wanted in guilds:
            return wanted
        return guilds[0] if guilds and not wanted else None

    async def _query(self, function, *args):
        if self.database_path is None or not self.database_path.exists():
            raise FileNotFoundError

        def run():
            db = panel_data.connect(self.database_path)
            try:
                return function(db, *args)
            finally:
                db.close()

        return await asyncio.to_thread(run)

    async def guilds(self, request: web.Request) -> web.Response:
        return web.json_response({"servers": self._guilds()})

    async def _guild_data(self, request: web.Request, function, *args) -> web.Response:
        guild = self._guild(request)
        if guild is None:
            return error("No server with respawn timers.", 404)
        try:
            data = await self._query(function, guild, *args)
        except (FileNotFoundError, sqlite3.Error):
            return error("The bot database is not available yet.", 503)
        return web.json_response({"guild": guild, "data": data})

    async def overview(self, request: web.Request) -> web.Response:
        guild = self._guild(request)
        if guild is None:
            return error("No server with respawn timers.", 404)
        try:
            data = await self._query(panel_data.overview, guild, self.clock())
        except (FileNotFoundError, sqlite3.Error):
            return error("The bot database is not available yet.", 503)
        name = request[PANEL_USER]
        link = self.discord_link(name)
        mine = link["discord_id"] if link else None
        if link is None and self.skips_link(request):
            mine = WEB_ID_PREFIX + self.web_id(name)
        sites = [data["systems"][name]["site"] for name in data["systems"]]
        sites.append(data["site"]["active"])
        for site in sites:
            if site:
                # Discord IDs stay on the server; the page only learns "this one is yours".
                site["mine"] = mine is not None and site.pop("claimer_id", None) == mine
                site.pop("claimer_id", None)
                # The finder can take a misclicked report back (Release) for 10 minutes.
                site["found_mine"] = mine is not None and site.pop("finder_id", None) == mine
                site.pop("finder_id", None)
        data["board"] = self.site_actions_ready(guild)
        # A "nolink" account uses the buttons as if it had linked Discord.
        data["linked"] = link is not None or self.skips_link(request)
        data["actions"] = data["board"] and data["linked"]
        data["admin"] = request[PANEL_ACCESS][0] is None
        data["site"]["bugged"] = self.bugged_notice(guild, data["site"])
        data["can_bug"] = self.trusted_up(request[PANEL_ACCESS])
        await asyncio.to_thread(self.save_bug_rights)
        return web.json_response({"guild": guild, "data": data})

    @staticmethod
    def trusted_up(access: tuple) -> bool:
        """Trusted or higher: an admin, or a role that sees every tab like Trusted does
        (Trusted, Trusted+, Editor). User and User+ do not."""
        return access[0] is None or set(ROLE_TABS) <= set(access[1])

    def bug_rights(self) -> list[str]:
        """The accounts that may press Site bugged on Discord."""
        try:
            users = load_users(self.store)
        except sqlite3.Error:
            return []
        roles = self.roles()
        allowed = []
        for name, entry in users.items():
            if not isinstance(entry, dict) or entry.get("pending"):
                continue
            role = entry.get("role") or DEFAULT_ROLE
            tabs = roles[role]["tabs"] if isinstance(role, str) and role in roles else ()
            if entry.get("admin") or self.trusted_up((role, tabs)):
                allowed.append(name)
        return sorted(allowed)

    def save_bug_rights(self) -> None:
        """Keep site-bug-rights.json for the bot up to date (written only on a change)."""
        if self.link_folder is None or not self.link_folder.is_dir():
            return
        allowed = self.bug_rights()
        if allowed == self._bug_rights_saved:
            return
        path = self.link_folder / panel_link.BUG_RIGHTS_FILE
        if panel_link.read_json(path).get("users") != allowed:
            panel_link.write_json(path, {"users": allowed})
        self._bug_rights_saved = allowed

    def bugged_notice(self, guild: str, site: dict) -> dict | None:
        """The latest site marked bugged on this server, while it is still news: for
        3 hours, and not once a newer site was reported or finished (2026-12-03)."""
        if self.link_folder is None:
            return None
        entry = panel_link.read_json(self.link_folder / panel_link.BUGS_FILE).get(str(guild))
        if not isinstance(entry, dict):
            return None
        at, system, by = entry.get("at"), entry.get("system"), entry.get("by")
        if (
            not isinstance(at, (int, float))
            or system not in panel_data.SYSTEMS
            or not isinstance(by, str)
            or self.clock() - at >= panel_link.BUG_NOTICE_SECONDS
        ):
            return None
        active, last = site.get("active"), site.get("last")
        if active and (active.get("found_at") or 0) > at:
            return None
        if last and (last.get("payout_at") or 0) > at:
            return None
        return {"system": system, "by": by[:64], "at": int(at)}

    # Discord link and site-board buttons on the web page

    def bot_alive(self) -> bool:
        """The bot wrote its heartbeat lately. A bot from before the heartbeat (no file
        at all) counts as running."""
        if self.link_folder is None:
            return False
        try:
            beat = json.loads((self.link_folder / panel_link.HEARTBEAT_FILE).read_text())
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False
        at = beat.get("at") if isinstance(beat, dict) else None
        return isinstance(at, (int, float)) and (
            self.clock() - at < panel_link.HEARTBEAT_STALE_SECONDS
        )

    def site_actions_ready(self, guild: str | None = None) -> bool:
        """A bot with a site board shares the panel folder on this machine."""
        if self.link_folder is None or not self.link_folder.is_dir():
            return False
        try:
            servers = read_config(self.config_path).get("servers", [])
        except (OSError, ValueError):
            return False
        return any(
            isinstance(server, dict)
            and (server.get("site_board") or {}).get("channel_id")
            and (guild is None or server.get("id") == guild)
            for server in servers
        )

    # Avatars ---------------------------------------------------------------

    def _avatar_folder(self, kind: str) -> Path | None:
        """`avatars` (uploaded here), `discord-avatars` and `discord-chat-avatars` (saved
        by the bot)."""
        if self.link_folder is None:
            return None
        if kind == "c":
            return self.link_folder / panel_link.CHAT_AVATARS_DIR
        return self.link_folder / (
            panel_link.DISCORD_AVATARS_DIR if kind == "d" else panel_link.AVATARS_DIR
        )

    def avatar_urls(self, names, *, users: dict | None = None) -> dict:
        """Login -> picture address for each of `names` (one read of each file)."""
        if users is None:
            try:
                users = load_users(self.store)
            except sqlite3.Error:
                users = {}
        links = {}
        if self.link_folder is not None:
            links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
        out = {}
        chat_avatars = self._avatar_folder("c")
        for name in names:
            if not isinstance(name, str):
                continue
            if name.startswith("discord:") and chat_avatars is not None:
                path = chat_avatars / f"{name[len('discord:') :]}.png"
                if CHAT_AVATAR_NAME.fullmatch(path.name) and path.is_file():
                    out[name] = f"/api/avatars/c/{path.name}?v={int(path.stat().st_mtime)}"
                    continue
            entry = users.get(name) if isinstance(users.get(name), dict) else {}
            out[name] = self._avatar_url(name, entry, links.get(name))
        return out

    def _avatar_url(self, name: str, entry: dict, link) -> str:
        mode = entry.get("avatar")
        own = entry.get("avatar_file")
        uploads, discord = self._avatar_folder("u"), self._avatar_folder("d")
        if (
            mode == "upload"
            and isinstance(own, str)
            and AVATAR_NAME.fullmatch(own)
            and uploads is not None
            and (uploads / own).is_file()
        ):
            return "/api/avatars/u/" + own
        if mode != "auto" and isinstance(link, dict):
            saved = link.get("avatar")
            if (
                isinstance(saved, str)
                and DISCORD_AVATAR_NAME.fullmatch(saved)
                and discord is not None
                and (discord / saved).is_file()
            ):
                return "/api/avatars/d/" + saved
        return auto_avatar_url(entry.get("web_id") if valid_username(entry.get("web_id")) else name)

    def avatar_info(self, name: str) -> dict:
        try:
            users = load_users(self.store)
        except sqlite3.Error:
            users = {}
        entry = users.get(name) if isinstance(users.get(name), dict) else {}
        link = self.discord_link(name)
        discord = self._avatar_folder("d")
        saved = (link or {}).get("avatar")
        return {
            "avatar": self.avatar_urls([name], users=users)[name],
            "avatar_mode": entry.get("avatar") if entry.get("avatar") in ("auto", "upload") else "",
            "discord_avatar": bool(
                isinstance(saved, str)
                and DISCORD_AVATAR_NAME.fullmatch(saved)
                and discord is not None
                and (discord / saved).is_file()
            ),
            "linked": link is not None,
        }

    def _drop_avatar_file(self, entry: dict) -> None:
        own = entry.get("avatar_file") if isinstance(entry, dict) else None
        folder = self._avatar_folder("u")
        if isinstance(own, str) and AVATAR_NAME.fullmatch(own) and folder is not None:
            (folder / own).unlink(missing_ok=True)

    def _avatar_slow_down(self, name: str) -> web.Response | None:
        now = self.clock()
        recent = [t for t in self.avatar_times.get(name, []) if now - t < 3600]
        if len(recent) >= AVATAR_CHANGES_PER_HOUR:
            return error("Too many avatar changes. Try again in an hour.", 429)
        self.avatar_times[name] = [*recent, now]
        return None

    async def upload_avatar(self, request: web.Request) -> web.Response:
        """The account's own picture: the raw file in the body (the page sends 256x256)."""
        name = request[PANEL_USER]
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        folder = self._avatar_folder("u")
        if folder is None:
            return error("Pictures cannot be saved here.", 500)
        if (request.content_length or 0) > AVATAR_MAX_BYTES:
            return error("The picture is too big (at most 512 KB).", 413)
        chunks, size = [], 0
        while chunk := await request.content.read(64 * 1024):
            size += len(chunk)
            if size > AVATAR_MAX_BYTES:
                return error("The picture is too big (at most 512 KB).", 413)
            chunks.append(chunk)
        data = b"".join(chunks)
        kind = image_kind(data)
        if kind is None:
            return error("Only pictures can be used (PNG, JPEG or WebP).", 400)
        data = strip_metadata(data, kind)
        side = image_size(data, kind) if data is not None else None
        if side is None:
            return error("This picture file is damaged.", 400)
        if not (16 <= side[0] <= AVATAR_MAX_SIDE and 16 <= side[1] <= AVATAR_MAX_SIDE):
            return error(f"A picture is 16 to {AVATAR_MAX_SIDE} pixels wide and high.", 400)
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        refused = self._avatar_slow_down(name)
        if refused:
            return refused
        file_name = f"{secrets.token_hex(16)}.{kind}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            atomic_write(folder / file_name, data)
        except OSError:
            return error("The server could not save the picture.", 500)
        old = dict(users[name])
        users[name]["avatar"] = "upload"
        users[name]["avatar_file"] = file_name
        save_users(self.store, users)
        if old.get("avatar_file") != file_name:
            self._drop_avatar_file(old)
        self.audit(request, "uploaded an avatar")
        return web.json_response(self.avatar_info(name))

    async def choose_avatar(self, request: web.Request) -> web.Response:
        """{"use": "discord"} (Discord picture, else the default) or {"use": "auto"}."""
        name = request[PANEL_USER]
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        use = (await json_body(request)).get("use")
        if use not in ("discord", "auto"):
            return error("Unknown choice.", 400)
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        refused = self._avatar_slow_down(name)
        if refused:
            return refused
        self._reset_avatar(users, name, "auto" if use == "auto" else None)
        self.audit(request, f"chose the {use} avatar")
        return web.json_response(self.avatar_info(name))

    def _reset_avatar(self, users: dict, name: str, mode: str | None) -> None:
        old = dict(users[name])
        users[name].pop("avatar_file", None)
        if mode:
            users[name]["avatar"] = mode
        else:
            users[name].pop("avatar", None)
        save_users(self.store, users)
        self._drop_avatar_file(old)

    async def reset_user_avatar(self, request: web.Request) -> web.Response:
        """A moderator or admin takes someone's uploaded picture away."""
        name = request.match_info["username"]
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        refused = self._admin_only_target(request, users, name)
        if refused:
            return refused
        self._reset_avatar(users, name, None)
        self.audit(request, f"reset the avatar of {name}")
        return await self.users(request)

    async def avatar_get(self, request: web.Request) -> web.StreamResponse:
        kind, file_name = request.match_info["kind"], request.match_info["name"]
        pattern = {"d": DISCORD_AVATAR_NAME, "c": CHAT_AVATAR_NAME}.get(kind, AVATAR_NAME)
        folder = self._avatar_folder(kind) if kind in ("u", "d", "c") else None
        if folder is None or not pattern.fullmatch(file_name):
            return error("Unknown picture.", 404)
        path = folder / file_name
        if not path.is_file() or path.stat().st_size > AVATAR_MAX_BYTES * 2:
            return error("Unknown picture.", 404)
        data = path.read_bytes()
        ext = file_name.rsplit(".", 1)[1]
        # Served only when the bytes really are the picture type the name says.
        if image_kind(data) != ext:
            return error("Unknown picture.", 404)
        response = web.Response(body=data, content_type=CHAT_IMAGE_TYPES[ext])
        response.headers["Cache-Control"] = "private, max-age=2592000, immutable"
        response.headers["Content-Disposition"] = f'inline; filename="avatar.{ext}"'
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response[AVATAR_RESPONSE] = True
        return response

    async def public_avatar(self, request: web.Request) -> web.StreamResponse:
        """An uploaded picture without login, for Discord's copy of a chat message (1.17.3).
        Only by its random name, which the panel gives out in chat messages on Discord."""
        file_name = request.match_info["name"]
        folder = self._avatar_folder("u")
        if folder is None or not AVATAR_NAME.fullmatch(file_name):
            return error("Unknown picture.", 404)
        path = folder / file_name
        if not path.is_file() or path.stat().st_size > AVATAR_MAX_BYTES * 2:
            return error("Unknown picture.", 404)
        data = path.read_bytes()
        ext = file_name.rsplit(".", 1)[1]
        if image_kind(data) != ext:
            return error("Unknown picture.", 404)
        response = web.Response(body=data, content_type=CHAT_IMAGE_TYPES[ext])
        response.headers["Cache-Control"] = "public, max-age=86400"
        response[AVATAR_RESPONSE] = True
        return response

    def _public_avatar_url(self, user: str) -> str | None:
        """The full address of a panel account's picture, for Discord; None when Discord
        should show the linked Discord avatar (or the panel is not public)."""
        if not self.public_base or user.startswith("discord:"):
            return None
        url = self.avatar_urls([user]).get(user, "")
        if url.startswith("/api/avatars/u/"):
            return f"{self.public_base}/pub/avatars/{url.rsplit('/', 1)[1]}"
        try:
            mode = (load_users(self.store).get(user) or {}).get("avatar")
        except sqlite3.Error:
            mode = None
        if mode != "auto" and self.discord_link(user):  # their real Discord picture
            return None
        if url.startswith("/avatars/"):
            return self.public_base + url
        return None

    async def auto_avatar(self, request: web.Request) -> web.StreamResponse:
        number = request.match_info["number"]
        if not plain_number(number) or int(number) >= AUTO_AVATARS:
            return error("Unknown picture.", 404)
        path = Path(__file__).with_name("panel_static") / "avatars" / f"{int(number)}.png"
        if not path.is_file():
            return error("Unknown picture.", 404)
        response = web.Response(body=path.read_bytes(), content_type="image/png")
        response.headers["Cache-Control"] = "public, max-age=86400"
        response[AVATAR_RESPONSE] = True
        return response

    def discord_link(self, user: str) -> dict | None:
        if self.link_folder is None:
            return None
        return panel_link.link_of(self.link_folder, user)

    @staticmethod
    def skips_link(request: web.Request) -> bool:
        """The role may use the site buttons without linking Discord (Trusted+)."""
        return "nolink" in request[PANEL_ACCESS][1]

    def board_name(self, user: str) -> str:
        """The account's own name for the site board and the chat; the login by default."""
        try:
            users = load_users(self.store)
        except sqlite3.Error:
            users = {}
        return shown_name(users, user)

    def web_id(self, user: str) -> str:
        """The board ID of a Trusted+ account is "web:<this>": its first login, kept
        when an admin renames the account so its stats stay together."""
        try:
            kept = load_users(self.store).get(user, {}).get("web_id")
        except sqlite3.Error:
            kept = None
        return kept if valid_username(kept) else user

    async def discord_status(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        link = self.discord_link(name)
        return web.json_response(
            {
                "available": self.site_actions_ready(),
                "linked": None
                if link is None
                else {"name": link.get("name") or "", "linked_at": link.get("linked_at")},
                "nolink": self.skips_link(request),
                "board_name": self.board_name(name),
            }
        )

    async def save_board_name(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        value = (await json_body(request)).get("board_name")
        value = " ".join(value.split()) if isinstance(value, str) else ""
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        if (value or name) == shown_name(users, name):
            return await self.discord_status(request)  # no change: no write, no audit (5A-3)
        if not self._spend("profile", name, PROFILE_CHANGES_PER_HOUR, 3600):
            return error("Slow down a little and try again.", 429)
        if not value or value == name:
            users[name].pop("board_name", None)
        elif not BOARD_NAME.fullmatch(value):
            return error(
                "A name has 2-37 characters: letters, digits, space, apostrophe, . - _", 400
            )
        elif any(
            other != name
            and squash_name(value)
            in {
                squash_name(other),
                squash_name(entry.get("board_name")),
                squash_name(entry.get("web_id")),
            }
            for other, entry in users.items()
        ):
            # One name, one person: nobody signs as the FC (package 4).
            return error("Someone else already uses this name. Choose another one.", 409)
        else:
            users[name]["board_name"] = value
        save_users(self.store, users)
        self.audit(request, f"set the board name {value or name}")
        return await self.discord_status(request)

    async def discord_code(self, request: web.Request) -> web.Response:
        if not self.site_actions_ready():
            return error("The bot's site board is not running on this server.", 503)
        name = request[PANEL_USER]
        if not self._spend("linkcode", name, LINK_CODES_PER_MINUTE, 60):
            return error("Slow down a little and try again.", 429)
        try:
            with panel_link.codes_lock(self.link_folder):
                return self._new_link_code(request, name)
        except Timeout:
            return error("The panel is busy. Try again in a few seconds.", 503)

    def _new_link_code(self, request: web.Request, name: str) -> web.Response:
        path = self.link_folder / panel_link.CODES_FILE
        now = self.clock()
        codes = {
            key: entry
            for key, entry in panel_link.read_json(path).items()
            if isinstance(entry, dict)
            and entry.get("user") != name
            and isinstance(entry.get("expires"), (int, float))
            and entry["expires"] > now
        }
        if len(codes) >= MAX_LINK_CODES:
            return error("Too many people are linking right now. Try again in a few minutes.", 429)
        code = panel_link.new_code()
        expires = now + panel_link.CODE_SECONDS
        codes[panel_link.code_hash(code)] = {"user": name, "expires": expires}
        panel_link.write_json(path, codes)
        self.audit(request, "created a Discord link code")
        return web.json_response({"code": code, "expires_at": expires})

    def _queue(self, request: web.Request, action: dict) -> web.Response:
        name = request[PANEL_USER]
        now = self.clock()
        if not self.bot_alive():  # nothing piles up for a bot that is off (audit B14)
            return error("The bot is not running right now. Try again when it is back.", 503)
        recent = [t for t in self.action_times.get(name, []) if now - t < 60]
        if len(recent) >= ACTIONS_PER_MINUTE:
            return error("Slow down a little and try again.", 429)
        self.action_times[name] = [*recent, now]
        request_id = secrets.token_hex(8)
        body = {**action, "user": name, "created_at": now}
        panel_link.write_json(
            self.link_folder / panel_link.ACTIONS_DIR / f"{request_id}.json", body
        )
        self.pending_actions[request_id] = (name, now)
        for key, (_, since) in list(self.pending_actions.items()):
            if now - since > panel_link.RESULT_SECONDS:
                del self.pending_actions[key]
        return web.json_response({"id": request_id})

    async def discord_unlink(self, request: web.Request) -> web.Response:
        if self.discord_link(request[PANEL_USER]) is None:
            return web.json_response({"ok": True, "id": None})
        if self.link_folder is None or not self.link_folder.is_dir():
            return error("The bot is not on this server.", 503)
        guild = self._guilds()[0]["id"] if self._guilds() else "0"
        return self._queue(request, {"action": "unlink", "guild_id": str(guild)})

    async def site_action(self, request: web.Request) -> web.Response:
        guild = self._guild(request)
        if guild is None or not self.site_actions_ready(guild):
            return error("The site board is not running for this server.", 503)
        name = request[PANEL_USER]
        linked = self.discord_link(name) is not None
        if not linked and not self.skips_link(request):
            return error("Link your Discord account first (Account → Discord).", 403)
        if not linked and request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        body = await json_body(request)
        action = body.get("action")
        if action not in ("report", "claim", "release", "done", "gone", "bugged"):
            return error("Unknown action.", 400)
        entry = {"action": action, "guild_id": guild}
        if action == "report":
            if body.get("system") not in panel_data.SYSTEMS:
                return error("Choose Kino, Niarja or Archee.", 400)
            entry["system"] = body["system"]
        else:
            if type(body.get("site_id")) is not int:
                return error("Unknown site.", 400)
            entry["site_id"] = body["site_id"]
        if action == "bugged":
            # Only Trusted and higher (2026-12-03); the bot checks the flag again.
            if not self.trusted_up(request[PANEL_ACCESS]):
                return error("Only Trusted and higher can mark a site bugged.", 403)
            entry["trusted"] = True
        if action == "done":
            payout = body.get("payout")
            if not isinstance(payout, str) or not re.fullmatch(r"\d{2}:\d{2}", payout):
                return error("Enter the payout time in EVE time as HH:MM.", 400)
            entry["payout"] = payout
        if not linked:
            # The bot posts under this name; the panel already checked the role.
            entry["as_name"] = self.board_name(name)
            entry["as_id"] = self.web_id(name)
        if request[PANEL_ACCESS][0] is None:
            # A panel admin (not a preview) may release or clear anyone's site.
            entry["admin"] = True
        return self._queue(request, entry)

    async def site_result(self, request: web.Request) -> web.Response:
        request_id = request.match_info["request_id"]
        owner = self.pending_actions.get(request_id)
        if not panel_link.ACTION_ID.fullmatch(request_id) or owner is None:
            return error("Unknown request.", 404)
        if owner[0] != request[PANEL_USER]:
            return error("Unknown request.", 404)
        path = self.link_folder / panel_link.RESULTS_DIR / f"{request_id}.json"
        result = panel_link.read_json(path)
        if not result:
            if self.clock() - owner[1] > panel_link.ACTION_SECONDS + 10:
                del self.pending_actions[request_id]
                return web.json_response(
                    {"done": True, "ok": False, "message": "The bot did not answer. Is it running?"}
                )
            return web.json_response({"done": False})
        path.unlink(missing_ok=True)
        del self.pending_actions[request_id]
        return web.json_response(
            {
                "done": True,
                "ok": result.get("ok") is True,
                "message": str(result.get("message", "")),
            }
        )

    # Chat on Live ------------------------------------------------------------

    @staticmethod
    def _room(request: web.Request) -> str:
        """ "map" for the chat on the map (2026-12-01), "live" for the chat on Live."""
        return "map" if request.path.startswith("/api/map-chat") else "live"

    def _chat_file(self, room: str) -> Path | None:
        return self.map_chat_path if room == "map" else self.chat_path

    def chat(self, room: str = "live") -> dict:
        """{"version", "next_id", "messages"}; read once from the database, then kept here.
        A chat file of an older version is moved into the database the first time."""
        if room not in self._chats:
            path = self._chat_file(room)
            try:
                stored = self.store.chat(room)
            except sqlite3.Error as exc:
                LOG.warning("%s chat not read: %s", room, exc)
                stored = None
            if stored is not None:
                self._chats[room] = stored
                self._chat_saved[room] = {
                    m["id"]: json.dumps(m, ensure_ascii=False) for m in stored["messages"]
                }
                return stored
            data = panel_link.read_json(path) if path and path.exists() else {}
            messages = [
                m
                for m in data.get("messages") or []
                if isinstance(m, dict)
                and type(m.get("id")) is int
                and isinstance(m.get("text"), str)
            ]
            version, next_id = data.get("version"), data.get("next_id")
            last = max([0, *(m["id"] for m in messages)])
            self._chats[room] = {
                "version": version if type(version) is int else 0,
                "next_id": next_id if type(next_id) is int and next_id > last else last + 1,
                "messages": messages[-CHAT_KEEP:],
            }
            if data:
                self._save_chat_rows(room)
                if room in self._chat_saved:  # in the database now: the file is set aside
                    _, imported = import_json(path)
                    imported()
        return self._chats[room]

    @property
    def chat_images(self) -> Path | None:
        return self._images("live")

    def _images(self, room: str) -> Path | None:
        path = self._chat_file(room)
        if path is None:
            return None
        return path.parent / ("map-chat-images" if room == "map" else "chat-images")

    def _prune_chat_images(self, room: str = "live") -> None:
        """Photos older than 30 days lose their file; files no message uses are removed;
        the folder stays under its size cap."""
        chat, folder = self.chat(room), self._images(room)
        oldest = self.clock() - CHAT_IMAGE_DAYS * 86400
        for message in chat["messages"]:
            if message.get("image") and (message.get("at") or 0) < oldest:
                message["image"] = None
                message["image_gone"] = True
        if folder is None or not folder.is_dir():
            return
        used = {m["image"] for m in chat["messages"] if m.get("image")}
        files = []
        for path in folder.iterdir():
            if path.name not in used:
                path.unlink(missing_ok=True)
            else:
                files.append(path)
        total = sum(path.stat().st_size for path in files)
        if total <= CHAT_IMAGES_MAX_BYTES:
            return
        for message in chat["messages"]:  # oldest first
            if total <= CHAT_IMAGES_MAX_BYTES:
                break
            if message.get("image"):
                path = folder / message["image"]
                total -= path.stat().st_size if path.exists() else 0
                path.unlink(missing_ok=True)
                message["image"] = None
                message["image_gone"] = True

    def _save_chat(self, room: str = "live") -> None:
        chat = self.chat(room)
        chat["version"] += 1
        chat["messages"] = chat["messages"][-CHAT_KEEP:]
        try:
            self._prune_chat_images(room)
        except OSError:
            pass
        self._save_chat_rows(room)

    def _save_chat_rows(self, room: str) -> None:
        saved = self._chat_saved.get(room, {})
        try:
            self.store.save_chat(room, self.chat(room), saved)
        except (sqlite3.Error, OSError) as exc:
            LOG.warning("%s chat not saved: %s", room, exc)
            return
        self._chat_saved[room] = saved

    def chat_muted(self, name: str) -> bool:
        try:
            return bool(load_users(self.store).get(name, {}).get("chat_muted"))
        except sqlite3.Error:
            return False

    def _online(self, room: str = "live") -> list[str]:
        """The same list in both chats: who has the page open (`room` kept for callers)."""
        now = self.clock()
        seen_here = self.chat_seen.setdefault("page", {})
        for user, (seen, _) in list(seen_here.items()):
            if now - seen > CHAT_ONLINE_SECONDS:
                del seen_here[user]
        return sorted({shown for _, shown in seen_here.values()}, key=str.lower)

    def _online_avatars(self, room: str = "live") -> dict:
        """Shown name -> avatar for the people in the online list."""
        seen = self.chat_seen.get("page", {})
        # Every chat poll asked for every online person's picture (n polls x n people,
        # load test 2026-12-16): the same list is answered from memory for 10 s.
        key = tuple(sorted((login, shown) for login, (_, shown) in seen.items()))
        hit = self.__dict__.get("_online_cache")
        if hit is not None and hit[1] == key and 0 <= self.clock() - hit[0] < 10:
            return dict(hit[2])
        urls = self.avatar_urls(seen)
        result = {shown: urls[login] for login, (_, shown) in seen.items()}
        self._online_cache = (self.clock(), key, result)
        return dict(result)

    def _mentioned(self, text: str, author: str) -> list[str]:
        """The accounts an @name in `text` points at, by login or board name."""
        if "@" not in text:
            return []
        try:
            users = load_users(self.store)
        except sqlite3.Error:
            return []
        return sorted(
            u for u in users if u != author and self._mention_pattern(u, users).search(text)
        )[:20]

    def _mention_pattern(self, name: str, users: dict | None = None) -> re.Pattern:
        if users is not None:
            names = {name, shown_name(users, name)}
        else:
            names = {name, self.board_name(name)}
        alternatives = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        return re.compile(rf"@(?:{alternatives})(?![\w])", re.IGNORECASE)

    async def _refresh_crabs(self) -> None:
        """Who wears the crab badge in the chat: the week's top three, read every 5 minutes."""
        now = self.clock()
        if now - self.crabs_at < 300:
            return
        self.crabs_at = now
        guilds = self._guilds()
        try:
            places = await self._query(panel_data.top_crabs, guilds[0]["id"], now) if guilds else {}
            accounts = load_users(self.store)
            links = {}
            if self.link_folder is not None:
                links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
        except (OSError, ValueError, sqlite3.Error):
            return
        crabs = {}
        for board_id, place in places.items():
            if board_id.startswith(WEB_ID_PREFIX):
                web = board_id[len(WEB_ID_PREFIX) :]
                login = next((u for u, e in accounts.items() if e.get("web_id") == web), web)
            else:
                crabs[f"discord:{board_id}"] = place
                login = self._discord_login(board_id, links)
            if login is not None:
                crabs[login] = place
        self.crabs = crabs

    def _chat_view(self, request: web.Request) -> dict:
        room = self._room(request)
        chat = self.chat(room)
        name = request[PANEL_USER]
        admin = request[PANEL_ACCESS][0] is None
        now = self.clock()
        # The accounts are read once for the whole view (audit 5, 5A-1).
        try:
            accounts = load_users(self.store)
        except sqlite3.Error:
            accounts = {}
        mention = self._mention_pattern(name, accounts)
        by_id = {m["id"]: m for m in chat["messages"]}
        muted = set()
        if admin:
            muted = {u for u, e in accounts.items() if e.get("chat_muted")}
        discord_logins = {}  # "discord:<id>" -> the linked account
        if self.link_folder is not None:
            links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
            discord_logins = {
                f"discord:{link.get('discord_id')}": user
                for user, link in links.items()
                if isinstance(link, dict)
            }
        images = "/api/map-chat/image/" if room == "map" else "/api/chat/image/"
        avatars = self.avatar_urls({m.get("user") for m in chat["messages"][-CHAT_SHOWN:]})
        messages = []
        for m in chat["messages"][-CHAT_SHOWN:]:
            mine = m.get("user") == name
            fresh = now - (m.get("at") or 0) < CHAT_EDIT_SECONDS
            quoted = by_id.get(m.get("reply_to"))
            reactions = []
            given = m.get("reactions") or {}
            # The panel's own reactions first, then the other emoji used on Discord.
            for emoji in (*CHAT_REACTIONS, *(e for e in given if e not in CHAT_REACTIONS)):
                # A linked person who reacted here and on Discord counts once.
                users = list(
                    dict.fromkeys(discord_logins.get(u, u) for u in given.get(emoji) or [])
                )
                if users:
                    reactions.append(
                        {
                            "emoji": emoji,
                            "count": len(users),
                            "mine": name in users,
                            "names": [
                                (m.get("reaction_names") or {}).get(u) or shown_name(accounts, u)
                                for u in users[:20]
                            ],
                        }
                    )
            item = {
                "id": m["id"],
                "at": m.get("at"),
                "name": m.get("name") or m.get("user") or "?",
                "avatar": avatars.get(m.get("user")) or auto_avatar_url(m.get("user") or "?"),
                "text": m["text"],
                "discord": bool(m.get("discord")),
                "crab": self.crabs.get(m.get("user")) if room == "live" else None,
                "ping": m.get("ping"),
                "kill": m.get("kill") if room == "map" else None,
                "image": images + m["image"] if m.get("image") else None,
                "gif": m.get("gif") if m.get("image") else None,
                "image_gone": bool(m.get("image_gone")),
                "mine": mine,
                "edited": bool(m.get("edited_at")),
                "can_edit": mine and fresh,
                "can_delete": admin or (mine and fresh) or (room == "map" and bool(m.get("ping"))),
                "mentions_me": not mine
                and (
                    name in m["mentions"]
                    if isinstance(m.get("mentions"), list)
                    else "@" in m["text"] and bool(mention.search(m["text"]))
                ),
                "reactions": reactions,
                "answers": self._answers_view(m, name, accounts),
                "answer_keys": list(panel_map.answers_for(m.get("ping"))) if m.get("ping") else [],
                "reply": None
                if m.get("reply_to") is None
                else {
                    "id": m["reply_to"],
                    "name": (quoted.get("name") or quoted.get("user") or "?") if quoted else "",
                    "text": quoted["text"][:CHAT_QUOTE] if quoted else "",
                    "ping": quoted.get("ping") if quoted else None,
                    "image": bool(quoted and quoted.get("image")),
                    "gone": quoted is None,
                },
            }
            if admin and not mine:
                item["author"] = m.get("user")
                item["author_muted"] = m.get("user") in muted
            messages.append(item)
        return {
            "version": chat["version"],
            "can_delete": admin,
            "admin": admin,
            "muted": self.chat_muted(name),
            "reactions": list(CHAT_REACTIONS),
            "online": self._online(room),
            "online_avatars": self._online_avatars(room),
            "messages": messages,
        }

    async def chat_get(self, request: web.Request) -> web.Response:
        room = self._room(request)
        name = request[PANEL_USER]
        if not request.get(PANEL_PREVIEW):  # any tab of the page checks the chat
            self.chat_seen.setdefault("page", {})[name] = (self.clock(), self.board_name(name))
            if self.ops is not None:
                self.ops.count_person(name)
        if request.query.get("seen") == "1":  # the page is on screen and rings by itself
            self.page_seen[name] = self.clock()
        await self._refresh_crabs()
        since = request.query.get("since", "")
        if plain_number(since) and int(since) == self.chat(room)["version"]:
            return web.json_response(
                {
                    "version": int(since),
                    "same": True,
                    "online": self._online(room),
                    "online_avatars": self._online_avatars(room),
                }
            )
        return web.json_response(self._chat_view(request))

    def _chat_guard(self, request: web.Request) -> web.Response | None:
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        if self.chat_muted(request[PANEL_USER]):
            return error("An admin has muted you in the chat.", 403)
        return None

    def _spend(self, what: str, name: str, limit: int, seconds: float) -> bool:
        """One more `what` by `name`, when fewer than `limit` happened in `seconds`."""
        now = self.clock()
        recent = [t for t in self.budgets.get((what, name), []) if now - t < seconds]
        if len(recent) >= limit:
            self.budgets[(what, name)] = recent
            return False
        self.budgets[(what, name)] = [*recent, now]
        if len(self.budgets) > 5000:  # forget people who stopped long ago
            self.budgets = {k: v for k, v in self.budgets.items() if now - v[-1] < 3600}
        return True

    def _chat_slot(self, name: str) -> bool:
        """The 20-a-minute limit shared by messages and photos in both chats."""
        now = self.clock()
        recent = [t for t in self.chat_times.get(name, []) if now - t < 60]
        if len(recent) >= CHAT_PER_MINUTE:
            self.chat_times[name] = recent
            return False
        self.chat_times[name] = [*recent, now]
        return True

    def _chat_message(self, request: web.Request) -> dict | None:
        room = self._room(request)
        try:
            message_id = int(request.match_info["message_id"])
        except ValueError:
            return None
        return next((m for m in self.chat(room)["messages"] if m["id"] == message_id), None)

    def _reply_to(self, value, room: str = "live") -> int | None | web.Response:
        if value is None:
            return None
        if type(value) is not int or not any(m["id"] == value for m in self.chat(room)["messages"]):
            return error("That message is no longer in the chat.", 400)
        return value

    async def chat_edit(self, request: web.Request) -> web.Response:
        room = self._room(request)
        refused = self._chat_guard(request)
        if refused:
            return refused
        # The body first, then the message: it may be removed while the body comes (audit 3).
        body = await json_body(request)
        message = self._chat_message(request)
        if message is None:
            return error("Unknown message.", 404)
        if message.get("user") != request[PANEL_USER]:
            return error("You can only edit your own messages.", 403)
        if self.clock() - (message.get("at") or 0) >= CHAT_EDIT_SECONDS:
            return error("A message can be edited only in its first 5 minutes.", 403)
        text = clean_chat_text(body.get("text"))
        if not text and not message.get("image") and not message.get("ping"):
            return error("Write something first.", 400)
        if len(text) > CHAT_MAX_TEXT:
            return error(f"A message has at most {CHAT_MAX_TEXT} characters.", 400)
        if text != message["text"]:
            if not self._spend("edit", request[PANEL_USER], EDITS_PER_MINUTE, 60):
                return error("Slow down a little and try again.", 429)
            message["text"] = text
            message["edited_at"] = int(self.clock())
            # Who is meant follows the new text; an edit never sends a new push (audit 3).
            mentioned = self._mentioned(text, message.get("user") or "")
            if mentioned:
                message["mentions"] = mentioned
            else:
                message.pop("mentions", None)
            self._save_chat(room)
            self._to_discord("edit", message, room)
        return web.json_response(self._chat_view(request))

    async def chat_react(self, request: web.Request) -> web.Response:
        room = self._room(request)
        refused = self._chat_guard(request)
        if refused:
            return refused
        body = await json_body(request)  # the body first, then the message (audit 3)
        message = self._chat_message(request)
        if message is None:
            return error("Unknown message.", 404)
        emoji = body.get("emoji")
        # An emoji that came from Discord can be joined, not started here.
        if emoji not in CHAT_REACTIONS and emoji not in (message.get("reactions") or {}):
            return error("Unknown reaction.", 400)
        name = request[PANEL_USER]
        if not self._spend("react", name, REACTIONS_PER_MINUTE, 60):
            return error("Slow down a little and try again.", 429)
        reactions = message.setdefault("reactions", {})
        users = reactions.setdefault(emoji, [])
        if name in users:
            users.remove(name)
        else:
            users.append(name)
        on = any(not user.startswith("discord:") for user in users)
        if not users:
            del reactions[emoji]
        self._save_chat(room)
        if self._discord_chat_on(room):
            event = {"op": "react", "room": room, "id": message["id"], "emoji": emoji, "on": on}
            try:
                panel_chat.write_event(self.link_folder / panel_chat.OUT_DIR, event, self.clock)
            except OSError as exc:
                LOG.warning("Chat reaction not passed to Discord: %s", exc)
        return web.json_response(self._chat_view(request))

    def _answers_view(self, message: dict, name: str, accounts: dict | None = None) -> list[dict]:
        given = message.get("answers") if message.get("ping") else None
        if not isinstance(given, dict):
            return []
        if accounts is None:
            try:
                accounts = load_users(self.store)
            except sqlite3.Error:
                accounts = {}
        out = []
        for key in panel_map.answers_for(message.get("ping")):
            users = [u for u, a in given.items() if a == key]
            if users:
                out.append(
                    {
                        "key": key,
                        "mine": name in users,
                        "count": len(users),
                        "names": [
                            (message.get("reaction_names") or {}).get(u) or shown_name(accounts, u)
                            for u in users[:20]
                        ],
                    }
                )
        return out

    async def chat_answer(self, request: web.Request) -> web.Response:
        """A quick answer under a map ping (2026-12-02), from the answers that fit
        that ping (panel_map.ANSWERS_BY_KIND). One per person, the one who pinged too; the
        same again takes it back. The one who pinged hears others' answers (a push when
        the page is hidden)."""
        refused = self._chat_guard(request)
        if refused:
            return refused
        try:  # the body first, then the message: it may be removed while this one waits
            body = await request.json()
        except (ValueError, UnicodeDecodeError, RecursionError, LookupError):
            body = None
        if not isinstance(body, dict):
            return error("Bad request.", 400)
        message = self._chat_message(request)
        if message is None or not message.get("ping"):
            return error("Unknown ping.", 404)
        name = request[PANEL_USER]
        answer = body.get("answer")
        allowed = panel_map.answers_for(message.get("ping"))
        if answer not in (None, "") and choice(answer, allowed) is None:
            return error("Unknown answer.", 400)
        if not self._spend("answer", name, ANSWERS_PER_MINUTE, 60):
            return error("Slow down a little: at most 10 answers a minute.", 429)
        answers = message.setdefault("answers", {})
        before = answers.get(name)
        if not answer or answers.get(name) == answer:
            answers.pop(name, None)
        else:
            answers[name] = answer
            if message.get("user") != name:
                self._push_answer(message, name, answer)
        if not answers:
            del message["answers"]
        self._save_chat("map")
        self._answers_to_discord(message, {before, answers.get(name) if answers else None})
        return web.json_response(self._chat_view(request))

    def _answers_to_discord(self, message: dict, keys: set) -> None:
        """The bot's reaction on Discord stands for everyone on the web who gave this
        answer (1.29.0), like the chat reactions."""
        if not self._discord_chat_on("map"):
            return
        given = message.get("answers") or {}
        for key in keys - {None}:
            on = any(a == key and not u.startswith("discord:") for u, a in given.items())
            event = {
                "op": "react",
                "room": "map",
                "id": message["id"],
                "emoji": panel_map.ANSWER_EMOJI[key],
                "on": on,
            }
            try:
                panel_chat.write_event(self.link_folder / panel_chat.OUT_DIR, event, self.clock)
            except OSError as exc:
                LOG.warning("Ping answer not passed to Discord: %s", exc)

    def _push_answer(self, message: dict, name: str, answer: str) -> None:
        center = self.push_center()
        owner = message.get("user")
        if not center.enabled or not owner or owner not in center.subscribed():
            return
        now = self.clock()
        if now - self.page_seen.get(owner, 0) < PUSH_QUIET_SECONDS:
            return  # the page is on screen and rings by itself
        if now - (message.get("at") or 0) > ANSWER_PUSH_MAX_AGE:
            return  # an old ping: nobody waits for answers any more
        # Changing one's answer back and forth gives one push a minute (audit 2).
        key = (message["id"], name)
        if now - self.answer_pushes.get(key, -1e9) < ANSWER_PUSH_SECONDS:
            return
        self.answer_pushes = {
            k: t for k, t in self.answer_pushes.items() if now - t < ANSWER_PUSH_SECONDS
        }
        self.answer_pushes[key] = now
        if not self._sees_room(owner, "map"):
            return
        center.notify(
            [owner],
            {
                "id": message["id"],
                "room": "map",
                "name": self.board_name(name),
                "text": "",
                "ping": message["ping"],
                "answer": answer,
            },
        )

    async def chat_mute(self, request: web.Request) -> web.Response:
        name = request.match_info["username"]
        muted = (await json_body(request)).get("muted")
        if type(muted) is not bool:
            return error("Say muted true or false.", 400)
        users = load_users(self.store)
        if name not in users:
            return error("No such account.", 404)
        if muted:
            users[name]["chat_muted"] = True
        else:
            users[name].pop("chat_muted", None)
        save_users(self.store, users)
        self.audit(request, f"{'muted' if muted else 'unmuted'} {name} in the chat")
        return web.json_response(self._chat_view(request))

    async def chat_post(self, request: web.Request) -> web.Response:
        room = self._room(request)
        name = request[PANEL_USER]
        refused = self._chat_guard(request)
        if refused:
            return refused
        body = await json_body(request)
        text = clean_chat_text(body.get("text"))
        ping = None
        if room == "map" and body.get("ping") is not None:
            ping = panel_map.clean_ping(body["ping"])
            if ping is None:
                return error("Unknown ping.", 400)
        extra = None
        if room == "map" and body.get("kill") is not None:
            card = await self._kill_card(request, body["kill"])
            if isinstance(card, web.Response):
                return card
            ping, extra = {"kind": "zkill", "system": card["system"]}, {"kill": card}
        if not text and not ping:
            return error("Write something first.", 400)
        if len(text) > CHAT_MAX_TEXT:
            return error(f"A message has at most {CHAT_MAX_TEXT} characters.", 400)
        reply_to = self._reply_to(body.get("reply_to"), room)
        if isinstance(reply_to, web.Response):
            return reply_to
        now = self.clock()
        recent = [t for t in self.chat_times.get(name, []) if now - t < 60]
        if len(recent) >= CHAT_PER_MINUTE:
            return error("Slow down a little: at most 20 messages a minute.", 429)
        if ping and ping["kind"] in panel_map.LOUD_PINGS:
            spot = (name, ping.get("system") or "", ping.get("gate") or "", ping["kind"])
            if now - self.loud_pings.get(spot, -1e9) < panel_map.LOUD_PING_SECONDS:
                return error("Wait a few seconds before the same alarm about the same system.", 429)
            if not self._spend("loud", name, LOUD_PINGS_PER_WINDOW, LOUD_WINDOW_SECONDS):
                return error("Wait a few seconds: at most 5 red pings in 30 seconds.", 429)
            self.loud_pings = {
                k: t for k, t in self.loud_pings.items() if now - t < panel_map.LOUD_PING_SECONDS
            }
            self.loud_pings[spot] = now
        self._chat_slot(name)
        self._add_chat(name, text, reply_to=reply_to, room=room, ping=ping, extra=extra)
        return web.json_response(self._chat_view(request))

    async def _kill_card(self, request: web.Request, value) -> dict | web.Response:
        """A system's kills from the killfeed for "Share in the map chat" (1.29.0). The
        server counts them itself, so a card always matches the killboard."""
        if "kills" not in request[PANEL_ACCESS][1]:
            return error("Your role cannot see this.", 403)
        if not isinstance(value, dict):
            return error("Bad request.", 400)
        system = panel_map.system_name(value.get("system"))
        minutes = value.get("minutes")
        if system is None or minutes not in panel_data.SHARE_MINUTES or type(minutes) is not int:
            return error("Bad request.", 400)
        try:
            kills = await self._query(panel_data.killfeed)
        except (FileNotFoundError, sqlite3.Error):
            kills = []
        card = panel_data.kill_share(kills, system, minutes, self.clock())
        if card is None:
            return error("No kills there any more.", 404)
        top = card["top"]
        types = {i for i, _ in card["ships"]} | ({top["ship"]} if top["ship"] else set())
        names = await self.type_names(types)
        others = {i for i, _ in card["groups"]} | {top[k] for k in ("victim", "group") if top[k]}
        if self.names is not None:
            names.update(await self.names.resolve(others))
        return panel_data.kill_share_names(card, names)

    def _add_chat(
        self,
        name: str,
        text: str,
        image: str | None = None,
        reply_to: int | None = None,
        room: str = "live",
        ping: dict | None = None,
        shown: str | None = None,
        extra: dict | None = None,
    ) -> None:
        chat = self.chat(room)
        message = {
            "id": chat["next_id"],
            "at": int(self.clock()),
            "user": name,
            "name": shown or self.board_name(name),
            "text": text,
            **(extra or {}),
        }
        if image:
            message["image"] = image
        if reply_to is not None:
            message["reply_to"] = reply_to
        if ping:
            message["ping"] = ping
        mentioned = self._mentioned(text, name)
        if mentioned:  # who was meant, kept as it was when sent (fix plan, package 4)
            message["mentions"] = mentioned
        chat["messages"].append(message)
        chat["next_id"] += 1
        self._save_chat(room)
        self._push_message(message, room)
        self._to_discord("send", message, room)

    # Live and Map chat <-> Discord (1.17.0, 1.17.1): see wabot.panel_chat -------

    def _discord_chat_on(self, room: str) -> bool:
        if self.link_folder is None:
            return False
        try:
            servers = read_config(self.config_path).get("servers", [])
        except (OSError, ValueError):
            return False
        key = "chat_channel_id" if room == "live" else "map_chat_channel_id"
        return any((s.get("site_board") or {}).get(key) for s in servers)

    def _discord_login(self, discord_id: str, links: dict) -> str | None:
        """The panel account linked to this Discord user, if any."""
        return next(
            (
                user
                for user, link in links.items()
                if isinstance(link, dict) and link.get("discord_id") == discord_id
            ),
            None,
        )

    def _to_discord(self, op: str, message: dict, room: str = "live") -> None:
        """Leaves a sent, edited or removed chat message for the bot to copy."""
        if not self._discord_chat_on(room):
            return
        event = {"op": op, "room": room, "id": message["id"]}
        if op != "delete":
            text = message["text"]
            if message.get("ping") and not message.get("kill"):  # a card goes as an embed
                text = f"{panel_map.ping_text(message['ping'])} {text}".strip()
            links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
            for user in message.get("mentions") or []:  # @name pings the linked person
                link = links.get(user)
                if isinstance(link, dict) and str(link.get("discord_id", "")).isdigit():
                    text = self._mention_pattern(user).sub(f"<@{link['discord_id']}>", text)
            quoted = next(
                (m for m in self.chat(room)["messages"] if m["id"] == message.get("reply_to")),
                None,
            )
            event.update(
                user=message["user"],
                name=message.get("name") or message["user"],
                text=text,
                image=message.get("image"),
                reply={
                    "name": quoted.get("name") or quoted.get("user"),
                    "text": quoted["text"]
                    or (panel_map.ping_text(quoted["ping"]) if quoted.get("ping") else ""),
                }
                if quoted
                else None,
                origin=message.get("origin"),
                avatar_url=self._public_avatar_url(message["user"]),
                kill=message.get("kill"),
                map_url=f"{self.public_base}/#map" if self.public_base else None,
            )
        try:
            panel_chat.write_event(self.link_folder / panel_chat.OUT_DIR, event, self.clock)
        except OSError as exc:
            LOG.warning("Live chat message not passed to Discord: %s", exc)

    def take_discord(self) -> None:
        """Adds what was written in the Discord chat channels to the panel's chats."""
        if self.link_folder is None:
            return
        panel_chat.waiting_events(self.link_folder / panel_chat.OUT_DIR, self.clock, read=False)
        for path, event in panel_chat.waiting_events(
            self.link_folder / panel_chat.IN_DIR, self.clock
        ):
            try:
                self._from_discord(event, path)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                LOG.warning("A Discord chat message was skipped: %s", type(exc).__name__)
            panel_chat.drop_event(path)

    def _discord_text(self, event: dict, links: dict) -> str:
        text = clean_chat_text(event.get("text"))[:CHAT_MAX_TEXT]
        names = event.get("names") if isinstance(event.get("names"), dict) else {}

        def name_of(match: re.Match) -> str:
            login = self._discord_login(match.group(1), links)
            if login is not None:
                return "@" + self.board_name(login)
            return "@" + clean_chat_text(names.get(match.group(1)) or "someone")[:40]

        return panel_chat.USER_MENTION.sub(name_of, text)

    def _from_discord(self, event: dict, path: Path) -> None:
        links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
        room = event.get("room", "live")
        if room not in ("live", "map"):
            return
        chat = self.chat(room)
        op = event.get("op")
        if op == "react":
            self._discord_reaction(event, chat, room)
            return
        if op in ("edit", "delete"):
            message = next(
                (m for m in chat["messages"] if m["id"] == event.get("id") and m.get("origin")),
                None,
            )
            if message is None:
                return
            if op == "delete":
                chat["messages"] = [m for m in chat["messages"] if m is not message]
                self._save_chat(room)
                self._to_discord("delete", message, room)
                return
            text = self._discord_text(event, links)
            if not text and not message.get("image"):
                return
            message["text"] = text
            message["edited_at"] = int(self.clock())
            mentioned = self._mentioned(text, message["user"])
            if mentioned:
                message["mentions"] = mentioned
            else:
                message.pop("mentions", None)
            self._save_chat(room)
            self._to_discord("edit", message, room)
            return
        discord_id = str(event.get("discord_id") or "")
        if op != "send" or not discord_id.isdigit():
            return
        login = self._discord_login(discord_id, links)
        if login is not None and self.chat_muted(login):
            return
        text = self._discord_text(event, links)
        image = self._discord_image(path, event, room)
        if not text and image is None:
            return
        reply_to = event.get("reply_to")
        if type(reply_to) is not int or not any(m["id"] == reply_to for m in chat["messages"]):
            reply_to = None
        extra = {
            "origin": {"channel": str(event.get("channel")), "message": str(event.get("message"))}
        }
        if image and isinstance(event.get("gif"), str) and KLIPY_FILE.fullmatch(event["gif"]):
            extra["gif"] = event["gif"]  # where it came from, so it can be a favourite
        if login is not None:
            self._add_chat(login, text, image, reply_to, room, extra=extra)
        else:
            name = clean_chat_text(event.get("name"))[:40] or "Discord pilot"
            extra["discord"] = True
            user = f"discord:{discord_id}"
            self._add_chat(user, text, image, reply_to, room, shown=name, extra=extra)

    def _discord_reaction(self, event: dict, chat: dict, room: str) -> None:
        """A reaction given or taken back on Discord, kept under "discord:<id>"."""
        message = next((m for m in chat["messages"] if m["id"] == event.get("id")), None)
        emoji = event.get("emoji")
        discord_id = str(event.get("discord_id") or "")
        if message is None or not discord_id.isdigit() or not isinstance(emoji, str):
            return
        answer = panel_map.answer_for_emoji(message.get("ping"), emoji) if room == "map" else None
        if answer is not None:  # a reaction under a ping is a quick answer (1.29.0)
            links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
            user = self._discord_login(discord_id, links) or f"discord:{discord_id}"
            answers = message.setdefault("answers", {})
            if event.get("on"):
                answers[user] = answer
                name = clean_chat_text(event.get("name"))[:40]
                if name and user.startswith("discord:"):
                    message.setdefault("reaction_names", {})[user] = name
            elif answers.get(user) == answer:
                del answers[user]
            if not answers:
                del message["answers"]
            self._save_chat(room)
            return
        emoji = next((e for e in CHAT_REACTIONS if e.replace("\ufe0f", "") == emoji), emoji)
        reactions = message.setdefault("reactions", {})
        if emoji not in reactions and emoji not in CHAT_REACTIONS:
            # Other emoji: plain emoji only, at most 20 kinds on a message (as on Discord).
            if not 0 < len(emoji) <= 16 or any(c.isascii() for c in emoji) or len(reactions) >= 20:
                return
        user = f"discord:{discord_id}"
        users = reactions.setdefault(emoji, [])
        if event.get("on") and user not in users:
            users.append(user)
            name = clean_chat_text(event.get("name"))[:40]
            if name:
                message.setdefault("reaction_names", {})[user] = name
        elif not event.get("on") and user in users:
            users.remove(user)
        if not users:
            del reactions[emoji]
        self._save_chat(room)

    def _store_picture(self, data: bytes, room: str) -> str | None:
        """A GIF or photo from outside, checked and cleaned; the stored file name."""
        folder = self._images(room)
        if folder is None:
            return None
        if data[:6] in (b"GIF87a", b"GIF89a") and len(data) <= CHAT_GIF_MAX_BYTES:
            kind, data = "gif", clean_gif(data)
            side = data and (
                int.from_bytes(data[6:8], "little"),
                int.from_bytes(data[8:10], "little"),
            )
        else:
            kind = image_kind(data) if len(data) <= CHAT_IMAGE_MAX_BYTES else None
            data = strip_metadata(data, kind) if kind else None
            side = image_size(data, kind) if data else None
        if not side or not all(1 <= x <= CHAT_IMAGE_MAX_SIDE for x in side):
            return None
        file_name = f"{secrets.token_hex(16)}.{kind}"
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / file_name, data)
        return file_name

    def _discord_image(self, path: Path, event: dict, room: str) -> str | None:
        """A photo from Discord, checked and cleaned like one sent on the panel."""
        name = event.get("image_file")
        folder = self._images(room)
        if not isinstance(name, str) or folder is None:
            return None
        try:
            data = (path.parent / Path(name).name).read_bytes()
        except OSError:
            return None
        return self._store_picture(data, room)

    # Web push (2026-12-01): @name and Fight / Need help pings reach people whose
    # page is minimized or closed.

    def push_center(self) -> PushCenter:
        if self.push is None:
            self.push = PushCenter(self.link_folder, self.clock, store=self.store)
        # A browser's subscription lives as long as the login it was made with.
        self.push.alive = lambda tag: any(
            key.startswith(tag) and value[1] > self.clock()
            for key, value in self._sessions().items()
        )
        self.push.user_alive = lambda user: any(
            value[0] == user and value[1] > self.clock() for value in self._sessions().values()
        )
        self.push.lang_of = self.user_lang
        return self.push

    def _sees_room(self, name: str, room: str) -> bool:
        try:
            entry = load_users(self.store).get(name)
        except sqlite3.Error:
            return False
        if not entry or entry.get("pending"):
            return False
        if entry.get("admin"):
            tabs = ROLE_CHOICES
        else:
            roles = self.roles()
            role = entry.get("role") or DEFAULT_ROLE
            tabs = roles[role]["tabs"] if choice(role, roles) else ()
        return ("map" in tabs and "mapnotes" in tabs) if room == "map" else "live" in tabs

    def _push_message(self, message: dict, room: str) -> None:
        center = self.push_center()
        if not center.enabled:
            return
        ping = message.get("ping") if room == "map" else None
        loud = bool(ping and ping.get("kind") in PUSH_PINGS)
        now = self.clock()
        chosen = []
        for user in sorted(center.subscribed() - {message["user"]}):
            if not loud and user not in (message.get("mentions") or []):
                continue
            # Looking at the page right now: it rings by itself.
            if now - self.page_seen.get(user, 0) < PUSH_QUIET_SECONDS:
                continue
            if not self._sees_room(user, room):
                continue
            # "@bob @bob @bob…" from one person wakes bob's phone twice a minute at most.
            if not loud and not self._spend(
                "mentionpush", f"{message['user']}>{user}", MENTION_PUSHES_PER_MINUTE, 60
            ):
                continue
            chosen.append(user)
        center.notify(
            chosen,
            {
                "id": message["id"],
                "room": room,
                "name": message["name"],
                "text": message["text"][:200],
                "photo": bool(message.get("image")),
                "ping": ping if loud else None,
            },
        )

    async def push_info(self, request: web.Request) -> web.Response:
        center = self.push_center()
        return web.json_response({"enabled": center.enabled, "key": center.public_key()})

    async def push_subscribe(self, request: web.Request) -> web.Response:
        if request.get(PANEL_PREVIEW):
            return error("Not in a preview.", 403)
        center = self.push_center()
        if not center.enabled:
            return error("Notifications are not set up on this server.", 503)
        body = await json_body(request)
        endpoint = body.get("endpoint")
        if not endpoint_ok(endpoint):
            return error("This browser's notification service is not supported.", 400)
        origin = request.headers.get("Origin", "")
        # 6A-6 (audit 7): install.sh sets the public address, so the VAPID `sub`
        # does not depend on request headers when it is known.
        fixed = os.environ.get("PANEL_ORIGIN", "")
        if re.fullmatch(r"https://[\w.-]+(:\d+)?", fixed):
            origin = fixed
        keys = body.get("keys") if isinstance(body.get("keys"), dict) else None
        # Keys that cannot encrypt a message are refused now, not at every ping (audit 4).
        if keys is not None and not keys_ok(keys.get("p256dh"), keys.get("auth")):
            return error("This browser's notification service is not supported.", 400)
        token = request.cookies.get(SESSION_COOKIE, "")
        center.subscribe(
            request[PANEL_USER],
            endpoint,
            # Only the panel's own address: the proxy serves just that one (audit 2).
            origin
            if re.fullmatch(r"https://[\w.-]+(:\d+)?", origin)
            and (origin == fixed or origin == "https://" + request.host)
            else None,
            keys,
            self._key(token)[:SESSION_TAG] if token else None,
        )
        return web.json_response({"ok": True})

    async def push_test(self, request: web.Request) -> web.Response:
        """A Fight ping only for your own browsers, to check the notifications work."""
        name = request[PANEL_USER]
        center = self.push_center()
        if request.get(PANEL_PREVIEW) or not center.enabled:
            return error("Notifications are not set up on this server.", 503)
        now = self.clock()
        if now - self.push_tests.get(name, 0) < 20:
            return error("Too many tests. Try again in a minute.", 429)
        self.push_tests[name] = now
        item = {"id": int(now), "room": "map", "name": "WaBot", "text": "Test"}
        center.notify([name], {**item, "ping": {"kind": "fight", "system": "Kino"}})
        return web.json_response({"ok": True})

    async def push_unsubscribe(self, request: web.Request) -> web.Response:
        endpoint = (await json_body(request)).get("endpoint")
        if not isinstance(endpoint, str):
            return error("Bad request.", 400)
        self.push_center().unsubscribe(request[PANEL_USER], endpoint)
        return web.json_response({"ok": True})

    async def push_pending(self, request: web.Request) -> web.Response:
        """Asked by the service worker after a push; the address stays out of the URL."""
        name = request[PANEL_USER]
        endpoint = (await json_body(request)).get("endpoint")
        items = self.push_center().take(name, endpoint) if isinstance(endpoint, str) else []
        return web.json_response({"lang": self.user_lang(name), "items": items})

    async def service_worker(self, request: web.Request) -> web.Response:
        """Shows the notifications; at the root so it covers the whole page."""
        worker = Path(__file__).with_name("panel_static") / "sw.js"
        response = web.Response(
            text=worker.read_text(encoding="utf-8"), content_type="text/javascript"
        )
        response.headers["Cache-Control"] = "no-cache"
        return response

    async def manifest(self, request: web.Request) -> web.Response:
        """Lets a phone add the page to its home screen (iPhone needs that for notifications)."""
        body = {
            "name": "Cartel // Pochven",
            "short_name": "Pochven",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#080506",
            "theme_color": "#080506",
            "icons": [{"src": "/favicon.svg", "sizes": "any", "type": "image/svg+xml"}],
        }
        return web.json_response(body, content_type="application/manifest+json")

    async def chat_image_post(self, request: web.Request) -> web.Response:
        """A photo (the raw file in the body) with optional text in `?text=`."""
        room = self._room(request)
        name = request[PANEL_USER]
        refused = self._chat_guard(request)
        if refused:
            return refused
        if self._images(room) is None:
            return error("Photos cannot be saved here.", 500)
        text = clean_chat_text(request.query.get("text"))
        if len(text) > CHAT_MAX_TEXT:
            return error(f"A message has at most {CHAT_MAX_TEXT} characters.", 400)
        reply = request.query.get("reply_to", "")
        reply_to = self._reply_to(int(reply) if plain_number(reply) else None, room)
        if isinstance(reply_to, web.Response):
            return reply_to
        if (request.content_length or 0) > CHAT_IMAGE_MAX_BYTES:
            return error("The photo is too big (at most 2 MB).", 413)
        now = self.clock()
        sent = [(t, n) for t, n in self.image_bytes.get(name, []) if now - t < 86400]
        if sum(n for _, n in sent) >= IMAGE_BYTES_PER_DAY:
            return error("You sent many photos today. Try again tomorrow.", 429)
        if not self._chat_slot(name):  # photos count with the messages (audit 2)
            return error("Slow down a little: at most 20 messages a minute.", 429)
        # 2 MB are booked in the live list before the first wait, so photos sent at the same
        # time cannot all pass the daily check (audit 3, M7); the real size replaces it.
        booked = [now, CHAT_IMAGE_MAX_BYTES]
        self.image_bytes[name] = [*sent, booked]
        try:
            data = await self._read_photo(request)
        finally:
            if booked in self.image_bytes.get(name, []):
                self.image_bytes[name].remove(booked)
        if isinstance(data, web.Response):
            return data
        self.image_bytes.setdefault(name, []).append((now, len(data)))
        kind = image_kind(data)
        if kind is None:
            return error("Only photos can be sent (JPEG, PNG or WebP).", 400)
        data = strip_metadata(data, kind)
        side = image_size(data, kind) if data is not None else None
        if data is None or side is None:
            return error("This photo file is damaged.", 400)
        if not (1 <= side[0] <= CHAT_IMAGE_MAX_SIDE and 1 <= side[1] <= CHAT_IMAGE_MAX_SIDE):
            return error(f"A photo is at most {CHAT_IMAGE_MAX_SIDE} pixels wide and high.", 400)
        file_name = f"{secrets.token_hex(16)}.{kind}"
        try:
            self._images(room).mkdir(parents=True, exist_ok=True)
            atomic_write(self._images(room) / file_name, data)
        except OSError:
            return error("The server could not save the photo.", 500)
        self._add_chat(name, text, file_name, reply_to=reply_to, room=room)
        return web.json_response(self._chat_view(request))

    # GIF picker (1.26.0) ------------------------------------------------------

    def gif_key(self) -> str:
        key = self.options().get("klipy_key")
        return key if isinstance(key, str) and KLIPY_KEY.fullmatch(key) else ""

    async def gifs(self, request: web.Request) -> web.Response:
        """GIFs for the picker: trending, or a search with `?q=`. Answers are kept for ten
        minutes, so the same words cost one call to Klipy."""
        key = self.gif_key()
        if not key:
            return web.json_response({"on": False, "items": [], "more": False})
        words = clean_chat_text(request.query.get("q"))[:50]
        page = request.query.get("page", "1")
        page = int(page) if plain_number(page) and 1 <= int(page) <= 20 else 1
        now = self.clock()
        cached = self.gif_cache.get((words.lower(), page))
        if cached and now - cached[0] < GIF_CACHE_SECONDS:
            return web.json_response(cached[1])
        if not self._spend("gifs", request[PANEL_USER], 30, 60):
            return error("Slow down a little.", 429)
        try:
            payload = await klipy_search(key, words, page, request[PANEL_USER])
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return error("The GIF search does not answer right now.", 502)
        inner = payload.get("data") if isinstance(payload, dict) else None
        more = bool(inner.get("has_next")) if isinstance(inner, dict) else False
        answer = {"on": True, "items": klipy_items(payload), "more": more}
        if len(self.gif_cache) >= 200:
            self.gif_cache.clear()
        self.gif_cache[(words.lower(), page)] = (now, answer)
        return web.json_response(answer)

    async def chat_gif_post(self, request: web.Request) -> web.Response:
        """A GIF picked in the picker: the server loads it and keeps it like a chat photo,
        so Discord gets it as a file too."""
        room = self._room(request)
        name = request[PANEL_USER]
        refused = self._chat_guard(request)
        if refused:
            return refused
        body = await json_body(request)
        url = body.get("url")
        if not isinstance(url, str) or not KLIPY_FILE.fullmatch(url):
            return error("Unknown GIF.", 400)
        reply_to = self._reply_to(body.get("reply_to"), room)
        if isinstance(reply_to, web.Response):
            return reply_to
        if not self._spend("gif-send", name, 60, 86400):
            return error("You sent many GIFs today. Try again tomorrow.", 429)
        if not self._chat_slot(name):
            return error("Slow down a little: at most 20 messages a minute.", 429)
        data = await panel_chat.fetch_gif(url)
        file_name = self._store_picture(data, room) if data else None
        if file_name is None:
            return error("This GIF could not be loaded.", 502)
        self._add_chat(name, "", file_name, reply_to=reply_to, room=room, extra={"gif": url})
        return web.json_response(self._chat_view(request))

    def _all_gif_favourites(self) -> dict:
        """{login: [GIF]}, in the database since 1.30.0 (gif-favourites.json before)."""
        found = self.store.document("gif-favourites", self.link_folder / GIF_FAVOURITES_FILE)
        return found if isinstance(found, dict) else {}

    def _gif_favourites(self, name: str) -> list:
        if self.link_folder is None:
            return []
        mine = self._all_gif_favourites().get(name)
        return mine if isinstance(mine, list) else []

    def _move_gif_favourites(self, old: str, new: str | None) -> None:
        """Favourites follow a rename and go with a removed account, so a later account
        with the old login does not get someone else's (audit 2026-12-16)."""
        if self.link_folder is None:
            return
        everyone = self._all_gif_favourites()
        if old not in everyone:
            return
        mine = everyone.pop(old)
        if new is not None:
            everyone[new] = mine
        self.store.save_document("gif-favourites", everyone)

    async def gif_favourites(self, request: web.Request) -> web.Response:
        return web.json_response({"items": self._gif_favourites(request[PANEL_USER])})

    async def gif_favourite_put(self, request: web.Request) -> web.Response:
        """{"gif", "preview", "w", "h", "on"}: the star on a GIF, per account."""
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        if self.link_folder is None:
            return error("Favourites cannot be saved here.", 500)
        body = await json_body(request)
        gif, preview = body.get("gif"), body.get("preview") or body.get("gif")
        if not all(isinstance(u, str) and KLIPY_FILE.fullmatch(u) for u in (gif, preview)):
            return error("Unknown GIF.", 400)
        name = request[PANEL_USER]
        mine = [e for e in self._gif_favourites(name) if e.get("gif") != gif]
        if body.get("on") is not False:
            side = [
                v if type(v) is int and 0 < v <= 4000 else 0 for v in (body.get("w"), body.get("h"))
            ]
            mine.insert(0, {"gif": gif, "preview": preview, "w": side[0], "h": side[1]})
        everyone = self._all_gif_favourites()
        everyone[name] = mine[:GIF_FAVOURITES_MAX]
        self.store.save_document("gif-favourites", everyone)
        return web.json_response({"items": everyone[name]})

    async def gif_key_get(self, request: web.Request) -> web.Response:
        return web.json_response({"set": bool(self.gif_key())})

    async def gif_key_put(self, request: web.Request) -> web.Response:
        """The Klipy API key for the GIF picker; empty turns the picker off."""
        key = (await json_body(request)).get("key")
        if not isinstance(key, str) or (key.strip() and not KLIPY_KEY.fullmatch(key.strip())):
            return error("This does not look like a Klipy API key.", 400)
        if self.options_path is None:
            return error("Panel settings cannot be saved here.", 500)
        options = self.options()
        options["klipy_key"] = key.strip()
        self.store.save_document("options", options)
        self.gif_cache.clear()
        self.audit(request, "saved the GIF search key")
        return await self.gif_key_get(request)

    @staticmethod
    async def _read_photo(request: web.Request) -> bytes | web.Response:
        """The app reads at most 64 KB per request; a photo is read here with its own cap."""
        chunks, size = [], 0
        while chunk := await request.content.read(64 * 1024):
            size += len(chunk)
            if size > CHAT_IMAGE_MAX_BYTES:
                return error("The photo is too big (at most 2 MB).", 413)
            chunks.append(chunk)
        return b"".join(chunks)

    async def chat_image_get(self, request: web.Request) -> web.StreamResponse:
        room = self._room(request)
        file_name = request.match_info["name"]
        if not CHAT_IMAGE_NAME.fullmatch(file_name) or self._images(room) is None:
            return error("Unknown photo.", 404)
        path = self._images(room) / file_name
        if not path.is_file():
            return error("This photo is no longer kept.", 404)
        response = web.Response(
            body=path.read_bytes(),
            content_type=CHAT_IMAGE_TYPES[file_name.rsplit(".", 1)[1]],
        )
        # The name never changes its content, so each viewer loads it once.
        response.headers["Cache-Control"] = "private, max-age=2592000, immutable"
        return response

    async def chat_delete(self, request: web.Request) -> web.Response:
        room = self._room(request)
        removed = self._chat_message(request)
        if removed is None:
            return error("Unknown message.", 404)
        admin = request[PANEL_ACCESS][0] is None
        own = (
            removed.get("user") == request[PANEL_USER]
            and not request.get(PANEL_PREVIEW)
            and self.clock() - (removed.get("at") or 0) < CHAT_EDIT_SECONDS
        )
        # Anyone on the map clears an old intel ping (2026-12-01), not other messages.
        shared = room == "map" and bool(removed.get("ping")) and not request.get(PANEL_PREVIEW)
        if not admin and not own and not shared:
            if removed.get("user") == request[PANEL_USER]:
                return error("A message can be removed only in its first 5 minutes.", 403)
            return error("Only a panel admin can remove messages.", 403)
        if not admin and not own:  # someone else's ping: muted people cannot (package 4)
            refused = self._chat_guard(request)
            if refused:
                return refused
            if not self._spend("clear", request[PANEL_USER], CLEARS_PER_MINUTE, 60):
                return error("Slow down a little: at most 10 clears a minute.", 429)
        chat = self.chat(room)
        chat["messages"] = [m for m in chat["messages"] if m["id"] != removed["id"]]
        self._save_chat(room)  # also deletes its photo
        self._to_discord("delete", removed, room)
        if removed.get("user") == request[PANEL_USER]:
            self.audit(request, f"removed own {room} chat message")
        else:
            self.audit(request, f"removed a {room} chat message by {removed.get('user', '?')}")
        return web.json_response(self._chat_view(request))

    async def map_chat_clear(self, request: web.Request) -> web.Response:
        """Removes every intel ping about one system, e.g. after the fight (2026-12-01).
        Anyone on the map can, like removing one ping; not someone muted (package 4)."""
        refused = self._chat_guard(request)
        if refused:
            return refused
        if not self._spend("clear", request[PANEL_USER], CLEARS_PER_MINUTE, 60):
            return error("Slow down a little: at most 10 clears a minute.", 429)
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError, RecursionError, LookupError):
            return error("Bad request.", 400)
        name = panel_map.system_name(body.get("system") if isinstance(body, dict) else None)
        if name is None:
            return error("Unknown system.", 400)
        gate = body.get("gate")
        if gate not in (None, ""):
            # Only the gate pings on one connection, both ends (2026-12-01).
            gate = panel_map.system_name(gate)
            if gate is None or frozenset((name, gate)) not in panel_map.GATE_PAIRS:
                return error("Unknown gate.", 400)

        def hit(m: dict) -> bool:
            ping = m.get("ping") or {}
            if not gate:  # the system's own pings; gate camps have their own Clear (audit 2)
                return ping.get("system") == name and not ping.get("gate")
            return {ping.get("system"), ping.get("gate")} == {name, gate}

        chat = self.chat("map")
        kept = [m for m in chat["messages"] if not hit(m)]
        gone = [m for m in chat["messages"] if hit(m)]
        removed = len(gone)
        if removed:
            chat["messages"] = kept
            self._save_chat("map")
            for message in gone:
                self._to_discord("delete", message, "map")
            where = f"on the {name} - {gate} gate" if gate else f"in {name}"
            self.audit(request, f"cleared {removed} pings {where}")
        return web.json_response({**self._chat_view(request), "cleared": removed})

    # Pochven map ----------------------------------------------------------------

    def map_notes(self) -> dict:
        """{"version", "next_id", "notes"}; read once from the database (`map-notes.json`
        before 1.30.0), then kept here."""
        if self._map is None:
            try:
                data = self.store.document("map-notes", self.map_path) if self.map_path else None
            except sqlite3.Error as exc:
                LOG.warning("map notes not read: %s", exc)
                data = None
            data = data if isinstance(data, dict) else {}
            notes = panel_map.valid_notes(data)
            version, next_id = data.get("version"), data.get("next_id")
            last = max([0, *(n["id"] for n in notes)])
            self._map = {
                "version": version if type(version) is int else 0,
                "next_id": next_id if type(next_id) is int and next_id > last else last + 1,
                "notes": panel_map.trim_notes(notes, panel_map.NOTE_KEEP),
            }
        state = self._map
        kept = panel_map.drop_expired(state["notes"], self.clock())
        if len(kept) != len(state["notes"]):
            state["notes"] = kept
            self._save_map()
        return state

    def _save_map(self) -> None:
        state = self._map
        state["version"] += 1
        state["notes"] = panel_map.trim_notes(state["notes"], panel_map.NOTE_KEEP)
        if self.map_path is not None:
            try:
                self.store.save_document("map-notes", state)
            except sqlite3.Error as exc:
                LOG.warning("map notes not saved: %s", exc)

    def _map_view(self, request: web.Request) -> dict:
        name = request[PANEL_USER]
        if "mapnotes" not in request[PANEL_ACCESS][1]:
            return {"version": 0, "can_write": False, "notes_hidden": True, "notes": []}
        state = self.map_notes()
        return {
            "version": state["version"],
            "can_write": not request.get(PANEL_PREVIEW),
            "notes": [
                {
                    "id": n["id"],
                    "system": n["system"],
                    "kind": n["kind"],
                    "text": n["text"],
                    "name": n.get("name") or n.get("user") or "?",
                    "at": n.get("at"),
                    "until": n.get("until"),
                    "mine": n.get("user") == name,
                    "can_delete": True,
                }
                for n in state["notes"]
            ],
        }

    async def map_get(self, request: web.Request) -> web.Response:
        since = request.query.get("since", "")
        version = self.map_notes()["version"] if "mapnotes" in request[PANEL_ACCESS][1] else 0
        if plain_number(since) and int(since) == version:
            return web.json_response({"version": int(since), "same": True})
        view = self._map_view(request)
        if request.query.get("layout") == "1":
            view["layout"] = panel_map.layout()
        return web.json_response(view)

    async def map_note_post(self, request: web.Request) -> web.Response:
        if "mapnotes" not in request[PANEL_ACCESS][1]:
            return error("Your role cannot see the map notes.", 403)
        refused = self._chat_guard(request)  # preview, and muted people (package 4)
        if refused:
            return refused
        body = await json_body(request)
        system = panel_map.system_name(body.get("system"))
        if system is None:
            return error("Pick a Pochven system.", 400)
        kind = body.get("kind", "info")
        if kind not in panel_map.NOTE_KINDS:
            return error("Unknown note type.", 400)
        hours = body.get("hours", panel_map.NOTE_DEFAULT_HOURS)
        if type(hours) is not int or hours not in panel_map.NOTE_HOURS:
            return error("Pick how long the note stays.", 400)
        text = panel_map.clean_note(body.get("text"))
        if not text:
            return error("Write something first.", 400)
        if len(text) > panel_map.NOTE_MAX_TEXT:
            return error(f"A note has at most {panel_map.NOTE_MAX_TEXT} characters.", 400)
        state = self.map_notes()
        if sum(n["system"] == system for n in state["notes"]) >= panel_map.NOTES_PER_SYSTEM:
            return error(f"{system} already has {panel_map.NOTES_PER_SYSTEM} notes.", 400)
        name, now = request[PANEL_USER], int(self.clock())
        # One account cannot fill the map: a cap per person, and a full map refuses new
        # notes instead of cutting other people's (audit 5, 5A-2).
        if len(state["notes"]) >= panel_map.NOTE_KEEP:
            return error(f"Pochven already has {panel_map.NOTE_KEEP} notes.", 400)
        admin = request[PANEL_ACCESS][0] is None
        if not admin and (
            sum(n.get("user") == name for n in state["notes"]) >= panel_map.NOTES_PER_USER
        ):
            return error(
                f"{shown_name(load_users(self.store), name)} already has "
                f"{panel_map.NOTES_PER_USER} notes.",
                400,
            )
        if not self._spend("note", name, NOTES_PER_MINUTE, 60):
            return error("Slow down a little and try again.", 429)
        state["notes"].append(
            {
                "id": state["next_id"],
                "system": system,
                "kind": kind,
                "text": text,
                "user": name,
                "name": self.board_name(name),
                "at": now,
                "until": now + hours * 3600 if hours else None,
            }
        )
        state["next_id"] += 1
        self._save_map()
        self.audit(request, f"added a map note in {system}")
        return web.json_response(self._map_view(request))

    async def map_note_delete(self, request: web.Request) -> web.Response:
        if "mapnotes" not in request[PANEL_ACCESS][1]:
            return error("Your role cannot see the map notes.", 403)
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        try:
            note_id = int(request.match_info["note_id"])
        except ValueError:
            note_id = None
        state = self.map_notes()
        note = next((n for n in state["notes"] if n["id"] == note_id), None)
        if note is None:
            return error("Unknown note.", 404)
        # Everyone with the map notes removes any note, e.g. once the hostiles left (2026-12-01),
        # but not when muted, and no faster than clearing pings (audit 3, M6).
        if note.get("user") != request[PANEL_USER] and request[PANEL_ACCESS][0] is not None:
            refused = self._chat_guard(request)
            if refused:
                return refused
            if not self._spend("clear", request[PANEL_USER], CLEARS_PER_MINUTE, 60):
                return error("Slow down a little: at most 10 clears a minute.", 429)
        state["notes"] = [n for n in state["notes"] if n["id"] != note_id]
        self._save_map()
        if note.get("user") != request[PANEL_USER]:
            self.audit(
                request, f"removed a map note by {note.get('user', '?')} in {note['system']}"
            )
        return web.json_response(self._map_view(request))

    async def ranking(self, request: web.Request) -> web.Response:
        period = request.query.get("period", "week")
        if period not in panel_data.PERIODS:
            return error("Unknown period.", 400)
        return await self._shared_data(
            request, ("ranking", period), panel_data.ranking, period, self.clock()
        )

    async def history(self, request: web.Request) -> web.Response:
        return await self._shared_data(request, ("history",), panel_data.history)

    async def _shared_data(self, request: web.Request, key: tuple, function, *args):
        """Ranking and History are the same for everyone: one answer per guild every few
        seconds, not one database scan per viewer every 5 s (load test 2026-12-16)."""
        guild = self._guild(request)
        cache = self.__dict__.setdefault("_shared_cache", {})
        hit = cache.get((guild, *key))
        if hit is not None and 0 <= self.clock() - hit[0] < SHARED_DATA_SECONDS:
            return web.json_response(hit[1])
        response = await self._guild_data(request, function, *args)
        if response.status == 200:
            if len(cache) > 50:
                cache.clear()
            cache[(guild, *key)] = (self.clock(), json.loads(response.body))
        return response

    def options(self) -> dict:
        """Panel-only settings the bot does not use, such as ISK per site. In the panel
        database since 1.30.0; `options_path` is the file they were kept in before."""
        if self.options_path is None:
            return {}
        try:
            data = self.store.document("options", self.options_path)
        except sqlite3.Error:
            return {}
        return data if isinstance(data, dict) else {}

    def isk_per_site(self, key: str = "isk_per_site") -> dict:
        values = self.options().get(key)
        if not isinstance(values, dict):
            # Until an admin saves their own: one site's payout measured in game.
            default = DEFAULT_PAYOUT[key]
            return dict.fromkeys(panel_data.SYSTEMS, default)
        return {
            system: values[system]
            for system in panel_data.SYSTEMS
            if isinstance(values.get(system), (int, float))
            and not isinstance(values.get(system), bool)
        }

    async def intel(self, request: web.Request) -> web.Response:
        period = request.query.get("period", "30d")
        if period not in panel_data.INTEL_PERIODS and not panel_data.INTEL_MONTH.fullmatch(period):
            return error("Unknown period.", 400)
        # The same numbers for everyone for a minute: many open Intel tabs ask the
        # database once (audit 2).
        guild = self._guild(request)
        isk, lp = self.isk_per_site(), self.isk_per_site("lp_per_site")
        key = (guild, period, json.dumps([isk, lp], sort_keys=True))
        cache = getattr(self, "_intel_cache", {})
        hit = cache.get(key)
        if hit is not None and self.clock() - hit[0] < INTEL_CACHE_SECONDS:
            return web.json_response(hit[1])
        response = await self._guild_data(request, panel_data.intel, period, self.clock(), isk, lp)
        if response.status == 200:
            self._intel_cache = {
                k: v for k, v in cache.items() if self.clock() - v[0] < INTEL_CACHE_SECONDS
            }
            self._intel_cache[key] = (self.clock(), json.loads(response.body))
        return response

    async def save_isk(self, request: web.Request) -> web.Response:
        """ISK and LP one finished site pays, per system: {"isk": {...}, "lp": {...}}."""
        body = await json_body(request)
        if "isk" not in body and "lp" not in body:
            # Older form {system: isk}; anything else (an empty body) changes nothing, it
            # used to wipe the saved ISK (audit 3).
            if not body or not set(body) <= set(panel_data.SYSTEMS):
                return error("Send the ISK or LP per site.", 400)
            body = {"isk": body}
        saved = {}
        for kind, label in (("isk", "ISK"), ("lp", "LP")):
            if kind not in body:
                continue  # only what was sent changes (audit 2): LP stays when ISK is saved
            given = body.get(kind) or {}
            if not isinstance(given, dict):
                return error("Invalid payout values.", 400)
            values = {}
            for system in panel_data.SYSTEMS:
                try:
                    value = parse_amount(given.get(system))
                except ValueError:
                    return error(f"{label} per site must be a number.", 400)
                if value is None:
                    continue
                if not 0 <= value <= MAX_ISK_PER_SITE:
                    return error(f"{label} per site must be between 0 and 10 billion.", 400)
                values[system] = value
            saved[kind] = values
        if self.options_path is None:
            return error("Panel settings cannot be saved here.", 500)
        options = self.options()
        for kind in saved:
            options[f"{kind}_per_site"] = saved[kind]
        self.store.save_document("options", options)
        self.audit(request, "saved payout per site")
        return await self.get_isk(request)

    async def get_isk(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "isk_per_site": self.isk_per_site(),
                "lp_per_site": self.isk_per_site("lp_per_site"),
            }
        )

    # Personal market watchlists (every account)

    async def items(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        try:
            found = await asyncio.to_thread(self.market_watch.search, request.query.get("q", ""))
        except ValueError as exc:
            return error(str(exc), 503)
        return web.json_response({"items": found})

    async def watchlist(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        try:
            data = await asyncio.to_thread(self.market_watch.watchlist, request[PANEL_USER])
        except ValueError as exc:
            return error(str(exc), 503)
        return web.json_response(data)

    async def save_watchlist(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        body = await json_body(request)
        try:
            data = await asyncio.to_thread(
                self.market_watch.save, request[PANEL_USER], body.get("items"), body.get("window")
            )
        except ValueError as exc:
            return error(str(exc), 400)
        return web.json_response(data)

    async def watch_item(self, request: web.Request) -> web.Response:
        if self.market_watch is None:
            return error("Market lookups are not available.", 503)
        if not self._spend("watch", request[PANEL_USER], WATCH_PER_MINUTE, 60):
            return error("Slow down a little: too many market lookups.", 429)
        try:
            type_id = int(request.match_info["type_id"])
            window = int(request.query.get("window", "30"))
        except ValueError:
            return error("Invalid item or window.", 400)
        try:
            data = await self.market_watch.item(type_id, window)
        except ValueError as exc:
            return error(str(exc), 400)
        except Exception as exc:
            return error(f"EVE market data is not available right now ({type(exc).__name__}).", 502)
        return web.json_response(data)

    def watched_alliances(self) -> list[int]:
        """The alliances chosen for the Discord alliance feed, on any server."""
        try:
            servers = read_config(self.config_path).get("servers", [])
        except (OSError, ValueError):
            return []
        found = set()
        for server in servers if isinstance(servers, list) else []:
            pvp = server.get("pvp") if isinstance(server, dict) else None
            for alliance in (pvp or {}).get("alliance_ids") or []:
                try:
                    found.add(int(alliance))
                except (TypeError, ValueError):
                    continue
        return sorted(found)

    def _type_names(self, ids) -> dict[int, str]:
        found = {}
        if self.market_watch is not None:
            with contextlib.suppress(ValueError, OSError):
                catalog = self.market_watch._catalog()
                found = {i: catalog.by_id[i].name for i in ids if i in catalog.by_id}
        # Ships newer than the item catalog: the names ESI gave before (type_names).
        if self.names is not None:
            found.update(self.names.known(set(ids) - found.keys()))
        return found

    async def type_names(self, ids) -> dict[int, str]:
        """Ship and item names; a type the catalog does not have yet (a ship from a new
        EVE patch showed as #95630) is asked from ESI once and kept in names.json."""
        ids = {i for i in ids if type(i) is int and i > 0}
        found = await asyncio.to_thread(self._type_names, ids)
        if self.names is not None and ids - found.keys():
            found.update(await self.names.resolve(ids - found.keys()))
        return found

    async def kills(self, request: web.Request) -> web.Response:
        """The Pochven killboard; `?view=ours` keeps the watched alliances' kills and losses."""
        try:
            data = await self._query(panel_data.killfeed)
        except (FileNotFoundError, sqlite3.Error):
            data = []
        ours = set(self.watched_alliances())
        pilots = set()
        # Reading the forum's 2000 pilots takes tens of ms: off the event loop, like the
        # rest of the 7.62 work (audit 6, 6A-5).
        roster = await asyncio.to_thread(self.roster_names)
        if roster and self.names is not None:
            pilots = set((await self.names.character_ids(roster)).values())
        for kill in data:
            kill["side"] = panel_data.kill_side(kill, ours, pilots)
            kill["ours"] = sorted(
                p["character"]
                for p in [kill.get("victim") or {}, *(kill.get("party") or [])]
                if isinstance(p, dict) and p.get("character") in pilots
            )
        if request.query.get("view") == "ours":
            data = [kill for kill in data if kill["side"]]
        types, others = panel_data.kill_ids(data)
        names = await self.type_names(types)
        others |= set(ours)
        if self.names is not None:
            names.update(await self.names.resolve(others))
        return web.json_response(
            {
                "kills": data,
                "names": {str(key): value for key, value in names.items()},
                "alliances": sorted(ours),
            }
        )

    # The 7.62 pilot list (admins edit it, everyone with the Killboard sees it)

    def manual_roster(self) -> list[str]:
        if self.roster_path is None:
            return []
        try:
            return panel_data.parse_roster(self.roster_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []

    def forum_roster(self) -> dict:
        if self.link_folder is None:
            return {}
        return panel_link.read_json(self.link_folder / panel_link.ROSTER_FORUM_FILE)

    def roster_names(self) -> list[str]:
        names = self.manual_roster()
        known = {name.casefold() for name in names}
        threads = [t for t in self.forum_roster().get("threads") or [] if isinstance(t, dict)]
        added = [str(e.get("name", "")) for e in self.roster_extra().values()]
        for name in [*panel_data.forum_names(t.get("text") or "" for t in threads), *added]:
            if name and name.casefold() not in known:
                known.add(name.casefold())
                names.append(name)
        return names[: panel_data.ROSTER_LIMIT]

    # Daily 7.62 list check (the bot writes roster-watch.json) ----------------

    def roster_watch(self) -> dict:
        if self.link_folder is None:
            return {}
        return panel_link.read_json(self.link_folder / WATCH_FILE)

    def roster_review(self) -> dict:
        data = (
            {} if self.link_folder is None else panel_link.read_json(self.link_folder / REVIEW_FILE)
        )
        if not isinstance(data.get("added"), dict):
            data["added"] = {}
        if not isinstance(data.get("ignored"), list):
            data["ignored"] = []
        # Characters taken back from a pack ("Undo"), waiting for a decision again, and
        # empty packs an admin or editor removed from the site (2026-12-04).
        if not isinstance(data.get("returned"), dict):
            data["returned"] = {}
        if not isinstance(data.get("hidden_packs"), list):
            data["hidden_packs"] = []
        if not isinstance(data.get("banned_packs"), list):
            data["banned_packs"] = []
        if not isinstance(data.get("banned_owners"), list):
            data["banned_owners"] = []
        return data

    def roster_auto(self) -> dict:
        """Characters the daily check added by itself and nobody took off again."""
        review = self.roster_review()
        ignored = {str(i) for i in review["ignored"]} | set(review["returned"])
        auto = self.roster_watch().get("auto") or {}
        return {k: v for k, v in auto.items() if isinstance(v, dict) and k not in ignored}

    def roster_profiles(self) -> dict:
        """What the daily check read about single characters, with ship names.

        {character id: {"ship", "also", "peak", "kills"}}"""
        raw = {
            k: v
            for k, v in (self.roster_watch().get("profiles") or {}).items()
            if isinstance(v, dict) and isinstance(v.get("ships"), list)
        }
        names = self._type_names({ship for v in raw.values() for ship, _ in v["ships"]})
        profiles = {}
        for key, entry in raw.items():
            total = max(1, entry.get("kills") or 0)
            ships = [(names.get(ship, ""), count) for ship, count in entry["ships"]]
            ships = [(name, count) for name, count in ships if name]
            profiles[key] = {
                "ship": ships[0][0] if ships else "",
                # Like the forum's "also": other ships it flies a fair share of the time.
                "also": [name for name, count in ships[1:4] if count * 5 >= total],
                "peak": entry.get("peak") or "",
                "kills": entry.get("kills") or 0,
            }
        return profiles

    async def named_profiles(self) -> dict:
        """roster_profiles, after asking ESI for ships the item catalog does not know yet."""
        raw = (self.roster_watch().get("profiles") or {}).values()
        await self.type_names(
            {
                ship
                for v in raw
                if isinstance(v, dict) and isinstance(v.get("ships"), list)
                for ship, _ in v["ships"]
            }
        )
        return await asyncio.to_thread(self.roster_profiles)

    def roster_extra(self) -> dict:
        """Everything on the list that is not on the forum: added by the bot or by hand."""
        auto = {k: {**v, "auto": True} for k, v in self.roster_auto().items()}
        return auto | self.roster_review()["added"]

    def list_rows(self, moves: dict | None = None) -> list[dict]:
        """The forum's pilots plus the ones added from the daily check."""
        rows = panel_data.pack_rows(self.forum_roster().get("threads") or [])
        known = {row["name"].casefold() for row in rows}
        # A character added on the site gets what the forum says about its pack.
        packs: dict[tuple[str, str], dict] = {}
        for row in rows:
            packs.setdefault((row["owner"], row["pack"]), row)
        for entry in self.roster_extra().values():
            name = str(entry.get("name", ""))
            if not name or name.casefold() in known or len(rows) >= panel_data.ROSTER_LIMIT:
                continue
            known.add(name.casefold())
            owner, pack = str(entry.get("owner", ""))[:60], str(entry.get("pack", ""))[:60]
            like = packs.get((owner, pack), {})
            how = (
                f"Added automatically ({entry.get('kills', 0)} killmails with the pack)"
                if entry.get("auto")
                else "Added from the daily check"
            )
            rows.append(
                {
                    "name": name,
                    "owner": owner,
                    "note": " · ".join(part for part in (like.get("note"), how) if part)[:160],
                    "pack": pack,
                    "corp": like.get("corp") or str(entry.get("corp", ""))[:60],
                    "corp_id": like.get("corp_id") or entry.get("corp_id"),
                    "peak": like.get("peak", ""),
                    "ship": "",
                    "also": [],
                    "status": like.get("status", "active"),
                    "added": "auto" if entry.get("auto") else "hand",
                }
            )
        if moves is None:
            moves = self.roster_review().get("moved")
        rows = panel_data.apply_moves(rows, moves)
        # Packs an admin or editor marked banned on the site (2026-12-04); the forum stays.
        review = self.roster_review()
        banned = {str(k) for k in review["banned_packs"]}
        owners = {str(k) for k in review["banned_owners"]}  # the whole player, every pack
        for row in rows:
            if f"{row['owner']}|{row['pack']}" in banned:
                row["status"], row["banned_here"] = "banned", True
            if row["owner"] in owners:
                row["status"], row["banned_here"], row["owner_banned"] = "banned", True, True
        return rows

    async def roster(self, request: web.Request) -> web.Response:
        names = await asyncio.to_thread(self.roster_names)  # audit 6, 6A-5
        ids = await self.names.character_ids(names) if names and self.names is not None else {}
        forum = self.forum_roster()
        source = {}
        if self.link_folder is not None:
            source = panel_link.read_json(self.link_folder / panel_link.ROSTER_SOURCE_FILE)
        threads = [t for t in forum.get("threads") or [] if isinstance(t, dict)]
        # Pilots found in EVE first; names ESI does not know are probably not pilots.
        # Forum lines that are not EVE characters (headings, notes) are left out.
        manual = self.manual_roster()
        typed = {name.casefold() for name in manual}
        pilots = [
            {"name": name, "id": ids.get(name)}
            for name in names
            if ids.get(name) or name.casefold() in typed
        ]
        await self._add_current_names(pilots)
        return web.json_response(
            {
                "pilots": [p for p in pilots if p["id"]] + [p for p in pilots if not p["id"]],
                "manual": manual,
                "forum": {
                    "channel_id": source.get("channel_id") or "",
                    "fetched_at": forum.get("fetched_at"),
                    "error": forum.get("error"),
                    "posts": [
                        {"title": str(t.get("title", ""))[:100], "text": str(t.get("text", ""))}
                        for t in threads
                    ],
                },
            }
        )

    async def _add_current_names(self, rows: list[dict]) -> None:
        """`now` = the character's name in EVE today, when it differs from the listed one.

        `name` stays the listed (forum) name: moving, adding and the post view use it."""
        if self.names is None:
            return
        ids = [row["id"] for row in rows if type(row.get("id")) is int]
        current = await self.names.current(ids) if ids else {}
        for row in rows:
            now = current.get(row.get("id"))
            if now and now.casefold() != str(row.get("name", "")).casefold():
                row["now"] = now

    async def list762(self, request: web.Request) -> web.Response:
        """Every character of the multibox forum with owner, pack, corporation and ship."""
        forum = self.forum_roster()
        rows = await asyncio.to_thread(self.list_rows)  # audit 6, 6A-5
        names = [row["name"] for row in rows]
        ids = await self.names.character_ids(names) if names and self.names is not None else {}
        watch = self.roster_watch()
        pilots = {
            str(p.get("name", "")).casefold(): p
            for p in (watch.get("pilots") or {}).values()
            if isinstance(p, dict)
        }
        packs = watch.get("packs") or {}
        corp_names = watch.get("corp_names") or {}
        ships = await self.type_names({p.get("ship") for p in pilots.values()})
        profiles = await self.named_profiles()
        extra_ids = {str(e.get("name", "")).casefold(): k for k, e in self.roster_extra().items()}
        for row in rows:
            row["id"] = ids.get(row["name"])
            # An added character is described from its own killmails, like the forum does.
            own = profiles.get(extra_ids.get(row["name"].casefold())) if row.get("added") else None
            if own:
                row["ship"], row["also"] = own["ship"], own["also"]
                row["pack_peak"], row["peak"] = row["peak"], own["peak"] or row["peak"]
                row["analysed"] = own["kills"]
            seen = pilots.get(row["name"].casefold()) or {}
            row["last_seen"] = seen.get("last_seen")
            row["last_ship"] = ships.get(seen.get("ship"), "")
            row["kill"] = seen.get("kill")
            corp = seen.get("corp")
            row["corp_now_id"] = corp
            row["corp_now"] = corp_names.get(str(corp), "") if corp else ""
            row["left"] = bool(corp and row.get("corp_id") and corp != row["corp_id"])
            pack = packs.get(f"{row['owner']}|{row['pack']}") or {}
            if row["status"] != "banned" and pack.get("status"):
                row["status"] = pack["status"]
            # Where the pack usually hunts (Veles / Svarog / Perun) and its usual system.
            for key in ("area", "area_kills", "system", "system_kills", "hunt_kills"):
                if pack.get(key):
                    row["hunt_" + key.removeprefix("hunt_")] = pack[key]
        await self._add_current_names(rows)
        week = int(self.clock()) - 7 * 86400
        changes = [
            c
            for c in watch.get("changes") or []
            if isinstance(c, dict) and (c.get("at") or 0) >= week
        ]
        posts = [
            {
                "id": str(t.get("id") or ""),
                "title": str(t.get("title") or "")[:100],
                "text": str(t.get("text") or ""),
            }
            for t in forum.get("threads") or []
            if isinstance(t, dict)
        ]
        return web.json_response(
            {
                "fetched_at": forum.get("fetched_at"),
                "pilots": rows,
                "posts": posts,
                "checked_at": watch.get("checked_at"),
                "changes": changes[:100],
                "hidden_packs": self.hidden_packs(rows),
            }
        )

    def hidden_packs(self, rows: list[dict]) -> list[str]:
        """Removed empty packs ("owner|pack"); a pack that has pilots again shows again."""
        used = {f"{row['owner']}|{row['pack']}" for row in rows}
        return [str(k) for k in self.roster_review()["hidden_packs"] if str(k) not in used]

    async def roster_new(self, request: web.Request) -> web.Response:
        """Characters of the packs' corporations that are not on the list.

        For admins and roles with the "roster" right."""
        watch, review = self.roster_watch(), self.roster_review()
        done = {str(i) for i in review["ignored"]} | set(review["added"])
        corp_names = watch.get("corp_names") or {}
        waiting = self.roster_waiting(watch, review)
        new = [
            {
                "id": key,
                "name": entry.get("name") or "",
                "corp": corp_names.get(str(entry.get("corp")), ""),
                "corp_id": entry.get("corp"),
                "kills": entry.get("kills", 0),
                "together": (entry.get("with") or {}).get(entry.get("guess"), 0),
                "same": (entry.get("same") or {}).get(entry.get("guess"), 0),
                "first_seen": entry.get("first_seen"),
                "last_seen": entry.get("last_seen"),
                "kill": entry.get("kill"),
                "guess": entry.get("guess") or "",
                "own": entry.get("own", 0),
                "new_pack": new_pack(entry),
                "returned": key in review["returned"],
            }
            for key, entry in waiting.items()
            if key not in done
        ]
        profiles = await self.named_profiles()
        rows = await asyncio.to_thread(self.list_rows)  # audit 6, 6A-5
        pack_peaks = {f"{row['pack']} ({row['owner']})": row["peak"] for row in rows if row["peak"]}
        for item in new:
            own = profiles.get(item["id"]) or {}
            item["ship"], item["also"] = own.get("ship", ""), own.get("also", [])
            item["peak"], item["analysed"] = own.get("peak", ""), own.get("kills", 0)
            item["pack_peak"] = pack_peaks.get(item["guess"], "")
            item["peak_fits"] = peaks_fit(item["peak"], item["pack_peak"])
        for item in new:
            # A possible new pack is never "likely" for the pack it was guessed for: adding
            # all likely alts would put it into the owner's old pack (2026-12-04).
            item["likely"] = item["same"] >= LIKELY_KILLS and not item["new_pack"]
        new.sort(key=lambda item: (-item["same"], -item["together"], -(item["last_seen"] or 0)))
        groups = self.new_pack_groups(waiting, {item["id"] for item in new if item["new_pack"]})
        for item in new:
            item["group"] = groups.get(item["id"], "")
        auto = [
            {
                "id": key,
                "name": entry.get("name") or "",
                "owner": entry.get("owner") or "",
                "pack": entry.get("pack") or "",
                "corp": entry.get("corp") or "",
                "kills": entry.get("kills", 0),
                "at": entry.get("at"),
            }
            for key, entry in self.roster_auto().items()
        ]
        auto.sort(key=lambda item: -(item["at"] or 0))
        pack_corps: dict[tuple[str, str], int | None] = {}
        for row in rows:
            if row["pack"]:
                key = (row["owner"], row["pack"])
                pack_corps[key] = pack_corps.get(key) or row.get("corp_id")
        packs = sorted(pack_corps)
        # Added by hand, newest first: a wrong pack can be taken back (2026-12-04).
        added = [
            {
                "id": key,
                "name": entry.get("name") or "",
                "owner": entry.get("owner") or "",
                "pack": entry.get("pack") or "",
                "corp": entry.get("corp") or "",
                "at": entry.get("at"),
            }
            for key, entry in review["added"].items()
            if isinstance(entry, dict)
        ]
        added.sort(key=lambda item: -(item["at"] or 0))
        # New groups first in the list: the possible new packs are shown together.
        shown = new[:300]
        shown += [i for i in new[300:] if i["group"]][:200]
        return web.json_response(
            {
                "new": shown,
                "added": added[:100],
                "added_total": len(added),
                "owners": sorted({o for o, _ in packs}, key=str.casefold),
                "new_pack_kills": NEW_PACK_KILLS,
                "total": len(new),
                "auto": auto[:300],
                "auto_on": review.get("auto", True) is not False,
                "auto_kills": AUTO_ADD_KILLS,
                "likely_kills": LIKELY_KILLS,
                "packs": [{"owner": o, "pack": p, "corp_id": pack_corps[(o, p)]} for o, p in packs],
                "checked_at": watch.get("checked_at"),
                "error": watch.get("error"),
                "last_run": watch.get("last_run"),
                # A check the bot did not finish (it stopped meanwhile) is not "running".
                "running_since": watch.get("running_since") if self.bot_alive() else None,
                "requested_at": review.get("check_at"),
            }
        )

    def roster_waiting(self, watch: dict | None = None, review: dict | None = None) -> dict:
        """Characters waiting for a decision: the check's new ones, plus the ones taken back
        from a pack ("Undo") as they were when added (the check forgets listed ones)."""
        watch = self.roster_watch() if watch is None else watch
        review = self.roster_review() if review is None else review
        waiting = {str(k): v for k, v in (watch.get("new") or {}).items() if isinstance(v, dict)}
        for key, entry in review["returned"].items():
            if isinstance(entry, dict) and str(key) not in waiting:
                waiting[str(key)] = entry
        return waiting

    @staticmethod
    def new_pack_groups(waiting: dict, flagged: set[str]) -> dict[str, str]:
        """Possible new packs: flagged characters that attacked together (2+ killmails)
        are one group. {character id: group id (the smallest id in it)}."""
        parent = {key: key for key in flagged}

        def root(key: str) -> str:
            while parent[key] != key:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        for key in flagged:
            for mate, count in (waiting.get(key, {}).get("crew") or {}).items():
                if mate in parent and isinstance(count, int) and count >= 2:
                    a, b = root(key), root(mate)
                    if a != b:
                        parent[max(a, b, key=int)] = min(a, b, key=int)
        return {key: root(key) for key in flagged}

    def _added_entry(self, entry: dict, name: str, owner: str, pack: str, corp_names) -> dict:
        """One character put into a pack on the panel. `from` keeps what the check knew,
        so "Undo" puts it back on the waiting list as it was (2026-12-04)."""
        keep = ("name", "corp", "kills", "with", "same", "guess", "own", "crew")
        keep += ("first_seen", "last_seen", "kill", "ship")
        if "owner" in entry:  # one the bot added by itself: it has the corporation's name
            corp_id, corp, came = entry.get("corp_id"), str(entry.get("corp") or ""), {}
        else:
            corp_id, corp = entry.get("corp"), corp_names.get(str(entry.get("corp")), "")
            came = {k: entry[k] for k in keep if k in entry}
        return {
            "name": name,
            "owner": owner,
            "pack": pack,
            "corp_id": corp_id,
            "corp": corp,
            "at": int(self.clock()),
            "from": came,
        }

    async def _roster_undo(self, request: web.Request, char: str, review: dict) -> web.Response:
        """Take a character added on the site (by hand or by the bot) back out of its pack:
        it waits for a decision again, with what the check knew about it (2026-12-04)."""
        if not plain_number(char):
            return error("That character was not added on the site.", 404)
        if isinstance(review["added"].get(char), dict):
            entry = review["added"].pop(char)
            back = dict(entry.get("from") or {}) if isinstance(entry.get("from"), dict) else {}
            back.setdefault("name", entry.get("name") or "")
            back.setdefault("corp", entry.get("corp_id"))
            back.setdefault("kills", 0)
        elif isinstance(self.roster_auto().get(char), dict):
            entry = self.roster_auto()[char]
            label = f"{entry.get('pack', '')} ({entry.get('owner', '')})"
            kills = entry.get("kills") if isinstance(entry.get("kills"), int) else 0
            back = {
                "name": entry.get("name") or "",
                "corp": entry.get("corp_id"),
                "kills": kills,
                "with": {label: kills},
                "same": {label: kills},
                "guess": label,
            }
        else:
            return error("That character was not added on the site.", 404)
        name = str(entry.get("name") or char)
        moved = review.get("moved")
        if isinstance(moved, dict):
            moved.pop(name.casefold(), None)  # a drag after adding goes with it
        review["returned"][char] = {**back, "returned_at": int(self.clock())}
        if len(review["returned"]) > 2000:
            newest = sorted(
                review["returned"].items(), key=lambda kv: -(kv[1].get("returned_at") or 0)
            )
            review["returned"] = dict(newest[:2000])
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        where = f"{entry.get('pack', '')} ({entry.get('owner', '')})"
        self.audit(request, f"took {name} back out of {where} on the 7.62 list")
        return await self.roster_new(request)

    async def _roster_new_pack(
        self, request: web.Request, body: dict, review: dict, waiting: dict
    ) -> web.Response:
        """Put characters into a pack the forum does not have yet: an owner's next pack."""
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 500:
            return error("Send 1-500 characters.", 400)
        owner, pack = (str(body.get(k) or "").strip() for k in ("owner", "pack"))
        for text in (owner, pack):
            if not text or len(text) > 60 or "|" in text or not text.isprintable():
                return error(
                    "Give the owner and a name for the new pack (up to 60 characters).", 400
                )
        ids = [str(i) for i in ids if isinstance(waiting.get(str(i)), dict)]
        ids = [i for i in ids if plain_number(i) and waiting[i].get("name")]
        if not ids:
            return error("That character is not on the check list.", 404)
        corp_names = self.roster_watch().get("corp_names") or {}
        for char in ids:
            entry = waiting[char]
            review["added"][char] = self._added_entry(entry, entry["name"], owner, pack, corp_names)
        self._forget_returned(review, ids)
        review["hidden_packs"] = [k for k in review["hidden_packs"] if k != f"{owner}|{pack}"]
        self._cap_added(review)
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        self.audit(request, f"added {len(ids)} characters as new pack {pack} ({owner})")
        return await self.roster_new(request)

    async def _roster_ban_owner(
        self, request: web.Request, body: dict, review: dict
    ) -> web.Response:
        """Mark a player banned on the site: all of their packs, also ones added later."""
        owner = str(body.get("owner") or "")
        if not any(r["owner"] == owner for r in self.list_rows()):
            return error("No such owner on the list.", 400)
        rest = [k for k in review["banned_owners"] if k != owner]
        if body["action"] == "ban_owner":
            review["banned_owners"] = (rest + [owner])[-1000:]
            self.audit(request, f"marked the player {owner} banned on the 7.62 list")
        else:
            review["banned_owners"] = rest
            # "Not banned" for the player takes the marks off their single packs too.
            review["banned_packs"] = [
                k for k in review["banned_packs"] if str(k).split("|", 1)[0] != owner
            ]
            self.audit(request, f"took the banned mark off the player {owner}")
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    async def _roster_ban(self, request: web.Request, body: dict, review: dict) -> web.Response:
        """Mark a pack banned on the site, or take the mark off again (2026-12-04). Its
        pilots show as banned on the list; the forum is not edited."""
        owner, pack = str(body.get("owner") or ""), str(body.get("pack") or "")
        if not any(r["owner"] == owner and r["pack"] == pack for r in self.list_rows()):
            return error("That owner has no such pack.", 400)
        key = f"{owner}|{pack}"
        rest = [k for k in review["banned_packs"] if k != key]
        if body["action"] == "ban_pack":
            review["banned_packs"] = (rest + [key])[-1000:]
            self.audit(request, f"marked the pack {pack} ({owner}) banned on the 7.62 list")
        else:
            review["banned_packs"] = rest
            self.audit(request, f"took the banned mark off the pack {pack} ({owner})")
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    async def _roster_pack_view(
        self, request: web.Request, body: dict, review: dict
    ) -> web.Response:
        """Remove an empty pack from the site, or show the removed ones again. The forum
        is not edited; a removed pack that gets pilots again shows again (2026-12-04)."""
        owner, pack = str(body.get("owner") or ""), str(body.get("pack") or "")
        if not owner or len(owner) > 60 or len(pack) > 60:
            return error("Bad request.", 400)
        if body["action"] == "hide_pack":
            if not pack:
                return error("Bad request.", 400)
            if any(r["owner"] == owner and r["pack"] == pack for r in self.list_rows()):
                return error("Only an empty pack can be removed. Move its pilots first.", 400)
            key = f"{owner}|{pack}"
            if key not in review["hidden_packs"]:
                review["hidden_packs"] = (review["hidden_packs"] + [key])[-500:]
            self.audit(request, f"removed the empty pack {pack} ({owner}) from the 7.62 list")
        else:
            gone = [
                k
                for k in review["hidden_packs"]
                if str(k).split("|", 1)[0] == owner and (not pack or k == f"{owner}|{pack}")
            ]
            review["hidden_packs"] = [k for k in review["hidden_packs"] if k not in gone]
            self.audit(request, f"showed {len(gone)} removed packs of {owner} again")
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    def _forget_returned(self, review: dict, ids) -> None:
        for char in ids:
            review["returned"].pop(str(char), None)

    async def roster_decide(self, request: web.Request) -> web.Response:
        if self.link_folder is None or not self.link_folder.is_dir():
            return error("The bot is not on this server.", 503)
        body = await json_body(request)
        review = self.roster_review()
        admin = request[PANEL_ACCESS][0] is None
        for key in ("owner", "pack", "name"):
            if body.get(key) is not None and not isinstance(body.get(key), str):
                return error("Bad request.", 400)
        if body.get("action") == "check":
            asked = review.get("check_at")
            if (
                not admin
                and isinstance(asked, (int, float))
                and self.clock() - asked < ROSTER_CHECK_SECONDS
            ):
                # A full check reads many killmails: others ask at most every 30 min (audit 2).
                return error("A check was asked for a moment ago. Try again later.", 429)
            review["check_at"] = int(self.clock())
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            self.audit(request, "asked for a 7.62 list check")
            return await self.roster_new(request)
        if body.get("action") == "auto":
            if not admin:
                return error("Only a panel admin can switch automatic adding.", 403)
            review["auto"] = bool(body.get("on"))
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            state = "on" if review["auto"] else "off"
            self.audit(request, f"switched automatic adding to the 7.62 list {state}")
            return await self.roster_new(request)
        if body.get("action") == "move":
            # Drag on a forum post: another pack of the same owner. The forum is not edited.
            name, pack = str(body.get("name") or ""), body.get("pack")
            moved = dict(review["moved"]) if isinstance(review.get("moved"), dict) else {}
            moved.pop(name.casefold(), None)  # where the forum (or the check) has the pilot
            base = {row["name"].casefold(): row for row in self.list_rows(moves=moved)}
            row = base.get(name.casefold())
            if row is None:
                return error("That pilot is not on the list.", 404)
            if (row["owner"], pack) not in {(r["owner"], r["pack"]) for r in base.values()}:
                return error("That owner has no such pack.", 400)
            if pack != row["pack"]:
                moved[name.casefold()] = {
                    "name": row["name"],
                    "owner": row["owner"],
                    "pack": pack,
                    "at": int(self.clock()),
                }
                if len(moved) > 2000:
                    return error("Too many moved pilots.", 400)
            review["moved"] = moved
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            self.audit(request, f"moved {row['name']} to pack {pack} ({row['owner']})")
            return await self.roster_new(request)
        if body.get("action") in ("ban_owner", "unban_owner"):
            return await self._roster_ban_owner(request, body, review)
        if body.get("action") in ("ban_pack", "unban_pack"):
            return await self._roster_ban(request, body, review)
        if body.get("action") in ("hide_pack", "show_pack"):
            return await self._roster_pack_view(request, body, review)
        waiting = self.roster_waiting(review=review)
        if body.get("action") == "new_pack":
            return await self._roster_new_pack(request, body, review, waiting)
        if body.get("action") in ("ignore_many", "add_many"):
            ids = body.get("ids")
            if not isinstance(ids, list) or not ids or len(ids) > 500:
                return error("Send 1-500 characters.", 400)
            ids = [str(i) for i in ids if isinstance(waiting.get(str(i)), dict)]
            done = 0
            if body["action"] == "ignore_many":
                review["ignored"] = (
                    review["ignored"] + [i for i in ids if i not in review["ignored"]]
                )[-5000:]
                self._forget_returned(review, ids)
                done = len(ids)
            else:
                labels = {f"{row['pack']} ({row['owner']})": row for row in self.list_rows()}
                corp_names = self.roster_watch().get("corp_names") or {}
                for char in ids:
                    row = labels.get(waiting[char].get("guess"))
                    # A possible new pack is not put into the pack it was guessed for.
                    if row is None or not waiting[char].get("name") or new_pack(waiting[char]):
                        continue
                    review["added"][char] = self._added_entry(
                        waiting[char], waiting[char]["name"], row["owner"], row["pack"], corp_names
                    )
                    self._forget_returned(review, [char])
                    done += 1
                self._cap_added(review)
            panel_link.write_json(self.link_folder / REVIEW_FILE, review)
            verb = "ignored" if body["action"] == "ignore_many" else "added (suggested packs)"
            self.audit(request, f"{verb} {done} characters on the 7.62 check")
            return await self.roster_new(request)
        char = str(body.get("id") or "")
        if body.get("action") == "undo":
            return await self._roster_undo(request, char, review)
        entry = waiting.get(char) or self.roster_auto().get(char)
        if not plain_number(char) or not isinstance(entry, dict):
            return error("That character is not on the check list.", 404)
        name = entry.get("name") or char
        if body.get("action") == "ignore":
            if char not in review["ignored"]:
                review["ignored"].append(char)
            review["ignored"] = review["ignored"][-5000:]
            self._forget_returned(review, [char])
            self.audit(request, f"ignored {name} on the 7.62 check")
        elif body.get("action") == "add":
            owner, pack = body.get("owner"), body.get("pack")
            known = {(row["owner"], row["pack"]) for row in self.list_rows()}
            if (owner, pack) not in known:
                return error("Pick a pack from the list.", 400)
            corp_names = self.roster_watch().get("corp_names") or {}
            review["added"][char] = self._added_entry(entry, name, owner, pack, corp_names)
            self._forget_returned(review, [char])
            self.audit(request, f"added {name} to {pack} ({owner}) on the 7.62 list")
        else:
            return error("Unknown action.", 400)
        self._cap_added(review)
        panel_link.write_json(self.link_folder / REVIEW_FILE, review)
        return await self.roster_new(request)

    @staticmethod
    def _cap_added(review: dict) -> None:
        """Like the other lists (audit 2); also after adding many at once (audit 7, 7A-1)."""
        if len(review["added"]) > 5000:
            newest = sorted(review["added"].items(), key=lambda kv: -(kv[1].get("at") or 0))
            review["added"] = dict(newest[:5000])

    async def save_roster_source(self, request: web.Request) -> web.Response:
        channel = str((await json_body(request)).get("channel_id") or "").strip()
        if channel and not re.fullmatch(r"[1-9][0-9]{16,19}", channel):
            return error(
                "Paste the forum's channel ID (right-click the forum → Copy Channel ID).", 400
            )
        if self.link_folder is None or not self.link_folder.is_dir():
            return error("The bot is not on this server.", 503)
        panel_link.write_json(
            self.link_folder / panel_link.ROSTER_SOURCE_FILE,
            {"channel_id": channel, "requested_at": self.clock()},
        )
        self.audit(request, f"set the 7.62 forum to {channel or 'none'}")
        return web.json_response({"ok": True})

    async def save_roster(self, request: web.Request) -> web.Response:
        text = (await json_body(request)).get("text")
        if not isinstance(text, str) or len(text) > 100_000:
            return error("Paste the names as text, one per line.", 400)
        try:
            names = panel_data.parse_roster(text)
        except ValueError as exc:
            return error(str(exc), 400)
        if self.roster_path is None:
            return error("The list cannot be saved here.", 500)
        atomic_write(self.roster_path, ("\n".join(names) + "\n").encode())
        self.audit(request, f"saved the 7.62 pilot list ({len(names)} names)")
        return web.json_response({"ok": True, "count": len(names)})

    async def market(self, request: web.Request) -> web.Response:
        data = None
        if self.market_path is not None:
            data = await asyncio.to_thread(panel_data.read_market, self.market_path)
        return web.json_response({"market": data})

    # Settings (admins)

    def _read(self) -> dict:
        return read_config(self.config_path)

    def _write(self, config: dict) -> None:
        atomic_write(self.config_path, json_bytes(config))

    async def settings(self, request: web.Request) -> web.Response:
        try:
            return web.json_response(settings_view(self._read()))
        except (OSError, ValueError) as exc:
            return error(f"The configuration cannot be read: {exc}", 500)

    async def save_server(self, request: web.Request) -> web.Response:
        changes = await json_body(request)
        try:
            config = apply_server(self._read(), request.match_info["guild_id"], changes)
        except ValueError as exc:
            return error(str(exc), 400)
        self._write(config)
        self.audit(request, f"saved server {request.match_info['guild_id']}")
        return web.json_response({"ok": True, "settings": settings_view(config)})

    async def save_admin(self, request: web.Request) -> web.Response:
        body = await json_body(request)
        try:
            config = apply_admin(self._read(), body.get("admin_user_id"))
        except ValueError as exc:
            return error(str(exc), 400)
        self._write(config)
        self.audit(request, "saved alert admin ID")
        return web.json_response({"ok": True, "settings": settings_view(config)})

    async def ops_status(self, request: web.Request) -> web.Response:
        """Numbers for the admin Ops dashboard (admin only, see ADMIN_PATHS); create_app
        makes self.ops together with this route."""
        return web.json_response(await self.ops.snapshot(self.board_name(request[PANEL_USER])))

    async def ops_page(self, request: web.Request) -> web.Response:
        """The Ops dashboard page (panel_static/ops, the OpsBoard build): admins only."""
        name = self.user(request)
        if name is None or self.access(request, name)[0] is not None:
            raise web.HTTPFound("/")
        if "path" not in request.match_info:
            raise web.HTTPFound("/ops/")
        wanted = request.match_info["path"] or "index.html"
        kind = OPS_TYPES.get(Path(wanted).suffix)
        if kind is None or not OPS_FILE.fullmatch(wanted):
            raise web.HTTPNotFound()
        file = Path(__file__).with_name("panel_static") / "ops" / wanted
        if not file.is_file():
            raise web.HTTPNotFound()
        response = web.Response(body=file.read_bytes(), content_type=kind)
        if wanted.startswith("assets/"):  # Vite puts a hash in these names
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    async def favicon(self, request: web.Request) -> web.Response:
        """The red triangle of the page header, as the browser tab icon."""
        icon = Path(__file__).with_name("panel_static") / "favicon.svg"
        response = web.Response(body=icon.read_bytes(), content_type="image/svg+xml")
        response.headers["Cache-Control"] = "public, max-age=604800"
        return response

    async def index(self, request: web.Request) -> web.Response:
        if self.ops is not None:
            self.ops.count_visit()
        page = PANEL_STATIC / "index.html"
        # Scripts and styles are files of their own (no inline script, so the page's CSP can
        # forbid them, audit 2); their addresses carry the build, so a browser keeps them
        # until the next update.
        text = PAGE_LINK.sub(
            lambda m: f'{m[1]}="/{m[2]}?v={page_build()}"', page.read_text(encoding="utf-8")
        )
        # The modules import each other by their plain address: the import map gives each
        # one the build too (ADR 0004). The CSP allows this one inline script by its hash.
        text = text.replace(
            '<script type="module"',
            f'<script type="importmap">{page_import_map()[0]}</script>\n<script type="module"',
            1,
        )
        return web.Response(text=text, content_type="text/html")

    async def page_file(self, request: web.Request) -> web.Response:
        """One script or style of the page: main.js, core/*, tabs/<tab>/* (1.28.0)."""
        name = request.path.lstrip("/")
        path = PANEL_STATIC / name
        if not PAGE_FILE.fullmatch(name) or not path.is_file():
            raise web.HTTPNotFound()
        text = path.read_text(encoding="utf-8")
        if name.endswith(".js"):
            text = text.replace("__PAGE_BUILD__", page_build())
        response = web.Response(
            text=text, content_type="text/javascript" if name.endswith(".js") else "text/css"
        )
        if request.query.get("v") == page_build():
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


_PAGE_BUILD: list = []
_PAGE_IMPORT_MAP: list = []


def page_files() -> list[str]:
    """The page's own scripts and styles, as their addresses without the leading "/"."""
    return sorted(
        path.relative_to(PANEL_STATIC).as_posix()
        for folder in ("core", "tabs")
        for path in (PANEL_STATIC / folder).rglob("*")
        if path.is_file()
    ) + ["main.js"]


def page_build() -> str:
    """A short fingerprint of the page this server serves: open pages compare it and
    reload themselves after an update (2026-12-02)."""
    if not _PAGE_BUILD:
        digest = hashlib.sha256()
        for name in ("index.html", "sw.js", "i18n/ru.json", "i18n/zh.json", *page_files()):
            try:
                digest.update((PANEL_STATIC / name).read_bytes())
            except OSError:
                pass
        _PAGE_BUILD.append(digest.hexdigest()[:12])
    return _PAGE_BUILD[0]


def page_import_map() -> tuple[str, str]:
    """The page's import map, {"imports": {"/core/dom.js": "/core/dom.js?v=<build>", ...}} for
    every script, and its hash for the CSP (ADR 0004)."""
    if not _PAGE_IMPORT_MAP:
        build = page_build()
        imports = {
            f"/{name}": f"/{name}?v={build}" for name in page_files() if name.endswith(".js")
        }
        text = json.dumps({"imports": imports}, separators=(",", ":"))
        digest = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
        _PAGE_IMPORT_MAP.append((text, f"'sha256-{digest}'"))
    return _PAGE_IMPORT_MAP[0]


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


def image_size(data: bytes, kind: str) -> tuple[int, int] | None:
    """Width and height from the picture's own header; None when it cannot be read."""
    try:
        if kind == "png":
            if data[12:16] != b"IHDR":
                return None
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if kind == "jpg":
            pos = 2
            while pos + 9 < len(data):
                if data[pos] != 0xFF:
                    return None
                marker = data[pos + 1]
                if marker == 0xFF:
                    pos += 1
                    continue
                if marker in (0x01, *range(0xD0, 0xD8)):
                    pos += 2
                    continue
                length = int.from_bytes(data[pos + 2 : pos + 4], "big")
                if marker in (
                    *range(0xC0, 0xC4),
                    *range(0xC5, 0xC8),
                    *range(0xC9, 0xCC),
                    *range(0xCD, 0xD0),
                ):
                    high = int.from_bytes(data[pos + 5 : pos + 7], "big")
                    wide = int.from_bytes(data[pos + 7 : pos + 9], "big")
                    return wide, high
                if marker == 0xDA or length < 2:
                    return None
                pos += 2 + length
            return None
        if kind == "webp":
            chunk = data[12:16]
            if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
                return (
                    int.from_bytes(data[26:28], "little") & 0x3FFF,
                    int.from_bytes(data[28:30], "little") & 0x3FFF,
                )
            if chunk == b"VP8L" and data[20] == 0x2F:
                bits = int.from_bytes(data[21:25], "little")
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if chunk == b"VP8X":
                return (
                    int.from_bytes(data[24:27], "little") + 1,
                    int.from_bytes(data[27:30], "little") + 1,
                )
    except IndexError:
        return None
    return None


async def klipy_search(key: str, words: str, page: int, user: str) -> dict:
    """Klipy's answer for a search, or what is trending when there are no words."""
    params = {
        "per_page": "24",
        "page": str(page),
        "rating": "pg-13",
        # Klipy wants an id per person; a hash, so no login name leaves the server.
        "customer_id": hashlib.sha256(user.encode()).hexdigest()[:16],
    }
    if words:
        params["q"] = words
    address = f"{KLIPY_API}/{key}/gifs/{'search' if words else 'trending'}"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        async with session.get(address, params=params, allow_redirects=False) as answer:
            answer.raise_for_status()
            return await answer.json(content_type=None)


def klipy_items(payload) -> list[dict]:
    """What the picker shows of a Klipy answer: a small moving preview and the GIF to
    send. Rows without both (adverts, other shapes) are left out."""

    def pick(files, sizes, kinds) -> dict | None:
        for size in sizes:
            for kind in kinds:
                entry = files.get(size) if isinstance(files, dict) else None
                entry = entry.get(kind) if isinstance(entry, dict) else None
                if isinstance(entry, dict) and isinstance(entry.get("url"), str):
                    if KLIPY_FILE.fullmatch(entry["url"]):
                        return entry
        return None

    rows = payload.get("data") if isinstance(payload, dict) else None
    rows = rows.get("data") if isinstance(rows, dict) else None
    items = []
    for row in rows if isinstance(rows, list) else []:
        files = row.get("file") if isinstance(row, dict) else None
        small = pick(files, ("sm", "xs", "md"), ("webp", "gif"))
        full = pick(files, ("md", "sm", "hd"), ("gif",))
        if small is None or full is None:
            continue
        side = [
            v if type(v) is int and 0 < v <= 4000 else 0
            for v in (small.get("width"), small.get("height"))
        ]
        items.append(
            {
                "gif": full["url"],
                "preview": small["url"],
                "w": side[0],
                "h": side[1],
                "title": clean_chat_text(row.get("title"))[:80],
            }
        )
    return items


def image_kind(data: bytes) -> str | None:
    """The photo's type from its first bytes, never from what the browser says."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


# Metadata a photo file can carry (camera, time, GPS position, comments). The page draws
# photos again before sending, which drops it; a file sent past the page is cleaned here.
JPEG_DROP = {0xE1, *range(0xE3, 0xF0), 0xFE}  # APP1 (EXIF, XMP), APP3-APP15, comments
PNG_DROP = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"}
WEBP_DROP = {b"EXIF", b"XMP "}


def clean_gif(data: bytes) -> bytes | None:
    """The GIF with only its pictures, timing and loop count: comments, other application
    data and anything after the end mark are dropped. None when the file is broken."""
    try:
        pos = 13 + (3 * (2 << (data[10] & 7)) if data[10] & 0x80 else 0)
        out = [data[:pos]]
        while True:
            start, block = pos, data[pos]
            if block == 0x3B:  # the end
                return b"".join(out) + b";"
            if block == 0x21:  # extension: keep timing (F9) and the loop count
                keep = data[pos + 1] == 0xF9 or data[pos + 3 : pos + 14] == b"NETSCAPE2.0"
                pos += 2
            elif block == 0x2C:  # a picture
                keep = True
                pos += 11 + (3 * (2 << (data[pos + 9] & 7)) if data[pos + 9] & 0x80 else 0)
            else:
                return None
            while data[pos]:
                pos += 1 + data[pos]
            pos += 1
            if keep:
                out.append(data[start:pos])
    except IndexError:
        return None


def strip_metadata(data: bytes, kind: str) -> bytes | None:
    """The photo without EXIF/GPS and text metadata; None when the file is broken."""
    try:
        if kind == "jpg":
            return _strip_jpeg(data)
        if kind == "png":
            return _strip_png(data)
        if kind == "webp":
            return _strip_webp(data)
    except (IndexError, ValueError):
        return None
    return None


def _strip_jpeg(data: bytes) -> bytes | None:
    out, pos = [data[:2]], 2
    while True:
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker == 0xDA:  # start of scan: the picture itself follows
            # Cut after the first end-of-image marker: bytes hidden behind the picture
            # (a second file, a page) are not kept (audit 3). Inside the scan 0xFF is
            # always followed by 0x00 or a restart marker, so the first FF D9 is the end.
            length = int.from_bytes(data[pos + 2 : pos + 4], "big")
            end = data.find(b"\xff\xd9", pos + 2 + length)
            out.append(data[pos : end + 2] if end >= 0 else data[pos:])
            return b"".join(out)
        if marker in (0x01, *range(0xD0, 0xD8)):  # markers without a length
            out.append(data[pos : pos + 2])
            pos += 2
            continue
        if marker == 0xD9:
            return None  # ends before the picture
        length = int.from_bytes(data[pos + 2 : pos + 4], "big")
        if length < 2 or pos + 2 + length > len(data):
            return None
        if marker not in JPEG_DROP:
            out.append(data[pos : pos + 2 + length])
        pos += 2 + length


def _strip_png(data: bytes) -> bytes | None:
    out, pos = [data[:8]], 8
    while pos < len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if len(kind) < 4 or end > len(data):
            return None
        if kind not in PNG_DROP:
            out.append(data[pos:end])
        pos = end
        if kind == b"IEND":
            return b"".join(out)
    return None


def _strip_webp(data: bytes) -> bytes | None:
    body, pos = [], 12
    while pos < len(data):
        kind = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "little")
        end = pos + 8 + size + (size & 1)
        if len(kind) < 4 or pos + 8 + size > len(data):
            return None
        chunk = bytearray(data[pos : min(end, len(data))])
        if kind == b"VP8X" and size >= 1:
            chunk[8] &= ~0x0C  # the "has EXIF" and "has XMP" flags
        if kind not in WEBP_DROP:
            body.append(bytes(chunk))
        pos = end
    if not body:
        return None
    joined = b"".join(body)
    return b"RIFF" + (len(joined) + 4).to_bytes(4, "little") + b"WEBP" + joined


THOUSANDS = re.compile(r"[0-9]{3}")
LEAD = re.compile(r"-?[1-9][0-9]{0,2}")  # the first group of 1,608,750,000


def parse_amount(value) -> float | None:
    """A number as people type it in EVE: `1,608,750,000`, `1 608 750 000` or `1.5e9`."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("Not a number.")
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        raise ValueError("Not a number.")
    text = value.strip().replace(" ", "").replace("\u00a0", "").replace("_", "")
    text = text.removesuffix("ISK").removesuffix("isk").removesuffix("LP").removesuffix("lp")
    if not text:
        return None
    # EVE writes thousands with commas (or dots in some locales: 1.608.750.000).
    if text.count(",") > 1 or ("," in text and "." in text):
        text = text.replace(",", "")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    elif (
        "." in text
        and THOUSANDS.fullmatch(text.partition(".")[2])
        and LEAD.fullmatch(text.partition(".")[0])
    ):
        # 1.500 = 1500 like 1,500: a payout is never 1.5 ISK. Only three plain digits after
        # the dot: "1.5e9" stays 1.5e9, not 15e9 (audit 3, M10).
        text = text.replace(".", "")
    elif "," in text:
        whole, _, rest = text.partition(",")
        # 1,500 is 1500, but 0,125 is 0.125: thousands never start with 0.
        thousands = THOUSANDS.fullmatch(rest) and LEAD.fullmatch(whole)
        text = whole + rest if thousands else whole + "." + rest
    number = float(text)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError("Not a number.")
    return number


def is_loopback(address: str | None) -> bool:
    try:
        return ipaddress.ip_address(address or "").is_loopback
    except ValueError:
        return False


def allowed_address(address: str | None) -> bool:
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in network for network in ALLOWED_NETWORKS)


def create_app(panel: Panel) -> web.Application:
    @web.middleware
    async def guard(request: web.Request, handler):
        # Public mode: the HTTPS proxy on this server connects from loopback.
        if not panel.public and not allowed_address(request.remote):
            return web.Response(status=403, text="Forbidden")
        # The site's own address comes from install.sh (PANEL_ORIGIN). Only without it is
        # the Host header used, and then only after a login: before, any request could set
        # the address used for Discord pictures and the Ops checks (audit 2026-12-16).
        if panel.public and not panel.public_base:
            fixed = os.environ.get("PANEL_ORIGIN", "")
            if re.fullmatch(r"https://[A-Za-z0-9.-]{1,253}", fixed):
                panel.public_base = fixed
        path = request.path
        if path.startswith("/api/"):
            # Same-origin fetch only: a form or link on another site cannot add this header.
            if request.method != "GET" and request.headers.get("X-Wabot-Panel") != "1":
                return error("Missing panel header.", 403)
            # Logging out works with an expired session too: the cookie still goes.
            if path not in ("/api/login", "/api/register", "/api/signup", "/api/logout"):
                name = panel.user(request)
                if name is None:
                    return error("Please log in.", 401)
                request[PANEL_USER] = name
                if (
                    panel.public
                    and not panel.public_base
                    and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", request.host or "")
                ):
                    panel.public_base = "https://" + request.host  # no PANEL_ORIGIN set
                role, tabs = request[PANEL_ACCESS] = panel.access(request, name)
                if path.startswith(ADMIN_PATHS) and role is not None:
                    if request.get(PANEL_PREVIEW):
                        return error("Preview: this role cannot do this.", 403)
                    if not ("users" in tabs and moderator_path(request.method, path)):
                        return error("Only a panel admin can do this.", 403)
                if (
                    request.get(PANEL_PREVIEW)
                    and request.method != "GET"
                    and path not in ("/api/logout", "/api/push/pending")
                ):
                    return error("Preview: this role cannot do this.", 403)
                for tab, prefixes in TAB_PATHS.items():
                    if tab not in tabs and (
                        path in prefixes
                        or path.startswith(tuple(p for p in prefixes if p.endswith("/")))
                    ):
                        return error("Your role cannot see this.", 403)
        try:
            response = await handler(request)
        except web.HTTPException:
            raise  # 404, 405, 413…: their headers come from secure_headers below
        except Exception:
            # Never a stack trace for the visitor; the log has it (audit 2, package 6).
            LOG.exception("panel request %s %s failed", request.method, path)
            if panel.ops is not None:
                panel.ops.count_error()
            return error("Server error. Try again in a moment.", 500)
        if PANEL_USER in request and path != "/api/logout":
            panel.renew(request, response)
        return response

    async def secure_headers(request: web.Request, response: web.StreamResponse) -> None:
        """On every answer, errors from the framework too (audit 2, package 6)."""
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Server"] = "Wabot"  # no framework or Python version
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if response.get(AVATAR_RESPONSE):
            response.headers["Content-Security-Policy"] = AVATAR_CSP
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                # *.klipy.com: the small previews in the GIF picker (1.26.0).
                "img-src 'self' blob: https://images.evetech.net https://*.klipy.com; "
                # The hash: the page's import map, its only inline script (ADR 0004).
                f"script-src 'self' {page_import_map()[1]}; object-src 'none'; base-uri 'none'; "
                "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'; "
                # Skill plans tab: the EVE Remap Planner page inside a frame.
                "frame-src https://easyk0.github.io"
            )
        if panel.public:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"

    app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
    app.on_response_prepare.append(secure_headers)

    async def close_market(app):
        if panel.market_watch is not None:
            await panel.market_watch.close()

    app.on_cleanup.append(close_market)

    async def item_catalog(app):
        stop = asyncio.Event()

        async def run():
            wait = 120  # not right at start: the panel is busy then
            while True:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), wait)
                if stop.is_set():
                    return
                try:
                    if await asyncio.to_thread(panel.market_watch.refresh_catalog):
                        LOG.info("Item catalog updated from CCP")
                except Exception as exc:  # tomorrow tries again
                    LOG.warning("Item catalog update failed: %s", type(exc).__name__)
                wait = 86400

        task = asyncio.create_task(run())
        yield
        stop.set()
        await task

    if panel.market_watch is not None:
        app.cleanup_ctx.append(item_catalog)

    async def discord_chat(app):
        stop = asyncio.Event()

        async def run():
            while not stop.is_set():
                try:
                    panel.take_discord()
                except Exception as exc:  # the next round tries again
                    LOG.warning("Discord chat failed: %s", type(exc).__name__)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), 2)

        task = asyncio.create_task(run())
        yield
        stop.set()
        await task

    app.cleanup_ctx.append(discord_chat)
    panel.ops = Ops(panel)
    app.cleanup_ctx.append(panel.ops.run)
    app.add_routes(
        [
            web.get("/", panel.index),
            web.get("/ops", panel.ops_page),
            web.get("/ops/{path:.*}", panel.ops_page),
            web.get("/api/ops", panel.ops_status),
            web.get("/favicon.svg", panel.favicon),
            web.get("/favicon.ico", panel.favicon),
            web.get("/sw.js", panel.service_worker),
            web.get("/main.js", panel.page_file),
            web.get("/core/{name}", panel.page_file),
            web.get("/tabs/{tab}/{name}", panel.page_file),
            web.get("/manifest.webmanifest", panel.manifest),
            web.get("/api/push", panel.push_info),
            web.post("/api/push", panel.push_subscribe),
            web.post("/api/push/remove", panel.push_unsubscribe),
            web.post("/api/push/test", panel.push_test),
            web.post("/api/push/pending", panel.push_pending),
            web.get("/avatars/{number}.png", panel.auto_avatar),
            web.get("/pub/avatars/{name}", panel.public_avatar),
            web.get("/api/avatars/{kind}/{name}", panel.avatar_get),
            web.post("/api/me/avatar", panel.upload_avatar),
            web.put("/api/me/avatar", panel.choose_avatar),
            web.delete("/api/users/{username}/avatar", panel.reset_user_avatar),
            web.post("/api/login", panel.login),
            web.post("/api/register", panel.register),
            web.get("/api/signup", panel.signup_info),
            web.post("/api/users/{username}/approve", panel.approve_user),
            web.put("/api/users/{username}/role", panel.set_role),
            web.put("/api/users/{username}/name", panel.rename_user),
            web.get("/api/roles", panel.get_roles),
            web.put("/api/roles", panel.save_roles),
            web.put("/api/users-signup", panel.save_signup),
            web.get("/api/users-blocks", panel.blocks_view),
            web.delete("/api/users-blocks/{key}", panel.unblock),
            web.post("/api/users-invites", panel.create_invite),
            web.delete("/api/users-invites/{invite}", panel.delete_invite),
            web.post("/api/logout", panel.logout),
            web.get("/api/status", panel.status),
            web.post("/api/control", panel.control),
            web.get("/api/logs", panel.logs),
            web.get("/api/settings", panel.settings),
            web.put("/api/servers/{guild_id}", panel.save_server),
            web.put("/api/admin", panel.save_admin),
            web.get("/api/me", panel.me),
            web.put("/api/me/password", panel.change_own_password),
            web.put("/api/me/board-name", panel.save_board_name),
            web.get("/api/users", panel.users),
            web.post("/api/users", panel.save_user),
            web.delete("/api/users/{username}", panel.delete_user),
            web.get("/api/audit", panel.audit_log),
            web.get("/api/guilds", panel.guilds),
            web.get("/api/overview", panel.overview),
            web.get("/api/ranking", panel.ranking),
            web.get("/api/history", panel.history),
            web.get("/api/kills", panel.kills),
            web.get("/api/roster", panel.roster),
            web.get("/api/list762", panel.list762),
            web.get("/api/roster-new", panel.roster_new),
            web.post("/api/roster-new", panel.roster_decide),
            web.put("/api/admin-roster", panel.save_roster),
            web.put("/api/admin-roster-forum", panel.save_roster_source),
            web.get("/api/market", panel.market),
            web.get("/api/intel", panel.intel),
            web.get("/api/isk", panel.get_isk),
            web.put("/api/isk", panel.save_isk),
            web.get("/api/items", panel.items),
            web.get("/api/watchlist", panel.watchlist),
            web.put("/api/watchlist", panel.save_watchlist),
            web.get("/api/watch/{type_id}", panel.watch_item),
            web.get("/api/discord", panel.discord_status),
            web.post("/api/discord/code", panel.discord_code),
            web.post("/api/discord/unlink", panel.discord_unlink),
            web.post("/api/site", panel.site_action),
            web.get("/api/site/{request_id}", panel.site_result),
            web.get("/api/map-chat", panel.chat_get),
            web.post("/api/map-chat", panel.chat_post),
            web.delete("/api/map-chat/{message_id}", panel.chat_delete),
            web.put("/api/map-chat/{message_id}", panel.chat_edit),
            web.post("/api/map-chat/{message_id}/react", panel.chat_react),
            web.post("/api/map-chat/{message_id}/answer", panel.chat_answer),
            web.post("/api/map-chat/image", panel.chat_image_post),
            web.get("/api/map-chat/gifs", panel.gifs),
            web.post("/api/map-chat/gif", panel.chat_gif_post),
            web.get("/api/map-chat/gif-favourites", panel.gif_favourites),
            web.put("/api/map-chat/gif-favourites", panel.gif_favourite_put),
            web.post("/api/map-chat/clear", panel.map_chat_clear),
            web.get("/api/map-chat/image/{name}", panel.chat_image_get),
            web.get("/i18n/{lang}.json", panel.i18n),
            web.put("/api/me/lang", panel.save_own_lang),
            web.put("/api/users/{username}/lang", panel.set_user_lang),
            web.get("/api/chat", panel.chat_get),
            web.post("/api/chat", panel.chat_post),
            web.get("/api/admin-gifs", panel.gif_key_get),
            web.put("/api/admin-gifs", panel.gif_key_put),
            web.delete("/api/chat/{message_id}", panel.chat_delete),
            web.put("/api/chat/{message_id}", panel.chat_edit),
            web.post("/api/chat/{message_id}/react", panel.chat_react),
            web.put("/api/chat-mute/{username}", panel.chat_mute),
            web.post("/api/chat/image", panel.chat_image_post),
            web.get("/api/chat/gifs", panel.gifs),
            web.post("/api/chat/gif", panel.chat_gif_post),
            web.get("/api/chat/gif-favourites", panel.gif_favourites),
            web.put("/api/chat/gif-favourites", panel.gif_favourite_put),
            web.get("/api/chat/image/{name}", panel.chat_image_get),
            web.get("/api/map", panel.map_get),
            web.post("/api/map/notes", panel.map_note_post),
            web.delete("/api/map/notes/{note_id}", panel.map_note_delete),
        ]
    )
    return app


def market_watch_from(config_path: Path, store: Path):
    from wabot.market_config import MarketSettings
    from wabot.panel_market import MarketWatch

    try:
        market = read_config(config_path).get("market")
        settings = MarketSettings.from_config(market, environ={})
    except (OSError, ValueError):
        settings = MarketSettings.from_config(None, environ={})
    return MarketWatch(settings=settings, store_path=store)


def panel_from_env() -> Panel:
    database = Path(os.environ.get("DATABASE_PATH", "data/bot.sqlite3")).expanduser()
    config_path = Path(os.environ.get("CONFIG_PATH", "config.json")).expanduser()
    return Panel(
        config_path=config_path,
        log_path=database.parent / "logs" / "wabot.log",
        auth_path=Path(os.environ.get("PANEL_AUTH_PATH", "panel-auth.json")).expanduser(),
        store_path=database.parent / "panel" / STORE_NAME,
        control_path=Path(
            os.environ.get("PANEL_CONTROL_PATH", str(database.parent / "panel" / "request"))
        ).expanduser(),
        audit_path=database.parent / "panel" / "audit.log",
        database_path=database,
        market_path=database.parent / "panel" / "market.json",
        options_path=Path(
            os.environ.get("PANEL_OPTIONS_PATH", str(database.parent / "panel" / "options.json"))
        ).expanduser(),
        market_watch=market_watch_from(config_path, database.parent / "panel" / "watchlists.json"),
        names=NameCache(database.parent / "panel" / "names.json"),
        sessions_path=database.parent / "panel" / "sessions.json",
        link_folder=database.parent / "panel",
        roster_path=database.parent / "panel" / "roster.txt",
        chat_path=database.parent / "panel" / "chat.json",
        map_chat_path=database.parent / "panel" / "map-chat.json",
        map_path=database.parent / "panel" / "map-notes.json",
        service=os.environ.get("PANEL_SERVICE", "wabot"),
        public=os.environ.get("PANEL_PUBLIC", "") == "1",
    )


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Wabot web panel")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the panel")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8787)
    user = commands.add_parser("user", help="Add a panel account or set its password")
    user.add_argument("name")
    user.add_argument("--admin", action="store_true", help="Make the account a panel admin")
    commands.add_parser("users", help="List panel accounts")
    args = parser.parse_args(argv)
    panel = panel_from_env()
    if args.command == "users":
        users = load_users(panel.store)
        for name, entry in sorted(users.items()):
            print(f"{name}{'  (admin)' if entry.get('admin') else ''}")
        return
    if args.command == "user":
        first = getpass.getpass(f"New panel password for {args.name}: ")
        if first != getpass.getpass("Repeat the password: "):
            sys.exit("The passwords are different. Nothing was changed.")
        try:
            set_user(panel.store, args.name, first, admin=True if args.admin else None)
        except ValueError as exc:
            sys.exit(str(exc))
        print(f"Panel account {args.name} saved.")
        return
    web.run_app(create_app(panel), host=args.host, port=args.port, access_log=None)


if __name__ == "__main__":
    main()
