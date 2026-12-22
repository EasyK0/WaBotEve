"""Accounts (admins and moderators): roles, invites, renames, removal, page languages."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import sqlite3

from aiohttp import web
from filelock import Timeout

from wabot import panel_link
from wabot.panel_core import (
    DEFAULT_LANG,
    DEFAULT_ROLE,
    LANGUAGES,
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    PROFILE_CHANGES_PER_HOUR,
    ROLE_CHOICES,
    ROLE_RIGHTS,
    ROLE_TABS,
    SESSION_COOKIE,
    SIGNUP_MODES,
    STARTER_ROLES,
    account_key,
    choice,
    error,
    json_body,
    load_users,
    name_in_use,
    save_users,
    set_user_async,
    valid_username,
)

# A removed account's login cannot be taken by someone signing up for this long.
RETIRED_NAME_SECONDS = 30 * 24 * 60 * 60
DELETED_PREFIX = "deleted:"
AUDIT_LINES = 200
# One-time invite codes an admin generates: each makes one account, active at once.
INVITE_SECONDS = 7 * 24 * 3600
MAX_INVITE_DAYS = 90
MAX_INVITE_USES = 1000  # 0 = no limit
MAX_INVITES = 50
ADMIN_ONLY_RIGHTS = ("nolink", "roster")  # a moderator cannot give or take these
# Roles saved before the map (2026-12-01) get it once: the map for all, notes for all but "user".
# Version 3 (2026-12-01): the saved "editor" role gets "users" (moderator) once.
ROLES_VERSION = 4
MAX_ROLES = 20
ROLE_NAME = re.compile(r"[a-z0-9][a-z0-9 ._+-]{0,23}")


class UsersRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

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
        self.save_bug_rights()  # who may press Site bugged on Discord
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
        self.save_bug_rights()  # who may press Site bugged on Discord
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
        self.esi.rename(old, new)
        for store in (self.action_times, self.page_seen, *self.chat_seen.values()):
            if old in store:
                store[new] = store.pop(old)
        for key, (owner, since) in list(self.pending_actions.items()):
            if owner == old:
                self.pending_actions[key] = (new, since)
        if request[PANEL_USER] == old:
            request[PANEL_USER] = new
        self.audit(request, f"renamed account {old} to {new}")
        self.save_bug_rights()  # who may press Site bugged on Discord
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
            lang = (self.store.account(name) or {}).get("lang")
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
                        **(
                            {
                                "map_approved": bool(entry.get("map_approved")),
                                "fc": bool(entry.get("fc")),
                                "characters": [self._character(c) for c in self.esi.of(name)],
                            }
                            if admin
                            else {}
                        ),
                    }
                    for name, entry in sorted(users.items())
                ],
                "map_rights_log": self.map_rights_log() if admin else [],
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
        if not users[name].get("pending"):
            return error("This account is not waiting for approval.", 409)
        users[name].pop("pending", None)
        save_users(self.store, users)
        self.audit(request, f"approved account {name}")
        self.save_bug_rights()  # who may press Site bugged on Discord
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

    async def save_user(self, request: web.Request) -> web.Response:
        """Add an account, or reset its password. A reset keeps the account's admin right,
        role and waiting state unless "admin" is sent (tester report 2026-12-21: a reset
        without the Admin box ticked took the right away and approved waiting accounts)."""
        body = await json_body(request)
        name = body.get("username")
        name = name.strip() if isinstance(name, str) else name
        if isinstance(name, str):  # a reset keeps the account's own spelling
            name = account_key(load_users(self.store), name) or name
        admin = body.get("admin")
        password = body.get("password")
        if (admin is not None and type(admin) is not bool) or not isinstance(password, str):
            return error("Enter a login name and a password.", 400)
        if name == request[PANEL_USER] and admin is False:
            return error("You cannot take admin rights from yourself.", 400)
        users = load_users(self.store)
        existed = name in users
        try:
            # create: a reset never brings back an account removed meanwhile, and an add
            # never overwrites one made meanwhile (audit 3, M1).
            await set_user_async(
                self.store,
                name,
                password,
                admin=admin if existed else bool(admin),
                pending=None if existed else False,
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
        now_admin = bool(load_users(self.store).get(name, {}).get("admin"))
        if existed and admin is not None and admin != bool(users[name].get("admin")):
            change = ", made admin" if admin else ", admin right taken away"
        else:
            change = ""
        role = "admin" if now_admin else "user"
        self.audit(request, f"{'reset' if existed else 'added'} account {name} ({role}{change})")
        self.save_bug_rights()  # who may press Site bugged on Discord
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
        # First: if a later step fails, no EVE login stays behind without its account.
        self.esi.forget(name)
        save_users(self.store, users)
        for seen in (self.page_seen, self.chat_seen.get("page", {})):
            seen.pop(name, None)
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
        self.save_bug_rights()  # who may press Site bugged on Discord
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
