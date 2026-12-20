import logging

import discord
from discord import app_commands

from wabot.config import Settings
from wabot.formatting import NO_MENTIONS, rank_message, safe_name, stats_message, timer_reply
from wabot.models import SYSTEMS
from wabot.repository import DuplicatePayoutError, Repository, TimerLimitError
from wabot.timekeeping import eve_time, resolve_payout

log = logging.getLogger(__name__)
CONTEXT_ERROR = "Use this command in a configured server text channel."
PERMISSION_ERROR = (
    "I need Send Messages and Mention Everyone in this channel. No completion was recorded."
)
SAVE_ERROR = "Could not save the timer. No site was recorded."
FEATURE_ERROR = "This feature is turned off for this server in the Wabot launcher."
# Each timer pings @everyone later, so one member cannot queue a pile of pings.
MAX_ACTIVE_PER_AUTHOR = 1
MAX_ACTIVE_PER_GUILD = 3
AUTHOR_LIMIT_ERROR = (
    "You already have a timer waiting for its reminder. No completion was recorded. "
    "An administrator can cancel a wrong timer with /cancel-timer."
)
GUILD_LIMIT_ERROR = (
    f"This server already has {MAX_ACTIVE_PER_GUILD} timers waiting for their reminders. "
    "No completion was recorded. An administrator can cancel a wrong timer with /cancel-timer."
)
ADMIN_ERROR = "Only server administrators can cancel timers."


class CommandHandlers:
    def __init__(self, repository: Repository, settings: Settings):
        self.repository = repository
        self.settings = settings
        # Set by the bot: False while a server's site board is broken, so /timer works.
        self.board_healthy = lambda guild_id: True

    async def private(self, interaction: discord.Interaction, message: str) -> None:
        if interaction.response.is_done():
            await interaction.edit_original_response(content=message, allowed_mentions=NO_MENTIONS)
        else:
            await interaction.response.send_message(
                message, ephemeral=True, allowed_mentions=NO_MENTIONS
            )

    async def context(
        self, interaction: discord.Interaction, *, timer: bool = False, feature: str = "timers"
    ) -> bool:
        if (
            interaction.guild is None
            or str(interaction.guild_id) not in self.settings.guild_ids
            or not isinstance(interaction.channel, discord.TextChannel)
            or interaction.channel.type != discord.ChannelType.text
        ):
            await self.private(interaction, CONTEXT_ERROR)
            return False
        if not self.settings.feature_enabled(interaction.guild_id, feature):
            await self.private(interaction, FEATURE_ERROR)
            return False
        permissions = interaction.app_permissions
        if (
            not permissions.view_channel
            or not permissions.send_messages
            or (
                timer
                and self.settings.messages.timer_mentions_everyone()
                and not permissions.mention_everyone
            )
        ):
            await self.private(
                interaction,
                PERMISSION_ERROR
                if timer
                else "I need View Channel and Send Messages in this channel.",
            )
            return False
        return True

    async def public_result(
        self, interaction: discord.Interaction, message: str | None, embed=None
    ) -> None:
        # A deferred ephemeral interaction's first followup inherits its privacy.
        # Complete it first, then post a separate public followup. Errors stay private.
        extra = {"embed": embed} if embed is not None else {}
        try:
            await interaction.edit_original_response(
                content=message, allowed_mentions=NO_MENTIONS, **extra
            )
            await interaction.followup.send(
                message, ephemeral=False, allowed_mentions=NO_MENTIONS, **extra
            )
            await interaction.delete_original_response()
        except discord.HTTPException:
            log.warning(
                "Command result delivery unavailable; interaction=%s. A committed timer remains recorded.",
                interaction.id,
            )

    @app_commands.guild_only()
    @app_commands.describe(
        time="Payout time as HH:MM in EVE Time (UTC)",
        system="System where the previous site was completed",
    )
    @app_commands.choices(
        system=[app_commands.Choice(name=name, value=key) for key, name in SYSTEMS.items()]
    )
    async def timer(self, interaction: discord.Interaction, time: str, system: str) -> None:
        board_channel = self.settings.buttons_only_guilds().get(str(interaction.guild_id))
        if board_channel is not None and self.board_healthy(interaction.guild_id):
            # The command may still be visible until the next command sync.
            await self.private(
                interaction,
                f"/timer is turned off on this server. Use the site board in <#{board_channel}>: "
                "press the system, then I'm running it, then Done. No completion was recorded.",
            )
            return
        if not await self.context(interaction, timer=True):
            return
        if system not in SYSTEMS:
            await self.private(interaction, "Choose Kino, Niarja or Archee.")
            return
        try:
            payout_at, due_at = resolve_payout(time, interaction.created_at)
        except ValueError as exc:
            await self.private(interaction, str(exc))
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            timer, inserted = await self.repository.record_timer(
                interaction_id=str(interaction.id),
                guild_id=str(interaction.guild_id),
                channel_id=str(interaction.channel_id),
                author_id=str(interaction.user.id),
                author_name=interaction.user.display_name,
                system=system,
                payout_at=payout_at,
                due_at=due_at,
                created_at=int(interaction.created_at.timestamp()),
                max_per_author=MAX_ACTIVE_PER_AUTHOR,
                max_per_guild=MAX_ACTIVE_PER_GUILD,
                reject_duplicate_payout=True,
            )
        except DuplicatePayoutError as exc:
            await self.private(interaction, str(exc))
            return
        except TimerLimitError as exc:
            log.info("Timer refused (%s limit) guild=%s", exc, interaction.guild_id)
            await self.private(
                interaction, AUTHOR_LIMIT_ERROR if str(exc) == "author" else GUILD_LIMIT_ERROR
            )
            return
        except Exception as exc:
            log.error(
                "Timer insert failed; interaction=%s error=%s", interaction.id, type(exc).__name__
            )
            await self.private(interaction, SAVE_ERROR)
            return
        log.info("Timer ID: %s accepted (inserted=%s) guild=%s", timer.id, inserted, timer.guild_id)
        content, embed = timer_reply(timer, inserted=inserted, messages=self.settings.messages)
        await self.public_result(interaction, content, embed)

    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        timer_id="Timer ID from the confirmation; leave empty to list waiting timers"
    )
    async def cancel_timer(
        self, interaction: discord.Interaction, timer_id: app_commands.Range[int, 1] | None = None
    ) -> None:
        if not await self.context(interaction):
            return
        if not interaction.permissions.administrator:
            await self.private(interaction, ADMIN_ERROR)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild_id = str(interaction.guild_id)
        try:
            if timer_id is None:
                waiting = await self.repository.active_timers(guild_id)
            else:
                timer = await self.repository.cancel_timer(guild_id, timer_id)
        except Exception as exc:
            log.error("Timer cancel failed: %s", type(exc).__name__)
            await self.private(interaction, "Could not cancel the timer. Please try again.")
            return
        if timer_id is None:
            if not waiting:
                await self.private(interaction, "No timers are waiting for a reminder.")
                return
            rows = "\n".join(
                f"Timer ID {t.id}: {SYSTEMS[t.system]}, reminder {eve_time(t.due_at)}, "
                f"by {safe_name(t.author_name) or 'User ' + t.author_id}"
                for t in waiting
            )
            await self.private(interaction, "Waiting timers:\n" + rows)
            return
        if timer is None:
            await self.private(
                interaction, f"Timer ID {timer_id} is not waiting for a reminder in this server."
            )
            return
        log.info(
            "Timer ID: %s cancelled by admin=%s guild=%s", timer.id, interaction.user.id, guild_id
        )
        await self.private(
            interaction,
            f"Timer ID {timer.id} ({SYSTEMS[timer.system]}) cancelled. "
            "No reminder will be sent and it no longer counts as a completion.",
        )

    @app_commands.guild_only()
    async def stats(self, interaction: discord.Interaction) -> None:
        if not await self.context(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            counts = await self.repository.stats(str(interaction.guild_id))
        except Exception as exc:
            log.error("Stats query failed: %s", type(exc).__name__)
            await self.private(
                interaction, "Could not load completion statistics. Please try again."
            )
            return
        await self.public_result(interaction, stats_message(counts, self.settings.messages))

    @app_commands.guild_only()
    @app_commands.describe(page="Leaderboard page (10 people per page; default 1)")
    async def rank(
        self, interaction: discord.Interaction, page: app_commands.Range[int, 1] = 1
    ) -> None:
        if not await self.context(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await self.repository.leaderboard(str(interaction.guild_id), page)
        except ValueError as exc:
            await self.private(interaction, str(exc))
            return
        except Exception as exc:
            log.error("Leaderboard query failed: %s", type(exc).__name__)
            await self.private(interaction, "Could not load the leaderboard. Please try again.")
            return
        if not result.entries:
            await self.private(interaction, "No sites recorded yet.")
            return
        await self.public_result(
            interaction, rank_message(result, interaction.guild, self.settings.messages)
        )


TIMER_DESCRIPTION = "Record a completed site and remind everyone 23 minutes after its payout."


def timer_command(handlers: CommandHandlers) -> app_commands.Command:
    return app_commands.Command(
        name="timer", description=TIMER_DESCRIPTION, callback=handlers.timer
    )


def register_commands(
    tree: app_commands.CommandTree, handlers: CommandHandlers, guilds=None, timer_guilds=None
) -> None:
    """Global commands by default; `guilds` limits them to servers with timers enabled.

    `timer_guilds` narrows /timer further: servers whose site board replaces it are left out.
    """
    if guilds is not None and not guilds:
        return
    for name, description in (
        ("timer", TIMER_DESCRIPTION),
        ("stats", "Show reported site completions in this server, for all time."),
        ("rank", "Show the all-time completion reports leaderboard for this server."),
        ("cancel-timer", "Admins: cancel a wrong timer so it does not ping everyone."),
    ):
        targets = timer_guilds if name == "timer" and timer_guilds is not None else guilds
        if targets is not None and not targets:
            continue
        tree.add_command(
            app_commands.Command(
                name=name,
                description=description,
                callback=getattr(handlers, name.replace("-", "_")),
            ),
            **({} if targets is None else {"guilds": targets}),
        )
