"""EVE characters, the players on the map, statuses and the Activity window."""

from __future__ import annotations

import base64
import re
from urllib.parse import quote

from aiohttp import web

from wabot import panel_players
from wabot.panel_core import (
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    choice,
    error,
    json_body,
    load_users,
    save_users,
)
from wabot.panel_esi import ESI_URL, FEATURES, MAX_CHARACTERS, EsiDown, EsiProblem

SSO_TEXT = re.compile(r"[A-Za-z0-9._~-]{1,2048}")
RIGHTS_LOG_LINES = 250
MAX_GROUPS = 50


class EsiRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    def sees_everyone(self, request: web.Request) -> bool:
        """Admins and FCs, asked for on every request: a right taken away ends at once."""
        return "fc" in request[PANEL_ACCESS][1]

    def own_roles(self, held: tuple | None) -> list[dict]:
        """The roles of an account with their texts, for its own page."""
        roles, parts = self.roles(), ("name", "text", "tabs", "built_in")
        return [{"id": key, **{part: roles[key][part] for part in parts}} for key in held or ()]

    def _people(self) -> dict:
        """The accounts for the rules in panel_players, with "approved": since when a role
        lets them see the others on the map (left out: none does)."""
        users, roles = load_users(self.store), self.roles()
        for entry in users.values():
            since = [
                at
                for key, at in (entry.get("roles") or {}).items()
                if key in roles and "approved" in roles[key]["tabs"]
            ]
            if since:
                entry["approved"] = min(since)
        return users

    def user_status(self, name: str) -> str:
        return panel_players.status_of(self.store.account(name) or {})

    def own_state(self, request: web.Request) -> dict | None:
        """What every open window of a person keeps up with (core/player-status.js). Not in
        "View as": a late answer with that role must not reach the admin's own page."""
        if request.get(PANEL_PREVIEW):
            return None
        held, tabs = request[PANEL_ACCESS]
        return {
            "name": self.board_name(request[PANEL_USER]),
            "roles": self.own_roles(held),
            "tabs": list(tabs),
            "status": self.user_status(request[PANEL_USER]),
            "sees_everyone": self.sees_everyone(request),
        }

    def _esi_names(self) -> dict:
        ids = {
            i
            for c in self.esi.characters.values()
            for i in (c.system_id, c.ship_type_id, c.corporation_id, c.alliance_id)
            if i
        }
        return self.names.known(ids) if self.names is not None else {}

    # Players and statuses ----------------------------------------------------------

    async def players(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        if not request.get(PANEL_PREVIEW) and self.esi.of(name):
            self.esi.looked(name)
        people = self._people()
        if request.get(PANEL_PREVIEW):  # like somebody with that role, not like the admin
            opened = "approved" in request[PANEL_ACCESS][1]
            people[name].update(admin=False, approved=0 if opened else None)
        answer = panel_players.view(
            name, self.sees_everyone(request), people, self.esi, self._esi_names()
        )
        if request.query.get("since") == answer["version"]:
            answer = {"version": answer["version"], "same": True}
        return web.json_response(answer)

    async def save_status(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        status = choice((await json_body(request)).get("status"), panel_players.STATUSES)
        if status is None:
            return error("Unknown status.", 400)
        if not self._spend("status", name, 30, 60):
            return error("Slow down a little and try again.", 429)
        users = load_users(self.store)
        if status == "online":
            users[name].pop("status", None)
        else:
            users[name]["status"] = status
        save_users(self.store, users)
        return web.json_response({"ok": True, "status": status})

    async def activity(self, request: web.Request) -> web.Response:
        if not self.sees_everyone(request):
            return error("Only an admin or FC can see this.", 403)
        return web.json_response(
            panel_players.activity(self._people(), self.esi, self._esi_names(), self.clock())
        )

    # Own characters ------------------------------------------------------------------

    def _esi_view(self, name: str) -> dict:
        return {
            "ready": self.esi.client() is not None,
            "max": MAX_CHARACTERS,
            "features": [
                {"key": key, "name": entry["name"], "text": entry["text"]}
                for key, entry in FEATURES.items()
            ],
            "characters": [self._character(c) for c in self.esi.of(name)],
        }

    @staticmethod
    def _character(c) -> dict:
        """Never the login itself, for nobody."""
        return {
            "id": c.character_id,
            "name": c.name,
            "features": c.features.split(),
            "connected": c.connected_at,
            "fetched": c.fetched_at,
            "needs_login": c.needs_login,
        }

    async def esi_get(self, request: web.Request) -> web.Response:
        return web.json_response(self._esi_view(request[PANEL_USER]))

    async def esi_login(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        features = (await json_body(request)).get("features")
        if not isinstance(features, list) or not features:
            return error("Choose what to use the character for.", 400)
        if any(choice(feature, FEATURES) is None for feature in features):
            return error("Choose what to use the character for.", 400)
        if not self._spend("esi", name, 10, 600):
            return error("Slow down a little and try again.", 429)
        origin = self.public_base or f"{request.scheme}://{request.host}"
        try:
            url = self.esi.login_url(name, sorted(set(features)), origin)
        except EsiProblem as exc:
            return error(str(exc), 503)
        return web.json_response({"url": url})

    async def esi_callback(self, request: web.Request) -> web.Response:
        """EVE sends the person back here from its own site, so the login cookie (Strict) is
        not in this request. The page gets the code after the "#", where it reaches no
        server log, and hands it over in a request of its own."""
        code, state = request.query.get("code", ""), request.query.get("state", "")
        found = SSO_TEXT.fullmatch(code) and SSO_TEXT.fullmatch(state)
        raise web.HTTPFound("/#esi=" + (f"{quote(code)}&{quote(state)}" if found else "none"))

    async def esi_finish(self, request: web.Request) -> web.Response:
        name = request[PANEL_USER]
        body = await json_body(request)
        code, state = body.get("code"), body.get("state")
        if not isinstance(code, str) or not isinstance(state, str):
            return error("Bad request.", 400)
        try:
            c, new = await self.esi.connect(name, code, state)
        except EsiProblem as exc:
            return error(str(exc), 400)
        name = c.account  # an admin may have renamed it meanwhile
        self.audit(request, f"connected the character {c.name}" if new else f"renewed {c.name}")
        seen = self.sees_everyone(request) or panel_players.approved(self._people().get(name) or {})
        if new and not seen:
            self.alert_admin(
                f"🗺️ Web panel: {name} connected the character {c.name} and has no Fleet map role "
                "yet, so they do not see the other players on the map (Account → Accounts)."
            )
        return web.json_response(self._esi_view(name))

    async def esi_disconnect(self, request: web.Request) -> web.Response:
        name, wanted = request[PANEL_USER], request.match_info["character"]
        c = next((c for c in self.esi.of(name) if str(c.character_id) == wanted), None)
        if c is None:
            return error("No such character.", 404)
        self.esi.disconnect(c)
        self.audit(request, f"disconnected the character {c.name}")
        return web.json_response(self._esi_view(name))

    # Admins --------------------------------------------------------------------------

    def _log_map_rights(self, admin: str, before: set, after: set) -> None:
        """Who changed who sees the others on the map, or everyone (UsersRoutes._map_rights)."""
        now = self.clock()
        changed = [(*what, False) for what in sorted(before - after)]
        changed += [(*what, True) for what in sorted(after - before)]
        if not changed:
            return
        with self.store.write() as db:
            db.executemany(
                "INSERT INTO map_rights_log (at, admin, account, what, given)"
                " VALUES (?, ?, ?, ?, ?)",
                [(now, admin, name, what, given) for name, what, given in changed],
            )

    def map_rights_log(self) -> list[dict]:
        with self.store.lock:
            rows = self.store.db.execute(
                "SELECT at, admin, account, what, given FROM map_rights_log"
                " ORDER BY id DESC LIMIT ?",
                (RIGHTS_LOG_LINES,),
            ).fetchall()
        return [
            {"at": at, "admin": admin, "account": account, "what": what, "given": bool(given)}
            for at, admin, account, what, given in rows
        ]

    def esi_settings_view(self) -> dict:
        found = self.esi.settings()
        return {
            "client_id": found.get("client_id") or "",
            "has_secret": self.esi.client() is not None,
            "callback": (self.public_base or "") + "/esi/callback",
            "groups": sorted(self.esi.groups().values(), key=str.casefold),
        }

    async def esi_settings(self, request: web.Request) -> web.Response:
        return web.json_response(self.esi_settings_view())

    async def esi_settings_put(self, request: web.Request) -> web.Response:
        """The app registered at developers.eveonline.com, and our corporations and
        alliances. The Client Secret is stored encrypted and never sent back; an empty
        field keeps the saved one."""
        body = await json_body(request)
        client_id, secret = body.get("client_id", ""), body.get("secret", "")
        groups = body.get("groups", [])
        if not isinstance(client_id, str) or not isinstance(secret, str):
            return error("Bad request.", 400)
        client_id, secret = client_id.strip(), secret.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{0,100}", client_id) or len(secret) > 200:
            return error("This does not look like a Client ID and Client Secret.", 400)
        if (
            not isinstance(groups, list)
            or len(groups) > MAX_GROUPS
            or any(not isinstance(name, str) or len(name) > 60 for name in groups)
        ):
            return error(f"At most {MAX_GROUPS} corporations and alliances.", 400)
        groups = list(dict.fromkeys(name.strip() for name in groups if name.strip()))
        options = self.options()
        before = options.get("esi")
        esi = before if isinstance(before, dict) else {}
        found, missing = await self._group_ids(groups, esi.get("groups") or {})
        if found is None:
            return error("EVE does not answer right now. Nothing was saved. Try again.", 503)
        if missing:
            return error("EVE knows no corporation or alliance called: " + ", ".join(missing), 400)
        esi = {**esi, "client_id": client_id, "groups": found}
        if secret:
            try:
                esi["secret"] = base64.b64encode(self.esi.encrypt(secret, "secret")).decode()
            except EsiProblem as exc:
                return error(str(exc), 503)
        options = self.options()  # read again: ESI was asked in between
        if options.get("esi") != before:
            return error("Somebody else saved these settings meanwhile. Reload the page.", 409)
        options["esi"] = esi
        self.store.save_document("options", options)
        self.audit(request, "saved the EVE login settings" + (" (new secret)" if secret else ""))
        return web.json_response(self.esi_settings_view())

    async def _group_ids(self, names: list[str], known: dict) -> tuple[dict | None, list[str]]:
        """({ID: name}, names EVE does not know); known ones are not asked again."""
        found = {key: name for key, name in known.items() if name in names}
        asked = [name for name in names if name not in found.values()]
        if not asked:
            return found, []
        try:
            status, _, body = await self.esi._ask("POST", f"{ESI_URL}/universe/ids/", json=asked)
        except EsiDown:
            return None, []
        if status != 200 or not isinstance(body, dict):
            return None, []
        for kind in ("corporations", "alliances"):
            for row in body.get(kind) or []:
                found[str(row["id"])] = row["name"]
        got = {name.casefold() for name in found.values()}
        return found, [name for name in asked if name.casefold() not in got]
