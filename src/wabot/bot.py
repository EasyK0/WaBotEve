import asyncio
import logging

import discord
from discord import app_commands

from wabot.alerts import AdminAlerts
from wabot.backup import BackupManager
from wabot.commands import CommandHandlers, register_commands, timer_command
from wabot.config import Settings
from wabot.list_sightings import ListSightings
from wabot.market import MarketMonitor
from wabot.market_analysis import AnalysisButton
from wabot.market_commands import MarketCommands, register_market_commands
from wabot.models import SYSTEMS
from wabot.panel_bridge import PanelBridge, register_link_command
from wabot.panel_chat import PingButton
from wabot.pvp import PvpMonitor
from wabot.queue import DeliveryQueue
from wabot.repository import Repository
from wabot.roster_watch import RosterWatch
from wabot.site_board import BoardButton, SiteBoard
from wabot.transport import DiscordReminderSender

log = logging.getLogger(__name__)
# Shutdown waits this long for a killmail POST in flight before cancelling it.
PVP_STOP_SECONDS = 10


REMINDER_PROBLEMS = {
    "skipped_expired": "was skipped",
    "failed": "could not be sent",
    "delivery_unknown": "may or may not have been sent",
}


class Wabot(discord.Client):
    def __init__(self, settings: Settings, repository: Repository, *, unclean_start: bool = False):
        board_servers = settings.board_servers()
        # Message events keep the site board channel clean. Their content is read only
        # in the Live chat channels (1.17.0): that needs Message Content Intent switched
        # on for the bot in the Discord Developer Portal.
        chat_channels = settings.chat_channels()
        super().__init__(
            intents=discord.Intents(
                guilds=True,
                guild_messages=bool(board_servers or chat_channels),
                guild_reactions=bool(chat_channels),
                message_content=bool(chat_channels),
            ),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.unclean_start = unclean_start
        self._ready_once = False
        self.repository = repository
        self.tree = app_commands.CommandTree(self)
        self.handlers = CommandHandlers(repository, settings)
        servers = settings.server_settings
        buttons_only = settings.buttons_only_guilds()
        register_commands(
            self.tree,
            self.handlers,
            self._guilds("timers"),
            timer_guilds=[
                guild for guild in self._guilds("timers") if str(guild.id) not in buttons_only
            ],
        )
        self.market = (
            MarketMonitor(self, settings)
            if any(server.market_active for server in servers)
            else None
        )
        self.sender = DiscordReminderSender(
            self, settings.token, settings.guild_ids, messages=settings.messages
        )
        self.pvp = (
            PvpMonitor(self, settings, repository, sender=self.sender)
            if any(server.pvp_active for server in servers)
            else None
        )
        if self.market is not None:
            self.market_handlers = MarketCommands(self.market, self.handlers)
            register_market_commands(self.tree, self.market_handlers, self._guilds("market"))
        # Each server gets only the commands of its enabled features. Commands are
        # registered remotely only by the explicit `sync` CLI command.
        self.sender.board_channels = dict(buttons_only)
        self.alerts = AdminAlerts(
            self,
            settings.alerts_admin_id,
            self.sender,
            log_channel_id=settings.alerts_log_channel_id,
            list_channel_id=settings.alerts_list_channel_id,
            list_pochven=settings.alerts_list_pochven,
        )
        if self.market is not None:
            self.market.alerts = self.alerts
        if self.pvp is not None:
            self.pvp.alerts = self.alerts
        self.site_board = (
            SiteBoard(self, settings, repository, alerts=self.alerts, sender=self.sender)
            if board_servers
            else None
        )
        if self.site_board is not None:
            self.handlers.board_healthy = self.site_board.healthy
            self.site_board.on_health = self.board_health_changed
            register_site_board_command(
                self.tree,
                self.site_board,
                [discord.Object(id=int(server.guild_id)) for server in board_servers],
            )
        # With a web panel on this machine, pilots can use the board from the panel too.
        panel_folder = settings.database_path.parent / "panel"
        self.panel_bridge = (
            PanelBridge(self, self.site_board, panel_folder, chat_channels=chat_channels)
            if (self.site_board is not None or chat_channels) and panel_folder.is_dir()
            else None
        )
        # The daily 7.62 list check needs only the panel folder (the web panel's server).
        self.roster_watch = (
            RosterWatch(panel_folder, alerts=self.alerts) if panel_folder.is_dir() else None
        )
        # Listed 7.62 pilots on a Pochven killmail, when switched on (2.4.0).
        if self.pvp is not None and panel_folder.is_dir() and settings.alerts_list_pochven:
            self.pvp.sightings = ListSightings(panel_folder, self.alerts, self.pvp._name)
        if self.panel_bridge is not None:
            register_link_command(
                self.tree,
                self.panel_bridge,
                [discord.Object(id=int(server.guild_id)) for server in board_servers],
            )
        self.queue = DeliveryQueue(repository, self.sender, on_problem=self.reminder_problem)
        self.backups = BackupManager(repository, settings.backup_dir, settings.offsite_backup_dir)
        self.backups.on_failure = lambda error: self.alerts.notify(
            "backup", f"The database backup failed ({error}). I will try again in one hour."
        )
        self.background: list[asyncio.Task] = []
        # Shutdowns started by a failed worker; kept referenced until they finish.
        self._failure_tasks: set[asyncio.Task] = set()
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._queue_started = False
        self.background_failed = False
        self.tree.on_error = self.command_error

    def _guilds(self, feature: str) -> list[discord.Object]:
        return [discord.Object(id=int(guild)) for guild in self.settings.feature_guilds(feature)]

    async def setup_hook(self) -> None:
        # setup_hook runs once per login; on_ready may run after every reconnect.
        if self.background or self._closing:
            return
        self.background = [
            asyncio.create_task(self.run_queue(), name="reminder-queue"),
            asyncio.create_task(self.backups.run(), name="daily-backup"),
        ]
        if self.market is not None:
            # Buttons under earlier reports keep working after a restart.
            self.add_dynamic_items(AnalysisButton)
            self.background.append(asyncio.create_task(self.run_market(), name="market-reports"))
        if self.pvp is not None:
            self.background.append(asyncio.create_task(self.run_pvp(), name="pochven-pvp"))
        if self.site_board is not None:
            self.add_dynamic_items(BoardButton)
            self.background.append(asyncio.create_task(self.run_site_board(), name="site-board"))
        if self.panel_bridge is not None:
            self.add_dynamic_items(PingButton)  # answers under map ping cards
            self.background.append(
                asyncio.create_task(self.run_panel_bridge(), name="panel-bridge")
            )
        if self.roster_watch is not None:
            self.background.append(
                asyncio.create_task(self.roster_watch.run(), name="roster-watch")
            )
        for task in self.background:
            task.add_done_callback(self.worker_finished)

    async def run_queue(self) -> None:
        await self.wait_until_ready()
        self._queue_started = True
        await self.queue.run()

    async def run_market(self) -> None:
        await self.wait_until_ready()
        await self.market.run()

    async def run_pvp(self) -> None:
        await self.wait_until_ready()
        await self.pvp.run()

    async def board_health_changed(self, guild_id: str, healthy: bool) -> None:
        """Bring /timer back on a server whose board is broken; remove it when it works."""
        if guild_id not in self.settings.buttons_only_guilds():
            return
        guild = discord.Object(id=int(guild_id))
        wanted = not healthy
        if wanted and self.tree.get_command("timer", guild=guild) is None:
            self.tree.add_command(timer_command(self.handlers), guild=guild)
        elif not wanted:
            self.tree.remove_command("timer", guild=guild)
        registered = {command.name for command in await self.tree.fetch_commands(guild=guild)}
        if ("timer" in registered) != wanted:
            await self.tree.sync(guild=guild)
            log.info("/timer %s on guild %s", "restored" if wanted else "removed again", guild_id)

    async def run_panel_bridge(self) -> None:
        await self.wait_until_ready()
        await self.panel_bridge.run()

    async def run_site_board(self) -> None:
        await self.wait_until_ready()
        await self.site_board.run()

    def reminder_problem(self, timer_id, timer, status, reason) -> None:
        where = f" for {SYSTEMS.get(timer.system, timer.system)}" if timer is not None else ""
        self.alerts.notify(
            f"reminder:{timer_id}:{status}",
            f"Respawn reminder{where} (timer {timer_id}) {REMINDER_PROBLEMS.get(status, status)}. "
            f"Reason: {reason}",
        )

    def worker_finished(self, task: asyncio.Task) -> None:
        if self._closing or task.cancelled():
            return
        error = task.exception()
        self.background_failed = True
        log.error(
            "Background worker stopped: %s (%s)",
            task.get_name(),
            type(error).__name__ if error else "unexpected exit",
        )
        closing = asyncio.create_task(self._close_after_failure(task.get_name(), error))
        self._failure_tasks.add(closing)
        closing.add_done_callback(self._failure_tasks.discard)

    async def _close_after_failure(self, name: str, error: BaseException | None) -> None:
        await self.alerts.send(
            f"worker:{name}",
            f"Background task `{name}` stopped "
            f"({type(error).__name__ if error else 'unexpected exit'}). The bot is shutting "
            "down so it can be restarted.",
        )
        await self.close()

    async def on_ready(self) -> None:
        log.info(
            "Connected to Discord as bot ID %s; configured guilds=%s",
            self.user.id,
            len(self.settings.guild_ids),
        )
        first = not self._ready_once
        self._ready_once = True
        if first and self.unclean_start:
            self.alerts.notify(
                "unclean-start",
                "The bot started again after an unexpected stop (crash, killed process or power "
                "loss). Reminders that were being sent at that moment are reported separately.",
            )
        for guild_id in self.settings.guild_ids:
            if self.get_guild(int(guild_id)) is None:
                log.warning("Bot is not present in configured guild %s", guild_id)
                if first:
                    self.alerts.notify(
                        f"missing-guild:{guild_id}",
                        f"The bot is not on server {guild_id}. Invite it again or remove the "
                        "server in the launcher.",
                    )
        for server in self.settings.server_settings:
            problems = []
            if server.market and not server.market_active:
                log.warning("Market reports enabled without a channel; guild=%s", server.guild_id)
                problems.append("market reports are on but have no channel")
            if server.pvp and not server.pvp_active:
                log.warning("Pochven PvP enabled without channels; guild=%s", server.guild_id)
                problems.append("PvP is on but has no channels")
            conflict = server.board_conflict()
            if server.board_active and conflict:
                log.warning("Site board disabled: channel conflict; guild=%s", server.guild_id)
                problems.append(f"the site board is off: {conflict[0].lower() + conflict[1:]}")
            if first and problems and server.guild_id is not None:
                self.alerts.notify(
                    f"setup:{server.guild_id}",
                    f"Server {server.label}: " + "; ".join(problems) + ".",
                )
        log.info(
            "Features: market=%s pvp=%s",
            "on" if self.market is not None else "off",
            "on" if self.pvp is not None else "off",
        )

    def _chat(self):
        bridge = getattr(self, "panel_bridge", None)
        return bridge.chat if bridge is not None else None

    async def on_message(self, message: discord.Message) -> None:
        if self.site_board is not None:
            await self.site_board.on_message(message)
        if self._chat() is not None:
            await self._chat().on_message(message)

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        if self._chat() is not None:
            self._chat().on_edit(payload)

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if self._chat() is not None:
            self._chat().on_reaction(payload, True)

    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        if self._chat() is not None:
            self._chat().on_reaction(payload, False)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if self.site_board is not None:
            await self.site_board.on_message_delete(
                payload.guild_id, payload.channel_id, payload.message_id
            )
        if self._chat() is not None:
            self._chat().on_delete(payload.channel_id, payload.message_id)

    async def on_disconnect(self) -> None:
        log.warning("Discord gateway disconnected; reconnect handled by discord.py")

    async def command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        log.error("Command failed; interaction=%s error=%s", interaction.id, type(error).__name__)
        try:
            await self.handlers.private(
                interaction, "The command could not be completed. Please try again."
            )
        except discord.HTTPException:
            log.warning("Could not respond to interaction %s", interaction.id)

    async def close(self) -> None:
        async with self._close_lock:
            if self._closing:
                return
            self._closing = True
            self.queue.stop()
            self.backups.stop()
            if self.site_board is not None:
                self.site_board.stop()
            if getattr(self, "roster_watch", None) is not None:
                self.roster_watch.stop()
            if getattr(self, "panel_bridge", None) is not None:
                self.panel_bridge.stop()
                for task in self.background:
                    if task.get_name() == "site-board":
                        task.cancel()
            if self.pvp is not None:
                self.pvp.stop()
                pvp_tasks = [task for task in self.background if task.get_name() == "pochven-pvp"]
                # Let an in-flight Discord POST finish and record "sent"; cancelling it
                # would leave its delivery uncertain. Cancel only if it hangs.
                if pvp_tasks and self.pvp.scanning:
                    await asyncio.wait(pvp_tasks, timeout=PVP_STOP_SECONDS)
                for task in pvp_tasks:
                    task.cancel()
                await asyncio.gather(*pvp_tasks, return_exceptions=True)
                await self.pvp.close()
            if self.market is not None:
                self.market.stop()
                for task in self.background:
                    if task.get_name() == "market-reports":
                        task.cancel()
                await self.market.close()
            if not self._queue_started:
                for task in self.background:
                    if task.get_name() == "reminder-queue":
                        task.cancel()
            if self.background:
                await asyncio.gather(*self.background, return_exceptions=True)
            if self.pvp is not None and self.pvp.sightings is not None:
                await self.pvp.sightings.drain()
            await self.alerts.drain()
            await self.sender.close()
            await super().close()


def register_site_board_command(tree: app_commands.CommandTree, board: SiteBoard, guilds) -> None:
    async def site_board(interaction: discord.Interaction) -> None:
        if board.board_for(interaction.guild_id) is None:
            await interaction.response.send_message(
                "The site board is not set up for this server in the Wabot launcher.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await board.publish(str(interaction.guild_id))
        except discord.HTTPException as exc:
            log.warning("Site board publish failed (%s)", type(exc).__name__)
            result = "The site board could not be posted. Check the bot's permissions."
        await interaction.edit_original_response(content=result)

    command = app_commands.Command(
        name="site-board",
        description="Post or renew the site board message (admins).",
        callback=site_board,
    )
    command.guild_only = True
    command.default_permissions = discord.Permissions(manage_guild=True)
    tree.add_command(command, guilds=guilds)
