"""Admin alerts as direct messages to one admin and, if set, to a log channel.

The same alert goes out at most once per 30 minutes. The 7.62 list alerts can go to their own
channel (2.3.0)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

import discord

log = logging.getLogger(__name__)
ALERT_COOLDOWN_SECONDS = 30 * 60
# A data source counts as down after failing for this long without a single success.
OUTAGE_ALERT_SECONDS = 15 * 60
SEND_TIMEOUT_SECONDS = 15
MAX_ALERT_LENGTH = 1900


ALERT_KEYS = {"admin_user_id", "channel_id", "log_channel_id", "list_channel_id", "list_pochven"}


@dataclass(frozen=True, slots=True)
class AlertSettings:
    admin_user_id: str | None = None
    # Every admin alert also goes to this channel (2.3.0).
    log_channel_id: str | None = None
    # The 7.62 list alerts go to this channel instead of the log channel (2.3.0).
    list_channel_id: str | None = None
    # A post in that channel when a listed pilot is on a Pochven killmail (2.4.0).
    list_pochven: bool = False

    def to_json(self) -> dict:
        """The `alerts` object; channels only when set, so older files stay as they were."""
        result: dict = {"admin_user_id": self.admin_user_id}
        if self.log_channel_id:
            result["log_channel_id"] = self.log_channel_id
        if self.list_channel_id:
            result["list_channel_id"] = self.list_channel_id
        if self.list_pochven:
            result["list_pochven"] = True
        return result


def _discord_id(value, label: str) -> str | None:
    if value is None or value == "":
        return None
    if (
        not isinstance(value, str)
        or re.fullmatch(r"[1-9][0-9]{0,19}", value) is None
        or int(value) >= 2**64
    ):
        raise ValueError(f"The {label} must be a valid Discord ID.")
    return value


def parse_alerts(value) -> AlertSettings:
    """The `alerts` configuration object; no admin and no channel turns alerts off."""
    if value is None:
        return AlertSettings()
    # `channel_id` is accepted and ignored: the first betas used an alerts channel.
    if not isinstance(value, dict) or set(value) - ALERT_KEYS:
        raise ValueError("alerts must be an object with admin_user_id.")
    list_pochven = value.get("list_pochven", False)
    if type(list_pochven) is not bool:
        raise ValueError("alerts.list_pochven must be true or false.")
    return AlertSettings(
        list_pochven=list_pochven,
        admin_user_id=_discord_id(value.get("admin_user_id"), "admin user ID for alerts"),
        log_channel_id=_discord_id(value.get("log_channel_id"), "channel ID for admin alerts"),
        list_channel_id=_discord_id(
            value.get("list_channel_id"), "channel ID for 7.62 list alerts"
        ),
    )


def parse_alerts_admin(value) -> str | None:
    """Only the admin of the `alerts` object; an empty admin ID turns direct messages off."""
    return parse_alerts(value).admin_user_id


class AdminAlerts:
    """Sends short admin alerts. Failures are logged and never stop the bot."""

    def __init__(
        self,
        client: discord.Client,
        admin_user_id: str | None,
        sender,
        *,
        log_channel_id: str | None = None,
        list_channel_id: str | None = None,
        list_pochven: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.admin_user_id = admin_user_id
        self.log_channel_id = log_channel_id
        self.list_channel_id = list_channel_id
        self.list_pochven = list_pochven
        self._dm_channel_id: str | None = None
        self.sender = sender
        self.clock = clock
        self._last_sent: dict[str, float] = {}
        self._failing_since: dict[str, float] = {}
        self._down: set[str] = set()
        self._tasks: set[asyncio.Task] = set()

    @property
    def enabled(self) -> bool:
        return bool(self.admin_user_id or self.log_channel_id or self.list_channel_id)

    def _throttled(self, key: str) -> bool:
        now = self.clock()
        last = self._last_sent.get(key)
        if last is not None and now - last < ALERT_COOLDOWN_SECONDS:
            return True
        self._last_sent[key] = now
        return False

    async def _dm_channel(self) -> str | None:
        """The admin's DM channel; Discord opens it only for users who share a server."""
        if self._dm_channel_id is None:
            try:
                user = self.client.get_user(int(self.admin_user_id))
                if user is None:
                    user = await self.client.fetch_user(int(self.admin_user_id))
                channel = user.dm_channel or await user.create_dm()
            except discord.HTTPException:
                log.warning("Admin for alerts not found or direct messages are unavailable")
                return None
            self._dm_channel_id = str(channel.id)
        return self._dm_channel_id

    async def send(
        self,
        key: str,
        text: str,
        *,
        prefix: str = "⚠️ **Wabot alert** —",
        channel_id: str | None = None,
        direct: bool = True,
    ) -> bool:
        """Post one alert now: a direct message to the admin and a post in `channel_id`, or
        else in the log channel. `direct=False` posts only in the channel. Returns whether
        any message was sent."""
        channel = channel_id or self.log_channel_id
        admin = self.admin_user_id if direct else None
        if not (admin or channel) or self._throttled(key):
            return False
        content = f"{prefix} {text}"[:MAX_ALERT_LENGTH]
        sent = False
        if admin:
            sent = await self._post(key, content, None)
        if channel:
            sent = await self._post(key, content, channel) or sent
        return sent

    async def _post(self, key: str, content: str, channel_id: str | None) -> bool:
        """One message; `None` is the admin's direct messages."""
        try:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                if channel_id is None:
                    channel_id = await self._dm_channel()
                    if channel_id is None:
                        return False
                    where = "direct message"
                else:
                    where = "channel"
                await self.sender.post_message(
                    channel_id,
                    {
                        "content": content,
                        "allowed_mentions": {
                            "parse": [],
                            "users": [],
                            "roles": [],
                            "replied_user": False,
                        },
                    },
                    retry_server_errors=False,
                )
        except Exception as exc:
            # A closed DM (privacy settings, blocked bot) or a missing channel must not stop
            # the bot.
            if channel_id is None or channel_id == self._dm_channel_id:
                self._dm_channel_id = None
            log.warning("Admin alert could not be sent (%s); key=%s", type(exc).__name__, key)
            return False
        log.info("Admin alert sent; key=%s to=%s", key, where)
        return True

    def notify(self, key: str, text: str) -> None:
        """Send in the background; callers never wait for Discord."""
        if not self.enabled:
            return
        task = asyncio.create_task(self.send(key, text), name=f"admin-alert-{key}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # Outages of external data sources ------------------------------------

    def failure(self, key: str, label: str) -> None:
        now = self.clock()
        since = self._failing_since.setdefault(key, now)
        if key in self._down or now - since < OUTAGE_ALERT_SECONDS:
            return
        self._down.add(key)
        minutes = int((now - since) // 60)
        self.notify(
            f"down:{key}",
            f"{label} has not worked for {minutes} minutes. I will post here when it works again.",
        )

    def success(self, key: str, label: str) -> None:
        self._failing_since.pop(key, None)
        if key in self._down:
            self._down.discard(key)
            self.notify(f"up:{key}", f"{label} works again.")


class NoAlerts(AdminAlerts):
    """Stand-in used by workers created without a bot (tests, maintenance commands)."""

    def __init__(self):
        super().__init__(None, None, None)
