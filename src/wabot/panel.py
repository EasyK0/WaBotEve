"""Web panel for a bot running on a Linux server.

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
import getpass
import hashlib
import ipaddress
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import web

from wabot import panel_data
from wabot.desktop_support import read_config
from wabot.panel_core import (
    ADMIN_ONLY_RIGHTS,
    AVATAR_RESPONSE,
    BASE_TABS,
    BUILT_IN_ROLES,
    PANEL,
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    REMEMBER_SECONDS,
    ROLE_CHOICES,
    SESSION_COOKIE,
    error,
    import_users,
    load_users,
    log,
    printable,
    set_user,
)
from wabot.panel_esi import Esi
from wabot.panel_names import NameCache
from wabot.panel_old_roles import convert as convert_roles
from wabot.panel_ops import Ops
from wabot.panel_routes_apps import AppsRoutes
from wabot.panel_routes_auth import AuthRoutes
from wabot.panel_routes_bot import BotRoutes, systemctl_show
from wabot.panel_routes_chat import ChatRoutes, discord_chat
from wabot.panel_routes_esi import EsiRoutes
from wabot.panel_routes_loot import LootRoutes
from wabot.panel_routes_map import MapRoutes
from wabot.panel_routes_market import (
    MarketRoutes,
    close_market,
    item_catalog,
    market_prices,
    price_alerts,
)
from wabot.panel_routes_media import MediaRoutes
from wabot.panel_routes_page import PageRoutes, not_found_page, page_import_map
from wabot.panel_routes_push import PushRoutes
from wabot.panel_routes_roster import RosterRoutes
from wabot.panel_routes_site import SiteRoutes
from wabot.panel_routes_stats import StatsRoutes
from wabot.panel_routes_translate import TranslateRoutes
from wabot.panel_routes_users import UsersRoutes
from wabot.panel_store import STORE_NAME, NewerDatabase, PanelStore

# A remembered login (REMEMBER_SECONDS) is renewed once less than this is left.
RENEW_BELOW_SECONDS = 15 * 24 * 60 * 60
# An avatar file is only ever shown as a picture: no scripts, no page, no frame.
AVATAR_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
AUDIT_MAX_BYTES = 2 * 1024 * 1024
# Old audit files kept: audit.log.1 … audit.log.5, so one busy account does not push an
# admin's entries out of the files within an evening.
AUDIT_FILES = 5
PICTURE_PATHS = ("/api/chat/image", "/api/map-chat/image", "/api/me/avatar")
# Tailscale addresses and the server itself; every other address is refused.
ALLOWED_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("100.64.0.0/10", "fd7a:115c:a1e0::/48", "127.0.0.0/8", "::1/128")
)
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
    ("PUT", re.compile(r"/api/users-roles")),
    ("POST", re.compile(r"/api/users/[^/]+/approve")),
    ("PUT", re.compile(r"/api/users/[^/]+/(?:name|lang)")),
    ("DELETE", re.compile(r"/api/users/[^/]+")),
    ("DELETE", re.compile(r"/api/users/[^/]+/avatar")),
)


def moderator_path(method: str, path: str) -> bool:
    return any(method == m and pattern.fullmatch(path) for m, pattern in MODERATOR_PATHS)


# The API behind each tab; an account without the tab gets 403 there.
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
        # A pilot's own loot from the sites.
        "/api/loot",
        "/api/loot/",
    ),
    # The Pochven map and the notes people pin on its systems. The map chat needs the map too, not
    # only the map notes right.
    "map": ("/api/map", "/api/map/", "/api/map-chat", "/api/map-chat/", "/api/players"),
    # The chat on the map with its intel pings goes with the map notes.
    "mapnotes": ("/api/map-chat", "/api/map-chat/"),
    "ranking": ("/api/ranking",),
    "history": ("/api/history",),
    "kills": ("/api/kills", "/api/roster"),
    "list762": ("/api/list762",),
    "roster": ("/api/roster-new",),
    "intel": ("/api/intel",),
    "market": (
        "/api/market",
        "/api/items",
        "/api/watchlist",
        "/api/watch/",
        "/api/alerts",
        "/api/alerts/",
    ),
}
# An admin previews a role with this header; the request then gets exactly that role's rights.
VIEW_AS_HEADER = "X-Wabot-View-As"
NO_ROLES = "-"  # in that header: as somebody without a role


# The state of the panel and what every feature uses (sessions, access, audit, budgets).
# Each feature's handlers come from its panel_routes_* module (docs/adr/0005).
@dataclass
class Panel(
    AuthRoutes,
    UsersRoutes,
    BotRoutes,
    StatsRoutes,
    SiteRoutes,
    ChatRoutes,
    MediaRoutes,
    TranslateRoutes,
    AppsRoutes,
    PushRoutes,
    MapRoutes,
    EsiRoutes,
    MarketRoutes,
    LootRoutes,
    RosterRoutes,
    PageRoutes,
):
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
    loot_prices: object = None  # Jita prices for the loot on Live, made at the first count
    _loot_names: tuple | None = field(default=None, repr=False)
    _loot_counted: dict = field(default_factory=dict, repr=False)  # account -> (paste, count)
    names: object = None
    service: str = "wabot"
    public: bool = False
    # "https://<domain>" of the public panel, from PANEL_ORIGIN or else from a logged-in
    # request (guard): Discord loads the pictures of web pilots from here.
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
    _bug_rights_generation: int | None = field(default=None, repr=False)
    map_chat_path: Path | None = None
    _chats: dict = field(default_factory=dict)
    _chat_saved: dict = field(default_factory=dict)  # room -> {id: JSON text in the database}
    _store: PanelStore | None = field(default=None, repr=False)
    chat_seen: dict = field(default_factory=dict)  # "page" -> {login: (seen at, shown name)}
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
    # Logging in (panel_routes_auth).
    _swept_at: float = field(default=-1e9, repr=False)  # the last clean-up of the counters
    _blocks: dict | None = field(default=None, repr=False)  # None: not read from the database yet
    # (kind, who) -> (last alert, alerts held back since)
    _alerted: dict = field(default_factory=dict, repr=False)
    _password_checks: asyncio.Semaphore | None = field(default=None, repr=False)
    _password_waiting: int = field(default=0, repr=False)
    # The bot service (panel_routes_bot).
    _status_cache: tuple | None = field(default=None, repr=False)  # (time, systemctl values)
    _status_task: asyncio.Future | None = field(default=None, repr=False)
    _status_refresh: asyncio.Future | None = field(default=None, repr=False)
    _control_at: float = field(default=-1e9, repr=False)  # the last start, stop or restart
    # Answers shared for some seconds (panel_routes_chat, panel_routes_stats).
    _online_cache: tuple | None = field(default=None, repr=False)  # (time, who, avatars)
    _shared_cache: dict = field(default_factory=dict, repr=False)  # (guild, ...) -> (time, answer)
    _shared_running: dict = field(default_factory=dict, repr=False)  # (guild, ...) -> its read
    _intel_cache: dict = field(default_factory=dict, repr=False)  # key -> (time, answer)

    # The key for the EVE logins, a file outside the backup (install.sh makes it).
    esi_key_path: Path | None = None
    esi: Esi = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.esi = Esi(self)

    # The panel's own database (ADR 0002): data/panel/panel.sqlite3 on a server. The accounts file
    # older versions kept is read in when it is first opened.

    @property
    def store(self) -> PanelStore:
        if self._store is None:
            self._store = PanelStore(self.store_path or self.auth_path.parent / STORE_NAME)
            import_users(self._store, self.auth_path)
            # Not before an accounts file that has to be repaired first is read in.
            if load_users(self._store) or not self.auth_path.is_file():
                convert_roles(self._store, self.options_path, self.clock())
        return self._store

    # Sessions and login. Only a hash of each token is kept, in memory and in the
    # database, so logins survive a panel restart or update.

    def _sessions(self) -> dict:
        if not self._sessions_loaded:
            # A database error fails the request and nothing is kept: an empty list saved
            # by the next login would log everyone out.
            now = self.clock()
            stored = self.store.sessions()
            data = self.store.old_file(self.sessions_path)  # sessions.json before 2.0.0
            self.sessions.update((key, value) for key, value in stored.items() if value[1] > now)
            self._sessions_loaded = True
            if isinstance(data, dict):
                for key, value in data.items():
                    try:
                        name, expires, remember = value
                        if isinstance(name, str) and float(expires) > now:
                            self.sessions.setdefault(key, (name, float(expires), bool(remember)))
                    except (ValueError, TypeError):
                        pass
            if data is not None:
                self._save_sessions(imported=self.sessions_path)
        return self.sessions

    def _save_sessions(self, imported: Path | None = None) -> None:
        now = self.clock()
        for key, (_, expires, _) in list(self.sessions.items()):
            if expires < now:
                del self.sessions[key]
        try:
            self.store.save_sessions(self.sessions, now, imported)
        except sqlite3.Error as exc:
            log.warning("Logins not saved: %s", exc)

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
            entry = self.store.account(name)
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
            # sent must not overwrite it.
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
                # .4 -> .5, …, the file itself -> .1.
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
        except OSError as exc:
            log.warning("audit log not written (%s)", type(exc).__name__)

    # Roles: what an account may open

    def roles(self) -> dict:
        """{id: role}: the built-in ones in their order, then the admin's own by name."""
        saved = self.options().get("roles")
        own = {
            key: {"name": str(role.get("name")), "text": str(role.get("text") or ""), "tabs": tabs}
            for key, role in (saved.items() if isinstance(saved, dict) else ())
            if key not in BUILT_IN_ROLES
            and isinstance(role, dict)
            and isinstance(tabs := role.get("tabs"), list)
        }
        own = sorted(own.items(), key=lambda item: (item[1]["name"].casefold(), item[0]))
        return {
            key: {
                **role,
                "tabs": [tab for tab in ROLE_CHOICES if tab in role["tabs"]],
                "built_in": key in BUILT_IN_ROLES,
                "admin_only": any(right in role["tabs"] for right in ADMIN_ONLY_RIGHTS),
            }
            for key, role in (*BUILT_IN_ROLES.items(), *own)
        }

    @staticmethod
    def rights(entry: dict, roles: dict) -> tuple:
        """What an account may open: BASE_TABS and what each of its roles adds; everything for
        an admin. A role that is gone adds nothing."""
        if entry.get("admin"):
            return ROLE_CHOICES
        held = [roles[key]["tabs"] for key in entry.get("roles") or () if key in roles]
        found = set(BASE_TABS).union(*held)
        return tuple(tab for tab in ROLE_CHOICES if tab in found)

    def access(self, request: web.Request, name: str) -> tuple[tuple | None, tuple]:
        """(role ids, tabs) for this request; None instead of the ids = full admin access."""
        try:
            entry = self.store.account(name) or {}
        except sqlite3.Error:
            return (), ()
        roles = self.roles()
        if entry.get("admin"):
            preview = request.headers.get(VIEW_AS_HEADER, "")
            if preview != NO_ROLES and preview not in roles:
                return None, ROLE_CHOICES
            request[PANEL_PREVIEW] = preview
            entry = {"roles": {} if preview == NO_ROLES else {preview: 0}}
        held = tuple(key for key in roles if key in (entry.get("roles") or ()))
        return held, self.rights(entry, roles)

    # Shared by the feature modules: the bot's database, rate budgets, panel settings.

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

    def _spend(self, what: str, name: str, limit: int, seconds: float, count: int = 1) -> bool:
        """`count` more `what` by `name`, when that makes at most `limit` in `seconds`."""
        now = self.clock()
        recent = [t for t in self.budgets.get((what, name), []) if now - t < seconds]
        if len(recent) + count > limit:
            self.budgets[(what, name)] = recent
            return False
        self.budgets[(what, name)] = [*recent, *[now] * count]
        if len(self.budgets) > 5000:  # forget people who stopped long ago
            self.budgets = {k: v for k, v in self.budgets.items() if now - v[-1] < 3600}
        return True

    def options(self) -> dict:
        """Panel-only settings the bot does not use, such as the admin's own roles. They are
        in the panel database; `options_path` is the file they were in before 2.0.0. A
        database error is raised, never {}: the caller may change one setting and save."""
        if self.options_path is None:
            return {}
        data = self.store.document("options", self.options_path)
        return data if isinstance(data, dict) else {}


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


@web.middleware
async def unreadable(request: web.Request, handler):
    """The panel database failed in the login check, before `guard` handles errors."""
    try:
        return await handler(request)
    except sqlite3.Error:
        log.exception("panel request %s %s failed", request.method, request.path)
        return error("Server error. Try again in a moment.", 503)


@web.middleware
async def guard(request: web.Request, handler):
    panel = request.app[PANEL]
    # Public mode: the HTTPS proxy on this server connects from loopback.
    if not panel.public and not allowed_address(request.remote):
        return web.Response(status=403, text="Forbidden")
    # The site's own address comes from install.sh (PANEL_ORIGIN). Only without it is the
    # Host header used, and then only after a login, so a stranger's request cannot set the
    # address used for Discord pictures and the Ops checks.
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
            # The text of a request is waited for first: one held back half sent would still
            # run with rights that were taken meanwhile. Pictures check them again themselves.
            if panel.user(request) is not None and path not in PICTURE_PATHS:
                try:
                    await request.read()
                except web.HTTPRequestEntityTooLarge:
                    return error("Too much text at once (at most 64 KB). Make it shorter.", 413)
                except web.RequestPayloadError:
                    return error("Bad request.", 400)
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
            held, tabs = request[PANEL_ACCESS] = panel.access(request, name)
            if path.startswith(ADMIN_PATHS) and held is not None:
                moderator = "users" in tabs and moderator_path(request.method, path)
                # A preview of a moderator role reads the accounts as that role would.
                if request.get(PANEL_PREVIEW) and not (moderator and request.method == "GET"):
                    return error("Preview: this role cannot do this.", 403)
                if not moderator:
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
                    return error("Your roles do not open this.", 403)
    try:
        response = await handler(request)
    except web.HTTPNotFound:
        # A person who opened a wrong address gets a page; scripts, pictures and the API
        # keep the plain answer.
        if (
            request.method == "GET"
            and not path.startswith("/api/")
            and "text/html" in request.headers.get("Accept", "")
        ):
            return not_found_page(request)
        raise
    except web.HTTPRequestEntityTooLarge:
        # Said in words: a bare "Error 413" on the page helps nobody.
        return error("Too much text at once (at most 64 KB). Make it shorter.", 413)
    except web.HTTPException:
        raise  # 404, 405…: their headers come from secure_headers below
    except Exception:
        # Never a stack trace for the visitor; the log has it.
        log.exception("panel request %s %s failed", request.method, path)
        if panel.ops is not None:
            panel.ops.count_error()
        return error("Server error. Try again in a moment.", 500)
    if PANEL_USER in request and path != "/api/logout":
        panel.renew(request, response)
    return response


async def secure_headers(request: web.Request, response: web.StreamResponse) -> None:
    """On every answer, errors from the framework too."""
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
            # *.klipy.com: the GIFs in the chats and the previews in the GIF picker.
            "img-src 'self' blob: https://images.evetech.net https://*.klipy.com; "
            # The hash: the page's import map, its only inline script (ADR 0004).
            f"script-src 'self' {page_import_map()[1]}; object-src 'none'; base-uri 'none'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'"
        )
    if request.app[PANEL].public:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"


def create_app(panel: Panel) -> web.Application:
    app = web.Application(middlewares=[unreadable, guard], client_max_size=64 * 1024)
    app[PANEL] = panel
    app.on_response_prepare.append(secure_headers)
    app.on_cleanup.append(close_market)
    if panel.market_watch is not None:
        app.cleanup_ctx.append(item_catalog)
        app.cleanup_ctx.append(market_prices)
        app.cleanup_ctx.append(price_alerts)
    app.cleanup_ctx.append(discord_chat)
    app.cleanup_ctx.append(panel.esi.run)
    panel.ops = Ops(panel)
    app.cleanup_ctx.append(panel.ops.run)
    app.add_routes(
        [
            web.get("/", panel.index),
            web.get("/ops", panel.ops_page),
            web.get("/ops/{path:.*}", panel.ops_page),
            web.get("/api/ops", panel.ops_status),
            web.get("/apps", panel.apps_page),
            web.get("/apps/img/{name}", panel.apps_picture),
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
            web.put("/api/users/{username}/name", panel.rename_user),
            web.post("/api/users/{username}/password", panel.reset_password),
            web.get("/api/roles", panel.get_roles),
            web.post("/api/roles", panel.save_role),
            web.put("/api/roles/{role}", panel.save_role),
            web.delete("/api/roles/{role}", panel.delete_role),
            web.put("/api/users-roles", panel.give_role),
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
            web.put("/api/me/status", panel.save_status),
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
            web.get("/api/items", panel.items),
            web.get("/api/watchlist", panel.watchlist),
            web.put("/api/watchlist", panel.save_watchlist),
            web.get("/api/watch/{type_id}", panel.watch_item),
            web.get("/api/watch/{type_id}/detail", panel.watch_detail),
            web.get("/api/watch/{type_id}/hubs", panel.watch_hubs),
            web.get("/api/alerts", panel.alerts),
            web.post("/api/alerts", panel.alert_add),
            web.put("/api/alerts/{alert_id}", panel.alert_rearm),
            web.delete("/api/alerts/{alert_id}", panel.alert_remove),
            web.get("/api/loot", panel.loot_view),
            web.post("/api/loot", panel.loot_save),
            web.post("/api/loot/count", panel.loot_count),
            web.delete("/api/loot/{run_id}", panel.loot_remove),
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
            web.post("/api/map-chat/{message_id}/translate", panel.chat_translate),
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
            web.get("/api/apps", panel.apps_tab),
            web.get("/api/admin-apps", panel.apps_settings),
            web.put("/api/admin-apps", panel.apps_settings_put),
            web.get("/api/admin-translate", panel.translate_settings),
            web.put("/api/admin-translate", panel.translate_settings_put),
            web.post("/api/admin-translate/test", panel.translate_test),
            web.delete("/api/chat/{message_id}", panel.chat_delete),
            web.put("/api/chat/{message_id}", panel.chat_edit),
            web.post("/api/chat/{message_id}/react", panel.chat_react),
            web.post("/api/chat/{message_id}/translate", panel.chat_translate),
            web.put("/api/chat-mute/{username}", panel.chat_mute),
            web.post("/api/chat/image", panel.chat_image_post),
            web.get("/api/chat/gifs", panel.gifs),
            web.post("/api/chat/gif", panel.chat_gif_post),
            web.get("/api/chat/gif-favourites", panel.gif_favourites),
            web.put("/api/chat/gif-favourites", panel.gif_favourite_put),
            web.get("/api/chat/image/{name}", panel.chat_image_get),
            web.get("/api/players", panel.players),
            web.get("/api/activity", panel.activity),
            web.get("/api/esi", panel.esi_get),
            web.post("/api/esi/login", panel.esi_login),
            web.post("/api/esi/finish", panel.esi_finish),
            web.delete("/api/esi/{character}", panel.esi_disconnect),
            web.get("/esi/callback", panel.esi_callback),
            web.get("/api/admin-esi", panel.esi_settings),
            web.put("/api/admin-esi", panel.esi_settings_put),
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
        esi_key_path=Path(
            os.environ.get("PANEL_ESI_KEY_PATH", str(config_path.parent / "esi.key"))
        ).expanduser(),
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
    folder = panel.store_path.parent
    if getattr(os, "geteuid", lambda: -1)() == 0 and folder.is_dir() and folder.stat().st_uid != 0:
        # The database (and its -wal and -shm files) root would make there are root's own,
        # and the panel service could no longer open them.
        sys.exit(f"Do not run this as root: {folder} belongs to another user. Use wabot-cli.")
    try:
        store = panel.store  # opens the database, and updates it when needed
    except NewerDatabase as exc:
        sys.exit(str(exc))
    except (sqlite3.Error, OSError) as exc:
        sys.exit(f"The panel database {panel.store_path} cannot be opened: {exc}")
    if args.command == "users":
        users = load_users(store)
        for name, entry in sorted(users.items()):
            print(f"{name}{'  (admin)' if entry.get('admin') else ''}")
        return
    if args.command == "user":
        first = getpass.getpass(f"New panel password for {args.name}: ")
        if first != getpass.getpass("Repeat the password: "):
            sys.exit("The passwords are different. Nothing was changed.")
        try:
            set_user(store, args.name, first, admin=True if args.admin else None)
        except ValueError as exc:
            sys.exit(str(exc))
        print(f"Panel account {args.name} saved.")
        return
    web.run_app(create_app(panel), host=args.host, port=args.port, access_log=None)


if __name__ == "__main__":
    main()
