"""Admin alerts as direct messages to one admin; the same alert at most once per 30 minutes."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable

import discord

log = logging.getLogger(__name__)
ALERT_COOLDOWN_SECONDS = 30 * 60
# A data source counts as down after failing for this long without a single success.
OUTAGE_ALERT_SECONDS = 15 * 60
SEND_TIMEOUT_SECONDS = 15
MAX_ALERT_LENGTH = 1900


def parse_alerts_admin(value) -> str | None:
    """The `alerts` configuration object; an empty admin ID turns alerts off."""
    if value is None:
        return None
    # `channel_id` is accepted and ignored: the first betas used an alerts channel.
    if not isinstance(value, dict) or set(value) - {"admin_user_id", "channel_id"}:
        raise ValueError("alerts must be an object with admin_user_id.")
    admin = value.get("admin_user_id")
    if admin is None or admin == "":
        return None
    if (
        not isinstance(admin, str)
        or re.fullmatch(r"[1-9][0-9]{0,19}", admin) is None
        or int(admin) >= 2**64
    ):
        raise ValueError("The admin user ID for alerts must be a valid Discord ID.")
    return admin


class AdminAlerts:
    """Sends short admin alerts. Failures are logged and never stop the bot."""

    def __init__(
        self,
        client: discord.Client,
        admin_user_id: str | None,
        sender,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.admin_user_id = admin_user_id
        self._dm_channel_id: str | None = None
        self.sender = sender
        self.clock = clock
        self._last_sent: dict[str, float] = {}
        self._failing_since: dict[str, float] = {}
        self._down: set[str] = set()
        self._tasks: set[asyncio.Task] = set()

    @property
    def enabled(self) -> bool:
        return self.admin_user_id is not None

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

    async def send(self, key: str, text: str, *, prefix: str = "⚠️ **Wabot alert** —") -> bool:
        """Post one alert now. Returns whether a message was sent."""
        if not self.enabled or self._throttled(key):
            return False
        content = f"{prefix} {text}"[:MAX_ALERT_LENGTH]
        try:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                channel_id = await self._dm_channel()
                if channel_id is None:
                    return False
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
            # A closed DM (privacy settings, blocked bot) must not stop the bot.
            self._dm_channel_id = None
            log.warning("Admin alert could not be sent (%s); key=%s", type(exc).__name__, key)
            return False
        log.info("Admin alert sent; key=%s", key)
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
