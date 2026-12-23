"""Site board: one channel where pilots call out sites, claim them and report the payout."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

import discord

from wabot.formatting import (
    AMBER,
    BLURPLE,
    GREEN,
    GREY,
    NO_MENTIONS,
    eve_clock,
    safe_name,
    timer_reply,
)
from wabot.models import SYSTEMS, BoardSite
from wabot.repository import DuplicatePayoutError
from wabot.timekeeping import INVALID_TIME, resolve_payout_allow_late

log = logging.getLogger(__name__)
# A second click on the same system within this window does not ping again.
REPORT_COOLDOWN_SECONDS = 5 * 60
# Release on a site you reported yourself, before anyone runs it: the report is taken back
# as if it was never clicked (2026-12-01, for misclicks).
UNDO_REPORT_SECONDS = 10 * 60
# Audit 6 (6D-1): a take-back deletes the report and its cooldown, so report -> Release ->
# report could ping a role again and again. A pilot can take back one report in this window.
UNDO_LIMIT_SECONDS = REPORT_COOLDOWN_SECONDS
# How old an unclaimed report is when it expires, or None: it stays until someone
# clicks (2026-11-12: a reported site stays until Claim, Gone or Done).
OPEN_SITE_SECONDS = None
# A claim ends this long after "I'm running it", so a forgotten one does not block the
# shared site (2026-12-20). Its pilot can still press Done.
CLAIM_SECONDS = 60 * 60
SWEEP_SECONDS = 60
# A payout time can be corrected this long after the completion was reported.
FIX_WINDOW_SECONDS = 3 * 60 * 60
# With everything in one channel, the bot's confirmations and reminders stay this long.
BOT_MESSAGE_SECONDS = 60 * 60
PURGE_EVERY_SWEEPS = 5
PURGE_LIMIT = 500
# How long the "Is this site bugged?" Yes / Cancel question stays clickable.
BUG_CONFIRM_SECONDS = 60
OFF = "The site board is not active on this server."


def board_embed() -> discord.Embed:
    """The card of the board message, above the system buttons."""
    embed = discord.Embed(
        title="📍 Site board",
        description=(
            "**Found a site?** Press its system: the bot pings that system's role.\n"
            "**Finished one nobody reported?** Use the second row: no ping."
        ),
        colour=BLURPLE,
    )
    embed.add_field(
        name="Under each ping",
        value=(
            "🟢 I'm running it · ↩️ Release\n"
            "✅ Done → payout time, 23 min reminder\n"
            "🗑️ Gone · ⚠️ Site bugged"
        ),
        inline=False,
    )
    embed.set_footer(text="Done counts toward /stats and /rank · Gone and Bugged record nothing")
    return embed


def board_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for system in SYSTEMS:
        view.add_item(BoardButton("find", system))
    # Second row: a site that was already finished, reported without pinging anyone.
    for system in SYSTEMS:
        view.add_item(BoardButton("direct", system))
    return view


def fix_view(timer_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(BoardButton("fix", str(timer_id)))
    return view


def site_view(site: BoardSite) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in ("claim", "release", "done", "gone"):
        view.add_item(BoardButton(action, str(site.id)))
    # Its own row, away from the others, and it asks before doing anything (2026-12-03).
    view.add_item(BoardButton("bugged", str(site.id)))
    return view


def bugged_confirm_view(board, site_id: int) -> discord.ui.View:
    """The Yes / Cancel question under the ephemeral "Is this site bugged?" answer."""
    view = discord.ui.View(timeout=BUG_CONFIRM_SECONDS)
    yes = discord.ui.Button(label="Yes, it is bugged", style=discord.ButtonStyle.danger)
    no = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)

    async def confirm(interaction: discord.Interaction) -> None:
        await board.bugged(interaction, site_id)

    async def cancel(interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(content="Cancelled. Nothing changed.", view=None)

    yes.callback = confirm
    no.callback = cancel
    view.add_item(yes)
    view.add_item(no)
    return view


def busy_text(site: BoardSite) -> str:
    """Kino, Niarja and Archee share one site: why a report in another of them waits."""
    where = SYSTEMS[site.system]
    if site.status == "claimed":
        return f"A site is already being run in {where} – finish it or press Gone there first."
    return f"A site is already reported in {where} – press Gone there if it is gone, or Done if you ran it."


def bugged_embed(site: BoardSite, name: str) -> dict:
    """The notice card in the board channel after a site was marked bugged (raw payload)."""
    return {
        "title": f"⚠️ {SYSTEMS[site.system]} site bugged",
        "description": (
            f"Marked by {safe_name(name) or 'a pilot'}. It was taken off the board; nothing was "
            "recorded. If it works again or a new one shows up, report it as usual."
        ),
        "color": GREY,
    }


def site_message(site: BoardSite, role_id: str | None = None) -> dict:
    """content + embed of a site ping: the role mention stays in the text so it notifies."""
    system = SYSTEMS[site.system]
    finder = safe_name(site.finder_name) or f"User {site.finder_id}"
    if site.status == "claimed":
        embed = discord.Embed(title=f"🛠️ Site in {system} · running", colour=AMBER)
        pilot = safe_name(site.claimer_name or "") or f"User {site.claimer_id}"
        embed.add_field(name="Pilot", value=pilot)
        embed.add_field(name="Since", value=eve_clock(site.claimed_at or site.found_at))
        embed.add_field(name="Found by", value=finder)
    else:
        embed = discord.Embed(title=f"📍 Site in {system} · free", colour=GREEN)
        embed.add_field(name="Found by", value=finder)
        embed.add_field(name="Reported", value=f"<t:{site.found_at}:R>")
    return {"content": f"<@&{role_id}>" if role_id else "", "embed": embed}


class BoardButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"wabot:board:(?P<action>find|direct|claim|release|done|gone|bugged|fix):(?P<arg>[a-z0-9]{1,20})",
):
    """Persistent board and site buttons; they keep working after a restart."""

    LABELS = {
        "claim": ("I'm running it", discord.ButtonStyle.success),
        "release": ("Release", discord.ButtonStyle.secondary),
        "done": ("Done", discord.ButtonStyle.primary),
        "gone": ("Gone", discord.ButtonStyle.danger),
        "bugged": ("⚠️ Site bugged", discord.ButtonStyle.secondary),
        "fix": ("Fix payout time", discord.ButtonStyle.secondary),
    }
    SYSTEM_ACTIONS = ("find", "direct")

    def __init__(self, action: str, arg: str) -> None:
        row = None
        if action == "find":
            label, style, row = SYSTEMS[arg], discord.ButtonStyle.primary, 0
        elif action == "direct":
            label, style, row = f"{SYSTEMS[arg]} done", discord.ButtonStyle.secondary, 1
        elif action == "bugged":
            label, style = self.LABELS[action]
            row = 1
        else:
            label, style = self.LABELS[action]
        super().__init__(
            discord.ui.Button(
                label=label, style=style, custom_id=f"wabot:board:{action}:{arg}", row=row
            )
        )
        self.action = action
        self.arg = arg

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        if match["action"] in cls.SYSTEM_ACTIONS and match["arg"] not in SYSTEMS:
            raise ValueError("Unknown system")
        if match["action"] not in cls.SYSTEM_ACTIONS and not match["arg"].isdigit():
            raise ValueError("Unknown site")
        return cls(match["action"], match["arg"])

    async def callback(self, interaction: discord.Interaction) -> None:
        board = getattr(interaction.client, "site_board", None)
        if board is None:
            await interaction.response.send_message(OFF, ephemeral=True)
            return
        await board.button(interaction, self.action, self.arg)


class TimeModal(discord.ui.Modal):
    """Asks for a payout time, then calls `submit(interaction, value)`."""

    def __init__(self, title: str, submit) -> None:
        super().__init__(title=title[:45], timeout=15 * 60)
        self.submit = submit
        self.payout = discord.ui.TextInput(
            label="Payout time in EVE time (HH:MM)",
            placeholder="20:20",
            min_length=4,
            max_length=5,
        )
        self.add_item(self.payout)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.submit(interaction, self.payout.value)


def is_moderator(interaction: discord.Interaction) -> bool:
    permissions = getattr(interaction, "permissions", None)
    return getattr(permissions, "manage_messages", False) is True


class SiteBoard:
    def __init__(
        self,
        client: discord.Client,
        settings,
        repository,
        *,
        alerts=None,
        sender=None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.settings = settings
        self.repository = repository
        self.alerts = alerts
        self.sender = sender
        self.clock = clock
        self.servers = {server.guild_id: server for server in settings.board_servers()}
        if sender is not None:
            # The respawn reminder on these servers carries the board's system buttons.
            sender.board_channels = {
                guild_id: server.site_board.channel_id for guild_id, server in self.servers.items()
            }
        self._stop = asyncio.Event()
        # None until the first check. While a board is broken, /timer works again.
        self.health: dict[str, bool] = {}
        # Called as `await on_health(guild_id, healthy)` on the first check and every change.
        self.on_health = None
        # Called as `on_bug(site, name)` after a site was marked bugged (the panel bridge
        # keeps the latest one per server for the Live tab).
        self.on_bug = None
        # `trusted(discord_user_id) -> bool`: may mark a site bugged on the web panel (the panel
        # bridge sets it). Without a panel only moderators can mark a site bugged.
        self.trusted = None
        # (guild, user) -> when that user last took a report back (6D-1).
        self._undos: dict[tuple[str, str], float] = {}

    def stop(self) -> None:
        self._stop.set()

    def board_for(self, guild_id) -> object | None:
        return self.servers.get(str(guild_id)) if guild_id is not None else None

    def is_board_channel(self, guild_id, channel_id) -> bool:
        server = self.board_for(guild_id)
        return server is not None and str(channel_id) == server.site_board.channel_id

    def _alert(self, key: str, text: str) -> None:
        if self.alerts is not None:
            self.alerts.notify(key, text)

    async def _channel(self, channel_id: str) -> discord.TextChannel | None:
        channel = self.client.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await self.client.fetch_channel(int(channel_id))
            except discord.HTTPException:
                return None
        if not isinstance(channel, discord.TextChannel):
            return None
        return channel

    @staticmethod
    def _missing_permissions(channel: discord.TextChannel) -> list[str]:
        me = channel.guild.me
        if me is None:
            return ["server membership"]
        permissions = channel.permissions_for(me)
        needed = {
            "View Channel": permissions.view_channel,
            "Send Messages": permissions.send_messages,
            "Read Message History": permissions.read_message_history,
            "Manage Messages": permissions.manage_messages,
        }
        return [name for name, ok in needed.items() if not ok]

    # Board message ---------------------------------------------------------

    async def publish(self, guild_id: str) -> str:
        """Send (or renew) the board message and clean the channel. Returns a status text."""
        server = self.board_for(guild_id)
        if server is None:
            return OFF
        channel = await self._channel(server.site_board.channel_id)
        if channel is None or str(channel.guild.id) != server.guild_id:
            self._alert(
                f"board-channel:{guild_id}",
                f"Site board channel {server.site_board.channel_id} on {server.label} is missing "
                "or not a text channel of that server.",
            )
            return "The site board channel is missing or is not a text channel of this server."
        missing = self._missing_permissions(channel)
        if missing:
            self._alert(
                f"board-permissions:{guild_id}",
                f"Site board on {server.label}: the bot is missing {', '.join(missing)} "
                f"in <#{channel.id}>.",
            )
            return "I need " + ", ".join(missing) + " in the site board channel."
        previous = await self.repository.board_message(guild_id)
        message = await channel.send(
            embed=board_embed(), view=board_view(), allowed_mentions=NO_MENTIONS
        )
        await self.repository.save_board_message(guild_id, str(channel.id), str(message.id))
        if previous is not None:
            old_channel = await self._channel(previous[0])
            if old_channel is not None:
                try:
                    await old_channel.get_partial_message(int(previous[1])).delete()
                except discord.HTTPException:
                    pass
        await self.purge(guild_id)
        return f"Site board posted in <#{channel.id}>."

    async def ensure_board(self, guild_id: str) -> None:
        server = self.board_for(guild_id)
        stored = await self.repository.board_message(guild_id)
        if stored is not None and stored[0] == server.site_board.channel_id:
            channel = await self._channel(stored[0])
            if channel is not None:
                try:
                    message = await channel.fetch_message(int(stored[1]))
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    # Discord is unreachable or access was lost: keep the old board.
                    await self.purge(guild_id)
                    return
                else:
                    await self._refresh_board(message)
                    await self.purge(guild_id)
                    return
        log.info("Posting the site board; guild=%s", guild_id)
        await self.publish(guild_id)

    @staticmethod
    async def _refresh_board(message) -> None:
        """A board in an older look gets the current card (same message, same buttons)."""
        embed = board_embed()
        current = message.embeds[0] if len(message.embeds) == 1 else None
        if (
            not message.content
            and current is not None
            and (current.title, current.description) == (embed.title, embed.description)
        ):
            return
        try:
            await message.edit(content=None, embed=embed, view=board_view())
        except discord.HTTPException as exc:
            log.warning("Could not update the site board message (%s)", type(exc).__name__)

    async def purge(self, guild_id: str) -> None:
        """Delete every message in the board channel except the board and active site pings.

        When confirmations and reminders share the channel, they stay for an hour.
        """
        server = self.board_for(guild_id)
        if server is None:
            return
        channel = await self._channel(server.site_board.channel_id)
        if channel is None or self._missing_permissions(channel):
            return
        keep = {
            int(site.message_id)
            for site in await self.repository.active_board_sites(guild_id)
            if site.message_id
        }
        stored = await self.repository.board_message(guild_id)
        if stored is not None:
            keep.add(int(stored[1]))
        me = self.client.user
        recent = server.site_board.one_channel and me is not None
        cutoff = self.clock() - BOT_MESSAGE_SECONDS

        def removable(message) -> bool:
            if message.id in keep:
                return False
            if recent and message.author.id == me.id:
                return message.created_at.timestamp() < cutoff
            return True

        try:
            deleted = await channel.purge(
                limit=PURGE_LIMIT,
                check=removable,
                reason="Wabot site board keeps its channel clean",
            )
        except discord.HTTPException as exc:
            log.warning("Site board cleanup failed (%s); guild=%s", type(exc).__name__, guild_id)
            return
        if deleted:
            log.info("Site board cleanup removed %s messages; guild=%s", len(deleted), guild_id)

    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or not self.is_board_channel(message.guild.id, message.channel.id):
            return
        if self.client.user is not None and message.author.id == self.client.user.id:
            return
        try:
            await message.delete()
        except discord.HTTPException as exc:
            log.warning("Could not delete a message on the site board (%s)", type(exc).__name__)

    # Worker ----------------------------------------------------------------

    async def run(self) -> None:
        for guild_id in self.servers:
            if self._stop.is_set():
                return
            try:
                await self.ensure_board(guild_id)
                await self.check_roles(guild_id)
            except Exception as exc:
                log.warning("Site board start failed (%s); guild=%s", type(exc).__name__, guild_id)
        sweeps = 0
        while not self._stop.is_set():
            sweeps += 1
            for guild_id, server in self.servers.items():
                try:
                    await self.update_health(guild_id)
                    if server.site_board.one_channel and sweeps % PURGE_EVERY_SWEEPS == 0:
                        await self.purge(guild_id)
                except Exception as exc:
                    log.warning("Site board check failed (%s)", type(exc).__name__)
            try:
                await self.sweep()
            except Exception as exc:
                log.warning("Site board sweep failed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=SWEEP_SECONDS)
            except TimeoutError:
                pass

    async def sweep(self) -> None:
        for site in await self.repository.expire_board_sites(
            int(self.clock()), OPEN_SITE_SECONDS, CLAIM_SECONDS
        ):
            await self._delete_ping(site)

    async def _delete_ping(self, site: BoardSite) -> None:
        if not site.message_id:
            return
        channel = await self._channel(site.channel_id)
        if channel is None:
            return
        try:
            await channel.get_partial_message(int(site.message_id)).delete()
        except discord.NotFound:
            pass
        except discord.HTTPException as exc:
            log.warning("Could not remove site ping %s (%s)", site.id, type(exc).__name__)

    # Buttons ---------------------------------------------------------------

    async def button(self, interaction: discord.Interaction, action: str, arg: str) -> None:
        server = self.board_for(interaction.guild_id)
        if server is not None and action == "fix":
            # This button sits under the confirmation in the timer channel.
            await self.fix(interaction, int(arg))
            return
        if (
            server is not None
            and action == "find"
            and str(interaction.channel_id) != server.site_board.channel_id
        ):
            # The same buttons sit under the respawn reminder; the ping goes to the board.
            await self.report_from_reminder(interaction, server, arg)
            return
        if server is None or str(interaction.channel_id) != server.site_board.channel_id:
            await interaction.response.send_message(OFF, ephemeral=True)
            return
        if action == "find":
            await self.report(interaction, server, arg)
            return
        if action == "direct":
            await interaction.response.send_modal(
                TimeModal(
                    f"{SYSTEMS[arg]} done",
                    lambda submitted, value: self.finish_direct(submitted, arg, value),
                )
            )
            return
        site = await self.repository.get_board_site(int(arg))
        if site is None or site.guild_id != server.guild_id:
            await interaction.response.send_message(
                "This site is no longer on the board.", ephemeral=True
            )
            return
        if action == "claim":
            await self.claim(interaction, server, site)
        elif action == "release":
            await self.release(interaction, server, site)
        elif action == "gone":
            await self.gone(interaction, site)
        elif action == "bugged":
            await self.ask_bugged(interaction, site)
        else:
            await self.done(interaction, site)

    async def report(self, interaction: discord.Interaction, server, system: str) -> None:
        user = interaction.user
        site, created = await self.repository.report_board_site(
            guild_id=server.guild_id,
            channel_id=str(interaction.channel_id),
            system=system,
            finder_id=str(user.id),
            finder_name=user.display_name,
            now=int(self.clock()),
            cooldown=REPORT_COOLDOWN_SECONDS,
        )
        if not created and (site.system != system or site.status == "claimed"):
            await interaction.response.send_message(busy_text(site), ephemeral=True)
            return
        if not created:
            finder = safe_name(site.finder_name) or f"User {site.finder_id}"
            await interaction.response.send_message(
                f"{SYSTEMS[system]} was already reported by {finder} <t:{site.found_at}:R>, "
                "so nobody was pinged again.",
                ephemeral=True,
                allowed_mentions=NO_MENTIONS,
            )
            return
        role_id = server.site_board.role_id(system)
        try:
            # An interaction can be answered only once, so the ping cannot be duplicated.
            sent = await interaction.response.send_message(
                **site_message(site, role_id),
                view=site_view(site),
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[discord.Object(id=int(role_id))]
                ),
            )
        except discord.HTTPException as exc:
            log.warning("Site ping failed (%s); site=%s", type(exc).__name__, site.id)
            await self.repository.drop_board_site(site.id)
            return
        # The ping is out: from here on the site stays on the board, so its cooldown
        # keeps a second report from pinging again (audit 5, 5B-3).
        message_id = getattr(sent, "message_id", None)
        if not isinstance(message_id, int):
            try:
                message_id = (await interaction.original_response()).id
            except discord.HTTPException as exc:
                log.warning("Site message unknown (%s); site=%s", type(exc).__name__, site.id)
                return
        await self.repository.set_board_site_message(site.id, str(message_id))
        log.info("Site %s reported in %s; guild=%s", site.id, system, server.guild_id)

    async def report_from_reminder(
        self, interaction: discord.Interaction, server, system: str
    ) -> None:
        """A system button under the reminder: post the ping on the board, answer privately."""
        if not self.healthy(server.guild_id):
            await interaction.response.send_message(OFF, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            ok, text = await self.web_report(server, interaction.user, system)
        except Exception as exc:
            log.warning("Report from the reminder failed (%s)", type(exc).__name__)
            ok, text = False, "The report could not be saved. Try the site board."
        if ok:
            text = (
                f"Reported {SYSTEMS[system]}. The role was pinged on the site board in "
                f"<#{server.site_board.channel_id}>."
            )
        try:
            await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Reminder report answer not shown (%s)", type(exc).__name__)

    async def claim(self, interaction: discord.Interaction, server, site: BoardSite) -> None:
        user = interaction.user
        site, claimed = await self.repository.claim_board_site(
            site.id, str(user.id), user.display_name, int(self.clock())
        )
        if not claimed:
            if site.status == "claimed" and site.claimer_id == str(user.id):
                text = "You are already running this site."
            elif site.status == "claimed":
                text = (
                    f"This site is already taken by "
                    f"{safe_name(site.claimer_name or '') or 'another pilot'}."
                )
            else:
                text = "This site is no longer available."
            await interaction.response.send_message(
                text, ephemeral=True, allowed_mentions=NO_MENTIONS
            )
            return
        await interaction.response.edit_message(
            **site_message(site, server.site_board.role_id(site.system)),
            view=site_view(site),
            allowed_mentions=NO_MENTIONS,
        )

    async def undo_report(
        self, site: BoardSite, user_id: str, *, admin: bool = False
    ) -> tuple[bool, str]:
        """Take back one's own report of an open site (misclick); the ping goes away.
        Admins (moderators on Discord, panel admins) can take back anyone's report."""
        undone, ok, text = await self._take_back(site, user_id, admin=admin)
        if ok:
            await self._delete_ping(undone)
        return ok, text

    async def _take_back(
        self, site: BoardSite, user_id: str, *, admin: bool = False
    ) -> tuple[BoardSite | None, bool, str]:
        """undo_report without removing the ping, so a Discord click is answered first."""
        if site.status != "open" or (site.finder_id != str(user_id) and not admin):
            return None, False, "Only the pilot running this site can release it."
        now = self.clock()
        key = (str(site.guild_id), str(user_id))
        last = self._undos.get(key)
        if not admin and last is not None and now - last < UNDO_LIMIT_SECONDS:
            text = (
                "You already took a report back in the last few minutes. "
                "Press Gone if the site is not there."
            )
            return None, False, text
        site, undone = await self.repository.undo_board_report(
            site.id, str(user_id), int(now) - UNDO_REPORT_SECONDS, force=admin
        )
        if not undone:
            text = (
                "A report can be taken back only in the first 10 minutes. "
                "Press Gone if the site is not there."
            )
            return None, False, text
        if not admin:
            self._undos = {k: at for k, at in self._undos.items() if now - at < UNDO_LIMIT_SECONDS}
            self._undos[key] = now
        log.info("Site %s report taken back by its finder; guild=%s", site.id, site.guild_id)
        text = f"Taken back: the {SYSTEMS[site.system]} report is gone, as if never sent."
        return site, True, text

    async def release(self, interaction: discord.Interaction, server, site: BoardSite) -> None:
        moderator = is_moderator(interaction)
        if site.status == "open":
            undone, ok, text = await self._take_back(
                site, str(interaction.user.id), admin=moderator
            )
            # Answer within Discord's 3 seconds first; the ping is removed after (6D-2).
            await interaction.response.send_message(text, ephemeral=True)
            if ok:
                await self._delete_ping(undone)
            return
        site, released = await self.repository.release_board_site(
            site.id, str(interaction.user.id), force=moderator
        )
        if not released:
            await interaction.response.send_message(
                "Only the pilot running this site can release it.", ephemeral=True
            )
            return
        await interaction.response.edit_message(
            **site_message(site, server.site_board.role_id(site.system)),
            view=site_view(site),
            allowed_mentions=NO_MENTIONS,
        )

    async def gone(self, interaction: discord.Interaction, site: BoardSite) -> None:
        """Someone outside the group finished the site: remove the ping, record nothing."""
        user = interaction.user
        # Moderators of the board channel can clear a site whose pilot went away.
        moderator = is_moderator(interaction)
        site, dismissed = await self.repository.dismiss_board_site(
            site.id, str(user.id), int(self.clock()), force=moderator
        )
        if not dismissed:
            text = (
                f"{safe_name(site.claimer_name or '') or 'Another pilot'} is running this site. "
                "Only they or a moderator can close it."
                if site is not None and site.status == "claimed"
                else "This site is no longer on the board."
            )
            await interaction.response.send_message(
                text, ephemeral=True, allowed_mentions=NO_MENTIONS
            )
            return
        log.info("Site %s marked gone by user %s; guild=%s", site.id, user.id, site.guild_id)
        await interaction.response.send_message(
            f"Removed the {SYSTEMS[site.system]} site from the board. Nothing was recorded. "
            "If it shows up in another system, press that system on the board.",
            ephemeral=True,
        )
        await self._delete_ping(site)

    def _is_trusted(self, user_id: str) -> bool:
        try:
            return self.trusted is not None and self.trusted(user_id) is True
        except Exception as exc:
            log.warning("Panel role check failed (%s)", type(exc).__name__)
            return False

    async def ask_bugged(self, interaction: discord.Interaction, site: BoardSite) -> None:
        """First click: only a question, so a misclick changes nothing."""
        user_id = str(interaction.user.id)
        refusal = self._bug_refusal(
            site, user_id, is_moderator(interaction), trusted=self._is_trusted(user_id)
        )
        if refusal:
            await interaction.response.send_message(
                refusal, ephemeral=True, allowed_mentions=NO_MENTIONS
            )
            return
        await interaction.response.send_message(
            f"Is the {SYSTEMS[site.system]} site bugged (broken in the game)? It is taken off "
            "the board, nothing is recorded, and the channel is told.",
            view=bugged_confirm_view(self, site.id),
            ephemeral=True,
        )

    async def bugged(self, interaction: discord.Interaction, site_id: int) -> None:
        """Yes on the question: close the site and tell the channel."""
        name = interaction.user.display_name
        site, text = await self._close_bugged(
            site_id,
            str(interaction.user.id),
            guild_id=str(interaction.guild_id),
            admin=is_moderator(interaction),
            trusted=self._is_trusted(str(interaction.user.id)),
        )
        # Audit 6 (6D-2): the interaction is answered first. Removing the ping and posting
        # the notice can take longer than Discord's 3 seconds for an answer.
        try:
            await interaction.response.edit_message(content=text, view=None)
        except discord.HTTPException as exc:
            log.warning("Bugged answer not shown (%s)", type(exc).__name__)
        if site is not None:
            await self._after_bugged(site, name)

    @staticmethod
    def _bug_refusal(
        site: BoardSite | None, user_id: str, admin: bool, *, trusted: bool
    ) -> str | None:
        # Only with that right on the panel, or moderators (2026-12-03).
        if not trusted and not admin:
            return (
                "Marking a site bugged needs the Live role on the panel. If you have it, link "
                "your Discord account there (Account → Discord)."
            )
        if site is None or site.status not in ("open", "claimed"):
            return "This site is no longer on the board."
        if site.status == "claimed" and site.claimer_id != user_id and not admin:
            return (
                f"{safe_name(site.claimer_name or '') or 'Another pilot'} is running this "
                "site. Only they or a moderator can mark it bugged."
            )
        return None

    async def mark_bugged(
        self,
        site_id: int,
        user_id: str,
        name: str,
        *,
        guild_id: str,
        admin: bool = False,
        trusted: bool = False,
    ) -> tuple[bool, str]:
        """Same rules as Gone: an open site anyone, a claimed one its pilot or a moderator."""
        site, text = await self._close_bugged(
            site_id, user_id, guild_id=guild_id, admin=admin, trusted=trusted
        )
        if site is None:
            return False, text
        await self._after_bugged(site, name)
        return True, text

    async def _close_bugged(
        self, site_id: int, user_id: str, *, guild_id: str, admin: bool, trusted: bool
    ) -> tuple[BoardSite | None, str]:
        """(closed site, answer), or (None, refusal)."""
        site = await self.repository.get_board_site(site_id)
        if site is not None and site.guild_id != guild_id:
            site = None
        refusal = self._bug_refusal(site, user_id, admin, trusted=trusted)
        if refusal:
            return None, refusal
        site, closed = await self.repository.dismiss_board_site(
            site.id, user_id, int(self.clock()), force=admin
        )
        if not closed:
            return None, self._bug_refusal(site, user_id, admin, trusted=trusted) or (
                "This site is no longer on the board."
            )
        log.info("Site %s marked bugged by user %s; guild=%s", site.id, user_id, site.guild_id)
        return site, (
            f"Marked the {SYSTEMS[site.system]} site as bugged and took it off the board. "
            "Nothing was recorded; the channel was told."
        )

    async def _after_bugged(self, site: BoardSite, name: str) -> None:
        await self._delete_ping(site)
        await self._post_bug(site, name)
        if self.on_bug is not None:
            try:
                self.on_bug(site, name)
            except Exception as exc:
                log.warning("Bugged site not saved for the panel (%s)", type(exc).__name__)

    async def _post_bug(self, site: BoardSite, name: str) -> None:
        if self.sender is None:
            return
        try:
            await self.sender.post_message(
                site.channel_id,
                {
                    "embeds": [bugged_embed(site, name)],
                    "allowed_mentions": {"parse": [], "users": [], "roles": []},
                },
                retry_server_errors=False,
            )
        except Exception as exc:
            log.warning("Bugged-site notice not posted (%s); site=%s", type(exc).__name__, site.id)

    async def done(self, interaction: discord.Interaction, site: BoardSite) -> None:
        # An expired claim can still be finished by its pilot.
        if site.status not in ("claimed", "expired") or site.claimer_id != str(interaction.user.id):
            await interaction.response.send_message(
                "Only the pilot running this site can finish it. Press I'm running it first.",
                ephemeral=True,
            )
            return
        site_id = site.id
        await interaction.response.send_modal(
            TimeModal(
                f"Done — {SYSTEMS[site.system]}",
                lambda submitted, value: self.finish(submitted, site_id, value),
            )
        )

    async def finish(self, interaction: discord.Interaction, site_id: int, value: str) -> None:
        server = self.board_for(interaction.guild_id)
        if server is None:
            await interaction.response.send_message(OFF, ephemeral=True)
            return
        try:
            payout_at, due_at, late = resolve_payout_allow_late(value, interaction.created_at)
        except ValueError:
            await interaction.response.send_message(INVALID_TIME, ephemeral=True)
            return
        try:
            site, timer = await self.repository.complete_board_site(
                site_id=site_id,
                user_id=str(interaction.user.id),
                interaction_id=str(interaction.id),
                timer_channel_id=server.site_board.timer_channel_id,
                payout_at=payout_at,
                due_at=due_at,
                created_at=int(interaction.created_at.timestamp()),
                late=late,
            )
        except DuplicatePayoutError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        log.info(
            "Site %s done; timer=%s late=%s guild=%s", site.id, timer.id, late, server.guild_id
        )
        await interaction.response.send_message(self._recorded_note(timer, late), ephemeral=True)
        await self._delete_ping(site)
        await self._announce(timer, late)

    async def finish_direct(
        self, interaction: discord.Interaction, system: str, value: str
    ) -> None:
        """A finished site that was never reported on the board: record it, ping nobody."""
        server = self.board_for(interaction.guild_id)
        if server is None or system not in SYSTEMS:
            await interaction.response.send_message(OFF, ephemeral=True)
            return
        try:
            payout_at, due_at, late = resolve_payout_allow_late(value, interaction.created_at)
        except ValueError:
            await interaction.response.send_message(INVALID_TIME, ephemeral=True)
            return
        user = interaction.user
        try:
            timer, _ = await self.repository.record_timer(
                interaction_id=str(interaction.id),
                guild_id=server.guild_id,
                channel_id=server.site_board.timer_channel_id,
                author_id=str(user.id),
                author_name=user.display_name,
                system=system,
                payout_at=payout_at,
                due_at=due_at,
                created_at=int(interaction.created_at.timestamp()),
                status="skipped_expired" if late else "pending",
                last_error=(
                    "Reported after the respawn time; recorded without a reminder."
                    if late
                    else None
                ),
                reject_duplicate_payout=True,
            )
        except DuplicatePayoutError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        log.info("Direct completion; timer=%s late=%s guild=%s", timer.id, late, server.guild_id)
        await interaction.response.send_message(self._recorded_note(timer, late), ephemeral=True)
        # Kino, Niarja and Archee share one site: it is finished, so every open or claimed
        # report of the three goes away.
        for site in await self.repository.active_board_sites(server.guild_id):
            _, closed = await self.repository.dismiss_board_site(
                site.id, str(user.id), int(self.clock()), force=True
            )
            if closed:
                await self._delete_ping(site)
        await self._announce(timer, late)

    # Buttons pressed on the web panel -------------------------------------
    # The panel bridge has checked that the Discord user linked their panel account
    # and is still on the server; `member` is that user. Each call returns the answer
    # the person sees on the web page, worded like the Discord one.

    async def _edit_ping(self, server, site: BoardSite) -> None:
        if not site.message_id:
            return
        channel = await self._channel(site.channel_id)
        if channel is None:
            return
        try:
            await channel.get_partial_message(int(site.message_id)).edit(
                **site_message(site, server.site_board.role_id(site.system)),
                view=site_view(site),
                allowed_mentions=NO_MENTIONS,
            )
        except discord.HTTPException as exc:
            log.warning("Could not update site ping %s (%s)", site.id, type(exc).__name__)

    async def _web_site(self, server, site_id) -> BoardSite | None:
        if type(site_id) is not int:
            return None
        site = await self.repository.get_board_site(site_id)
        return site if site is not None and site.guild_id == server.guild_id else None

    async def web_action(self, guild_id: str, member, request: dict) -> tuple[bool, str]:
        server = self.board_for(guild_id)
        if server is None or not self.healthy(guild_id):
            return False, OFF
        action = request.get("action")
        if action == "report":
            system = request.get("system")
            if system not in SYSTEMS:
                return False, "Choose Kino, Niarja or Archee."
            return await self.web_report(server, member, system)
        site = await self._web_site(server, request.get("site_id"))
        user_id = str(member.id)
        # An expired claim can still be finished by its pilot.
        expired_own = (
            action == "done"
            and site is not None
            and site.status == "expired"
            and site.claimer_id == user_id
        )
        if site is None or (site.status not in ("open", "claimed") and not expired_own):
            return False, "This site is no longer on the board."
        if action == "claim":
            site, claimed = await self.repository.claim_board_site(
                site.id, user_id, member.display_name, int(self.clock())
            )
            if not claimed:
                if site.status == "claimed" and site.claimer_id == user_id:
                    return False, "You are already running this site."
                if site.status == "claimed":
                    name = safe_name(site.claimer_name or "") or "another pilot"
                    return False, f"This site is already taken by {name}."
                return False, "This site is no longer available."
            await self._edit_ping(server, site)
            return True, f"You are running the {SYSTEMS[site.system]} site."
        # A panel admin may undo, release and clear anyone's site (like a Discord moderator).
        admin = request.get("admin") is True
        if action == "release" and site.status == "open":
            return await self.undo_report(site, user_id, admin=admin)
        if action == "release":
            site, released = await self.repository.release_board_site(site.id, user_id, force=admin)
            if not released:
                return False, "Only the pilot running this site can release it."
            await self._edit_ping(server, site)
            return True, "Released. Someone else can take the site now."
        if action == "gone":
            site, dismissed = await self.repository.dismiss_board_site(
                site.id, user_id, int(self.clock()), force=admin
            )
            if not dismissed:
                return False, (
                    f"{safe_name(site.claimer_name or '') or 'Another pilot'} is running this "
                    "site. Only they or a moderator on Discord can close it."
                )
            await self._delete_ping(site)
            log.info("Site %s marked gone from the panel; guild=%s", site.id, site.guild_id)
            return True, f"Removed the {SYSTEMS[site.system]} site. Nothing was recorded."
        if action == "bugged":
            # The panel sends "trusted" only for accounts that may mark a site bugged.
            return await self.mark_bugged(
                site.id,
                user_id,
                member.display_name,
                guild_id=server.guild_id,
                admin=admin,
                trusted=request.get("trusted") is True,
            )
        if action == "done":
            if site.status not in ("claimed", "expired") or site.claimer_id != user_id:
                return False, "Only the pilot running this site can finish it."
            now = datetime.fromtimestamp(self.clock(), tz=UTC)
            try:
                payout_at, due_at, late = resolve_payout_allow_late(
                    str(request.get("payout", "")), now
                )
            except ValueError:
                return False, INVALID_TIME
            try:
                site, timer = await self.repository.complete_board_site(
                    site_id=site.id,
                    user_id=user_id,
                    interaction_id="web:" + str(request.get("id")),
                    timer_channel_id=server.site_board.timer_channel_id,
                    payout_at=payout_at,
                    due_at=due_at,
                    created_at=int(now.timestamp()),
                    late=late,
                )
            except ValueError as exc:  # also DuplicatePayoutError
                return False, str(exc)
            log.info("Site %s done from the panel; timer=%s", site.id, timer.id)
            await self._delete_ping(site)
            await self._announce(timer, late)
            if late:
                return True, "Recorded. The respawn time has already passed, so no reminder."
            return True, "Recorded. The respawn reminder goes out 23 minutes after the payout."
        return False, "Unknown action."

    async def web_report(self, server, member, system: str) -> tuple[bool, str]:
        channel = await self._channel(server.site_board.channel_id)
        if channel is None:
            return False, OFF
        site, created = await self.repository.report_board_site(
            guild_id=server.guild_id,
            channel_id=server.site_board.channel_id,
            system=system,
            finder_id=str(member.id),
            finder_name=member.display_name,
            now=int(self.clock()),
            cooldown=REPORT_COOLDOWN_SECONDS,
        )
        if not created and (site.system != system or site.status == "claimed"):
            return False, busy_text(site)
        if not created:
            finder = safe_name(site.finder_name) or "someone"
            return False, f"{SYSTEMS[system]} was already reported by {finder}; nobody was pinged."
        role_id = server.site_board.role_id(system)
        try:
            message = await channel.send(
                **site_message(site, role_id),
                view=site_view(site),
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[discord.Object(id=int(role_id))]
                ),
            )
        except discord.HTTPException as exc:
            log.warning("Site ping from the panel failed (%s)", type(exc).__name__)
            await self.repository.drop_board_site(site.id)
            return False, "The bot could not post the ping on Discord."
        await self.repository.set_board_site_message(site.id, str(message.id))
        log.info("Site %s reported in %s from the panel", site.id, system)
        return True, f"Reported {SYSTEMS[system]}. The role was pinged on Discord."

    @staticmethod
    def _recorded_note(timer, late: bool) -> str:
        fix = f" Wrong time? Press **Fix payout time** under the confirmation in <#{timer.channel_id}>."
        if late:
            return (
                "Recorded for /stats and /rank. The respawn time has already passed, "
                "so there will be no reminder." + fix
            )
        return (
            f"Recorded. The respawn reminder goes to <#{timer.channel_id}> <t:{timer.due_at}:R>."
            + fix
        )

    def _confirmation(
        self, timer, late: bool, corrected_by: str | None = None
    ) -> tuple[str | None, discord.Embed | None]:
        """(content, embed): the card, or the admin's own plain text when it was edited."""
        content, embed = timer_reply(timer, inserted=True, messages=self.settings.messages)
        notes = []
        if late:
            notes.append("Recorded without a reminder: the respawn time had already passed.")
        if corrected_by:
            notes.append(f"Payout time corrected by {corrected_by}.")
        if embed is None:
            return "\n".join([content, *notes])[:2000], None
        if notes:
            embed.description = "\n".join(notes)
        return None, embed

    async def _announce(self, timer, late: bool) -> None:
        """Unpinged confirmation in the timer channel, with the Fix payout time button."""
        if self.sender is None:
            return
        content, embed = self._confirmation(timer, late)
        body = {"content": content} if embed is None else {"embeds": [embed.to_dict()]}
        try:
            await self.sender.post_message(
                timer.channel_id,
                {
                    **body,
                    "components": fix_view(timer.id).to_components(),
                    "allowed_mentions": {"parse": [], "users": [], "roles": []},
                },
                retry_server_errors=False,
            )
        except Exception as exc:
            log.warning(
                "Site board confirmation not posted (%s); timer=%s", type(exc).__name__, timer.id
            )
            self._alert(
                f"board-confirmation:{timer.guild_id}",
                f"The site board could not post a confirmation in <#{timer.channel_id}>. Check "
                "that the bot can send messages there. Completions are still recorded.",
            )

    # Payout correction ---------------------------------------------------------

    def _fix_refusal(self, interaction: discord.Interaction, timer) -> str | None:
        if timer is None or timer.guild_id != str(interaction.guild_id):
            return "This completion no longer exists."
        if str(interaction.user.id) != timer.author_id and not is_moderator(interaction):
            return "Only the pilot who reported this site or a moderator can correct it."
        if timer.status not in {"pending", "retry", "skipped_expired"}:
            return (
                "The respawn reminder for this site was already sent, so the payout time can "
                "no longer be changed."
            )
        # The typed HH:MM is read as its latest occurrence, so an old record would move days.
        if interaction.created_at.timestamp() - timer.created_at > FIX_WINDOW_SECONDS:
            return (
                "This completion is too old to correct here. Ask the admin to fix the statistics."
            )
        return None

    async def fix(self, interaction: discord.Interaction, timer_id: int) -> None:
        timer = await self.repository.get_timer(timer_id)
        refusal = self._fix_refusal(interaction, timer)
        if refusal is not None:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        await interaction.response.send_modal(
            TimeModal(
                f"Fix payout — {SYSTEMS[timer.system]}",
                lambda submitted, value: self.apply_fix(submitted, timer_id, value),
            )
        )

    async def apply_fix(self, interaction: discord.Interaction, timer_id: int, value: str) -> None:
        timer = await self.repository.get_timer(timer_id)
        refusal = self._fix_refusal(interaction, timer)
        if refusal is not None:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        try:
            payout_at, due_at, late = resolve_payout_allow_late(value, interaction.created_at)
        except ValueError:
            await interaction.response.send_message(INVALID_TIME, ephemeral=True)
            return
        try:
            timer = await self.repository.correct_timer_payout(
                timer_id, payout_at, due_at, late=late
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        log.info(
            "Timer ID: %s payout corrected by user %s; late=%s", timer.id, interaction.user.id, late
        )
        content, embed = self._confirmation(
            timer, late, safe_name(interaction.user.display_name) or "a moderator"
        )
        try:
            await interaction.response.edit_message(
                content=content,
                embed=embed,
                view=fix_view(timer.id),
                allowed_mentions=NO_MENTIONS,
            )
        except discord.HTTPException:
            await interaction.response.send_message("Payout time corrected.", ephemeral=True)

    # Health, roles and the board message -----------------------------------

    async def check_health(self, guild_id: str) -> bool | None:
        """Whether the bot can run the board in its channel; None when Discord cannot tell now."""
        server = self.board_for(guild_id)
        channel = self.client.get_channel(int(server.site_board.channel_id))
        if channel is None:
            try:
                channel = await self.client.fetch_channel(int(server.site_board.channel_id))
            except (discord.NotFound, discord.Forbidden):
                return False
            except Exception:
                # A network problem or a Discord outage is not a broken board.
                return None
        if not isinstance(channel, discord.TextChannel) or str(channel.guild.id) != server.guild_id:
            return False
        if channel.guild.unavailable or channel.guild.me is None:
            return None
        return not self._missing_permissions(channel)

    def healthy(self, guild_id) -> bool:
        """False only when a check has found the board broken; /timer then works again."""
        return self.health.get(str(guild_id), True)

    async def update_health(self, guild_id: str) -> None:
        server = self.board_for(guild_id)
        healthy = await self.check_health(guild_id)
        previous = self.health.get(guild_id)
        if healthy is None or previous is healthy:
            return
        self.health[guild_id] = healthy
        if healthy and previous is False:
            log.info("Site board works again; guild=%s", guild_id)
            self._alert(
                f"board-up:{guild_id}",
                f"The site board on {server.label} works again. /timer is turned off again.",
            )
            await self.ensure_board(guild_id)
        elif not healthy:
            log.warning("Site board is not usable; /timer is available; guild=%s", guild_id)
            self._alert(
                f"board-down:{guild_id}",
                f"The site board on {server.label} is not working (channel missing or the bot "
                "lacks View Channel, Send Messages, Read Message History or Manage Messages). "
                "/timer works again until the board is fixed.",
            )
        if self.on_health is not None:
            try:
                await self.on_health(guild_id, healthy)
            except Exception as exc:
                log.warning("Command update after a board change failed (%s)", type(exc).__name__)

    async def check_roles(self, guild_id: str) -> None:
        """Alert the admin when a system role is gone or cannot be pinged by the bot."""
        server = self.board_for(guild_id)
        channel = await self._channel(server.site_board.channel_id)
        if channel is None or channel.guild.me is None:
            return
        can_ping_any = channel.permissions_for(channel.guild.me).mention_everyone
        problems = []
        for system, name in SYSTEMS.items():
            role = channel.guild.get_role(int(server.site_board.role_id(system)))
            if role is None:
                problems.append(f"the {name} role does not exist")
            elif not role.mentionable and not can_ping_any:
                problems.append(f"the {name} role is not mentionable")
        timers = await self._channel(server.site_board.timer_channel_id)
        if timers is None or str(timers.guild.id) != server.guild_id:
            problems.append("the timer channel does not exist on this server")
        else:
            allowed = timers.permissions_for(channel.guild.me)
            if not (allowed.view_channel and allowed.send_messages):
                problems.append("the bot cannot send messages in the timer channel")
        if problems:
            log.warning("Site board setup problems; guild=%s count=%s", guild_id, len(problems))
            self._alert(
                f"board-roles:{guild_id}",
                f"Site board on {server.label}: " + "; ".join(problems) + ". Role pings or "
                "respawn reminders will not reach anyone until this is fixed: check the IDs in "
                "the launcher, make the roles mentionable (or give the bot Mention Everyone on "
                "the board channel) and let the bot write in the timer channel.",
            )

    async def on_message_delete(self, guild_id, channel_id, message_id) -> None:
        """Someone deleted the board or a ping by hand: restore the board, close the site."""
        if not self.is_board_channel(guild_id, channel_id):
            return
        guild_id = str(guild_id)
        stored = await self.repository.board_message(guild_id)
        if stored is not None and stored[1] == str(message_id):
            log.info("Site board message was deleted; posting it again; guild=%s", guild_id)
            await self.publish(guild_id)
            return
        for site in await self.repository.active_board_sites(guild_id):
            if site.message_id == str(message_id):
                await self.repository.dismiss_board_site(
                    site.id, "0", int(self.clock()), force=True
                )
                log.info("Site %s closed: its ping was deleted; guild=%s", site.id, guild_id)
