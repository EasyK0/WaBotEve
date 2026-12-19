"""Individual killmail forwarding every 30 seconds with durable deduplication."""

import asyncio
import logging
import math
from collections import OrderedDict
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import discord

from wabot.panel_data import (
    ISK_GROUPS,
    POD_MIN_VALUE,
    POD_TYPES,
    RECENT_KILLS,
    day_add,
    isk_add,
    isk_prune,
    isk_record,
    recent_kill,
)
from wabot.pvp_feed import PvpESI, ZkillFeed
from wabot.transport import DiscordReminderSender, PermanentDeliveryError, TransientDeliveryError

log = logging.getLogger(__name__)
POLL_SECONDS = 30
FEED_BATCH_SECONDS = 20
FEED_BATCH_RECORDS = 450
GAP_CHECK_SECONDS = 60
# Killmail times come from the EVE server, but `now` is the local PC clock. A slow
# Windows clock must not discard fresh kills; only reject clearly invalid timestamps.
FUTURE_TOLERANCE_SECONDS = 24 * 60 * 60
# After downtime the feed cursor replays every missed killmail; older ones are skipped
# so a restart does not flood Discord with stale kills.
MAX_KILL_AGE_SECONDS = 60 * 60
# An alliance killmail Discord keeps refusing is dropped after this many attempts.
ALLIANCE_MAX_ATTEMPTS = 5
# A Pochven killmail is dropped when it is older than MAX_KILL_AGE_SECONDS or failed this
# many scans: fixing a channel's permissions must not flood it with old @everyone pings.
# Only permanent failures (missing permissions, refused request) count as attempts; a
# Discord outage or reconnect is bounded by MAX_KILL_AGE_SECONDS alone.
KILL_MAX_ATTEMPTS = 10
# Delivery markers are kept twice as long as the feed may still replay the killmail,
# counted from the later of the marker time and the kill time (kills may be stamped
# up to FUTURE_TOLERANCE_SECONDS ahead of the local clock).
DELIVERY_KEEP_SECONDS = 2 * MAX_KILL_AGE_SECONDS
FINISHED_DELIVERIES = ("sent", "delivery_unknown", "expired")
# Cached EVE names (character, corporation, ...), least recently used dropped first.
MAX_NAMES = 5000
# 7.62 ISK stats history: months loaded from zKillboard after the first start (plus the
# current one), pages asked per scan, and zKillboard's page size and page limit.
ISK_HISTORY_MONTHS = 12
ISK_BACKFILL_PAGES = 2
ISK_PAGE_ROWS = 200
ISK_MAX_PAGES = 100


class DiscordUnavailableError(ValueError):
    """Discord or the channel's server is temporarily unreachable; retry later."""


def _is_permanent(exc):
    """True for failures a retry will not fix (permissions, refused request, bad channel)."""
    if isinstance(exc, (PermanentDeliveryError, discord.Forbidden, discord.NotFound)):
        return True
    return isinstance(exc, ValueError) and not isinstance(exc, DiscordUnavailableError)


def _marker(channel_id, status, at, kill_time):
    entry = {"channel_id": channel_id, "status": status, "at": at}
    if isinstance(kill_time, (int, float)):
        entry["kill_time"] = kill_time
    return entry


def empty_pod(packet):
    """An empty capsule (10k ISK or less): no Discord alert, not on the killboard (2.2.3)."""
    data = packet.get("esi", packet)
    victim = data.get("victim") if isinstance(data, dict) else None
    zkb = packet.get("zkb") if isinstance(packet.get("zkb"), dict) else {}
    value = zkb.get("totalValue")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        value = 0
    return (
        isinstance(victim, dict)
        and victim.get("ship_type_id") in POD_TYPES
        and (value <= POD_MIN_VALUE)
    )


def parse_kill(packet, systems, now):
    if not isinstance(packet, dict):
        raise ValueError("Invalid killmail envelope")
    data = packet.get("esi", packet)
    if not isinstance(data, dict):
        raise ValueError("Invalid killmail body")
    system = data["solar_system_id"]
    kill_id = data["killmail_id"]
    if any(type(value) is not int or value <= 0 for value in (system, kill_id)):
        raise ValueError("Invalid killmail ID or system")
    if system not in systems or empty_pod(packet):
        return None
    stamp = datetime.fromisoformat(data["killmail_time"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Killmail timestamp must include a timezone")
    when = stamp.timestamp()
    if when > now + FUTURE_TOLERANCE_SECONDS or when < now - MAX_KILL_AGE_SECONDS:
        return None
    return {"id": kill_id, "system": system, "time": when}


def _party(entry):
    return {
        name: entry.get(name)
        for name in ("character_id", "corporation_id", "alliance_id", "ship_type_id")
    }


def parse_alliance_kill(packet, alliances, now):
    """Kill or loss of a listed alliance anywhere in EVE; None for other killmails."""
    if not isinstance(packet, dict):
        raise ValueError("Invalid killmail envelope")
    data = packet.get("esi", packet)
    if not isinstance(data, dict):
        raise ValueError("Invalid killmail body")
    kill_id = data["killmail_id"]
    system = data["solar_system_id"]
    if any(type(value) is not int or value <= 0 for value in (system, kill_id)):
        raise ValueError("Invalid killmail ID or system")
    victim = data["victim"]
    attackers = data.get("attackers") or []
    if victim.get("alliance_id") in alliances:
        side = "loss"
    elif any(attacker.get("alliance_id") in alliances for attacker in attackers):
        side = "kill"
    else:
        return None
    if empty_pod(packet):
        return None
    stamp = datetime.fromisoformat(data["killmail_time"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Killmail timestamp must include a timezone")
    when = stamp.timestamp()
    if when > now + FUTURE_TOLERANCE_SECONDS or when < now - MAX_KILL_AGE_SECONDS:
        return None
    zkb = packet.get("zkb") or {}
    final = next((a for a in attackers if a.get("final_blow")), attackers[0] if attackers else {})
    value = zkb.get("totalValue") or 0
    return {
        "id": kill_id,
        "system": system,
        "time": when,
        "side": side,
        "victim": _party(victim),
        "final_blow": _party(final),
        "attackers": len(attackers),
        "ours": sum(attacker.get("alliance_id") in alliances for attacker in attackers),
        "value": float(value) if isinstance(value, (int, float)) else 0.0,
        "solo": bool(zkb.get("solo")),
        "npc": bool(zkb.get("npc")),
    }


def _isk(value):
    return f"{value:,.0f}".replace(",", " ") + " ISK"


def alliance_embed(kill, names):
    """Discord embed for an alliance kill or loss; `names` maps (kind, id) to a name."""

    def name(kind, entity):
        return names.get((kind, entity)) or str(entity)

    def pilot(party):
        if not party.get("character_id"):
            return "NPC / no pilot"
        character = party["character_id"]
        lines = [f"[{name('character', character)}](https://zkillboard.com/character/{character}/)"]
        if party.get("corporation_id"):
            lines.append(name("corporation", party["corporation_id"]))
        if party.get("alliance_id"):
            lines.append(name("alliance", party["alliance_id"]))
        return "\n".join(lines)

    loss = kill["side"] == "loss"
    victim = kill["victim"]
    embed = discord.Embed(
        title="🔴 LOSS" if loss else "🟢 KILL",
        url=f"https://zkillboard.com/kill/{kill['id']}/",
        color=0xDC2626 if loss else 0x22C55E,
        timestamp=datetime.fromtimestamp(kill["time"], UTC),
    )
    embed.add_field(name="Victim", value=pilot(victim), inline=True)
    ship = victim.get("ship_type_id")
    embed.add_field(name="Ship", value=name("type", ship) if ship else "?", inline=True)
    embed.add_field(name="Value", value=_isk(kill["value"]), inline=True)
    embed.add_field(name="Final blow", value=pilot(kill["final_blow"]), inline=True)
    embed.add_field(
        name="System",
        value=f"[{name('system', kill['system'])}](https://zkillboard.com/system/{kill['system']}/)",
        inline=True,
    )
    embed.add_field(
        name="Attackers",
        value=f"{kill['attackers']} (ours: {kill['ours']})" + (" · solo" if kill["solo"] else ""),
        inline=True,
    )
    if ship:
        embed.set_thumbnail(url=f"https://images.evetech.net/types/{ship}/render?size=128")
    embed.set_footer(text="Alliance loss" if loss else "Alliance kill")
    return embed


class PvpMonitor:
    def __init__(
        self, client, settings, repository, *, feed=None, esi=None, clock=None, sender=None
    ):
        self.client = client
        self.settings = settings
        # (server ID, that server's settings) for every server with Pochven PvP on.
        self.servers = [
            (server.guild_id, server.pvp_settings)
            for server in settings.server_settings
            if server.pvp_active
        ]
        self.alliance_servers = [
            (guild, config) for guild, config in self.servers if config.alliance_feed_active
        ]
        # The 7.62 alliances (every server's alliance feed list) for the ISK stats.
        self.isk_alliances = {
            int(alliance) for _, config in self.servers for alliance in config.alliance_ids
        }
        # Alliances with their own killboard button and ISK stats (ISEEU, Texas).
        self.isk_fixed = dict(ISK_GROUPS)
        self._names = OrderedDict()
        self.repository = repository
        self.feed = feed or ZkillFeed()
        self.esi = esi or PvpESI()
        self.clock = clock or (lambda: datetime.now(UTC).timestamp())
        self.state = None
        self.systems = None
        self._board_tried = False
        self._backfilled = False
        self.routes = {}
        self._stop = asyncio.Event()
        self.sender = sender or DiscordReminderSender(client, settings.token, settings.guild_ids)
        self._owns_sender = sender is None
        self._lock = asyncio.Lock()
        self._next_gap_check = 0.0
        self.alerts = None
        # 7.62 list pilots on Pochven killmails (list_sightings.py), when switched on.
        self.sightings = None
        self.feed_failed = False

    def stop(self):
        self._stop.set()

    @property
    def scanning(self):
        """True while a scan (and possibly a Discord POST) is in progress."""
        return self._lock.locked()

    async def close(self):
        self.stop()
        await self.feed.close()
        await self.esi.close()
        if self._owns_sender:
            await self.sender.close()

    async def run(self):
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while not self._stop.is_set():
            self.feed_failed = False
            failed = False
            try:
                await self.run_once()
            except Exception as exc:
                failed = True
                log.warning("Pochven monitor cycle failed (%s)", type(exc).__name__)
            if self.alerts is not None and not self._stop.is_set():
                if failed or self.feed_failed:
                    self.alerts.failure("pvp", "The killfeed (zKillboard/ESI)")
                else:
                    self.alerts.success("pvp", "The killfeed (zKillboard/ESI)")
            interval = POLL_SECONDS
            # Anchor scans to a fixed cadence, rather than adding 30s after each scan.
            # Slow network operations may skip a slot, but never start overlapping scans.
            deadline += interval
            now = loop.time()
            if deadline < now:
                deadline += math.ceil((now - deadline) / interval) * interval
            try:
                await asyncio.wait_for(self._stop.wait(), max(0, deadline - now))
            except TimeoutError:
                pass

    async def alert_channel(self, channel_id, config=None):
        config = config or self.servers[0][1]
        if not self.client.is_ready():
            raise DiscordUnavailableError("Discord is reconnecting")
        channel = self.client.get_channel(int(channel_id))
        if channel is None:
            channel = await self.client.fetch_channel(int(channel_id))
        if not isinstance(channel, discord.TextChannel) or channel.type != discord.ChannelType.text:
            raise ValueError("PvP alerts require a normal server text channel")
        if str(channel.guild.id) not in self.settings.guild_ids:
            raise ValueError("PvP channel server is unavailable or not configured")
        if channel.guild.unavailable or channel.guild.me is None:
            raise DiscordUnavailableError("PvP channel server is unavailable or not configured")
        permissions = channel.permissions_for(channel.guild.me)
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            raise ValueError("PvP channel requires View Channel, Send Messages and Embed Links")
        if config.ping == "everyone" and not permissions.mention_everyone:
            raise ValueError("PvP everyone ping requires Mention Everyone permission")
        if config.ping == "role":
            role = channel.guild.get_role(int(config.role_id))
            if (
                role is None
                or role.is_default()
                or not (role.mentionable or permissions.mention_everyone)
            ):
                raise ValueError("PvP role is missing or cannot be mentioned")
        return channel

    async def _backfill(self):
        """Fill a short killboard with Pochven's latest killmails from zKillboard, once per start."""
        if self._backfilled or not self.systems:
            return
        self._backfilled = True
        # Entries from bots before 1.14 have no victim or attackers: fetch them again.
        recent = [k for k in self.state.get("recent", []) if isinstance(k, dict) and "victim" in k]
        self.state["recent"] = recent
        if len(recent) >= RECENT_KILLS // 2:
            return
        known = {k.get("id") for k in recent}
        added = []
        try:
            for kill_id, zkb in (await self.feed.history())[:RECENT_KILLS]:
                if kill_id in known:
                    continue
                data = await self.esi.killmail(kill_id, zkb["hash"])
                system = data.get("solar_system_id")
                if system not in self.systems or data.get("killmail_id") != kill_id:
                    continue
                stamp = datetime.fromisoformat(data["killmail_time"].replace("Z", "+00:00"))
                route = self.routes.get(system)
                kill = {"id": kill_id, "system": system, "time": stamp.timestamp()}
                added.append(
                    recent_kill({"esi": data, "zkb": zkb}, kill, route[0] if route else None)
                )
        except Exception as exc:
            log.info("Killboard backfill stopped (%s)", type(exc).__name__)
        if added:
            merged = sorted([*recent, *added], key=lambda k: k.get("time") or 0, reverse=True)
            self.state["recent"] = merged[:RECENT_KILLS]
            self._remember_day(added)
            log.info("Killboard backfilled with %s Pochven killmails", len(added))

    def _remember(self, packet):
        """Recent kills in every Pochven system for the web panel's killboard, newest first."""
        if not self.systems:
            return
        try:
            kill = parse_kill(packet, self.systems, self.clock())
            if kill is None:
                return
            route = self.routes.get(kill["system"])
            entry = recent_kill(packet, kill, route[0] if route else None)
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            return
        recent = [k for k in self.state.get("recent", []) if k.get("id") != kill["id"]]
        self.state["recent"] = [entry, *recent][:RECENT_KILLS]
        self._remember_day([entry])

    def _remember_day(self, entries):
        """The 24 h Pochven totals of the killboard (day_add); the first time from the board."""
        if "kills24" not in self.state:
            entries = [*self.state.get("recent", []), *entries]
        store, now = self.state.get("kills24") or {}, self.clock()
        for entry in entries:
            if isinstance(entry, dict):
                store = day_add(store, entry, now)
        self.state["kills24"] = store

    def _watch_list(self, packet):
        """Hand a live Pochven killmail to the 7.62 list sightings; never raises."""
        if self.sightings is None or not self.systems:
            return
        try:
            kill = parse_kill(packet, self.systems, self.clock())
            if kill is not None:
                self.sightings.check(kill, packet.get("esi", packet))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            return

    def _isk_groups(self):
        """(state key, alliances) of every group with ISK stats: 7.62 and the fixed ones."""
        groups = [("isk762", self.isk_alliances)] if self.isk_alliances else []
        return groups + [(f"isk_{key}", set(ids)) for key, (_, ids) in self.isk_fixed.items()]

    def _isk_record(self, packet, alliances):
        data = packet.get("esi", packet)
        try:
            return isk_record(data, packet.get("zkb"), alliances, self.systems or set())
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            return None

    def _remember_isk(self, packet):
        """Count a killmail of a 7.62 (or ISEEU, ARK) alliance, anywhere in EVE, into its
        day's ISK sums."""
        if not isinstance(packet, dict):
            return
        now = self.clock()
        for key, alliances in self._isk_groups():
            record = self._isk_record(packet, alliances)
            store = self.state.setdefault(key, {})
            live_from = store.get("live_from") or 0
            # Older killmails are the history backfill's, so none is counted twice.
            if record is not None and live_from <= record["time"] <= now + FUTURE_TOLERANCE_SECONDS:
                isk_add(store, record, now)

    async def _backfill_isk(self):
        for key, alliances in self._isk_groups():
            await self._backfill_group(key, alliances)
            isk_prune(self.state.setdefault(key, {}), self.clock())

    async def _backfill_group(self, key, alliances):
        """A group's last ISK_HISTORY_MONTHS months from zKillboard, a few pages per scan,
        newest month first (today and this week show soonest), so the live feed is never
        held up for long."""
        store = self.state.setdefault(key, {})
        now = self.clock()
        if "backfill" not in store:
            store["live_from"] = int(now)
            first = datetime.fromtimestamp(now, UTC).replace(day=1)
            months = []
            for _ in range(ISK_HISTORY_MONTHS + 1):
                months.append(first.strftime("%Y-%m"))
                first = (first - timedelta(days=1)).replace(day=1)
            store["backfill"] = {
                "todo": [[a, m] for m in months for a in sorted(alliances)],
                "page": 1,
                "ids": [],
            }
        plan = store["backfill"]
        if plan["page"] == 1:
            # Plans made by 2.1.0's first build went oldest month first.
            plan["todo"].sort(key=lambda item: item[1], reverse=True)
        for _ in range(ISK_BACKFILL_PAGES):
            if not plan["todo"]:
                return
            alliance, month = plan["todo"][0]
            year, number = (int(x) for x in month.split("-"))
            try:
                rows = await self.feed.alliance_month(alliance, year, number, plan["page"])
            except Exception as exc:
                log.info("ISK history %s paused (%s)", key, type(exc).__name__)
                return
            ids = set(plan["ids"])
            for row in rows:
                record = self._isk_record(row, alliances)
                if record is None or record["id"] in ids or record["time"] >= store["live_from"]:
                    continue
                # A killmail with two alliances of the group on it is counted once, in the
                # list of the lower alliance ID.
                data = row.get("esi", row)
                on = {data.get("victim", {}).get("alliance_id")} | {
                    a.get("alliance_id") for a in data.get("attackers") or [] if isinstance(a, dict)
                }
                if min(on & alliances) != alliance:
                    continue
                ids.add(record["id"])
                isk_add(store, record, now, old=True)
            if len(rows) >= ISK_PAGE_ROWS and plan["page"] < ISK_MAX_PAGES:
                plan["page"] += 1
                plan["ids"] = sorted(ids)
            else:
                plan["todo"].pop(0)
                plan["page"] = 1
                plan["ids"] = []
                if not plan["todo"]:
                    log.info("ISK history %s loaded", key)

    async def _save(self):
        await self.repository.save_pvp_state(self.state)

    async def run_once(self):
        async with self._lock:
            if not self._stop.is_set():
                await self._scan()

    async def _scan(self):
        if self.state is None:
            self.state = await self.repository.load_pvp_state()
            self._settle_interrupted_posts()
        # Each system maps to every server channel that wants its killmails.
        wanted = {name for _, config in self.servers for name in config.system_channels}
        everything = any(config.pochven_channel for _, config in self.servers)
        if (wanted or everything) and self.systems is None:
            self.systems = await self.esi.pochven_systems()
        elif self.systems is None and not self._board_tried:
            # Alliance feed only: the panel's killboard still lists all of Pochven.
            self._board_tried = True
            try:
                self.systems = await self.esi.pochven_systems()
            except Exception:
                log.info("Pochven system list unavailable; panel killboard stays empty")
        if (wanted or everything) and not self.routes:
            routes = {}
            found = set()
            for system in self.systems:
                name = await self.esi.name("system", system)
                found.add(name)
                targets = [
                    (channel, config)
                    for _, config in self.servers
                    for channel in config.channels_for(name)
                ]
                if targets:
                    routes[system] = (name, targets)
                if not everything and wanted <= found:
                    break
            if not wanted <= found:
                raise ValueError("Could not resolve all configured killmail systems")
            self.routes = routes
        await self._backfill()
        await self._backfill_isk()
        if not self.state.get("sequence"):
            self.state["sequence"] = await self.feed.latest_sequence()
        # Upgrade persisted state without replaying killmails from old fight alerts.
        delivered = self.state.setdefault("killmail_deliveries", {})
        for alert in self.state.pop("alerts", {}).values():
            for kill_id in alert.get("ids", []):
                delivered.setdefault(str(kill_id), {"status": "sent"})
        self._prune_deliveries()
        self.state["kills"] = kills = {
            key: {
                **{name: kill[name] for name in ("id", "system", "time")},
                "attempts": int(kill.get("attempts") or 0),
            }
            for key, kill in self.state.get("kills", {}).items()
            if kill["system"] in self.routes
        }
        read = 0
        attempted = set(kills)
        # Retry pending messages before a slow or unavailable feed read.
        await self._forward_killmails()
        await self._forward_alliance()
        loop = asyncio.get_running_loop()
        batch_deadline = loop.time() + FEED_BATCH_SECONDS
        try:
            # Check the budget BETWEEN records: cancelling an in-flight Discord POST
            # at the batch boundary would unnecessarily make its delivery uncertain.
            for _ in range(FEED_BATCH_RECORDS):
                if self._stop.is_set():
                    return
                if loop.time() >= batch_deadline:
                    break
                packet = await self.feed.packet(self.state["sequence"])
                if packet is None:
                    # Normal live-edge 404: retry this sequence on the next scheduled scan.
                    # A pointer lookup on every 404 would add another six-second wait.
                    if read:
                        self._next_gap_check = loop.time() + GAP_CHECK_SECONDS
                    elif loop.time() >= self._next_gap_check:
                        self._next_gap_check = loop.time() + GAP_CHECK_SECONDS
                        latest = await self.feed.latest_sequence()
                        if latest > self.state["sequence"]:
                            log.warning("PvP feed gap; resuming at current sequence")
                            self.state["sequence"] = latest
                    break
                try:
                    kill = parse_kill(packet, self.routes, self.clock())
                except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
                    log.warning(
                        "Skipping malformed PvP feed record; sequence=%s",
                        self.state["sequence"],
                    )
                    kill = None
                if kill is not None:
                    kills[str(kill["id"])] = kill
                self._remember(packet)
                self._remember_isk(packet)
                self._watch_list(packet)
                alliance_keys = self._queue_alliance(packet)
                self.state["sequence"] += 1
                self.state["updated_at"] = self.clock()
                read += 1
                if kill is not None:
                    key = str(kill["id"])
                    if key not in attempted:
                        attempted.add(key)
                        # Save cursor and delivery marker, then POST immediately.
                        await self._forward_killmails(keys=(key,))
                if alliance_keys:
                    await self._forward_alliance(keys=alliance_keys)
        except Exception as exc:
            # Preserve successfully processed packets and still evaluate available kills.
            self.feed_failed = True
            log.warning("PvP feed read interrupted (%s)", type(exc).__name__)
        finally:
            await self._save()

    def _settle_interrupted_posts(self):
        """A "sending" marker in saved state is a POST cut off by a shutdown or crash.

        Discord may or may not have shown it, so it is never retried (a duplicate
        @everyone is worse than a missing one); it becomes "delivery_unknown" so pruning
        forgets it once the feed can no longer replay the kill.
        """
        delivered = self.state.get("killmail_deliveries")
        if not isinstance(delivered, dict):
            return
        now = self.clock()
        for key, entry in delivered.items():
            if isinstance(entry, dict) and entry.get("status") == "sending":
                entry["status"] = "delivery_unknown"
                entry.setdefault("at", now)
                log.warning("Killmail delivery interrupted by a shutdown; marker=%s", key)

    def _prune_deliveries(self):
        """Forget finished delivery markers once the feed can no longer replay their kill."""
        delivered = self.state["killmail_deliveries"]
        now = self.clock()
        for key, entry in list(delivered.items()):
            if not isinstance(entry, dict):
                continue
            # Markers saved by older versions have no time: their age starts now.
            stamp = entry.setdefault("at", now)
            if entry.get("status") not in FINISHED_DELIVERIES:
                continue
            if not isinstance(stamp, (int, float)):
                del delivered[key]
                continue
            # A kill stamped ahead of the local clock stays replayable for longer.
            kill_time = entry.get("kill_time")
            if isinstance(kill_time, (int, float)) and kill_time > stamp:
                stamp = kill_time
            if stamp < now - DELIVERY_KEEP_SECONDS:
                del delivered[key]

    async def _forward_killmails(self, *, keys=None):
        delivered = self.state.setdefault("killmail_deliveries", {})
        kills = self.state["kills"]
        for key in list(kills) if keys is None else keys:
            kill = kills[key]
            if self._stop.is_set():
                break
            # Older versions marked a kill delivered by its ID alone (one channel per kill).
            if key in delivered:
                del kills[key]
                continue
            name, targets = self.routes[kill["system"]]
            if self.clock() - kill["time"] > MAX_KILL_AGE_SECONDS:
                self._expire(key, kill, targets, "too old")
                await self._save()
                continue
            done = True
            failed = False
            for channel_id, config in targets:
                if self._stop.is_set():
                    done = False
                    break
                delivery = f"{key}:{channel_id}"
                if delivery in delivered:
                    continue
                result = await self._deliver(kill, name, channel_id, config, delivery)
                if result is not True:
                    done = False
                    # Transient failures (Discord 5xx/429, reconnect) are bounded by age only.
                    failed = failed or result == "permanent"
            if failed:
                kill["attempts"] = kill.get("attempts", 0) + 1
                if kill["attempts"] >= KILL_MAX_ATTEMPTS:
                    self._expire(key, kill, targets, f"{kill['attempts']} failed attempts")
                    done = True
            if done:
                kills.pop(key, None)
                await self._save()
        await self._save()

    def _expire(self, key, kill, targets, reason):
        """Give up a killmail on every channel it has not reached yet; never sent later."""
        delivered = self.state["killmail_deliveries"]
        log.warning("Dropping undelivered killmail (%s); kill=%s", reason, kill["id"])
        for channel_id, _ in targets:
            delivered.setdefault(
                f"{key}:{channel_id}",
                _marker(channel_id, "expired", self.clock(), kill.get("time")),
            )
        self.state["kills"].pop(key, None)

    async def _deliver(self, kill, name, channel_id, config, delivery):
        try:
            await self.alert_channel(channel_id, config)
            mention = ""
            mentions = discord.AllowedMentions.none()
            if config.ping == "everyone":
                mention = "@everyone "
                mentions = discord.AllowedMentions(everyone=True, users=False, roles=False)
            elif config.ping == "role":
                role = discord.Object(id=int(config.role_id))
                mention = f"<@&{role.id}> "
                mentions = discord.AllowedMentions(everyone=False, users=False, roles=[role])
            stamp = datetime.fromtimestamp(kill["time"], UTC)
            payload = {
                "content": f"{mention}**{name}** · {stamp:%Y-%m-%d %H:%M:%S} UTC\n"
                f"https://zkillboard.com/kill/{kill['id']}/",
                "allowed_mentions": mentions.to_dict(),
            }
            await self._post(delivery, channel_id, payload, kill["id"], kill["time"])
            return True
        except Exception as exc:
            log.warning(
                "Killmail forwarding failed; kill=%s channel=%s (%s)",
                kill["id"],
                channel_id,
                type(exc).__name__,
            )
            return "permanent" if _is_permanent(exc) else "transient"

    async def _post(self, delivery, channel_id, payload, kill_id, kill_time=None):
        """Mark, save, then POST once; a failed POST is retried, an uncertain one never."""
        delivered = self.state["killmail_deliveries"]
        delivered[delivery] = _marker(channel_id, "sending", self.clock(), kill_time)
        try:
            await self._save()
        except BaseException:
            delivered.pop(delivery, None)
            raise
        try:
            await self.sender.post_message(channel_id, payload, retry_server_errors=False)
        except (PermanentDeliveryError, TransientDeliveryError):
            delivered.pop(delivery, None)
            await self._save()
            raise
        except asyncio.CancelledError:
            raise
        except Exception:
            delivered[delivery]["status"] = "delivery_unknown"
            log.warning("Killmail delivery uncertain; kill=%s channel=%s", kill_id, channel_id)
        else:
            delivered[delivery]["status"] = "sent"
        await self._save()

    # Alliance killmails ---------------------------------------------------

    def _queue_alliance(self, packet):
        """Queue this packet for every server watching one of its alliances."""
        keys = []
        if not self.alliance_servers:
            return keys
        pending = self.state.setdefault("alliance_kills", {})
        delivered = self.state["killmail_deliveries"]
        for guild, config in self.alliance_servers:
            alliances = {int(alliance) for alliance in config.alliance_ids}
            try:
                kill = parse_alliance_kill(packet, alliances, self.clock())
            except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
                return keys  # Already reported as a malformed record.
            if kill is None:
                continue
            key = f"a:{kill['id']}:{config.alliance_channel}"
            if key in delivered or key in pending:
                continue
            pending[key] = {"guild": guild, "kill": kill, "attempts": 0}
            keys.append(key)
        return keys

    async def _name(self, kind, entity):
        if not entity:
            return None
        key = (kind, entity)
        if key in self._names:
            self._names.move_to_end(key)
            return self._names[key]
        try:
            found = await self.esi.name(kind, entity)
        except Exception as exc:
            # A missing name never blocks the killmail; the embed shows the ID.
            log.warning("EVE name lookup failed; %s=%s (%s)", kind, entity, type(exc).__name__)
            return None
        self._names[key] = found
        while len(self._names) > MAX_NAMES:
            self._names.popitem(last=False)
        return found

    async def alliance_payload(self, kill, config):
        names = {}
        lookups = [("system", kill["system"])]
        for party in (kill["victim"], kill["final_blow"]):
            lookups += [
                ("character", party.get("character_id")),
                ("corporation", party.get("corporation_id")),
                ("alliance", party.get("alliance_id")),
            ]
        lookups.append(("type", kill["victim"].get("ship_type_id")))
        for kind, entity in lookups:
            if entity and (found := await self._name(kind, entity)):
                names[(kind, entity)] = found
        threshold = (
            config.alliance_here_loss_value if kill["side"] == "loss" else config.here_min_value
        )
        here = kill["value"] >= threshold
        return {
            "content": "@here" if here else "",
            "embeds": [alliance_embed(kill, names).to_dict()],
            "allowed_mentions": (
                discord.AllowedMentions(everyone=True, users=False, roles=False)
                if here
                else discord.AllowedMentions.none()
            ).to_dict(),
        }

    async def _forward_alliance(self, *, keys=None):
        pending = self.state.get("alliance_kills", {})
        delivered = self.state["killmail_deliveries"]
        configs = dict(self.alliance_servers)
        for key in list(pending) if keys is None else keys:
            if self._stop.is_set():
                break
            entry = pending.get(key)
            config = configs.get(entry["guild"]) if entry else None
            if entry is None or key in delivered or config is None:
                pending.pop(key, None)
                continue
            channel_id = config.alliance_channel
            kill = entry["kill"]
            if self.clock() - kill["time"] > MAX_KILL_AGE_SECONDS:
                # After downtime a pending kill is stale; never ping @here for it.
                log.warning("Dropping undelivered alliance killmail (too old); kill=%s", kill["id"])
                delivered[key] = _marker(channel_id, "expired", self.clock(), kill["time"])
                pending.pop(key, None)
                await self._save()
                continue
            try:
                await self.alert_channel(channel_id, replace(config, ping="none"))
                payload = await self.alliance_payload(kill, config)
                await self._post(key, channel_id, payload, kill["id"], kill["time"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if _is_permanent(exc):
                    entry["attempts"] += 1
                log.warning(
                    "Alliance killmail forwarding failed; kill=%s channel=%s (%s)",
                    kill["id"],
                    channel_id,
                    type(exc).__name__,
                )
                if entry["attempts"] >= ALLIANCE_MAX_ATTEMPTS:
                    log.warning(
                        "Giving up alliance killmail after %s attempts; kill=%s channel=%s",
                        entry["attempts"],
                        kill["id"],
                        channel_id,
                    )
                    pending.pop(key, None)
                await self._save()
                continue
            pending.pop(key, None)
            await self._save()
