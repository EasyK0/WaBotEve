"""Ops dashboard for admins: numbers about the server, the site and its services.

The page itself is the OpsBoard build in panel_static/ops (served at /ops/); it reads
/api/ops every few seconds. Everything here uses the standard library and files the
panel can already read; nothing is sent anywhere.
"""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import logging
import os
import re
import shutil
import socket
import sqlite3
import ssl
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wabot import __version__

LOG = logging.getLogger("wabot.panel")
SAMPLE_SECONDS = 5  # CPU, RAM
SLOW_SECONDS = 30  # response time, people online, saving the day counters
POINTS = 60
DAYS_KEPT = 14
LOG_TAIL_BYTES = 2_000_000
CERT_CACHE_SECONDS = 3600
SERVICES = (
    ("wabot", "Discord bot", "🤖"),
    ("wabot-panel", "Web panel", "🌐"),
    ("caddy", "Caddy / HTTPS", "🔒"),
    ("jobscout", "JobScout", "💼"),
)
OPTIONAL_SERVICES = {"jobscout"}  # shown only where installed
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (ERROR|CRITICAL) (\S+) (.*)$")
AUDIT_LINE = re.compile(r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d):\d\dZ  (\S+)  \S+  (.*)$")


def read_cpu() -> tuple[int, int] | None:
    """(busy, total) jiffies from /proc/stat, None off Linux."""
    try:
        with open("/proc/stat", encoding="ascii") as stream:
            parts = [int(x) for x in stream.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    return sum(parts) - idle, sum(parts)


def read_memory() -> int | None:
    """Used RAM in percent."""
    try:
        with open("/proc/meminfo", encoding="ascii") as stream:
            info = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in stream)}
        return round(100 * (1 - info["MemAvailable"] / info["MemTotal"]))
    except (OSError, ValueError, KeyError, ZeroDivisionError):
        return None


def read_disk(path: str = "/") -> int | None:
    try:
        usage = shutil.disk_usage(path)  # also on Windows (the desktop panel)
        return round(100 * usage.used / (usage.used + usage.free))  # like df
    except (OSError, ZeroDivisionError):
        return None


def read_host() -> dict:
    host = {"name": socket.gethostname()[:40], "os": "", "uptime": None, "load": None}
    with contextlib.suppress(OSError, ValueError, IndexError):
        with open("/etc/os-release", encoding="utf-8") as stream:
            for line in stream:
                if line.startswith("PRETTY_NAME="):
                    host["os"] = line.split("=", 1)[1].strip().strip('"')[:60]
    with contextlib.suppress(OSError, ValueError, IndexError):
        with open("/proc/uptime", encoding="ascii") as stream:
            host["uptime"] = int(float(stream.read().split()[0]))
    with contextlib.suppress(OSError, AttributeError):
        host["load"] = round(os.getloadavg()[0], 2)
    return host


def cert_days(host: str) -> int | None:
    """Days until the HTTPS certificate of `host` expires (blocking, run in a thread)."""
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                not_after = tls.getpeercert()["notAfter"]
        return int((ssl.cert_time_to_seconds(not_after) - time.time()) // 86400)
    except (OSError, ssl.SSLError, KeyError, ValueError):
        return None


def tail_lines(path: Path | None, size: int = LOG_TAIL_BYTES) -> list[str]:
    if path is None:
        return []
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - size))
            return stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


class Ops:
    def __init__(self, panel):
        self.panel = panel
        self.cpu: deque = deque(maxlen=POINTS)
        self.resp: deque = deque(maxlen=POINTS)
        self.online: deque = deque(maxlen=POINTS)
        self.errors_5xx: deque = deque(maxlen=500)  # times of panel answers with status 500
        self._cpu_last = read_cpu()
        self._cert: tuple[float, int | None] = (-1e9, None)
        self._dirty = False
        folder = panel.link_folder
        # The day counters live in the panel database (ops-stats.json before 2.0.0).
        self.stats_path = Path(folder) / "ops-stats.json" if folder else None
        self.days: dict = {}
        if self.stats_path is not None:
            try:
                data = panel.store.document("ops-stats", self.stats_path)
            except sqlite3.Error as exc:
                # Counted but not saved this time, never over the stored days.
                LOG.warning("Ops day counters not read: %s", exc)
                self.stats_path = None
                data = None
            if isinstance(data, dict) and isinstance(data.get("days"), dict):
                self.days = data["days"]

    # Counters the panel feeds

    def _today(self) -> dict:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        entry = self.days.setdefault(day, {"visits": 0, "people": []})
        if len(self.days) > DAYS_KEPT:
            for old in sorted(self.days)[:-DAYS_KEPT]:
                del self.days[old]
        return entry

    def count_visit(self) -> None:
        self._today()["visits"] += 1
        self._dirty = True

    def count_person(self, login: str) -> None:
        people = self._today()["people"]
        if login not in people:
            people.append(login)
            self._dirty = True

    def count_error(self) -> None:
        self.errors_5xx.append(time.time())

    def save(self) -> None:
        if self._dirty and self.stats_path is not None:
            self._dirty = False
            with contextlib.suppress(sqlite3.Error):
                self.panel.store.save_document("ops-stats", {"days": self.days})

    # Background sampling

    def sample_fast(self) -> None:
        now = read_cpu()
        if now and self._cpu_last and now[1] > self._cpu_last[1]:
            busy, total = now[0] - self._cpu_last[0], now[1] - self._cpu_last[1]
            self.cpu.append(round(100 * busy / total, 1))
        self._cpu_last = now

    async def sample_slow(self) -> None:
        self.panel._online()  # forgets who left
        self.online.append(len(self.panel.chat_seen.get("page", {})))
        base = self.panel.public_base or ""
        if base.startswith("https://"):
            from aiohttp import ClientSession, ClientTimeout

            started = time.perf_counter()
            with contextlib.suppress(Exception):
                async with ClientSession(timeout=ClientTimeout(total=10)) as session:
                    # Through Caddy and back to this panel; not "/", which counts visits.
                    async with session.get(base + "/favicon.svg", allow_redirects=False) as answer:
                        await answer.read()
                self.resp.append(round((time.perf_counter() - started) * 1000))
        self.save()

    async def run(self, app):
        stop = asyncio.Event()

        async def loop():
            slow = 0.0
            while not stop.is_set():
                self.sample_fast()
                if time.monotonic() - slow >= SLOW_SECONDS:
                    slow = time.monotonic()
                    with contextlib.suppress(Exception):
                        await self.sample_slow()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), SAMPLE_SECONDS)

        task = asyncio.create_task(loop())
        yield
        stop.set()
        await task
        self.save()

    # The answer for /api/ops

    async def _cert_days(self) -> int | None:
        base = self.panel.public_base or ""
        if not base.startswith("https://"):
            return None
        at, days = self._cert
        if time.monotonic() - at > CERT_CACHE_SECONDS:
            days = await asyncio.to_thread(cert_days, base[len("https://") :])
            self._cert = (time.monotonic(), days)
        return days

    def _week(self, audit: list[str]) -> dict:
        # This EVE week, Monday to Sunday like the rest of the site; numbers stop at today.
        today = datetime.now(UTC).date()
        monday = today - timedelta(days=today.weekday())
        days = [monday + timedelta(days=n) for n in range(7)]
        keys = [d.isoformat() for d in days if d <= today]
        logins = dict.fromkeys(keys, 0)
        for line in audit:
            found = AUDIT_LINE.match(line)
            if found and found.group(1) in logins and found.group(4).startswith("login"):
                if not found.group(4).startswith("login failed"):
                    logins[found.group(1)] += 1
        chat = dict.fromkeys(keys, 0)
        for room in ("live", "map"):
            with contextlib.suppress(Exception):
                for message in self.panel.chat(room)["messages"]:
                    at = message.get("at")
                    if type(at) is int:
                        key = time.strftime("%Y-%m-%d", time.gmtime(at))
                        if key in chat:
                            chat[key] += 1
        return {
            "days": [d.strftime("%a") for d in days],
            "visits": [self.days.get(k, {}).get("visits", 0) for k in keys],
            "people": [len(self.days.get(k, {}).get("people", [])) for k in keys],
            "logins": list(logins.values()),
            "chat": list(chat.values()),
        }

    def _log_errors(self) -> list[tuple[float, str, str]]:
        """(time, logger, message) of ERROR lines in the bot log from the last 24 hours."""
        since = time.time() - 86400
        out = []
        for line in tail_lines(self.panel.log_path):
            found = LOG_LINE.match(line)
            if not found:
                continue
            with contextlib.suppress(ValueError):  # the bot log is in UTC
                at = calendar.timegm(time.strptime(found.group(1), "%Y-%m-%d %H:%M:%S"))
                if at >= since:
                    out.append((at, found.group(3), found.group(4)[:120]))
        return out

    def _events(self, audit: list[str], log_errors) -> list[dict]:
        # Newest first, also within one minute (the audit log has minutes only): the lines
        # are read from the end and the sort below keeps that order for equal times.
        events = []
        for line in reversed(audit[-40:]):
            found = AUDIT_LINE.match(line)
            if not found:
                continue
            action = found.group(4)
            kind = "bad" if "failed" in action else "warn" if "bot " in action else "ok"
            with contextlib.suppress(ValueError):  # the audit log is in UTC
                stamp = time.strptime(f"{found.group(1)} {found.group(2)}", "%Y-%m-%d %H:%M")
                events.append(
                    {
                        "at": calendar.timegm(stamp),
                        "kind": kind,
                        "text": f"{found.group(3)}: {action}"[:140],
                    }
                )
        for at, name, message in reversed(log_errors[-10:]):
            events.append({"at": int(at), "kind": "bad", "text": f"Bot error ({name}): {message}"})
        events.sort(key=lambda e: e["at"], reverse=True)
        return events[:12]

    async def _services(self) -> list[dict]:
        async def one(unit):
            try:
                return await self.panel.show_status(unit)
            except Exception:
                return {}

        states = await asyncio.gather(*(one(unit) for unit, _, _ in SERVICES))
        out = []
        for (unit, name, icon), values in zip(SERVICES, states, strict=True):
            if unit in OPTIONAL_SERVICES and values.get("LoadState") == "not-found":
                continue  # not installed on this server (JobScout was removed 2026-12-16)
            state = values.get("ActiveState") or "unknown"
            since = values.get("ActiveEnterTimestamp") or ""
            restarts = values.get("NRestarts") or "0"
            ok = state == "active"
            out.append(
                {
                    "name": name,
                    "icon": icon,
                    "pct": 100 if ok else 0,
                    "label": "OK" if ok else "OFF" if state in ("inactive", "failed") else "?",
                    "a": state,
                    "b": f"{restarts} restarts",
                    "since": since,
                    "tone": "ok" if ok else "bad",
                }
            )
        days = await self._cert_days()
        if days is not None:
            out.append(
                {
                    "name": "HTTPS certificate",
                    "icon": "📜",
                    "pct": max(0, min(100, days * 100 // 90)),
                    "label": f"{days}d",
                    "a": "valid for",
                    "b": f"{days} days",
                    "tone": "ok" if days > 20 else "warn" if days > 7 else "bad",
                }
            )
        return out

    async def snapshot(self, user: str) -> dict:
        # The log files can be megabytes: read them off the event loop.
        log_errors = await asyncio.to_thread(self._log_errors)
        audit = await asyncio.to_thread(tail_lines, self.panel.audit_path)
        hour = time.time() // 3600
        per_hour = [0] * 12
        for at in [*(e[0] for e in log_errors), *self.errors_5xx]:
            ago = int(hour - at // 3600)
            if 0 <= ago < 12:
                per_hour[11 - ago] += 1
        recent_5xx = sum(1 for at in self.errors_5xx if at > time.time() - 86400)
        self.panel._online()  # forgets who left
        seen = self.panel.chat_seen.get("page", {})
        now = self.panel.clock()
        avatars = self.panel.avatar_urls(seen)  # the profile pictures, as in the chat
        pilots = [
            {
                "name": shown,
                "where": "on the site",
                "state": "Active" if now - at < 30 else f"Idle {int(now - at)} s",
                "avatar": avatars.get(login),
            }
            for login, (at, shown) in sorted(seen.items(), key=lambda kv: -kv[1][0])
        ][:8]
        week = self._week(audit)
        today = self.days.get(time.strftime("%Y-%m-%d", time.gmtime()), {})
        return {
            "live": True,
            "user": user,
            "version": __version__,
            "host": read_host(),
            "cpu": list(self.cpu),
            "resp": list(self.resp),
            "ram": read_memory(),
            "disk": read_disk(),
            "visits": today.get("visits", 0),
            "people": len(today.get("people", [])),
            "visitsTrend": week["visits"],
            "online": len(seen),
            "onlineTrend": list(self.online),
            "errors": len(log_errors) + recent_5xx,
            "errorNote": f"{len(log_errors)} in bot log · {recent_5xx} × HTTP 500",
            "errorTrend": per_hour,
            "week": week,
            "pilots": pilots,
            "events": self._events(audit, log_errors),
            "services": await self._services(),
        }
