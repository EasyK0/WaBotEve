"""The web panel's Live chat shared with Discord channels (1.17.0).

Like the other panel <-> bot work, it goes through files in the panel folder:

- `discord-chat-out/<n>.json` (panel writes, bot deletes): a Live chat message was
  sent, edited or removed on the web. The bot posts it through a webhook in every chat
  channel, under the person's name (and Discord avatar when the account is linked).
- `discord-chat-in/<n>.json` (bot writes, panel deletes): a message was written, edited
  or removed in a chat channel on Discord. A photo comes next to it as `<n>.img`.
- `discord-chat-map.json` (bot only): panel message ID ("map:<id>" in the Map chat) -> its
  Discord messages, so edits, removals and Discord replies find each other.

Each event names its `room`: "live" (1.17.0) or "map" (1.17.1); a chat channel belongs to
one of them. A map ping goes to Discord as an English card (2026-12-20; one line before)
with a button per quick answer; a click comes back as an "answer" event and the panel
sends the card again with the answers on it as an "edit".

A message written on Discord comes back out of the panel with `origin`, so the bot copies
it to the other chat channels too, never to the one it came from. Messages from webhooks
and bots are never read, so nothing goes round in a loop.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import discord

from wabot import panel_map
from wabot.desktop_support import atomic_write
from wabot.panel_core import KLIPY_FILE
from wabot.panel_link import CHAT_AVATARS_DIR, LINKS_FILE, read_json, write_json

log = logging.getLogger(__name__)

OUT_DIR = "discord-chat-out"
IN_DIR = "discord-chat-in"
MAP_FILE = "discord-chat-map.json"
# Waiting files older than this are dropped: the bot (or the panel) was off.
EVENT_SECONDS = 2 * 60
ORPHAN_SECONDS = 60  # a photo with no message this long is removed
EVENTS_PER_ROUND = 20
MAP_KEEP = 600
# Ping cards stay editable for as long as the panel keeps their message (its 500).
CARD_KEEP = 500
TEXT_MAX = 500  # the panel's own limit for a chat message
IMAGE_MAX_BYTES = 2 * 1024 * 1024
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")
# GIFs (2026-12-15): a GIF file, or a GIF link from these sites, is downloaded by the bot and
# kept by the panel like a photo. A GIF from Klipy is never copied (its rules forbid that): only
# its address goes to the panel and the page loads it from Klipy, whatever its size.
GIF_MAX_BYTES = 6 * 1024 * 1024
GIF_HOSTS = re.compile(
    r"(cdn\.discordapp\.com|media\.discordapp\.net|tenor\.com|[a-z0-9-]+\.tenor\.com"
    r"|giphy\.com|[a-z0-9-]+\.giphy\.com|klipy\.com?|[a-z0-9-]+\.klipy\.com)"
)
GIF_LINK = re.compile(r"https://[^\s<>]+")


def gif_address(link: str) -> str | None:
    """Where the GIF file behind a link is; None when the link is not a GIF we fetch."""
    parts = urlsplit(link)
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.port or not GIF_HOSTS.fullmatch(host):
        return None
    if parts.path.lower().endswith((".gif", ".webp")):  # WebP: Klipy's moving picture
        return link
    if host == "tenor.com" and re.fullmatch(r"(/[a-z-]+)?/view/[\w%-]+-[0-9]+", parts.path):
        return f"https://tenor.com{parts.path}.gif"
    found = re.fullmatch(r"/gifs/(?:[\w%-]+-)?([A-Za-z0-9]+)", parts.path)
    if host == "giphy.com" and found:
        return f"https://media.giphy.com/media/{found[1]}/giphy-downsized.gif"  # at most 2 MB
    return None


async def fetch_gif(link: str) -> bytes | None:
    """The GIF behind a link: only from GIF_HOSTS (also after a redirect), only a real GIF,
    at most GIF_MAX_BYTES, within 15 seconds."""
    import aiohttp

    address = gif_address(link)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            for _ in range(4):
                if address is None:
                    return None
                async with session.get(address, allow_redirects=False) as answer:
                    if answer.status in (301, 302, 303, 307, 308):
                        address = urljoin(address, answer.headers.get("Location", ""))
                        parts = urlsplit(address)
                        if parts.scheme != "https" or not GIF_HOSTS.fullmatch(parts.hostname or ""):
                            return None
                        continue
                    if answer.status != 200 or (answer.content_length or 0) > GIF_MAX_BYTES:
                        return None
                    data = await answer.content.read(GIF_MAX_BYTES + 1)
                    while len(data) <= GIF_MAX_BYTES and (more := await answer.content.read(65536)):
                        data += more
                    webp = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
                    if len(data) > (IMAGE_MAX_BYTES if webp else GIF_MAX_BYTES):
                        return None
                    if not webp and data[:6] not in (b"GIF87a", b"GIF89a"):
                        return None
                    return data
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None
    return None


SALUTE = "\U0001fae1"  # the panel's "o7" reaction on Discord
WEBHOOK_NAME = "WaBot chat"
QUOTE_MAX = 90
EVENT_NAME = re.compile(r"[0-9]{15}-[0-9a-f]{8}\.json")
USER_MENTION = re.compile(r"<@!?([0-9]{1,20})>")
# Each folder has one writer: this keeps its events in order within one millisecond.
_SEQUENCE = itertools.count(secrets.randbelow(2**31))


def write_event(folder: Path, event: dict, clock=time.time, image: bytes | None = None) -> str:
    """Saves one event; the names sort in the order they were written."""
    name = f"{int(clock() * 1000):015d}-{next(_SEQUENCE) % 2**32:08x}"
    if image is not None:
        atomic_write(folder / f"{name}.img", image)
        event = {**event, "image_file": f"{name}.img"}
    atomic_write(folder / f"{name}.json", json.dumps(event, ensure_ascii=False).encode())
    return name


def waiting_events(folder: Path, clock=time.time, read=True) -> list[tuple[Path, dict]]:
    """The events in the order they were written; old ones are removed unread
    (with `read=False` only that: the panel tidies what a stopped bot left)."""
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.json")):
        if not EVENT_NAME.fullmatch(path.name):
            continue
        if clock() - int(path.name[:15]) / 1000 > EVENT_SECONDS:
            drop_event(path)
            continue
        if not read:
            continue
        found.append((path, read_json(path)))
        if len(found) >= EVENTS_PER_ROUND:
            break
    for path in folder.glob("*.img"):  # a photo whose message is gone
        # The writer saves the photo a moment before its message: only a photo that has
        # waited a minute alone is an orphan (audit 2026-12-16, photos went missing).
        try:
            orphan = clock() - int(path.name[:15]) / 1000 > ORPHAN_SECONDS
        except ValueError:
            orphan = True
        if orphan and not path.with_suffix(".json").exists():
            path.unlink(missing_ok=True)
    return found


def drop_event(path: Path) -> None:
    path.unlink(missing_ok=True)
    path.with_suffix(".img").unlink(missing_ok=True)


KILL_COLOUR = 0xF2A93B  # the panel's amber


def short_isk(value) -> str:
    value = float(value or 0)
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= size:
            return f"{value / size:.2f}".rstrip("0").rstrip(".") + unit
    return f"{value:.0f}"


def kill_embed(card: dict, map_url: str | None, now: float) -> discord.Embed:
    """A kill card shared in the map chat (1.29.0), as it shows on Discord."""
    ago = max(0, int((now - card["last"]) // 60))
    fight = max(1, round((card["last"] - card["first"]) / 60))
    line = (
        f"{card['kills']} kill{'s' if card['kills'] != 1 else ''} · ~{card['pilots']} pilots · "
        f"**{short_isk(card['value'])} ISK** lost · last kill "
        + (f"{ago} min ago" if ago else "now")
        + (f" · fight {fight} min" if card["kills"] > 1 else "")
    )
    embed = discord.Embed(
        title=f"{'⚔️ GANG' if card.get('gang') else '☠️ KILLS'} · {card['system'].upper()}",
        description=line,
        colour=KILL_COLOUR,
    )
    if card["ships"]:
        embed.add_field(
            name="What they fly", value="\n".join(f"{n}× {s}" for s, n in card["ships"][:5])
        )
    if card["groups"]:
        embed.add_field(name="Who", value="\n".join(f"{g} ({n})" for g, n in card["groups"]))
    top = card.get("top") or {}
    if top.get("ship"):
        embed.add_field(
            name="Biggest kill",
            value=f"{top['ship']} · {top.get('victim') or '?'}\n"
            f"{short_isk(top.get('value'))} · {top.get('group') or ''}".strip(" ·"),
        )
    links = []
    if map_url:
        links.append(f"[Show on the map]({map_url})")
    if type(card.get("system_id")) is int:
        hour = time.strftime("%Y%m%d%H00", time.gmtime(card["last"]))
        links.append(
            f"[Battle on zKillboard](https://zkillboard.com/related/{card['system_id']}/{hour}/)"
        )
    if links:
        embed.add_field(name="\u200b", value=" · ".join(links), inline=False)
    embed.set_footer(text="WaBotEve · from zKillboard")
    return embed


# The "coming" answer of a ping is green, "Can't come" red, the others grey.
COMING_ANSWERS = ("omw", "joining", "scouting", "taking", "oncomms", "reshipping", "ok")


def ping_embed(card: dict) -> discord.Embed:
    """A map ping as a card on Discord (2026-12-20): who answered what, under it."""
    ping = card["ping"]
    kind = ping.get("kind")
    emoji, _, label = panel_map.PING_TEXT.get(kind, "📡 Ping").partition(" ")
    title = f"{emoji} {label.upper()}" + (f" · {ping['system']}" if ping.get("system") else "")
    embed = discord.Embed(
        title=title,
        description=plain_links(card.get("note") or "") or None,
        colour=panel_map.PING_COLOURS.get(kind, 0x5865F2),
    )
    if ping.get("gate"):
        embed.add_field(name="Gate", value=f"→ {ping['gate']}")
    if ping.get("count"):
        name = "Hostiles" if kind in panel_map.LOUD_PINGS else "Count"
        embed.add_field(name=name, value=f"×{ping['count']}")
    for answer in card.get("answers") or []:
        key = answer.get("key")
        if key not in panel_map.ANSWER_LABELS:
            continue
        names = ", ".join(
            discord.utils.escape_markdown(plain_links(str(n))) for n in answer.get("names") or []
        )
        embed.add_field(
            name=f"{panel_map.ANSWER_EMOJI[key]} {panel_map.ANSWER_LABELS[key]} "
            f"({answer.get('count') or len(answer.get('names') or [])})",
            value=names[:1024] or "\u200b",
            inline=False,
        )
    at = time.strftime("%H:%M", time.gmtime(card.get("at") or 0))
    embed.set_footer(text=f"Cartel Pochven map · {at} EVE")
    return embed


class PingButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"wabot:ping:(?P<room>map):(?P<id>[0-9]{1,12}):(?P<answer>[a-z]{1,12})",
):
    """A quick answer under a ping card; it keeps working after a restart."""

    def __init__(self, room: str, panel_id: int, answer: str) -> None:
        if answer in COMING_ANSWERS:
            style = discord.ButtonStyle.success
        elif answer == "cant":
            style = discord.ButtonStyle.danger
        else:
            style = discord.ButtonStyle.secondary
        super().__init__(
            discord.ui.Button(
                label=panel_map.ANSWER_LABELS.get(answer, answer),
                emoji=panel_map.ANSWER_EMOJI.get(answer),
                style=style,
                custom_id=f"wabot:ping:{room}:{panel_id}:{answer}",
            )
        )
        self.room, self.panel_id, self.answer = room, panel_id, answer

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        if match["answer"] not in panel_map.ANSWER_LABELS:
            raise ValueError("Unknown answer")
        return cls(match["room"], int(match["id"]), match["answer"])

    async def callback(self, interaction: discord.Interaction) -> None:
        chat = getattr(interaction.client, "_chat", lambda: None)()
        if chat is None or not chat.on_answer(interaction, self.room, self.panel_id, self.answer):
            await interaction.response.send_message(
                "This answer could not be passed to the map. Try again on the site.",
                ephemeral=True,
            )
            return
        # The card itself changes when the panel has the answer, a few seconds later.
        label = panel_map.ANSWER_LABELS.get(self.answer, self.answer)
        await interaction.response.send_message(
            f"Sent: {label}. The card updates in a few seconds.", ephemeral=True
        )


def ping_view(room: str, panel_id: int, ping: dict, map_url) -> discord.ui.View:
    """The answer buttons of a ping card, and a link to the map."""
    view = discord.ui.View(timeout=None)
    for answer in panel_map.answers_for(ping)[:4]:
        view.add_item(PingButton(room, panel_id, answer))
    if isinstance(map_url, str) and map_url.startswith(("https://", "http://")):
        view.add_item(discord.ui.Button(label="Map", emoji="🗺️", url=map_url))
    # PingButton (added in bot.py) answers every click, so the view need not be kept in
    # memory for each message: a stopped view is not stored by discord.py.
    view.stop()
    return view


def webhook_name(name: str) -> str:
    """Discord refuses webhook names with "discord" or "clyde" in them. No "(web)" tag:
    everyone shows under the plain name (since 1.17.6)."""
    return (re.sub(r"(?i)discord|clyde", "", name).strip() or "pilot")[:80]


MASKED_LINK = re.compile(r"\[([^\]\n]*)\]\(\s*<?([^)\s>]+)>?\s*\)")


def plain_links(text: str) -> str:
    """[text](address) shows only "text" on Discord, so a web message could hide where a
    link goes: it is sent as "text address" instead (audit 2026-12-16)."""
    return MASKED_LINK.sub(lambda m: f"{m.group(1)} {m.group(2)}".strip(), text)


class DiscordChat:
    """The bot's side: posts web messages on Discord and passes Discord messages back."""

    def __init__(self, client, folder: Path, channels: dict, *, clock=time.time) -> None:
        self.client = client
        self.folder = folder
        self.rooms = dict(channels)  # channel ID -> "live" or "map"
        self.channel_ids = set(self.rooms)
        self.clock = clock
        self.hooks: dict[int, discord.Webhook] = {}
        self.avatars: dict[int, tuple[str | None, float]] = {}  # Discord ID -> (url, when)
        # panel message ID (text) -> {"channel ID": Discord message ID}, plus "origin".
        self.map: dict[str, dict] = read_json(folder / MAP_FILE)

    # Discord -> panel ---------------------------------------------------------

    @staticmethod
    def key(room: str, panel_id) -> str:
        return str(panel_id) if room == "live" else f"{room}:{panel_id}"

    def panel_id(self, channel_id: int, message_id: int) -> int | None:
        for key, sent in self.map.items():
            if sent.get(str(channel_id)) == message_id:
                return int(key.rsplit(":", 1)[-1])
        return None

    def _readable(self, message) -> bool:
        return (
            message.channel.id in self.channel_ids
            and message.webhook_id is None
            and not message.author.bot
        )

    def text_of(self, message) -> tuple[str, dict]:
        """The text for the panel and the names of the people it mentions."""
        text = message.content
        names = {str(user.id): user.display_name for user in message.mentions}
        if message.guild is not None:
            for role in message.role_mentions:
                text = text.replace(f"<@&{role.id}>", f"@{role.name}")
        for channel in message.channel_mentions:
            text = text.replace(f"<#{channel.id}>", f"#{channel.name}")
        text = re.sub(r"<a?:(\w+):[0-9]+>", r":\1:", text)  # server emoji
        return text, names

    async def preview_gif(self, message) -> tuple[bytes | None, str, str]:
        """The moving picture of Discord's preview of a link (it comes a moment after the
        message): a .gif or .webp on one of GIF_HOSTS, from Klipy only its address. What was
        found is noted in the log."""
        fresh = message
        for wait in (2, 3):
            await asyncio.sleep(wait)
            try:
                fresh = await message.channel.fetch_message(message.id)
            except discord.HTTPException as exc:
                log.info("GIF preview could not be read (%s)", type(exc).__name__)
                return None, "", ""
            if fresh.embeds:
                break
        seen = []
        for embed in fresh.embeds:
            for part in (embed.thumbnail, embed.image, embed.video):
                address = getattr(part, "url", None)
                if not address:
                    continue
                parts = urlsplit(address)
                seen.append(f"{embed.type} {parts.hostname}{Path(parts.path).suffix}")
                if KLIPY_FILE.fullmatch(address):
                    return None, embed.url or "", address
                if gif_address(address) == address and (image := await fetch_gif(address)):
                    return image, embed.url or "", address
        log.info("GIF preview without a picture to keep: %s", ", ".join(seen) or "no preview")
        return None, "", ""

    async def save_avatar(self, author) -> None:
        """The writer's Discord picture for the panel, refreshed at most once a day."""
        folder = self.folder / CHAT_AVATARS_DIR
        path = folder / f"{author.id}.png"
        try:
            if path.is_file() and self.clock() - path.stat().st_mtime < 86400:
                return
            data = await author.display_avatar.replace(size=128, format="png").read()
        except (discord.HTTPException, ValueError, OSError):
            return
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 512 * 1024:
            return
        atomic_write(path, data)
        for old in folder.glob("*.png"):  # people who stopped writing
            if self.clock() - old.stat().st_mtime > 30 * 86400:
                old.unlink(missing_ok=True)

    async def on_message(self, message) -> None:
        if not self._readable(message):
            return
        await self.save_avatar(message.author)
        text, names = self.text_of(message)
        image, source = None, ""
        for attachment in message.attachments:
            if image is None and (
                (attachment.content_type in IMAGE_TYPES and attachment.size <= IMAGE_MAX_BYTES)
                or (attachment.content_type == "image/gif" and attachment.size <= GIF_MAX_BYTES)
            ):
                try:
                    image = await attachment.read()
                    continue
                except discord.HTTPException:
                    pass
            text = f"{text}\n{attachment.url}".strip()  # files the panel does not keep
        if image is None:  # a GIF sent as a link (Tenor, Giphy, a .gif file on Discord)
            links = [
                link
                for link in GIF_LINK.findall(text)[:2]
                if GIF_HOSTS.fullmatch(urlsplit(link).hostname or "")
            ]
            for link in links:
                klipy = KLIPY_FILE.fullmatch(link)
                if klipy or (gif_address(link) and (image := await fetch_gif(link))):
                    source = gif_address(link)
                    text = text.replace(link, "", 1).strip()
                    break
            if not source and links:  # Klipy and others: Discord's own preview knows the file
                image, page, source = await self.preview_gif(message)
                if source:
                    text = text.replace(page if page in text else links[0], "", 1).strip()
        if not text and image is None and not source:
            return
        if len(text) > TEXT_MAX:
            text = text[: TEXT_MAX - 1] + "…"
        reply = None
        if message.reference is not None and message.reference.message_id:
            reply = self.panel_id(message.channel.id, message.reference.message_id)
        write_event(
            self.folder / IN_DIR,
            {
                "op": "send",
                "room": self.rooms[message.channel.id],
                "channel": str(message.channel.id),
                "message": str(message.id),
                "discord_id": str(message.author.id),
                "name": message.author.display_name,
                "text": text,
                "names": names,
                "reply_to": reply,
                "gif": source,
            },
            self.clock,
            image,
        )

    def on_edit(self, payload) -> None:
        data = payload.data
        if payload.channel_id not in self.channel_ids or data.get("webhook_id"):
            return
        if (data.get("author") or {}).get("bot") or not isinstance(data.get("content"), str):
            return
        panel_id = self.panel_id(payload.channel_id, payload.message_id)
        if panel_id is None:
            return
        names = {
            str(user["id"]): user.get("global_name") or user.get("username") or "someone"
            for user in data.get("mentions") or []
            if isinstance(user, dict) and "id" in user
        }
        text = re.sub(r"<a?:(\w+):[0-9]+>", r":\1:", data["content"])[:TEXT_MAX]
        write_event(
            self.folder / IN_DIR,
            {
                "op": "edit",
                "room": self.rooms[payload.channel_id],
                "id": panel_id,
                "text": text,
                "names": names,
            },
            self.clock,
        )

    def on_reaction(self, payload, on: bool) -> None:
        """A person's reaction on Discord goes to the same message on the panel."""
        if payload.channel_id not in self.channel_ids or payload.user_id == self.client.user.id:
            return
        if payload.emoji.id is not None or (payload.member is not None and payload.member.bot):
            return  # server emoji have no picture on the panel
        panel_id = self.panel_id(payload.channel_id, payload.message_id)
        if panel_id is None:
            return
        emoji = payload.emoji.name
        write_event(
            self.folder / IN_DIR,
            {
                "op": "react",
                "room": self.rooms[payload.channel_id],
                "id": panel_id,
                "emoji": "o7" if emoji == SALUTE else emoji,
                "on": on,
                "discord_id": str(payload.user_id),
                "name": payload.member.display_name if payload.member is not None else "",
            },
            self.clock,
        )

    def on_answer(self, interaction, room: str, panel_id: int, answer: str) -> bool:
        """A button under a ping card was clicked: the panel counts the answer."""
        if self.rooms.get(interaction.channel_id) != room:
            return False
        user = interaction.user
        try:
            write_event(
                self.folder / IN_DIR,
                {
                    "op": "answer",
                    "room": room,
                    "id": panel_id,
                    "answer": answer,
                    "discord_id": str(user.id),
                    "name": user.display_name,
                },
                self.clock,
            )
        except OSError as exc:
            log.warning("Ping answer not passed to the panel (%s)", type(exc).__name__)
            return False
        return True

    def on_delete(self, channel_id: int, message_id: int) -> None:
        """Only the writer's own message counts: the bot's copies are removed by the bot."""
        if channel_id not in self.channel_ids:
            return
        room = self.rooms[channel_id]
        panel_id = self.panel_id(channel_id, message_id)
        if panel_id is None:
            return
        if self.map[self.key(room, panel_id)].get("origin") == str(channel_id):
            write_event(
                self.folder / IN_DIR, {"op": "delete", "room": room, "id": panel_id}, self.clock
            )

    # Panel -> Discord ---------------------------------------------------------

    async def hook(self, channel_id: int) -> discord.Webhook | None:
        if channel_id in self.hooks:
            return self.hooks[channel_id]
        channel = self.client.get_channel(channel_id)
        if channel is None:
            return None
        try:
            hooks = await channel.webhooks()
            found = next(
                (
                    h
                    for h in hooks
                    if h.name == WEBHOOK_NAME and h.user and h.user.id == self.client.user.id
                ),
                None,
            )
            if found is None:
                found = await channel.create_webhook(name=WEBHOOK_NAME)
        except discord.HTTPException as exc:
            log.warning("No chat webhook in channel %s (%s)", channel_id, type(exc).__name__)
            return None
        self.hooks[channel_id] = found
        return found

    async def _avatar(self, event: dict, links: dict) -> str | None:
        """The Discord picture of the writer, when they have a Discord account."""
        user = str(event.get("user") or "")
        link = links.get(user)
        discord_id = link.get("discord_id") if isinstance(link, dict) else None
        if discord_id is None and user.startswith("discord:"):
            discord_id = user[len("discord:") :]
        if not str(discord_id).isdigit():
            return None
        # The bot keeps no member list, so someone who has not written lately is not in
        # its cache (1.17.5): ask Discord once a day.
        url, at = self.avatars.get(int(discord_id), (None, -1e9))
        if self.clock() - at > 86400:
            member = self.client.get_user(int(discord_id))
            try:
                if member is None:
                    member = await self.client.fetch_user(int(discord_id))
            except discord.HTTPException:
                member = None
            url = member.display_avatar.url if member else None
            self.avatars[int(discord_id)] = (url, self.clock())
        return url

    def content(self, event: dict) -> str:
        text = plain_links(event.get("text") or "")
        reply = event.get("reply")
        if isinstance(reply, dict):
            quote = (reply.get("text") or "📷").replace("\n", " ")[:QUOTE_MAX]
            text = f"> **{plain_links(reply.get('name', '?'))}**: {plain_links(quote)}\n{text}"
        if event.get("gif"):  # Discord shows a GIF from Klipy by its address
            text = f"{text}\n{event['gif']}".strip()
        return text[:2000]

    async def send_out(self) -> None:
        events = waiting_events(self.folder / OUT_DIR, self.clock)
        if not events:
            return
        for path, event in events:
            try:
                await self._send(event)
            except (discord.HTTPException, OSError, ValueError) as exc:
                log.warning("Chat message not copied to Discord (%s)", type(exc).__name__)
            drop_event(path)
        self._save_map()

    async def _send(self, event: dict) -> None:
        ops = ("send", "edit", "delete", "react")
        if event.get("op") not in ops or type(event.get("id")) is not int:
            return
        room = event.get("room", "live")
        if room not in ("live", "map"):
            return
        if event["op"] == "react":
            # The bot's own reaction stands for everyone who reacted on the web.
            emoji = SALUTE if event.get("emoji") == "o7" else str(event.get("emoji"))
            for key, message_id in self.map.get(self.key(room, event["id"]), {}).items():
                channel = self.client.get_channel(int(key)) if key.isdigit() else None
                if channel is None:
                    continue
                message = channel.get_partial_message(message_id)
                if event.get("on"):
                    await message.add_reaction(emoji)
                else:
                    await message.remove_reaction(emoji, self.client.user)
            return
        sent = self.map.setdefault(self.key(room, event["id"]), {})
        if event["op"] == "send" and room == "map" and isinstance(event.get("card"), dict):
            sent["card"] = True  # kept longer than other messages (_save_map)
        origin = event.get("origin") or {}
        if event.get("op") == "send" and origin:
            sent["origin"] = str(origin.get("channel"))
            sent[sent["origin"]] = int(origin.get("message"))
        # Only the panel sets "everyone", and only for EVERYONE_PINGS in the Map chat: a person
        # typing @everyone on the web never pings anyone.
        allowed = discord.AllowedMentions(
            everyone=event.get("everyone") is True and room == "map",
            roles=False,
            users=[
                discord.Object(id=int(i)) for i in USER_MENTION.findall(event.get("text") or "")
            ],
        )
        links = read_json(self.folder / LINKS_FILE)
        channels = sorted(c for c, r in self.rooms.items() if r == room)
        if not channels:
            log.warning("No Discord channel is set for the %s chat; restart the bot", room)
        for channel_id in channels:
            key = str(channel_id)
            if key == sent.get("origin"):
                if event.get("op") == "delete":  # removed on the web: the original goes too
                    channel = self.client.get_channel(channel_id)
                    if channel is not None and key in sent:
                        try:
                            await channel.get_partial_message(sent[key]).delete()
                        except discord.HTTPException:
                            pass
                continue
            try:
                await self._to_channel(channel_id, key, event, sent, links, allowed)
            except (discord.HTTPException, OSError) as exc:
                # One channel failing does not stop the copy to the others.
                log.warning("Chat message not copied to channel %s (%s)", key, type(exc).__name__)

    async def _to_channel(self, channel_id, key, event, sent, links, allowed) -> None:
        """Sends one event to one channel. A webhook someone deleted in Discord stayed
        cached until the bot restarted, so every web message failed (audit 2026-12-16):
        now the bot makes a new one and tries again, and a Discord server error gets
        one more try."""
        for attempt in range(3):
            try:
                await self._through_hook(channel_id, key, event, sent, links, allowed)
                return
            except discord.NotFound:
                if attempt or event.get("op") == "delete":
                    raise
                self.hooks.pop(channel_id, None)
            except discord.DiscordServerError:
                if attempt == 2:
                    raise
                await asyncio.sleep(2)

    async def _through_hook(self, channel_id, key, event, sent, links, allowed) -> None:
        room = event.get("room", "live")
        hook = await self.hook(channel_id)
        if hook is None:
            return
        if event.get("op") == "send":
            avatar = await self._avatar(event, links)
            own = event.get("avatar_url")  # the picture from the web panel (1.17.3)
            if isinstance(own, str) and own.startswith("https://"):
                avatar = own
            kwargs = {}
            if event.get("image"):
                images = "chat-images" if room == "live" else "map-chat-images"
                image = self.folder / images / Path(str(event["image"])).name
                if image.is_file():
                    kwargs["file"] = discord.File(image)
            text = self.content(event)
            if isinstance(event.get("kill"), dict) and room == "map":
                try:
                    kwargs["embed"] = kill_embed(event["kill"], event.get("map_url"), self.clock())
                except (KeyError, TypeError, ValueError):
                    pass  # an odd card goes as its text only
            kwargs.update(self._ping_card(event, room))
            if not text and "file" not in kwargs and "embed" not in kwargs:
                return
            message = await hook.send(
                text,
                username=webhook_name(str(event.get("name") or "?")),
                avatar_url=avatar,
                allowed_mentions=allowed,
                wait=True,
                **kwargs,
            )
            sent[key] = message.id
            if allowed.everyone and not message.mention_everyone:
                await self._everyone_reply(channel_id, key, message, sent)
        elif key in sent and event.get("op") == "edit":
            await hook.edit_message(
                sent[key],
                content=self.content(event),
                allowed_mentions=allowed,
                **self._ping_card(event, room),
            )
        elif key in sent and event.get("op") == "delete":
            try:
                await hook.delete_message(sent[key])
            except discord.NotFound:
                pass
            reply = sent.get(f"everyone:{key}")
            channel = self.client.get_channel(channel_id) if reply else None
            if channel is not None:
                try:
                    await channel.get_partial_message(reply).delete()
                except discord.HTTPException:
                    pass

    @staticmethod
    def _ping_card(event: dict, room: str) -> dict:
        """The embed and buttons of a ping card (2026-12-20); nothing for other messages."""
        card = event.get("card")
        if room != "map" or not isinstance(card, dict):
            return {}
        try:
            embed = ping_embed(card)
            view = ping_view(room, event["id"], card["ping"], event.get("map_url"))
        except (KeyError, TypeError, ValueError, AttributeError):
            return {}
        return {"embed": embed, "view": view}

    async def _everyone_reply(self, channel_id, key, message, sent) -> None:
        """A webhook pings @everyone only when the channel's @everyone role may do that,
        which most servers forbid. Then the bot, which usually may, answers the ping with
        a short @everyone of its own."""
        channel = self.client.get_channel(channel_id)
        guild = getattr(channel, "guild", None)
        if guild is None or not channel.permissions_for(guild.me).mention_everyone:
            log.warning(
                "A map ping in channel %s could not ping @everyone: give the bot "
                "Mention @everyone there",
                key,
            )
            return
        reply = await channel.send(
            "@everyone",
            reference=message,
            mention_author=False,
            allowed_mentions=discord.AllowedMentions(everyone=True, users=False, roles=False),
        )
        sent[f"everyone:{key}"] = reply.id

    def _save_map(self) -> None:
        if len(self.map) > MAP_KEEP:  # the newest stay (they were added last)
            items = list(self.map.items())
            keep = {k for k, _ in items[-MAP_KEEP:]}
            keep.update([k for k, v in items if v.get("card")][-CARD_KEEP:])
            self.map = {k: v for k, v in items if k in keep}
        write_json(self.folder / MAP_FILE, self.map)
