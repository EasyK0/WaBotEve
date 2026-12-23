"""The bot's side of Discord linking and web-panel site actions (1.14.0).

See `wabot.panel_link` for the files. Only the bot adds entries to
`discord-links.json`, and only for the Discord user who typed `/link` with a valid
code, so a panel account acts on Discord only as the person who linked it.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

import discord
from discord import app_commands
from filelock import Timeout

from wabot.desktop_support import atomic_write
from wabot.panel_chat import DiscordChat
from wabot.panel_link import (
    ACTION_ID,
    ACTION_SECONDS,
    ACTIONS_DIR,
    ALERTS_DIR,
    BOARD_NAME,
    BUG_NOTICE_SECONDS,
    BUG_RIGHTS_FILE,
    BUGS_FILE,
    CODES_FILE,
    DISCORD_AVATAR_SECONDS,
    DISCORD_AVATARS_DIR,
    HEARTBEAT_FILE,
    HEARTBEAT_SECONDS,
    LINKS_FILE,
    RESULT_SECONDS,
    RESULTS_DIR,
    ROSTER_FORUM_FILE,
    ROSTER_SOURCE_FILE,
    ROSTER_SYNC_SECONDS,
    WEB_ID_PREFIX,
    code_hash,
    codes_lock,
    is_valid_request,
    links_lock,
    read_json,
    write_json,
)

log = logging.getLogger(__name__)
POLL_SECONDS = 2
# Wrong codes per Discord user before /link stops answering for a while.
LINK_TRIES = 5
LINK_LOCK_SECONDS = 15 * 60
MAX_TRIES_KEPT = 1000


class PanelBridge:
    def __init__(self, client, board, folder: Path, *, clock=time.time, chat_channels=()) -> None:
        self.client = client
        self.chat = (
            DiscordChat(client, folder, chat_channels, clock=clock) if chat_channels else None
        )
        self.board = board
        self.folder = folder
        self.clock = clock
        self._stop = asyncio.Event()
        self._tries: dict[int, tuple[int, float]] = {}
        self._roster_synced: tuple[str, float, float] | None = None  # channel, requested, at
        self._beat = 0.0
        if board is not None:
            board.on_bug = self.record_bug
            board.trusted = self.trusted

    def stop(self) -> None:
        self._stop.set()

    # /link -------------------------------------------------------------------

    def link(self, user_id: int, user_name: str, guild_id: str, code: str) -> str:
        try:
            with codes_lock(self.folder), links_lock(self.folder):
                return self._link(user_id, user_name, guild_id, code)
        except Timeout:
            return "The panel is busy. Try /link again in a few seconds."

    def _link(self, user_id: int, user_name: str, guild_id: str, code: str) -> str:
        count, since = self._tries.get(user_id, (0, self.clock()))
        if self.clock() - since > LINK_LOCK_SECONDS:
            count, since = 0, self.clock()
        if count >= LINK_TRIES:
            return "Too many wrong codes. Try again in 15 minutes."
        # Audit 6 (6C-5): every Discord user who once typed a wrong code stayed here for
        # good. Entries whose lock ran out mean nothing any more.
        if len(self._tries) >= MAX_TRIES_KEPT:
            self._tries = {
                user: entry
                for user, entry in self._tries.items()
                if self.clock() - entry[1] <= LINK_LOCK_SECONDS
            }
        wanted = code_hash(code)
        codes = read_json(self.folder / CODES_FILE)
        entry = codes.get(wanted) if wanted else None
        links = read_json(self.folder / LINKS_FILE)
        used = {link.get("code") for link in links.values() if isinstance(link, dict)}
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("user"), str)
            or not isinstance(entry.get("expires"), (int, float))
            or entry["expires"] < self.clock()
            or wanted in used
        ):
            self._tries[user_id] = (count + 1, since)
            return (
                "That code is wrong or expired. On the web panel open Account → Discord "
                "and press Get a code; it works for 10 minutes."
            )
        self._tries.pop(user_id, None)
        # One Discord user belongs to one panel account.
        links = {
            name: link
            for name, link in links.items()
            if isinstance(link, dict) and link.get("discord_id") != str(user_id)
        }
        links[entry["user"]] = {
            "discord_id": str(user_id),
            "name": user_name,
            "guild_id": guild_id,
            "linked_at": int(self.clock()),
            "code": wanted,
        }
        write_json(self.folder / LINKS_FILE, links)
        # A code links once: after an Unlink it does not work again (audit B8).
        codes = read_json(self.folder / CODES_FILE)
        if codes.pop(wanted, None) is not None:
            write_json(self.folder / CODES_FILE, codes)
        log.info("Panel account %s linked to a Discord user", entry["user"])
        return (
            f"Linked: the web panel account **{entry['user']}** now acts as you on the "
            "site board. To undo it, press Unlink under Account → Discord on the web panel."
        )

    # Requests from the web page -----------------------------------------------

    def heartbeat(self) -> None:
        if self.clock() - self._beat < HEARTBEAT_SECONDS:
            return
        self._beat = self.clock()
        try:
            atomic_write(self.folder / HEARTBEAT_FILE, f'{{"at": {int(self._beat)}}}'.encode())
        except OSError as exc:
            log.warning("Panel heartbeat not written (%s)", type(exc).__name__)

    async def _heartbeat_loop(self) -> None:
        """The heartbeat on its own (audit 3): a slow forum sync or avatar download in the
        loop below no longer makes the panel think the bot is off."""
        while not self._stop.is_set():
            self.heartbeat()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=HEARTBEAT_SECONDS / 3)
            except TimeoutError:
                pass

    async def run(self) -> None:
        beat = asyncio.ensure_future(self._heartbeat_loop())
        try:
            await self._work()
        finally:
            beat.cancel()

    async def _work(self) -> None:
        while not self._stop.is_set():
            self.heartbeat()
            try:
                await self.process()
            except Exception as exc:
                log.warning("Panel actions failed (%s)", type(exc).__name__)
            if self.chat is not None:
                try:
                    await self.chat.send_out()
                except Exception as exc:
                    log.warning("Live chat to Discord failed (%s)", type(exc).__name__)
            try:
                await self.refresh_avatars()
            except Exception as exc:
                log.warning("Discord avatars failed (%s)", type(exc).__name__)
            try:
                self.forward_alerts()
            except Exception as exc:
                log.warning("Panel alerts failed (%s)", type(exc).__name__)
            try:
                await self.sync_roster()
            except Exception as exc:
                log.warning("7.62 forum sync failed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass

    async def refresh_avatars(self, *, per_round: int = 3) -> None:
        """Saves each linked pilot's Discord avatar for the panel: right after /link and
        then once a day. Pictures nobody uses any more are removed."""
        links = read_json(self.folder / LINKS_FILE)
        folder = self.folder / DISCORD_AVATARS_DIR
        now = self.clock()
        due = [
            name
            for name, link in links.items()
            if isinstance(link, dict)
            and str(link.get("discord_id", "")).isdigit()
            and not now - (link.get("avatar_at") or 0) < DISCORD_AVATAR_SECONDS
        ][:per_round]
        for name in due:
            discord_id = int(links[name]["discord_id"])
            data = None
            # Audit 6 (6C-4): Discord having a bad minute (5xx, 429) kept no picture at all
            # for a day; now the old one stays. A user Discord no longer knows loses it.
            kept = links[name].get("avatar")
            file_name = kept if isinstance(kept, str) else None
            try:
                user = self.client.get_user(discord_id)
                if user is None:
                    user = await self.client.fetch_user(discord_id)
                if user is None or user.avatar is None:  # none: the panel default
                    file_name = None
                else:
                    data = await user.avatar.replace(size=128, format="png").read()
            except discord.NotFound as exc:
                file_name = None
                log.info("No Discord avatar for a panel account (%s)", type(exc).__name__)
            except discord.HTTPException as exc:  # tried again tomorrow
                log.info("No Discord avatar for a panel account (%s)", type(exc).__name__)
            if data is not None and (
                not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 512 * 1024
            ):
                data = None
            if data is not None:
                file_name = f"{secrets.token_hex(16)}.png"
                folder.mkdir(parents=True, exist_ok=True)
                atomic_write(folder / file_name, data)
            # The file lock waits up to 5 s: off the event loop (audit 5, 5B-4).
            fresh = await asyncio.to_thread(
                self._store_avatar, name, discord_id, file_name, int(now)
            )
            if fresh is not None:
                links = fresh
        if folder.is_dir():
            used = {link.get("avatar") for link in links.values() if isinstance(link, dict)}
            for path in folder.iterdir():
                if path.name not in used:
                    path.unlink(missing_ok=True)

    def _store_avatar(
        self, name: str, discord_id: int, file_name: str | None, at: int
    ) -> dict | None:
        """The links after saving one avatar, or None when nothing was saved."""
        try:
            with links_lock(self.folder):
                fresh = read_json(self.folder / LINKS_FILE)  # /link may have run meanwhile
                link = fresh.get(name)
                if not isinstance(link, dict) or link.get("discord_id") != str(discord_id):
                    return None
                link["avatar"] = file_name
                link["avatar_at"] = at
                write_json(self.folder / LINKS_FILE, fresh)
                return fresh
        except Timeout:  # tried again next round
            return None

    def forward_alerts(self) -> None:
        """Messages the web panel left for the admin go out as admin alerts (DMs)."""
        inbox = self.folder / ALERTS_DIR
        if not inbox.is_dir():
            return
        alerts = getattr(self.client, "alerts", None)
        for path in sorted(inbox.glob("*.json"), key=lambda p: p.stat().st_mtime)[:20]:
            data = read_json(path)
            path.unlink(missing_ok=True)
            text, created = data.get("text"), data.get("created_at")
            if not isinstance(text, str) or not isinstance(created, (int, float)):
                continue
            if self.clock() - created > 24 * 60 * 60 or alerts is None:
                continue
            alerts.notify("panel:" + path.stem, text[:900])

    def trusted(self, discord_id: str) -> bool:
        """The Discord user is linked to a panel account that may mark a site bugged."""
        allowed = read_json(self.folder / BUG_RIGHTS_FILE).get("users")
        if not isinstance(allowed, list):
            return False
        links = read_json(self.folder / LINKS_FILE)
        return any(
            isinstance(link, dict)
            and str(link.get("discord_id")) == str(discord_id)
            and login in allowed
            for login, link in links.items()
        )

    def record_bug(self, site, name: str) -> None:
        """Keep the latest bugged site per server for the notice on the Live tab."""
        bugs = read_json(self.folder / BUGS_FILE)
        bugs = {
            guild: entry
            for guild, entry in bugs.items()
            if isinstance(entry, dict)
            and isinstance(entry.get("at"), (int, float))
            and self.clock() - entry["at"] < BUG_NOTICE_SECONDS
        }
        bugs[str(site.guild_id)] = {
            "site_id": site.id,
            "system": site.system,
            "by": str(name)[:64],
            "at": int(self.clock()),
        }
        write_json(self.folder / BUGS_FILE, bugs)

    def _answer(self, request_id: str, ok: bool, message: str) -> None:
        write_json(
            self.folder / RESULTS_DIR / f"{request_id}.json",
            {"ok": ok, "message": message, "at": int(self.clock())},
        )

    async def process(self) -> None:
        inbox = self.folder / ACTIONS_DIR
        if not inbox.is_dir():
            return
        files = sorted(inbox.glob("*.json"), key=lambda path: path.stat().st_mtime)
        for path in files:
            request_id = path.stem
            data = read_json(path)
            path.unlink(missing_ok=True)
            if not ACTION_ID.fullmatch(request_id) or not is_valid_request(data):
                continue
            if self.clock() - data["created_at"] > ACTION_SECONDS:
                self._answer(request_id, False, "The bot was not running; nothing was done.")
                continue
            data["id"] = request_id
            try:
                ok, message = await self.handle(data)
            except Exception:
                # The request file is gone already: answer it, and go on with the rest
                # of the batch and the clean-up (audit 5, 5B-5).
                log.exception("Panel action %s failed", data.get("action"))
                ok, message = False, "Server error. Try again in a moment."
            self._answer(request_id, ok, message)
        self._prune()

    def _prune(self) -> None:
        results = self.folder / RESULTS_DIR
        if not results.is_dir():
            return
        for path in results.glob("*.json"):
            try:
                if self.clock() - path.stat().st_mtime > RESULT_SECONDS:
                    path.unlink(missing_ok=True)
            except OSError:
                pass

    async def sync_roster(self) -> None:
        """Copy the 7.62 forum into the panel folder every 15 minutes or when asked."""
        source = read_json(self.folder / ROSTER_SOURCE_FILE)
        channel = str(source.get("channel_id") or "")
        if not channel.isdigit():
            return
        requested = source.get("requested_at")
        requested = float(requested) if isinstance(requested, (int, float)) else 0.0
        last = self._roster_synced
        if (
            last is not None
            and last[0] == channel
            and last[1] >= requested
            and self.clock() - last[2] < ROSTER_SYNC_SECONDS
        ):
            return
        self._roster_synced = (channel, requested, self.clock())
        data = await read_forum(self.client, int(channel), self.clock())
        data["channel_id"] = channel
        write_json(self.folder / ROSTER_FORUM_FILE, data)
        log.info("7.62 forum synced: %s posts", len(data["threads"]))

    def _unlink(self, user: str) -> bool:
        try:
            with links_lock(self.folder):
                links = read_json(self.folder / LINKS_FILE)
                if user in links:
                    del links[user]
                    write_json(self.folder / LINKS_FILE, links)
        except Timeout:
            return False
        return True

    async def handle(self, request: dict) -> tuple[bool, str]:
        if self.board is None and request["action"] != "unlink":
            return False, "The site board is off on every server."
        links = read_json(self.folder / LINKS_FILE)
        link = links.get(request["user"])
        if request["action"] == "unlink":
            if not await asyncio.to_thread(self._unlink, request["user"]):
                return False, "The panel is busy. Try again in a few seconds."
            return True, "Your Discord account is no longer linked."
        guild = self.client.get_guild(int(request["guild_id"]))
        if not isinstance(link, dict) or not str(link.get("discord_id", "")).isdigit():
            web_name = web_member(request)
            if web_name is None:
                return False, "Link your Discord account first (Account → Discord)."
            if guild is None:
                return False, "The bot is not on that Discord server."
            log.info("Panel action %s by %s (no Discord link)", request["action"], request["user"])
            return await self.board.web_action(str(guild.id), web_name, request)
        if guild is None:
            return False, "The bot is not on that Discord server."
        try:
            member = guild.get_member(int(link["discord_id"])) or await guild.fetch_member(
                int(link["discord_id"])
            )
        except discord.NotFound:
            return False, "Your Discord account is not a member of that server."
        except discord.HTTPException:
            return False, "Discord did not answer. Try again in a moment."
        log.info("Panel action %s by %s", request["action"], request["user"])
        return await self.board.web_action(str(guild.id), member, request)


@dataclass(frozen=True)
class WebMember:
    """A panel account without Discord (role Site runner): it acts on the board under the
    name from its panel profile. Its ID never looks like a Discord ID."""

    id: str
    display_name: str


WEB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{1,31}")


def web_member(request: dict) -> WebMember | None:
    """The stand-in the panel asked for with `as_name`; the panel checked the role."""
    name = request.get("as_name")
    if not isinstance(name, str) or not BOARD_NAME.fullmatch(name):
        return None
    # `as_id`: the account's first login, so a renamed account keeps its stats.
    web_id = request.get("as_id")
    if not isinstance(web_id, str) or not WEB_ID.fullmatch(web_id):
        web_id = request["user"]
    return WebMember(id=WEB_ID_PREFIX + web_id, display_name=name)


MAX_FORUM_THREADS = 50
MAX_FORUM_MESSAGES = 100
MAX_FORUM_TEXT = 200_000


def _forum_error(text: str, now: float) -> dict:
    return {"fetched_at": int(now), "threads": [], "error": text}


async def read_forum(client, channel_id: int, now: float) -> dict:
    """Titles and text of the posts in a Discord forum (or of a text channel's messages)."""
    try:
        channel = client.get_channel(channel_id) or await client.fetch_channel(channel_id)
    except discord.NotFound:
        return _forum_error("The bot cannot find that channel. Check the ID.", now)
    except discord.Forbidden:
        return _forum_error(
            "The bot may not see that channel. Give it View Channel and Read Message History.", now
        )
    threads = []
    if isinstance(channel, discord.ForumChannel):
        # The thread cache is empty without a gateway connection (wabot-cli), so the
        # open posts come from the guild's active threads over REST as well.
        sources, failed = list(channel.threads), []
        try:
            for thread in await channel.guild.active_threads():
                if thread.parent_id == channel.id:
                    sources.append(thread)
        except discord.HTTPException as exc:
            failed.append(exc)
        try:
            async for thread in channel.archived_threads(limit=MAX_FORUM_THREADS):
                sources.append(thread)
        except discord.HTTPException as exc:
            failed.append(exc)
        if not sources and failed:
            return _forum_error(
                "The bot may not read that forum's posts. Give it View Channel and Read Message History.",
                now,
            )
    elif isinstance(channel, (discord.TextChannel, discord.Thread)):
        sources = [channel]
    else:
        return _forum_error("That channel is not a forum or a text channel.", now)
    seen, empty, total = set(), 0, 0
    for source in sources[:MAX_FORUM_THREADS]:
        if source.id in seen:
            continue
        seen.add(source.id)
        lines = []
        writer = None  # who wrote the post: replies of other people are not the post
        try:
            async for message in source.history(limit=MAX_FORUM_MESSAGES, oldest_first=True):
                # Thread renames and other system messages carry the new title as text.
                kind = getattr(message, "type", discord.MessageType.default)
                if kind not in (discord.MessageType.default, discord.MessageType.reply):
                    continue
                # Only the post's author (2026-12-04): a pilot's "yooo its me" with a GIF
                # link under a forum post showed up on the site as part of the pack list.
                # A plain text channel is a list many people write in: all of it counts.
                author = getattr(getattr(message, "author", None), "id", None)
                if writer is None and not isinstance(source, discord.TextChannel):
                    owner = getattr(source, "owner_id", None)
                    writer = owner if type(owner) is int else author
                if writer is not None and type(author) is int and author != writer:
                    continue
                if message.content:
                    lines.append(message.content)
                elif not message.embeds and not message.attachments:
                    empty += 1
        except discord.Forbidden:
            return _forum_error("The bot may not read that channel's history.", now)
        text = "\n".join(lines)[: MAX_FORUM_TEXT - total]
        total += len(text)
        threads.append(
            {"id": str(source.id), "title": getattr(source, "name", "") or "", "text": text}
        )
    error = None
    if not threads:
        error = "The bot sees the forum but finds no posts in it."
    elif empty and not any(thread["text"] for thread in threads):
        error = (
            "Discord gave the posts without their text. Turn on Message Content Intent "
            "for the bot in the Discord Developer Portal (Bot page)."
        )
    return {"fetched_at": int(now), "threads": threads, "error": error}


def register_link_command(tree: app_commands.CommandTree, bridge: PanelBridge, guilds) -> None:
    @app_commands.describe(code="The code from the web panel (Account → Discord)")
    async def link(interaction: discord.Interaction, code: str) -> None:
        # The file locks may wait up to 5 s each: answer Discord first and wait for
        # them off the event loop (audit 5, 5B-4).
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = await asyncio.to_thread(
            bridge.link,
            interaction.user.id,
            interaction.user.display_name,
            str(interaction.guild_id),
            code,
        )
        await interaction.followup.send(text, ephemeral=True)

    command = app_commands.Command(
        name="link",
        description="Link your Discord account to your Wabot web panel account.",
        callback=link,
    )
    command.guild_only = True
    tree.add_command(command, guilds=guilds)
