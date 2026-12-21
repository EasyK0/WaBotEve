"""Site board buttons on the page and the Discord link behind them."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3

from aiohttp import web
from filelock import Timeout

from wabot import panel_data, panel_link
from wabot.desktop_support import read_config
from wabot.panel_core import (
    BOARD_NAME,
    DEFAULT_ROLE,
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    PROFILE_CHANGES_PER_HOUR,
    ROLE_TABS,
    error,
    json_body,
    load_users,
    save_users,
    shown_name,
    squash_name,
    valid_username,
)

MAX_LINK_CODES = 50
ACTIONS_PER_MINUTE = 12
LINK_CODES_PER_MINUTE = 5  # Discord link codes one account may make (audit 3)


class SiteRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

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
        # Accounts and roles are in the panel database: nothing to do until it changed
        # (every Live overview asks; load test 2026-12-18).
        generation = self.store.generation()
        if generation == self._bug_rights_generation:
            return
        allowed = self.bug_rights()
        if allowed != self._bug_rights_saved:
            path = self.link_folder / panel_link.BUG_RIGHTS_FILE
            if panel_link.read_json(path).get("users") != allowed:
                panel_link.write_json(path, {"users": allowed})
            self._bug_rights_saved = allowed
        self._bug_rights_generation = generation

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
            entry = self.store.account(user)
        except sqlite3.Error:
            entry = None
        return shown_name({user: entry} if entry else {}, user)

    def web_id(self, user: str) -> str:
        """The board ID of a Trusted+ account is "web:<this>": its first login, kept
        when an admin renames the account so its stats stay together."""
        try:
            kept = (self.store.account(user) or {}).get("web_id")
        except sqlite3.Error:
            kept = None
        return kept if valid_username(kept) else user

    async def discord_status(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        link = self.discord_link(name)
        return web.json_response(
            {
                "available": self.site_actions_ready(),
                "bot": self.bot_alive(),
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
        if not self.bot_alive():  # the bot reads the code: without it /link never works
            return error("The bot is not running right now. Try again when it is back.", 503)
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
                # The bot may still be finishing a request it took just in time: the
                # outcome is unknown, so this must not say that nothing happened.
                del self.pending_actions[request_id]
                message = "The bot has not answered yet. Check Discord in a moment."
                return web.json_response({"done": True, "ok": False, "message": message})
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
