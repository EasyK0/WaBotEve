"""The bot service: status, start / stop / restart, its log and its settings."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import time
from pathlib import Path

from aiohttp import web

from wabot import __version__
from wabot.desktop_support import (
    atomic_write,
    json_bytes,
    read_config,
    validate_config,
)
from wabot.panel_core import PANEL_ACCESS, error, json_body
from wabot.panel_routes_page import page_build
from wabot.servers import FEATURES, ServerSettings, SiteBoardSettings

CONTROL_SECONDS = 10  # start / stop / restart: one request at a time, 10 s apart
# A request the root helper has not taken after this long is stale (helper stopped or broken):
# it no longer blocks new requests and admins see it (audit 3).
CONTROL_STALE_SECONDS = 60
STATUS_CACHE_SECONDS = 5  # systemctl show: one call every 5 s for everyone (audit 3, M11)
LOG_TAIL_BYTES = 64 * 1024
LOG_CHUNK_BYTES = 256 * 1024
CONTROL_ACTIONS = ("start", "stop", "restart")
STATUS_PROPERTIES = (
    "ActiveState",
    "SubState",
    "ActiveEnterTimestamp",
    "NRestarts",
    "MainPID",
    "LoadState",
)


# Settings view -------------------------------------------------------------


def board_view(board: SiteBoardSettings) -> dict:
    return {
        "channel_id": board.channel_id or "",
        # The board channel is stored when everything shares one channel; show it empty.
        "timer_channel_id": "" if board.one_channel else (board.timer_channel_id or ""),
        "kino_role_id": board.kino_role_id or "",
        "niarja_role_id": board.niarja_role_id or "",
        "archee_role_id": board.archee_role_id or "",
        "keep_timer_command": board.keep_timer_command,
        "chat_channel_id": board.chat_channel_id or "",
        "map_chat_channel_id": board.map_chat_channel_id or "",
    }


def settings_view(config: dict) -> dict:
    """What the panel shows: no token, nothing that is not edited here."""
    servers = []
    for item in config.get("servers", []):
        server = ServerSettings.from_json(item)
        servers.append(
            {
                "id": server.guild_id,
                "name": server.name,
                "features": {name: getattr(server, name) for name in FEATURES},
                "site_board": board_view(server.site_board),
            }
        )
    alerts = config.get("alerts") or {}
    return {
        "servers": servers,
        "admin_user_id": alerts.get("admin_user_id") or "",
        "log_channel_id": alerts.get("log_channel_id") or "",
        "list_channel_id": alerts.get("list_channel_id") or "",
        "list_pochven": alerts.get("list_pochven") is True,
    }


def _id(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("IDs must be text.")
    return value.strip() or None


def apply_server(config: dict, guild_id: str, changes: dict) -> dict:
    """Name, feature switches and site board of one server; everything else is kept."""
    if not isinstance(changes, dict):
        raise ValueError("Invalid request.")
    result = copy.deepcopy(config)
    for item in result.get("servers", []):
        if item.get("id") == guild_id:
            break
    else:
        raise ValueError("This server is not in the configuration.")
    if "name" in changes:
        if not isinstance(changes["name"], str):
            raise ValueError("The server name must be text.")
        if any(not c.isprintable() for c in changes["name"]):
            raise ValueError("The server name cannot have line breaks or control characters.")
        item["name"] = changes["name"].strip()
    if "features" in changes:
        features = changes["features"]
        if not isinstance(features, dict) or set(features) - set(FEATURES):
            raise ValueError("Unknown feature.")
        if any(type(value) is not bool for value in features.values()):
            raise ValueError("Feature switches must be on or off.")
        item["features"] = {**item.get("features", {}), **features}
    if "site_board" in changes:
        board = changes["site_board"]
        if not isinstance(board, dict):
            raise ValueError("Invalid site board settings.")
        keep = board.get("keep_timer_command", False)
        if type(keep) is not bool:
            raise ValueError("The /timer switch must be on or off.")
        channel = _id(board.get("channel_id"))
        old_channel = (item.get("site_board") or {}).get("channel_id")
        # The board runs only with Respawn timers on: a new board channel without them
        # would be saved and do nothing (tester report 2026-12-21).
        if channel and channel != old_channel and not item.get("features", {}).get("timers"):
            raise ValueError(
                "The site board needs Respawn timers on: tick them or leave the board "
                "channel empty."
            )
        settings = SiteBoardSettings(
            channel_id=channel,
            timer_channel_id=_id(board.get("timer_channel_id")),
            kino_role_id=_id(board.get("kino_role_id")),
            niarja_role_id=_id(board.get("niarja_role_id")),
            archee_role_id=_id(board.get("archee_role_id")),
            keep_timer_command=keep,
            chat_channel_id=_id(board.get("chat_channel_id")),
            map_chat_channel_id=_id(board.get("map_chat_channel_id")),
        )
        item["site_board"] = settings.to_json()
    return validate_config(result)


def apply_admin(config: dict, admin_user_id, channels: dict | None = None) -> dict:
    """The alerts admin and, when given, the two alert channels; a missing one is kept.
    With `channels` (the request), the admin ID too is kept when its key is missing."""
    result = copy.deepcopy(config)
    alerts = dict(result.get("alerts") or {})
    if channels is None or "admin_user_id" in channels:
        alerts["admin_user_id"] = _id(admin_user_id)
    for name in ("log_channel_id", "list_channel_id"):
        if channels and name in channels:
            alerts[name] = _id(channels[name])
    if channels and "list_pochven" in channels:
        if type(channels["list_pochven"]) is not bool:
            raise ValueError("The 7.62 in Pochven switch must be on or off.")
        alerts["list_pochven"] = channels["list_pochven"]
    result["alerts"] = alerts
    return validate_config(result)


# Bot service ---------------------------------------------------------------


async def systemctl_show(service: str) -> dict:
    process = await asyncio.create_subprocess_exec(
        "systemctl",
        "show",
        service,
        "--property=" + ",".join(STATUS_PROPERTIES),
        "--timestamp=utc",  # "Running since" in EVE time, not the server's zone
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=10)
    except (TimeoutError, asyncio.CancelledError):
        # A hung systemctl must not stay behind, one per status call (audit 3, M11).
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(process.wait(), timeout=2)
        raise
    values = {}
    for line in output.decode("utf-8", "replace").splitlines():
        key, _, value = line.partition("=")
        values[key] = value
    return values


def read_log(path: Path, offset: int | None, file: str | None = None) -> dict:
    """New log text after `offset`, or the end of the log when `offset` is None."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return {"text": "", "offset": 0, "reset": True}
    size, same = info.st_size, f"{info.st_dev}-{info.st_ino}"
    # First call, or the log was rotated (a new file, even one that grew past the offset).
    reset = offset is None or offset > size or (file is not None and file != same)
    start = max(0, size - LOG_TAIL_BYTES) if reset else offset
    with path.open("rb") as stream:
        stream.seek(start)
        data = stream.read(min(size - start, LOG_CHUNK_BYTES))
    if reset and start > 0:
        # Start at a whole line.
        newline = data.find(b"\n")
        data = data[newline + 1 :] if newline >= 0 else b""
    return {
        "text": data.decode("utf-8", "replace"),
        "offset": start + len(data),
        "reset": reset,
        "file": same,
    }


class BotRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    # Status, control and logs

    async def _service_status(self) -> dict:
        """systemctl show, at most once every STATUS_CACHE_SECONDS for everyone together;
        requests that come while it runs wait for the same call (audit 3, M11)."""
        cached = getattr(self, "_status_cache", None)
        if cached is not None and self.clock() - cached[0] < STATUS_CACHE_SECONDS:
            return cached[1]
        running = getattr(self, "_status_task", None)
        if running is None or running.done():

            async def ask() -> dict:
                try:
                    values = await self.show_status(self.service)
                except Exception:
                    values = {}
                values = values if isinstance(values, dict) else {}
                self._status_cache = (self.clock(), values)
                return values

            running = self._status_task = asyncio.ensure_future(ask())
        return await asyncio.shield(running)

    async def status(self, request: web.Request) -> web.Response:
        if request[PANEL_ACCESS][0] is not None and getattr(self, "_status_cache", None):
            # Everyone but admins only needs the state: the last known one is enough while
            # a fresh one is fetched in the background.
            values = self._status_cache[1]
            if self.clock() - self._status_cache[0] >= STATUS_CACHE_SECONDS:
                running = getattr(self, "_status_task", None)
                if running is None or running.done():
                    self._status_refresh = asyncio.ensure_future(self._service_status())
        else:
            values = await self._service_status()
        requested, stale = self._control_request()
        body = {
            "version": __version__,
            "page": page_build(),
            "state": values.get("ActiveState", "unknown"),
            "mine": self.own_state(request),
        }
        if request[PANEL_ACCESS][0] is None:  # the service details are for admins (audit 2)
            body.update(
                substate=values.get("SubState", ""),
                since=values.get("ActiveEnterTimestamp", ""),
                restarts=values.get("NRestarts", ""),
                pending=requested,
                pending_stale=stale,
            )
        return web.json_response(body)

    def _control_request(self) -> tuple[str | None, bool]:
        """(the waiting start/stop/restart request or None, whether it waited too long)."""
        try:
            info = self.control_path.stat()
            with self.control_path.open("rb") as stream:
                text = stream.read(32).decode("utf-8", "replace").strip()
        except OSError:
            return None, False
        stale = time.time() - info.st_mtime > CONTROL_STALE_SECONDS
        return (text if text in CONTROL_ACTIONS else "?"), stale

    async def control(self, request: web.Request) -> web.Response:
        action = (await json_body(request)).get("action")
        if action not in CONTROL_ACTIONS:
            return error("Unknown action.", 400)
        # One at a time: a request still waiting, or one sent seconds ago, is not
        # overwritten by quick clicks (audit 2; systemd stops after 5 starts in 10 s).
        # A request nobody took for a minute is stale: it is replaced, not a 429 forever.
        waiting, stale = self._control_request()
        if waiting is not None and stale:
            self.audit(request, f"dropped a stale bot {waiting} request (not taken in time)")
            with contextlib.suppress(OSError):
                self.control_path.unlink()
            waiting = None
        if waiting is not None or self.clock() - getattr(self, "_control_at", -1e9) < (
            CONTROL_SECONDS
        ):
            return error("The bot is still handling the last request. Wait a few seconds.", 429)
        self._control_at = self.clock()
        # A root service watches this file and runs systemctl for the bot service only.
        atomic_write(self.control_path, f"{action}\n".encode())
        self.audit(request, f"bot {action}")
        return web.json_response({"ok": True, "requested": action})

    async def logs(self, request: web.Request) -> web.Response:
        raw = request.query.get("offset")
        try:
            offset = int(raw) if raw not in (None, "") else None
        except ValueError:
            return error("Invalid offset.", 400)
        if offset is not None and offset < 0:
            return error("Invalid offset.", 400)
        file = request.query.get("file") or None
        return web.json_response(await asyncio.to_thread(read_log, self.log_path, offset, file))

    # Settings (admins)

    def _read(self) -> dict:
        return read_config(self.config_path)

    def _write(self, config: dict) -> None:
        atomic_write(self.config_path, json_bytes(config))

    async def settings(self, request: web.Request) -> web.Response:
        try:
            return web.json_response(settings_view(self._read()))
        except (OSError, ValueError) as exc:
            return error(f"The configuration cannot be read: {exc}", 500)

    async def save_server(self, request: web.Request) -> web.Response:
        changes = await json_body(request)
        # Empty or broken JSON changed nothing but said "saved" in the audit (tester report).
        if not set(changes) & {"name", "features", "site_board"}:
            return error("Invalid request.", 400)
        try:
            config = apply_server(self._read(), request.match_info["guild_id"], changes)
        except ValueError as exc:
            return error(str(exc), 400)
        self._write(config)
        self.audit(request, f"saved server {request.match_info['guild_id']}")
        return web.json_response({"ok": True, "settings": settings_view(config)})

    async def save_admin(self, request: web.Request) -> web.Response:
        body = await json_body(request)
        if not set(body) & {"admin_user_id", "log_channel_id", "list_channel_id", "list_pochven"}:
            return error("Invalid request.", 400)
        try:
            config = apply_admin(self._read(), body.get("admin_user_id"), body)
        except ValueError as exc:
            return error(str(exc), 400)
        self._write(config)
        self.audit(request, "saved alert admin and channels")
        return web.json_response({"ok": True, "settings": settings_view(config)})
