"""Web push for @name and Fight / Need help pings."""

from __future__ import annotations

import os
import re
import sqlite3

from aiohttp import web

from wabot.panel_core import (
    DEFAULT_ROLE,
    PANEL_PREVIEW,
    PANEL_USER,
    PUSH_QUIET_SECONDS,
    ROLE_CHOICES,
    SESSION_COOKIE,
    choice,
    error,
    json_body,
)
from wabot.panel_push import PUSH_PINGS, PushCenter, endpoint_ok, keys_ok

MENTION_PUSHES_PER_MINUTE = 2  # @name pushes from one author to one person (audit 3)
SESSION_TAG = 24  # characters of a login's key kept with a push subscription


class PushRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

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
            entry = self.store.account(name)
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
            if not self._sees_room(user, room) or self.user_status(user) == "dnd":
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
        if self.user_status(name) == "dnd":
            return error("Do Not Disturb is on: no notifications.", 409)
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
        if self.user_status(name) == "dnd":  # queued just before it was switched on
            items = []
        return web.json_response({"lang": self.user_lang(name), "items": items})
