import argparse
import asyncio
import logging
import signal
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

import discord
from filelock import FileLock, Timeout

from wabot.backup import BackupManager, restore_database
from wabot.bot import Wabot
from wabot.config import ConfigurationError, Settings
from wabot.logging_setup import configure_logging
from wabot.repository import Repository

log = logging.getLogger(__name__)


async def execute(
    args: argparse.Namespace, settings: Settings, *, stop_event: threading.Event | None = None
) -> None:
    if args.command == "restore":
        await restore_database(Path(args.source), settings.database_path, int(time.time()))
        print(
            "Database restored. Past-due reminders were skipped; completion totals are preserved."
        )
        return
    repository = Repository(settings.database_path)
    try:
        await repository.initialize()
        if args.command == "check":
            print(f"Configuration and database OK. Configured servers: {len(settings.guild_ids)}.")
        elif args.command == "reset-stats":
            destination = await BackupManager(
                repository, settings.backup_dir, settings.offsite_backup_dir
            ).create_backup()
            print(f"Backup created first: {destination}")
            counts = await repository.reset_statistics(int(time.time()))
            print(
                "Statistics start from zero now. Removed: "
                f"{counts['timers']} finished sites, {counts['corrections']} corrections, "
                f"{counts['board_sites']} closed board sites. Waiting reminders were kept."
            )
        elif args.command == "backup":
            destination = await BackupManager(
                repository, settings.backup_dir, settings.offsite_backup_dir
            ).create_backup()
            print(f"Backup created: {destination}")
        else:
            marker = run_marker(settings.database_path)
            unclean_start = args.command == "run" and marker.exists()
            if args.command == "run":
                # Removed on every controlled stop; left behind by a crash, kill or power loss.
                marker.write_text(str(int(time.time())), encoding="utf-8")
            client = Wabot(settings, repository, unclean_start=unclean_start)
            async with client:
                if args.command == "sync":
                    # login runs setup_hook; sync needs no workers or gateway.
                    client.setup_hook = _no_setup
                    await client.login(settings.token)
                    for guild_id in settings.guild_ids:
                        commands = await client.tree.sync(guild=discord.Object(id=int(guild_id)))
                        print(f"Registered {len(commands)} commands in server {guild_id}.")
                elif args.command == "forum-check":
                    client.setup_hook = _no_setup
                    await client.login(settings.token)
                    await forum_check(client, settings, args.channel_id)
                else:
                    loop = asyncio.get_running_loop()
                    previous_handlers = {}

                    def shutdown(signum, frame):
                        loop.call_soon_threadsafe(lambda: asyncio.create_task(client.close()))

                    for sig in (signal.SIGINT, signal.SIGTERM):
                        previous_handlers[sig] = signal.signal(sig, shutdown)
                    stop_task = (
                        asyncio.create_task(_watch_desktop_stop(client, stop_event))
                        if stop_event is not None
                        else None
                    )
                    try:
                        log.info(
                            "Starting Wabot; SQLite persistent queue and single-instance lock enabled"
                        )
                        await client.start(settings.token)
                        if client.background_failed:
                            raise RuntimeError("A background worker stopped unexpectedly.")
                        marker.unlink(missing_ok=True)
                    finally:
                        if stop_task is not None:
                            stop_event.set()
                            await asyncio.gather(stop_task, return_exceptions=True)
                        for sig, previous in previous_handlers.items():
                            signal.signal(sig, previous)
    finally:
        await repository.close()
        log.info("Database closed")


async def forum_check(client, settings: Settings, channel_id: str) -> None:
    """Read the 7.62 forum like the panel sync does and print what was found (no token)."""
    from wabot.panel_bridge import read_forum
    from wabot.panel_data import forum_names
    from wabot.panel_link import ROSTER_SOURCE_FILE, write_json

    data = await read_forum(client, int(channel_id), time.time())
    texts = [thread["text"] for thread in data["threads"]]
    names = forum_names(texts)
    for thread in data["threads"]:
        found = [n for n in forum_names([thread["text"]]) if n in names]
        print(f"Post: {thread['title']!r}: {len(thread['text'])} characters, {len(found)} names")
        for line in thread["text"].splitlines()[:8]:
            print("    " + line[:120])
    print(f"Posts: {len(data['threads'])}. Names found: {len(names)}.")
    print("Problem: " + data["error"] if data["error"] else "Message text: readable.")
    panel = settings.database_path.parent / "panel"
    if panel.is_dir():
        write_json(
            panel / ROSTER_SOURCE_FILE, {"channel_id": channel_id, "requested_at": time.time()}
        )
        print("The web panel now takes the 7.62 list from this forum.")


def run_marker(database_path: Path) -> Path:
    return database_path.with_name(database_path.name + ".running")


async def _no_setup() -> None:
    pass


async def _watch_desktop_stop(client: Wabot, stop: threading.Event) -> None:
    await asyncio.to_thread(stop.wait)
    await client.close()


def main(*, stop_event: threading.Event | None = None) -> None:
    parser = argparse.ArgumentParser(description="EVE payout reminders for Discord")
    subparsers = parser.add_subparsers(dest="command")
    for name in ("run", "sync", "check", "backup"):
        subparsers.add_parser(name)
    forum = subparsers.add_parser(
        "forum-check", help="Read a Discord forum with the bot and print the 7.62 names found"
    )
    forum.add_argument("channel_id")
    restore = subparsers.add_parser(
        "restore", help="Restore a backup while the bot is stopped; skip old reminders"
    )
    restore.add_argument("source", help="Path to a SQLite backup")
    subparsers.add_parser(
        "reset-stats", help="Back up, then start statistics from zero (bot stopped)"
    )
    args = parser.parse_args()
    args.command = args.command or "run"
    try:
        settings = Settings.from_env(require_token=args.command in {"run", "sync", "forum-check"})
        settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        configure_logging(
            settings.log_level, settings.token, settings.database_path.parent / "logs"
        )
        # Online backups can coexist with run, but cannot overlap an offline restore.
        with ExitStack() as locks:
            # Backups and the forum check also work while the bot runs.
            if args.command not in ("backup", "forum-check"):
                locks.enter_context(FileLock(str(settings.database_path) + ".lock", timeout=0))
            if args.command != "run":
                locks.enter_context(
                    FileLock(str(settings.database_path) + ".maintenance.lock", timeout=0)
                )
            asyncio.run(execute(args, settings, stop_event=stop_event))
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    except Timeout:
        print(
            "Another bot or maintenance process is using this database. Stop it first.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        # Never print arbitrary exception text: network errors may contain credentials.
        logging.getLogger(__name__).error(
            "Startup or maintenance failed (%s). Check configuration, database access and Discord connectivity.",
            type(exc).__name__,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
