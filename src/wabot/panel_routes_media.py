"""Pictures: avatars, chat photos and GIFs."""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from pathlib import Path

import aiohttp
from aiohttp import web

from wabot import panel_chat, panel_link
from wabot.desktop_support import atomic_write
from wabot.panel_core import (
    AUTO_AVATARS,
    AVATAR_RESPONSE,
    CHAT_MAX_TEXT,
    KLIPY_FILE,
    PANEL_PREVIEW,
    PANEL_USER,
    auto_avatar_url,
    clean_chat_text,
    error,
    json_body,
    load_users,
    plain_number,
    save_users,
    valid_username,
)

IMAGE_BYTES_PER_DAY = 100 * 1024 * 1024  # photos one account sends a day
CHAT_IMAGE_MAX_SIDE = 8000  # pixels: a small file can still claim a huge picture (audit 3)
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


class MediaRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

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
        if users[name].get("avatar") != "upload" and not users[name].get("avatar_file"):
            return await self.users(request)  # nothing uploaded: no change, no audit line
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
            mode = (self.store.account(user) or {}).get("avatar")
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
        # The photo may have taken its time: may they still write here?
        if refused := self._chat_guard(request):
            return refused
        if not self._sees_room(name, room):
            return error("Your roles do not open this.", 403)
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
        """{login: [GIF]}, in the database since 2.0.0 (gif-favourites.json before)."""
        path = self.link_folder / GIF_FAVOURITES_FILE
        found = self.store.document("gif-favourites", path, backup=True)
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
        """The Klipy API key for the GIF picker. An empty field keeps the saved key (a second
        Save click turned the picker off, tester report 2026-12-21); {"remove": true} turns
        the picker off."""
        body = await json_body(request)
        remove = body.get("remove") is True
        key = "" if remove else body.get("key")
        if not isinstance(key, str) or (key.strip() and not KLIPY_KEY.fullmatch(key.strip())):
            return error("This does not look like a Klipy API key.", 400)
        if not key.strip() and not remove:
            return await self.gif_key_get(request)  # nothing typed: the saved key stays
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
