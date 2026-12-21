"""Durable completion records and atomic reminder delivery claims."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from importlib.resources import files
from pathlib import Path

import aiosqlite

from .models import PAGE_SIZE, SYSTEMS, TIMER_SECONDS, BoardSite, RankEntry, RankPage, Timer

log = logging.getLogger(__name__)


class DuplicatePayoutError(ValueError):
    """A completion for this server, system and payout time is already recorded."""


# Timers that can still post a reminder.
ACTIVE_STATUSES = ("pending", "retry", "sending")


class TimerLimitError(Exception):
    """A new timer was refused because too many reminders are already waiting."""


class Repository:
    def __init__(self, path: Path | str, *, upgrade_copy: bool = True) -> None:
        self.path = Path(path)
        # Before migrating an existing database, keep a copy an older version can open.
        self.upgrade_copy = upgrade_copy
        self._connection: aiosqlite.Connection | None = None
        # A transaction belongs to one coroutine, even though aiosqlite shares
        # a connection between coroutines. SQLite also protects other processes.
        self._lock = asyncio.Lock()

    @property
    def _db(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("Repository has not been initialized.")
        return self._connection

    async def initialize(self) -> None:
        async with self._lock:
            if self._connection is not None:
                return
            await asyncio.to_thread(self.path.parent.mkdir, parents=True, exist_ok=True)
            if self.upgrade_copy:
                await asyncio.to_thread(self._copy_before_upgrade)
            db = await aiosqlite.connect(str(self.path), timeout=10, isolation_level=None)
            db.row_factory = aiosqlite.Row
            try:
                await db.execute("PRAGMA busy_timeout = 10000")
                await db.execute("PRAGMA journal_mode = WAL")
                await db.execute("PRAGMA synchronous = FULL")
                await db.execute("PRAGMA foreign_keys = ON")
                await self._migrate(db)
            except BaseException:
                await db.close()
                raise
            self._connection = db

    @staticmethod
    def _latest_version() -> int:
        return sum(
            1 for entry in files("wabot.migrations").iterdir() if entry.name.endswith(".sql")
        )

    def _copy_before_upgrade(self) -> Path | None:
        if not self.path.is_file() or self.path.stat().st_size == 0:
            return None
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as source:
            version = source.execute("PRAGMA user_version").fetchone()[0]
            if not 0 < version < self._latest_version():
                return None
            target = self.path.with_name(f"{self.path.name}.before-upgrade-v{version}")
            if target.exists():
                return target
            temporary = target.with_name(target.name + ".tmp")
            temporary.unlink(missing_ok=True)
            with closing(sqlite3.connect(temporary)) as copy:
                source.backup(copy)
        temporary.replace(target)
        return target

    @staticmethod
    async def _migrate(db: aiosqlite.Connection) -> None:
        migrations = sorted(
            (entry for entry in files("wabot.migrations").iterdir() if entry.name.endswith(".sql")),
            key=lambda entry: entry.name,
        )
        versions = [int(entry.name.split("_", 1)[0]) for entry in migrations]
        if versions != list(range(1, len(versions) + 1)):
            raise RuntimeError("Database migrations must be numbered consecutively.")
        # The version check and migration share a write transaction so concurrent
        # first starts cannot both decide to create the schema.
        try:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("PRAGMA user_version") as cursor:
                row = await cursor.fetchone()
            version = row[0]
            if version > len(migrations):
                raise RuntimeError(
                    f"Database schema version {version} is newer than this application "
                    f"supports ({len(migrations)})."
                )
            for number, migration in enumerate(migrations, start=1):
                if number <= version:
                    continue
                statement = ""
                for line in migration.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        await db.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError(f"Incomplete SQL in {migration.name}.")
                # The value comes exclusively from bundled migration numbering.
                await db.execute(f"PRAGMA user_version = {number}")
                if migration.name == "007_duplicate_payouts.sql":
                    async with db.execute(
                        "SELECT id, kept_id, system, payout_at, author_name "
                        "FROM removed_duplicate_timers"
                    ) as cursor:
                        for row in await cursor.fetchall():
                            log.warning(
                                "Removed duplicate completion: timer %s (copy of %s) %s "
                                "payout_at=%s pilot=%s",
                                *row,
                            )
            await db.commit()
        except BaseException:
            await asyncio.shield(db.rollback())
            raise

    async def close(self) -> None:
        async with self._lock:
            if self._connection is not None:
                await self._connection.close()
                self._connection = None

    async def load_pvp_state(self) -> dict:
        async with self._transaction(write=False) as db:
            async with db.execute("SELECT payload FROM pvp_state WHERE id = 1") as cursor:
                row = await cursor.fetchone()
            return json.loads(row[0]) if row else {}

    async def save_pvp_state(self, state: dict) -> None:
        # Serialized on the event loop: json.dumps holds the GIL, so a worker thread would
        # not keep the loop responsive, and nothing can change the state mid-dump this way.
        payload = json.dumps(state)
        async with self._transaction() as db:
            await db.execute(
                "INSERT INTO pvp_state (id, payload) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                (payload,),
            )

    @asynccontextmanager
    async def _transaction(self, *, write: bool = True) -> AsyncIterator[aiosqlite.Connection]:
        async with self._lock:
            db = self._db
            try:
                await db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
                await db.commit()
            except BaseException:
                await asyncio.shield(db.rollback())
                raise

    @staticmethod
    def _timer(row: aiosqlite.Row) -> Timer:
        return Timer(**dict(row))

    async def record_timer(
        self,
        *,
        interaction_id: str,
        guild_id: str,
        channel_id: str,
        author_id: str,
        author_name: str,
        system: str,
        payout_at: int,
        due_at: int,
        created_at: int,
        status: str = "pending",
        last_error: str | None = None,
        reject_duplicate_payout: bool = False,
        max_per_author: int | None = None,
        max_per_guild: int | None = None,
    ) -> tuple[Timer, bool]:
        """Record a timer. The optional limits count timers that can still post a reminder."""
        async with self._transaction() as db:
            return await self._insert_timer(
                db,
                interaction_id=interaction_id,
                guild_id=guild_id,
                channel_id=channel_id,
                author_id=author_id,
                author_name=author_name,
                system=system,
                payout_at=payout_at,
                due_at=due_at,
                created_at=created_at,
                status=status,
                last_error=last_error,
                reject_duplicate_payout=reject_duplicate_payout,
                max_per_author=max_per_author,
                max_per_guild=max_per_guild,
            )

    async def _insert_timer(
        self,
        db: aiosqlite.Connection,
        *,
        interaction_id: str,
        guild_id: str,
        channel_id: str,
        author_id: str,
        author_name: str,
        system: str,
        payout_at: int,
        due_at: int,
        created_at: int,
        status: str = "pending",
        last_error: str | None = None,
        reject_duplicate_payout: bool = False,
        max_per_author: int | None = None,
        max_per_guild: int | None = None,
    ) -> tuple[Timer, bool]:
        if status not in {"pending", "skipped_expired"}:
            raise ValueError(f"Invalid initial timer status: {status}")
        # Check first: replaying an interaction always returns its original
        # record, even if a caller has subsequently changed its parameters.
        async with db.execute(
            "SELECT * FROM timers WHERE interaction_id = ?", (str(interaction_id),)
        ) as cursor:
            existing = await cursor.fetchone()
        if existing is not None:
            return self._timer(existing), False
        # One site has one payout: /timer and the site board's Done never count it twice.
        if reject_duplicate_payout:
            await self._reject_duplicate_payout(db, guild_id, system, payout_at)
        await self._check_limits(db, str(guild_id), str(author_id), max_per_author, max_per_guild)
        async with db.execute(
            """INSERT INTO timers (
                interaction_id, guild_id, channel_id, author_id, author_name,
                system, payout_at, due_at, created_at, next_attempt_at, status, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (interaction_id) DO NOTHING""",
            (
                str(interaction_id),
                str(guild_id),
                str(channel_id),
                str(author_id),
                author_name,
                system,
                payout_at,
                due_at,
                created_at,
                due_at,
                status,
                last_error,
            ),
        ) as cursor:
            inserted = cursor.rowcount == 1
        async with db.execute(
            "SELECT * FROM timers WHERE interaction_id = ?", (str(interaction_id),)
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise RuntimeError("Inserted timer could not be read back.")
        return self._timer(row), inserted

    @staticmethod
    async def _reject_duplicate_payout(
        db: aiosqlite.Connection,
        guild_id: str,
        system: str,
        payout_at: int,
        exclude_id: int | None = None,
        outcome: str = "No second completion was recorded.",
    ) -> None:
        # Kino, Niarja and Archee share one site, which respawns TIMER_SECONDS after a
        # payout: a second payout in any of the three closer than that is the same site.
        async with db.execute(
            "SELECT id FROM timers WHERE guild_id = ? AND payout_at > ? AND payout_at < ? "
            "AND status <> 'cancelled' AND id IS NOT ? LIMIT 1",
            (str(guild_id), payout_at - TIMER_SECONDS, payout_at + TIMER_SECONDS, exclude_id),
        ) as cursor:
            if await cursor.fetchone() is not None:
                raise DuplicatePayoutError(
                    "A completion for this site is already recorded: Kino, Niarja and Archee "
                    f"share one site, which respawns 23 minutes after a payout. {outcome}"
                )

    async def correct_timer_payout(
        self, timer_id: int, payout_at: int, due_at: int, *, late: bool
    ) -> Timer:
        """Move a completion to another payout time while its reminder has not gone out."""
        async with self._transaction() as db:
            async with db.execute("SELECT * FROM timers WHERE id = ?", (timer_id,)) as cursor:
                row = await cursor.fetchone()
            if row is None:
                raise ValueError("This completion no longer exists.")
            timer = self._timer(row)
            if timer.status not in {"pending", "retry", "skipped_expired"}:
                raise ValueError(
                    "The respawn reminder for this site was already sent, so the payout time "
                    "can no longer be changed."
                )
            await self._reject_duplicate_payout(
                db,
                timer.guild_id,
                timer.system,
                payout_at,
                exclude_id=timer_id,
                outcome="Nothing was changed.",
            )
            await db.execute(
                """UPDATE timers SET payout_at = ?, due_at = ?, next_attempt_at = ?,
                    status = ?, attempt_count = 0, last_error = ?
                WHERE id = ? AND status IN ('pending', 'retry', 'skipped_expired')""",
                (
                    payout_at,
                    due_at,
                    due_at,
                    "skipped_expired" if late else "pending",
                    "Payout corrected to a passed respawn time; no reminder." if late else None,
                    timer_id,
                ),
            )
            async with db.execute("SELECT * FROM timers WHERE id = ?", (timer_id,)) as cursor:
                return self._timer(await cursor.fetchone())

    # Site board ------------------------------------------------------------

    @staticmethod
    def _site(row: aiosqlite.Row) -> BoardSite:
        return BoardSite(**dict(row))

    async def _get_site(self, db: aiosqlite.Connection, site_id: int) -> BoardSite | None:
        async with db.execute("SELECT * FROM board_sites WHERE id = ?", (site_id,)) as cursor:
            row = await cursor.fetchone()
        return self._site(row) if row is not None else None

    async def get_board_site(self, site_id: int) -> BoardSite | None:
        async with self._transaction(write=False) as db:
            return await self._get_site(db, site_id)

    async def report_board_site(
        self,
        *,
        guild_id: str,
        channel_id: str,
        system: str,
        finder_id: str,
        finder_name: str,
        now: int,
        cooldown: int,
    ) -> tuple[BoardSite, bool]:
        """A new open site, or (recent site, False) if the system was reported within `cooldown`,
        or (open site, False) while Kino, Niarja or Archee has an open or claimed report, the
        same system included: the three share one site, so a report waits for Gone, Undo,
        Done or the claim to expire."""
        if system not in SYSTEMS:
            raise ValueError("Unknown system.")
        async with self._transaction() as db:
            async with db.execute(
                # Every recent report counts, also one already closed with Gone, so the
                # role cannot be pinged again and again through report -> Gone -> report.
                """SELECT * FROM board_sites WHERE guild_id = ? AND system = ?
                AND found_at > ?
                ORDER BY found_at DESC, id DESC LIMIT 1""",
                (str(guild_id), system, now - cooldown),
            ) as cursor:
                recent = await cursor.fetchone()
            if recent is not None:
                return self._site(recent), False
            async with db.execute(
                """SELECT * FROM board_sites WHERE guild_id = ?
                AND status IN ('open', 'claimed') ORDER BY found_at DESC, id DESC LIMIT 1""",
                (str(guild_id),),
            ) as cursor:
                active = await cursor.fetchone()
            if active is not None:
                return self._site(active), False
            async with db.execute(
                """INSERT INTO board_sites
                (guild_id, channel_id, system, finder_id, finder_name, found_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (str(guild_id), str(channel_id), system, str(finder_id), finder_name, now),
            ) as cursor:
                site_id = cursor.lastrowid
            return await self._get_site(db, site_id), True

    async def set_board_site_message(self, site_id: int, message_id: str | None) -> None:
        async with self._transaction() as db:
            await db.execute(
                "UPDATE board_sites SET message_id = ? WHERE id = ?",
                (str(message_id) if message_id is not None else None, site_id),
            )

    async def drop_board_site(self, site_id: int) -> None:
        """The ping could not be posted, so the report never became visible."""
        async with self._transaction() as db:
            await db.execute(
                "DELETE FROM board_sites WHERE id = ? AND status IN ('open', 'claimed')",
                (site_id,),
            )

    async def undo_board_report(
        self, site_id: int, user_id: str, since: int, *, force: bool = False
    ) -> tuple[BoardSite | None, bool]:
        """A misclicked report: its finder takes it back while nobody runs it yet and it is
        newer than `since`; an admin (`force`) any time. The row goes, so nothing counts
        and no cooldown is left."""
        async with self._transaction() as db:
            site = await self._get_site(db, site_id)
            async with db.execute(
                "DELETE FROM board_sites WHERE id = ? AND status = 'open' "
                "AND ((finder_id = ? AND found_at >= ?) OR ?)",
                (site_id, str(user_id), since, 1 if force else 0),
            ) as cursor:
                return site, cursor.rowcount == 1

    async def claim_board_site(
        self, site_id: int, user_id: str, user_name: str, now: int
    ) -> tuple[BoardSite | None, bool]:
        """(site, True) for the first claimer; otherwise the site as it is now and False."""
        async with self._transaction() as db:
            async with db.execute(
                """UPDATE board_sites SET status = 'claimed', claimer_id = ?, claimer_name = ?,
                claimed_at = ? WHERE id = ? AND status = 'open'""",
                (str(user_id), user_name, now, site_id),
            ) as cursor:
                claimed = cursor.rowcount == 1
            return await self._get_site(db, site_id), claimed

    async def release_board_site(
        self, site_id: int, user_id: str, *, force: bool = False
    ) -> tuple[BoardSite | None, bool]:
        """The runner (or an admin with `force`) gives the site back to the board."""
        async with self._transaction() as db:
            async with db.execute(
                """UPDATE board_sites SET status = 'open', claimer_id = NULL,
                claimer_name = NULL, claimed_at = NULL
                WHERE id = ? AND status = 'claimed' AND (claimer_id = ? OR ?)""",
                (site_id, str(user_id), 1 if force else 0),
            ) as cursor:
                released = cursor.rowcount == 1
            return await self._get_site(db, site_id), released

    async def dismiss_board_site(
        self, site_id: int, user_id: str, now: int, *, force: bool = False
    ) -> tuple[BoardSite | None, bool]:
        """Close a site someone else finished.

        A claimed site can be closed only by its pilot, or by a moderator (`force`).
        """
        async with self._transaction() as db:
            async with db.execute(
                """UPDATE board_sites SET status = 'expired', closed_at = ?
                WHERE id = ? AND (status = 'open' OR (status = 'claimed' AND (claimer_id = ? OR ?)))""",
                (now, site_id, str(user_id), 1 if force else 0),
            ) as cursor:
                dismissed = cursor.rowcount == 1
            return await self._get_site(db, site_id), dismissed

    async def complete_board_site(
        self,
        *,
        site_id: int,
        user_id: str,
        interaction_id: str,
        timer_channel_id: str,
        payout_at: int,
        due_at: int,
        created_at: int,
        late: bool,
    ) -> tuple[BoardSite, Timer]:
        """Record the completion and close the site in one transaction. A claim that expired
        (or was closed) can still be finished by its pilot."""
        async with self._transaction() as db:
            site = await self._get_site(db, site_id)
            if (
                site is None
                or site.status not in ("claimed", "expired")
                or site.claimer_id != str(user_id)
            ):
                raise ValueError("Only the pilot running this site can finish it.")
            timer, _ = await self._insert_timer(
                db,
                interaction_id=interaction_id,
                guild_id=site.guild_id,
                channel_id=timer_channel_id,
                author_id=site.claimer_id,
                author_name=site.claimer_name or site.claimer_id,
                system=site.system,
                payout_at=payout_at,
                due_at=due_at,
                created_at=created_at,
                status="skipped_expired" if late else "pending",
                last_error=(
                    "Reported after the respawn time; recorded without a reminder."
                    if late
                    else None
                ),
                reject_duplicate_payout=True,
            )
            await db.execute(
                "UPDATE board_sites SET status = 'done', timer_id = ?, closed_at = ? WHERE id = ?",
                (timer.id, created_at, site_id),
            )
            return await self._get_site(db, site_id), timer

    async def expire_board_sites(
        self, now: int, max_age: int | None, claim_age: int | None = None
    ) -> list[BoardSite]:
        """Close unclaimed reports older than `max_age` and claims older than `claim_age`;
        None keeps them."""
        where = "(status = 'open' AND found_at <= ?) OR (status = 'claimed' AND claimed_at <= ?)"
        cutoffs = tuple(None if age is None else now - age for age in (max_age, claim_age))
        async with self._transaction() as db:
            async with db.execute(
                f"SELECT * FROM board_sites WHERE {where} ORDER BY id", cutoffs
            ) as cursor:
                sites = [self._site(row) for row in await cursor.fetchall()]
            await db.execute(
                f"UPDATE board_sites SET status = 'expired', closed_at = ? WHERE {where}",
                (now, *cutoffs),
            )
            return sites

    async def active_board_sites(self, guild_id: str) -> list[BoardSite]:
        async with self._transaction(write=False) as db:
            async with db.execute(
                "SELECT * FROM board_sites WHERE guild_id = ? AND status IN ('open', 'claimed') "
                "ORDER BY id",
                (str(guild_id),),
            ) as cursor:
                return [self._site(row) for row in await cursor.fetchall()]

    async def board_message(self, guild_id: str) -> tuple[str, str] | None:
        async with self._transaction(write=False) as db:
            async with db.execute(
                "SELECT channel_id, message_id FROM board_messages WHERE guild_id = ?",
                (str(guild_id),),
            ) as cursor:
                row = await cursor.fetchone()
            return (row["channel_id"], row["message_id"]) if row else None

    async def save_board_message(self, guild_id: str, channel_id: str, message_id: str) -> None:
        async with self._transaction() as db:
            await db.execute(
                "INSERT INTO board_messages (guild_id, channel_id, message_id) VALUES (?, ?, ?) "
                "ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id, "
                "message_id = excluded.message_id",
                (str(guild_id), str(channel_id), str(message_id)),
            )

    @staticmethod
    async def _check_limits(
        db: aiosqlite.Connection,
        guild_id: str,
        author_id: str,
        max_per_author: int | None,
        max_per_guild: int | None,
    ) -> None:
        marks = ", ".join("?" * len(ACTIVE_STATUSES))
        if max_per_author is not None:
            async with db.execute(
                f"SELECT COUNT(*) FROM timers WHERE guild_id = ? AND author_id = ? AND status IN ({marks})",
                (guild_id, author_id, *ACTIVE_STATUSES),
            ) as cursor:
                if (await cursor.fetchone())[0] >= max_per_author:
                    raise TimerLimitError("author")
        if max_per_guild is not None:
            async with db.execute(
                f"SELECT COUNT(*) FROM timers WHERE guild_id = ? AND status IN ({marks})",
                (guild_id, *ACTIVE_STATUSES),
            ) as cursor:
                if (await cursor.fetchone())[0] >= max_per_guild:
                    raise TimerLimitError("guild")

    async def active_timers(self, guild_id: str) -> list[Timer]:
        marks = ", ".join("?" * len(ACTIVE_STATUSES))
        async with self._transaction(write=False) as db:
            async with db.execute(
                f"SELECT * FROM timers WHERE guild_id = ? AND status IN ({marks}) ORDER BY due_at, id",
                (str(guild_id), *ACTIVE_STATUSES),
            ) as cursor:
                return [self._timer(row) for row in await cursor.fetchall()]

    async def cancel_timer(self, guild_id: str, timer_id: int) -> Timer | None:
        """Cancel a waiting reminder of this server. None if there is no such waiting timer."""
        async with self._transaction() as db:
            async with db.execute(
                """UPDATE timers SET status = 'cancelled'
                WHERE id = ? AND guild_id = ? AND status IN ('pending', 'retry')""",
                (timer_id, str(guild_id)),
            ) as cursor:
                changed = cursor.rowcount == 1
            if not changed:
                return None
            async with db.execute("SELECT * FROM timers WHERE id = ?", (timer_id,)) as cursor:
                return self._timer(await cursor.fetchone())

    async def get_timer(self, timer_id: int) -> Timer | None:
        async with self._lock:
            async with self._db.execute("SELECT * FROM timers WHERE id = ?", (timer_id,)) as cursor:
                row = await cursor.fetchone()
            return self._timer(row) if row is not None else None

    async def stats(self, guild_id: str) -> dict[str, int]:
        async with self._lock:
            async with self._db.execute(
                "SELECT system, SUM(count) AS count FROM completion_totals WHERE guild_id = ? GROUP BY system",
                (str(guild_id),),
            ) as cursor:
                rows = await cursor.fetchall()
        counts = {"kino": 0, "niarja": 0, "archee": 0}
        counts.update({row["system"]: row["count"] for row in rows})
        counts["total"] = sum(counts.values())
        return counts

    async def leaderboard(self, guild_id: str, page: int = 1) -> RankPage:
        async with self._transaction(write=False) as db:
            async with db.execute(
                "SELECT COUNT(*) FROM (SELECT author_id FROM completion_totals WHERE guild_id = ? GROUP BY author_id HAVING SUM(count) > 0)",
                (str(guild_id),),
            ) as cursor:
                total_authors = (await cursor.fetchone())[0]
            total_pages = (total_authors + PAGE_SIZE - 1) // PAGE_SIZE
            if not total_authors:
                return RankPage(entries=[], page=page, total_pages=0, total_authors=0)
            if page < 1 or page > total_pages:
                raise ValueError(f"Invalid page. Choose a page between 1 and {total_pages}.")
            async with db.execute(
                """WITH counts AS (
                    SELECT author_id, SUM(count) AS count
                    FROM completion_totals WHERE guild_id = ? GROUP BY author_id HAVING SUM(count) > 0
                ), ranked AS (
                    SELECT author_id, count,
                           RANK() OVER (ORDER BY count DESC) AS place
                    FROM counts
                )
                SELECT ranked.author_id,
                    (SELECT author_name FROM completion_events e WHERE e.guild_id = ?
                     AND e.author_id = ranked.author_id ORDER BY created_at DESC, source DESC, id DESC LIMIT 1) AS author_name,
                    ranked.count, ranked.place
                FROM ranked
                ORDER BY ranked.count DESC,
                    LENGTH(LTRIM(ranked.author_id, '0')), LTRIM(ranked.author_id, '0'),
                    ranked.author_id
                LIMIT ? OFFSET ?""",
                (str(guild_id), str(guild_id), PAGE_SIZE, (page - 1) * PAGE_SIZE),
            ) as cursor:
                rows = await cursor.fetchall()
            return RankPage(
                entries=[
                    RankEntry(
                        author_id=row["author_id"],
                        author_name=row["author_name"],
                        count=row["count"],
                        rank=row["place"],
                    )
                    for row in rows
                ],
                page=page,
                total_pages=total_pages,
                total_authors=total_authors,
            )

    async def statistics_editor(self, guild_id: str) -> tuple[list[dict], list[dict]]:
        async with self._transaction(write=False) as db:
            async with db.execute(
                """SELECT t.author_id, t.system, t.count,
                    (SELECT author_name FROM completion_events e WHERE e.guild_id = t.guild_id
                     AND e.author_id = t.author_id ORDER BY created_at DESC, source DESC, id DESC LIMIT 1) AS author_name
                   FROM completion_totals t WHERE guild_id = ? ORDER BY author_id, system""",
                (str(guild_id),),
            ) as cursor:
                rows = await cursor.fetchall()
            players = {}
            for row in rows:
                player = players.setdefault(
                    row["author_id"],
                    {
                        "author_id": row["author_id"],
                        "author_name": row["author_name"],
                        **dict.fromkeys(SYSTEMS, 0),
                    },
                )
                player[row["system"]] = row["count"]
            async with db.execute(
                "SELECT * FROM statistics_adjustments WHERE guild_id = ? ORDER BY id DESC LIMIT 50",
                (str(guild_id),),
            ) as cursor:
                history = [dict(row) for row in await cursor.fetchall()]
            return list(players.values()), history

    async def set_statistic(
        self,
        *,
        guild_id: str,
        author_id: str,
        author_name: str,
        system: str,
        count: int,
        expected_count: int,
    ) -> None:
        # Pilots who use the site buttons on the web page without Discord have the ID
        # "web:<login>"; their counts can be corrected too (audit B10).
        web_pilot = (
            isinstance(author_id, str)
            and re.fullmatch(r"web:[A-Za-z0-9][A-Za-z0-9._-]{1,63}", author_id) is not None
        )
        for value in (guild_id,) if web_pilot else (guild_id, author_id):
            if (
                not isinstance(value, str)
                or not re.fullmatch(r"[1-9][0-9]{0,19}", value)
                or int(value) >= 2**64
            ):
                raise ValueError("Enter a valid Discord server and user ID.")
        if system not in SYSTEMS or type(count) is not int or not 0 <= count <= 1_000_000:
            raise ValueError("Choose a system and a completion count from 0 to 1000000.")
        if not isinstance(author_name, str) or not author_name.strip() or len(author_name) > 100:
            raise ValueError("Enter a player name (1–100 characters).")
        async with self._transaction() as db:
            async with db.execute(
                "SELECT count FROM completion_totals WHERE guild_id = ? AND author_id = ? AND system = ?",
                (guild_id, author_id, system),
            ) as cursor:
                row = await cursor.fetchone()
            current = row[0] if row else 0
            if current != expected_count:
                raise ValueError(
                    "The score changed since it was loaded. Refresh the statistics and try again."
                )
            await db.execute(
                """INSERT INTO statistics_adjustments
                (guild_id, author_id, author_name, system, before_count, after_count, delta, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    guild_id,
                    author_id,
                    author_name.strip(),
                    system,
                    current,
                    count,
                    count - current,
                    int(time.time()),
                ),
            )

    async def reset_statistics(self, now: int) -> dict[str, int]:
        """Start statistics from zero: finished sites, corrections and closed board sites go.

        Reminders still waiting to be sent and sites on the board right now stay, so
        nothing in progress breaks; those few count toward the new statistics.
        """
        async with self._transaction() as db:
            counts = {}
            async with db.execute(
                "DELETE FROM board_sites WHERE status IN ('done', 'expired')"
            ) as cursor:
                counts["board_sites"] = cursor.rowcount
            async with db.execute(
                "DELETE FROM timers WHERE NOT (status IN ('pending', 'sending', 'retry') "
                "AND due_at > ?) "
                "AND id NOT IN (SELECT timer_id FROM board_sites WHERE timer_id IS NOT NULL)",
                (now,),
            ) as cursor:
                counts["timers"] = cursor.rowcount
            async with db.execute("DELETE FROM statistics_adjustments") as cursor:
                counts["corrections"] = cursor.rowcount
            return counts

    async def claim_next_due(self, now: int) -> Timer | None:
        async with self._transaction() as db:
            async with db.execute(
                """SELECT id FROM timers
                WHERE status IN ('pending', 'retry') AND due_at <= ? AND next_attempt_at <= ?
                ORDER BY due_at, id LIMIT 1""",
                (now, now),
            ) as cursor:
                candidate = await cursor.fetchone()
            if candidate is None:
                return None
            timer_id = candidate["id"]
            async with db.execute(
                """UPDATE timers SET status = 'sending', attempt_count = attempt_count + 1
                WHERE id = ? AND status IN ('pending', 'retry')
                    AND due_at <= ? AND next_attempt_at <= ?""",
                (timer_id, now, now),
            ) as cursor:
                if cursor.rowcount != 1:
                    return None
            async with db.execute("SELECT * FROM timers WHERE id = ?", (timer_id,)) as cursor:
                return self._timer(await cursor.fetchone())

    async def update_delivery(
        self,
        timer_id: int,
        status: str,
        *,
        sent_at: int | None = None,
        message_id: str | None = None,
        next_attempt_at: int | None = None,
        last_error: str | None = None,
    ) -> None:
        if status not in {"retry", "sent", "skipped_expired", "failed", "delivery_unknown"}:
            raise ValueError(f"Invalid delivery result: {status}")
        async with self._transaction() as db:
            await db.execute(
                """UPDATE timers SET status = ?, sent_at = ?, message_id = ?,
                    next_attempt_at = COALESCE(?, next_attempt_at), last_error = ?
                WHERE id = ? AND status = 'sending'""",
                (
                    status,
                    sent_at,
                    str(message_id) if message_id is not None else None,
                    next_attempt_at,
                    last_error,
                    timer_id,
                ),
            )

    async def recover_sending(self) -> list[int]:
        async with self._transaction() as db:
            async with db.execute(
                "SELECT id FROM timers WHERE status = 'sending' ORDER BY id"
            ) as cursor:
                timer_ids = [row["id"] for row in await cursor.fetchall()]
            await db.execute(
                """UPDATE timers SET status = 'delivery_unknown',
                last_error = 'Process stopped before delivery could be confirmed.'
                WHERE status = 'sending'"""
            )
            return timer_ids

    async def backup(self, destination: Path) -> None:
        destination = Path(destination)
        if destination.resolve() == self.path.resolve():
            raise ValueError("The backup destination must differ from the active database.")
        await asyncio.to_thread(destination.parent.mkdir, parents=True, exist_ok=True)
        async with self._lock:
            async with aiosqlite.connect(str(destination)) as target:
                await self._db.backup(target, pages=100, sleep=0.01)
