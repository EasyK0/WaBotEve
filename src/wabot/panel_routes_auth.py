"""Logging in and out, wrong-password waits and blocks, sign-up and the own password."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import math
import re
import secrets
import sqlite3
from pathlib import Path

from aiohttp import web

from wabot import __version__, panel_link
from wabot.desktop_support import atomic_write
from wabot.panel_core import (
    DEFAULT_LANG,
    LANGUAGES,
    LOG,
    MIN_PASSWORD_LENGTH,
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    REMEMBER_SECONDS,
    SESSION_COOKIE,
    SIGNUP_MODES,
    account_key,
    check_password,
    choice,
    dummy_hash,
    error,
    json_body,
    load_users,
    meant_accounts,
    name_in_use,
    needs_rehash,
    password_problem,
    save_users,
    set_user_async,
    valid_username,
)

SESSION_SECONDS = 12 * 60 * 60
# Each account keeps at most this many logins (its oldest go first), so nobody can push
# other people out by logging in again and again (audit 2026-12-01).
MAX_USER_SESSIONS = 20
MAX_SESSIONS = 200 * MAX_USER_SESSIONS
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
MAX_PLACES = 10  # address groups an account logged in from (they skip the account's waits)
BLOCKS_FILE = "login-blocks.json"
DEFAULT_SIGNUP = "approval"
MAX_PENDING = 20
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


def forget_seconds(key: str) -> int:
    """How long wrong passwords are remembered: an account's for an hour, an address's
    for a day."""
    return LOGIN_FORGET_SECONDS if key.startswith("ip:") else USER_FORGET_SECONDS


def place_tag(address: str) -> str:
    """A short tag of the address group (home /64 or IPv4) an account logged in from."""
    return hashlib.sha256(address_group(address).encode()).hexdigest()[:16]


class AuthRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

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
        them (login-blocks.json before 2.0.0). A database error is raised, nothing kept."""
        if not hasattr(self, "_blocks"):
            path = self._blocks_path()
            data = self.store.document("login-blocks", path, backup=True) if path else None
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
        # A typed login with no account waits too (so the login form does not tell which
        # exist); only admins see this list, so it says which ones are made up.
        known = {name.lower() for name in load_users(self.store)}
        for row in rows:
            if row["key"].startswith(("user:", "pw:")):
                row["unknown"] = row["key"].split(":", 1)[1] not in known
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
                # Looked up for a known login too: the time of the answer tells nothing.
                meant = ", close to ".join(["unknown login", *meant_accounts(users, name)])
                self.audit(request, "login failed" + ("" if name in users else f" ({meant})"))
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
        held, tabs = request[PANEL_ACCESS]
        preview = request.get(PANEL_PREVIEW)
        roles = self.own_roles(held)
        return web.json_response(
            {
                "username": name,
                "name": self.board_name(name),
                "admin": held is None,
                "moderator": "users" in tabs,
                "roles": roles,
                "tabs": list(tabs),
                "preview": (roles[0]["name"] if roles else "no roles") if preview else None,
                "lang": self.user_lang(name),
                "languages": LANGUAGES,
                "version": __version__,
                "status": self.user_status(name),
                "sees_everyone": self.sees_everyone(request),
                **self.avatar_info(name),
            }
        )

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
            await set_user_async(
                self.store,
                name,
                new,
                # An admin's reset meanwhile ended this login: theirs counts.
                still=lambda: self.user(request) is not None,
                forget_devices=True,
                create=False,
            )
        except ValueError as exc:
            return error(str(exc), 400)
        self.end_sessions(name, keep=request.cookies.get(SESSION_COOKIE))
        self.audit(request, "changed own password")
        return web.json_response({"ok": True})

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
        problem = password_problem(password, name)
        if problem:
            return error(problem, 400)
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
        # Without a code (open or approval sign-up) an account starts without roles; an
        # admin or moderator gives them by hand.
        given = invite.get("roles") if invite else None
        lang = invite.get("lang") if invite else None
        if shared_ok:
            given = self.options().get("signup_code_roles")
            lang = self.options().get("signup_code_lang")
        if choice(lang, LANGUAGES) is None:  # no code: the language the page was shown in
            lang = choice(body.get("lang"), LANGUAGES) or DEFAULT_LANG
        users = load_users(self.store)
        users[name]["roles"] = dict.fromkeys(given or (), self.clock())
        if lang != DEFAULT_LANG:
            users[name]["lang"] = lang
        self._fresh_board_id(users, name)
        save_users(self.store, users)
        by = "sign-up code" if shared_ok else (invite or {}).get("by") or "invite code"
        self._log_map_rights(by, set(), self._map_rights({name: users[name]}))
        request[PANEL_USER] = name
        how = f" with an invite code ({invite.get('hint', '')}-…)" if invite else ""
        how = " with the shared code" if shared_ok else how
        self.audit(request, "signed up" + how + (" (waiting for approval)" if pending else ""))
        if pending:
            return web.json_response({"ok": True, "pending": True})
        response = self._start_session(request, name, body.get("remember", True) is not False)
        return response
