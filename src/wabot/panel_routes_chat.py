"""Live chat and map chat, and their bridge to Discord."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sqlite3
from pathlib import Path

from aiohttp import web

from wabot import panel_chat, panel_data, panel_link, panel_map
from wabot.desktop_support import read_config
from wabot.panel_core import (
    CHAT_MAX_TEXT,
    CLEARS_PER_MINUTE,
    KLIPY_FILE,
    LOG,
    PANEL,
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    PUSH_QUIET_SECONDS,
    WEB_ID_PREFIX,
    auto_avatar_url,
    choice,
    clean_chat_text,
    error,
    json_body,
    load_users,
    plain_number,
    save_users,
    shown_name,
)

# Chat on Live (2026-11-30): kept on the server, so a refresh or another device shows it.
CHAT_KEEP = 500
CHAT_SHOWN = 150
# 2026-12-01: own messages can be edited or removed for 5 minutes; a fixed set of
# reactions. "Online" (2026-12-01, later): everyone with the page open, on any tab;
# the page checks the chat every 5 s (a background tab less often, hence the minute).
CHAT_EDIT_SECONDS = 5 * 60
CHAT_REACTIONS = ("👍", "🔥", "o7", "😂", "❤️", "👀", "💀", "✅")
CHAT_ONLINE_SECONDS = 75
# Fix plan 2026-12-01: at most this many chat messages a minute per person (both chats).
CHAT_PER_MINUTE = 20  # messages and photos together
# Audit 2: the other chat actions have their own limits per person.
ANSWERS_PER_MINUTE = 10
# A Discord button shows nothing for a few seconds: the same click again this soon is not
# a take-back.
ANSWER_AGAIN_SECONDS = 15
ANSWER_PUSH_SECONDS = 60  # one push a minute per ping and answerer
ANSWER_PUSH_MAX_AGE = 6 * 3600  # no pushes for answers to old pings
LOUD_PINGS_PER_WINDOW = 5  # red pings, any system or kind, per LOUD_WINDOW_SECONDS
LOUD_WINDOW_SECONDS = 30
REACTIONS_PER_MINUTE = 30  # reactions one account gives or takes back (audit 3)
EDITS_PER_MINUTE = 10  # edits of one's own messages (audit 3)
CHAT_QUOTE = 90
# Only mentions the panel makes from @name ping on Discord: a hand-typed <@id>, <@!id>
# or <@&id> gets a zero-width space and shows as plain text there.
RAW_MENTION = re.compile(r"<(?=@[!&]?[0-9]{1,20}>)")


# Background work for the app (create_app in wabot.panel adds it).


async def discord_chat(app):
    panel = app[PANEL]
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


class ChatRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    # Chat on Live ------------------------------------------------------------

    @staticmethod
    def _room(request: web.Request) -> str:
        """ "map" for the chat on the map (2026-12-01), "live" for the chat on Live."""
        return "map" if request.path.startswith("/api/map-chat") else "live"

    def _chat_file(self, room: str) -> Path | None:
        return self.map_chat_path if room == "map" else self.chat_path

    def chat(self, room: str = "live") -> dict:
        """{"version", "next_id", "messages"}; read once from the database, then kept here.
        The chat file of 1.29.0 or older is read in the first time. A database error is
        raised and nothing is kept: an empty room would be saved over the stored one."""
        if room not in self._chats:
            path = self._chat_file(room)
            stored = self.store.chat(room)
            if stored is not None:
                self._chats[room] = stored
                self._chat_saved[room] = {
                    m["id"]: json.dumps(m, ensure_ascii=False) for m in stored["messages"]
                }
                return stored
            old = self.store.old_file(path, backup=True)
            data = old if isinstance(old, dict) else {}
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
            if old is not None:
                self._save_chat_rows(room, imported=path)
        return self._chats[room]

    def _save_chat(self, room: str = "live") -> None:
        chat = self.chat(room)
        chat["version"] += 1
        chat["messages"] = chat["messages"][-CHAT_KEEP:]
        try:
            self._prune_chat_images(room)
        except OSError:
            pass
        self._save_chat_rows(room)

    def _save_chat_rows(self, room: str, imported: Path | None = None) -> None:
        saved = self._chat_saved.get(room, {})
        try:
            self.store.save_chat(room, self.chat(room), saved, imported)
        except (sqlite3.Error, OSError) as exc:
            LOG.warning("%s chat not saved: %s", room, exc)
            return
        self._chat_saved[room] = saved

    def chat_muted(self, name: str) -> bool:
        try:
            return bool((self.store.account(name) or {}).get("chat_muted"))
        except sqlite3.Error:
            return False

    def _online(self, room: str = "live") -> list[str]:
        """The same list in both chats: who has the page open (`room` kept for callers)."""
        now = self.clock()
        seen_here = self.chat_seen.setdefault("page", {})
        for user, (seen, _) in list(seen_here.items()):
            if now - seen > CHAT_ONLINE_SECONDS:
                del seen_here[user]
        return sorted({shown for _, shown in self._shown_online().values()}, key=str.lower)

    def _shown_online(self) -> dict:
        """Who the online list may name: not the people who are Invisible."""
        return {
            login: seen
            for login, seen in self.chat_seen.get("page", {}).items()
            if self.user_status(login) != "invisible"
        }

    def _online_avatars(self, room: str = "live") -> dict:
        """Shown name -> avatar for the people in the online list."""
        seen = self._shown_online()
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
                "gif": m.get("gif"),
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
                    "image": bool(quoted and (quoted.get("image") or quoted.get("gif"))),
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
            "translate": bool(self.deepl_key()),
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
                    "mine": self.own_state(request),
                }
            )
        return web.json_response({**self._chat_view(request), "mine": self.own_state(request)})

    def _chat_guard(self, request: web.Request) -> web.Response | None:
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        if self.chat_muted(request[PANEL_USER]):
            return error("An admin has muted you in the chat.", 403)
        return None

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
        if not text and not any(message.get(k) for k in ("image", "gif", "ping")):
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
        self._set_answer(message, name, answer)
        return web.json_response(self._chat_view(request))

    def _set_answer(self, message: dict, name: str, answer, *, click: bool = False) -> None:
        """One answer per person; the same again (or none) takes it back. A Discord `click`
        on the same answer within ANSWER_AGAIN_SECONDS of giving it changes nothing."""
        answers = message.setdefault("answers", {})
        before = answers.get(name)
        given = ("answered", f"{message['id']}:{name}")  # when the answer was given
        if click and answer and before == answer:
            if self.clock() - (self.budgets.get(given) or [-1e9])[-1] < ANSWER_AGAIN_SECONDS:
                return
        if not answer or before == answer:
            answers.pop(name, None)
        else:
            answers[name] = answer
            self.budgets[given] = [self.clock()]
            if message.get("user") != name:
                self._push_answer(message, name, answer)
        if not answers:
            del message["answers"]
        self._save_chat("map")
        self._answers_to_discord(message, {before, answers.get(name)})

    def _answers_to_discord(self, message: dict, keys: set) -> None:
        """A ping card on Discord (2026-12-20) is sent again with the answers on it. On
        older pings and kill cards the bot's reaction stands for everyone on the web who
        gave this answer (1.29.0), like the chat reactions."""
        if not self._discord_chat_on("map"):
            return
        if message.get("discord_card"):
            self._to_discord("edit", message, "map")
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
        if not self._sees_room(owner, "map") or self.user_status(owner) == "dnd":
            return
        center.notify(
            [owner],
            {
                "id": message["id"],
                "room": "map",
                "name": (message.get("reaction_names") or {}).get(name) or self.board_name(name),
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
        for room in ("live", "map"):  # a new version: the open page of this person learns it
            self._save_chat(room)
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
        elif ping:
            extra = {"discord_card": True}  # goes to Discord as a card with answer buttons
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
        elif ping and ping["kind"] != "zkill":
            if self._ping_still_there(name, ping, now):
                return error("You sent this ping a moment ago: it is still in the map chat.", 429)
        self._chat_slot(name)
        self._add_chat(name, text, reply_to=reply_to, room=room, ping=ping, extra=extra)
        return web.json_response(self._chat_view(request))

    def _ping_still_there(self, name: str, ping: dict, now: float) -> bool:
        """The same quiet ping of this person is still in the map chat, and nothing else was
        pinged about that place since: after new hostiles, "clear" is news again."""
        for message in reversed(self.chat("map")["messages"]):
            if now - (message.get("at") or 0) >= panel_map.QUIET_PING_SECONDS:
                break
            old = message.get("ping") or {}
            if old.get("kind") in (None, "zkill") or any(
                (old.get(k) or "") != (ping.get(k) or "") for k in ("system", "gate")
            ):
                continue
            if old["kind"] == ping["kind"]:
                if message.get("user") == name:
                    return True
            elif ping.get("system"):
                break
        return False

    async def _kill_card(self, request: web.Request, value) -> dict | web.Response:
        """A system's kills from the killfeed for "Share in the map chat" (1.29.0). The
        server counts them itself, so a card always matches the killboard."""
        if "kills" not in request[PANEL_ACCESS][1]:
            return error("Your roles do not open this.", 403)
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
        card = bool(message.get("discord_card") and message.get("ping"))
        if op != "delete":
            text = message["text"]
            if card and message["ping"].get("kind") in panel_map.EVERYONE_PINGS:
                event["everyone"] = True
            elif message.get("ping") and not message.get("kill") and not card:  # old pings
                text = f"{panel_map.ping_text(message['ping'])} {text}".strip()
                if message["ping"].get("kind") in panel_map.EVERYONE_PINGS:
                    text = f"@everyone {text}"
                    event["everyone"] = True
            text = RAW_MENTION.sub("<\u200b", text)
            links = panel_link.read_json(self.link_folder / panel_link.LINKS_FILE)
            for user in message.get("mentions") or []:  # @name pings the linked person
                link = links.get(user)
                if isinstance(link, dict) and str(link.get("discord_id", "")).isdigit():
                    text = self._mention_pattern(user).sub(f"<@{link['discord_id']}>", text)
            if card:  # the note goes on the card; only the pings stay in the message
                event["card"] = {
                    "ping": message["ping"],
                    "note": text,
                    "answers": self._answers_view(message, ""),
                    "at": message.get("at"),
                }
                users = dict.fromkeys(panel_chat.USER_MENTION.findall(text))
                text = " ".join(
                    (["@everyone"] if event.get("everyone") else []) + [f"<@{u}>" for u in users]
                )
            quoted = next(
                (m for m in self.chat(room)["messages"] if m["id"] == message.get("reply_to")),
                None,
            )
            event.update(
                user=message["user"],
                name=message.get("name") or message["user"],
                text=text,
                image=message.get("image"),
                gif=None if message.get("image") else message.get("gif"),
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
        out = self.link_folder / panel_chat.OUT_DIR
        try:
            # A card edit the bot has not sent yet is replaced: only the newest counts.
            if op == "edit" and card and message.get("card_edit"):
                panel_chat.drop_event(out / f"{message.pop('card_edit')}.json")
            written = panel_chat.write_event(out, event, self.clock)
            if op == "edit" and card:
                message["card_edit"] = written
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
        if op == "answer" and room == "map":
            self._discord_answer(event, chat, links)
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
            if not text and not message.get("image") and not message.get("gif"):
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
        gif = event.get("gif")
        gif = gif if isinstance(gif, str) and KLIPY_FILE.fullmatch(gif) else None
        if not text and image is None and gif is None:
            return
        reply_to = event.get("reply_to")
        if type(reply_to) is not int or not any(m["id"] == reply_to for m in chat["messages"]):
            reply_to = None
        extra = {
            "origin": {"channel": str(event.get("channel")), "message": str(event.get("message"))}
        }
        if gif:
            extra["gif"] = gif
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
            login = self._discord_login(discord_id, links)
            if login is not None and self.chat_muted(login):
                return
            user = login or f"discord:{discord_id}"
            answers = message.setdefault("answers", {})
            before = answers.get(user)
            after = answer if event.get("on") else (None if before == answer else before)
            # The button's rules; nothing changed, nothing is sent (no card edit flood).
            if after == before or not self._spend("answer", user, ANSWERS_PER_MINUTE, 60):
                if not answers:
                    del message["answers"]
                return
            if after:
                answers[user] = after
                name = clean_chat_text(event.get("name"))[:40]
                if name and user.startswith("discord:"):
                    message.setdefault("reaction_names", {})[user] = name
            else:
                del answers[user]
            if not answers:
                del message["answers"]
            self._save_chat(room)
            self._answers_to_discord(message, set())  # a ping card shows the new answers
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

    def _discord_answer(self, event: dict, chat: dict, links: dict) -> None:
        """A button under a ping card on Discord (2026-12-20), with the web's rules. Someone
        without a linked account still counts, as "discord:<id>" under their Discord name."""
        message = next((m for m in chat["messages"] if m["id"] == event.get("id")), None)
        discord_id = str(event.get("discord_id") or "")
        if message is None or not message.get("ping") or not discord_id.isdigit():
            return
        answer = event.get("answer")
        if answer not in panel_map.answers_for(message["ping"]):
            return
        login = self._discord_login(discord_id, links)
        if login is not None and self.chat_muted(login):
            return
        user = login or f"discord:{discord_id}"
        if not self._spend("answer", user, ANSWERS_PER_MINUTE, 60):
            return
        if login is not None:  # linked since an earlier click: counted once
            (message.get("answers") or {}).pop(f"discord:{discord_id}", None)
        else:
            name = clean_chat_text(event.get("name"))[:40]
            if name:
                message.setdefault("reaction_names", {})[user] = name
        self._set_answer(message, user, answer, click=True)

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
