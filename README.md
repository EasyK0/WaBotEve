# Wabot

[![CI](https://github.com/EasyK0/WaBotEve/actions/workflows/ci.yml/badge.svg)](https://github.com/EasyK0/WaBotEve/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/EasyK0/WaBotEve)](https://github.com/EasyK0/WaBotEve/releases)
[![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A Discord bot for EVE Online groups that run sites in Pochven. It schedules site-respawn reminders, keeps completion leaderboards, posts Jita/Perimeter market reports with a 30-day sell-timing verdict, and streams killmails from Pochven and chosen alliances. It runs 24/7 on a VPS with Docker, or on a Windows PC through a desktop launcher.

![Market analysis page of the desktop launcher](docs/images/market-analysis.png)
<sub>Desktop launcher, Market analysis page. Screenshots use demo data.</sub>

## Features

**Respawn timers**
- `/timer time:20:20 system:Kino` records a completed site and schedules an `@everyone` reminder 23 minutes after the payout. Payout times are in EVE time (UTC), and a payout typed just after midnight correctly counts as the previous day.
- A member can have one timer waiting for its reminder at a time, and a server at most three. Administrators can list and cancel wrong timers with `/cancel-timer`.
- `/stats` and `/rank` show completions per system and a paginated leaderboard per server, with standard competition ranking (1, 1, 3).
- Reminders survive restarts and are never sent twice (see [Reliability](#reliability)).
- **Site board** (optional): one channel with Kino / Niarja / Archee buttons. A click pings that system's role, the first pilot to press *I'm running it* takes the site, and *Done* asks for the payout time and starts the same 23-minute reminder. The bot keeps the channel clean, *X done* buttons record a site that was never reported, and a *Fix payout time* button corrects a typo. `/timer` is removed on servers with a working board unless you keep it, and comes back by itself while the board is broken. See [docs/site-board.md](docs/site-board.md).

**Market**
- Hourly report for watched items, combining Jita 4-4 and Perimeter into one market: best buy/sell, depth at those prices, spread, and a *safe volume* above a price floor, with 🟢 SAFE / 🟠 LOW DEPTH / 🔴 STOP status.
- `/market-analysis` and 📈 buttons under each report: a 30-day verdict from ESI price history (where today's price sits in the month's range, trend, best weekday to sell).
- `/market-now` and `/market-status` let admins post a report on demand and check that the data is fresh.
- Item search over the full CCP static data export (27,000+ types). Works offline and updates from CCP on request.

**PvP**
- Killmails from Kino, Niarja, Archee or all of Pochven, polled every 30 s from zKillboard's R2Z2 feed, each system routed to its own channel.
- Alliance kills and losses from anywhere in EVE as rich cards, with an optional `@here` above a set ISK value.

**Web panel** (Linux server, see [docs/web-panel.md](docs/web-panel.md))
- A web page next to the bot, over Tailscale only or public over HTTPS, with one login per person, roles that add up and decide what each person sees, invite codes and sign-up approval.
- Live: the shared Kino / Niarja / Archee site, respawn countdown and site board buttons (after `/link` on Discord, or without Discord with the Site runner role), plus a chat with photos, emoji, reactions, replies and `@name` mentions.
- Map: all 27 Pochven systems and their gates with notes, a map chat and intel pings (fight, gate camp, bubbles, need help, ...) with quick answers, sounds and browser push notifications.
- Ranking, History, Statistics, Killboard (all of Pochven, from zKillboard), Market watchlists per account, and a public EVE apps page (/apps) with download links to our tools.
- 7.62 list: the characters of a multibox forum in one table, a daily check of their corporation and activity, and suggested new characters from killmails.
- The page is in English, Chinese or Russian; the language comes with the invite code and can be changed per account.

![Map tab of the web panel](docs/images/web-panel-map.png)
<sub>Web panel, Map tab with notes, intel pings and the map chat. Demo data.</sub>

| Home | Live |
|---|---|
| ![Home page with the numbers of the week and one tile per tab](docs/images/web-panel-home.png) | ![Live tab: the shared site, chat and top pilots](docs/images/web-panel-live.png) |

![Short walk through Home, Live, Map and Ranking](docs/images/web-panel-demo.gif)
<sub>All panel screenshots use made-up pilots, accounts and chat.</sub>

**Operations**
- Admin alerts as direct messages to one admin and, if set, to a log channel: a start after a crash, a stopped background task, skipped or uncertain reminders, market or killfeed outages and recovery, failed backups, setup problems and a broken site board or unpingable roles. The same alert is sent at most once per 30 minutes.
- One bot serves many Discord servers, and each feature can be switched on per server.
- Every message text is editable, with a live preview.
- Desktop launcher (Tkinter) with start/stop, logs, settings, statistics corrections and one-click data transfer to another PC.

| | |
|---|---|
| ![Market settings](docs/images/market.png) | ![PvP settings](docs/images/pvp.png) |

## Architecture

```
Discord gateway ──► commands.py ──► repository.py ──► SQLite (WAL, versioned migrations)
                                                         │
                         queue.py  (single worker, 5 s) ◄┘──► transport.py ──► Discord REST
                         market.py (hourly)  ──► market_esi.py ──► ESI (ETag/Expires cache, paging)
                         pvp.py    (30 s)    ──► pvp_feed.py   ──► zKillboard R2Z2
                         backup.py (24 h)    ──► SQLite Backup API ──► local + off-site copies
```

- **Python 3.11+, asyncio**, `discord.py`, `aiohttp` and `aiosqlite`. Every dependency is pinned, including transitive ones.
- **No privileged gateway intents.** The bot never reads normal messages or member lists. Replies, reports and leaderboards are sent with `allowed_mentions=none`, so user names can't smuggle in pings. Only the reminder and the configured PvP pings may mention anyone.
- **Least-privilege permissions:** View Channel, Send Messages, Mention Everyone, Embed Links (`150528`). No Administrator.

## Reliability

The bot is built to never send the same `@everyone` twice, even if it crashes or the network fails.

- **Idempotent writes.** Each `/timer` is stored in one transaction keyed by the Discord `interaction_id`, so a re-delivered interaction can't create a second record.
- **Durable queue.** Reminders live in SQLite. Before each request, the record moves atomically from `pending` to `sending`, and on success to `sent` with the message ID.
- **At-most-once delivery.** A timeout after the request has started becomes `delivery_unknown` and is not retried automatically. So do `sending` records found at startup. Transient errors retry after 5/15/30/60 s within a five-minute window, and HTTP 429 honours `retry_after`.
- **Late reminders** are labelled `Delayed reminder` after 30 s and skipped after 5 minutes, so nobody gets pinged for a site that is long gone.
- **Single instance.** A file lock stops two processes from using one database.
- **Backups.** Consistent snapshots through the SQLite Backup API at startup and every 24 h, keeping 7, with optional copies to an off-site mount. `restore` checks integrity and schema version, and marks old reminders as skipped before the queue starts.

## Deploying with Docker

Needs Docker with Compose and a host that keeps processes running.

```sh
cp config.example.json config.json   # put your server ID in guild_ids
cp .env.example .env && chmod 600 .env   # put your bot token in DISCORD_TOKEN
docker compose build
docker compose run --rm --no-deps bot check   # validates config, applies migrations
docker compose run --rm --no-deps bot sync    # registers slash commands
docker compose up -d --scale bot=1
```

The container is hardened: it runs as a non-root user (UID 10001) with a read-only root filesystem, all capabilities dropped and `no-new-privileges`. Data, logs and backups live in the `bot-data` volume. Secrets stay out of the image and out of Git.

| Variable | Default | Purpose |
|---|---|---|
| `DISCORD_TOKEN` | required for `run`/`sync` | Bot token |
| `DATABASE_PATH` | `data/bot.sqlite3` | SQLite file on persistent storage |
| `CONFIG_PATH` | `config.json` | Servers and features |
| `LOG_LEVEL` | `INFO` | `DEBUG` … `CRITICAL`. The token is redacted from logs |
| `BACKUP_DIR` | `backups/` next to the database | Snapshot folder |
| `OFFSITE_BACKUP_DIR` | unset | Mounted folder on independent storage |
| `MARKET_*` | from `config.json` | Override market settings (see [`.env.example`](.env.example)) |

Other commands: `backup` (manual snapshot while running) and `restore <file>` (bot stopped). To upgrade: back up, stop, rebuild, run `check` (migrations are transactional), run `sync` if commands changed, then start.

## Running on Windows

The desktop launcher bundles Python and the bot into a per-user installer. No admin rights are needed. The token is stored with Windows DPAPI, tied to your Windows account. See [docs/windows-launcher.md](docs/windows-launcher.md) for installing, moving the bot to another PC and rebuilding the installer.

## Development

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

The suite has about 1,300 tests. They run on a controlled clock, with fake Discord and ESI responses and a real temporary SQLite database, so no token or network is needed. CI runs lint and tests on Windows and Ubuntu with Python 3.11, 3.12 and 3.13. Manual checks against a real Discord server are listed in [docs/acceptance.md](docs/acceptance.md).

## Documentation

- [docs/windows-launcher.md](docs/windows-launcher.md): installer, launcher, item catalog, moving data
- [docs/site-board.md](docs/site-board.md): site board setup and rules, admin alerts
- [docs/web-panel.md](docs/web-panel.md): running on a Linux server with the web panel
- [docs/pvp-and-messages.md](docs/pvp-and-messages.md): killmail channels, channel tests, message templates, statistics corrections
- [docs/acceptance.md](docs/acceptance.md): acceptance test plan for Discord and hosting
- [docs/specification.txt](docs/specification.txt): original requirements (in Polish)

## License

[MIT](LICENSE). EVE Online and all related data are the property of CCP hf. Killmail data comes from [zKillboard](https://zkillboard.com/). This project is not affiliated with CCP or Discord.
