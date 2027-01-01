# Wabot

[![CI](https://github.com/EasyK0/WaBotEve/actions/workflows/ci.yml/badge.svg)](https://github.com/EasyK0/WaBotEve/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/EasyK0/WaBotEve)](https://github.com/EasyK0/WaBotEve/releases)
[![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Wabot is a Discord bot and a web panel for a group of players in the online game EVE Online. Both are made to run 24/7 on one small Linux server.

The group finishes the same kind of mission again and again, and the next one appears 23 minutes after the last. Everybody has to know where it is now, who is on it, when the next one comes and where enemies were seen. Wabot keeps this in one place: on a web page, and in the Discord channels the group already uses.

The web panel has accounts and roles, a live chat that can be connected to Discord, a map with warnings, push notifications, statistics and a dashboard for the admins.

![Live page of the web panel: the current site, the three systems, loot and the chat](docs/images/web-panel-live.png)
<sub>Web panel, Live page. All pictures use invented players, chats and numbers.</sub>

| Map with players, notes and warnings | Statistics |
|---|---|
| ![Map page with the 27 systems and the map chat](docs/images/web-panel-map.png) | ![Statistics page with sites per day, busiest hours and a table of pilots](docs/images/web-panel-statistics.png) |
| **Ops dashboard for admins** | **Home** |
| ![Ops page with visits, people online, errors, server load and services](docs/images/web-panel-ops.png) | ![Home page with the numbers of the week and one tile per page](docs/images/web-panel-home.png) |

### Game words used here

| Word | Meaning |
|---|---|
| Pochven | A region of 27 star systems in EVE Online |
| Site | A mission in space that a group of ships finishes for a reward. The one Wabot follows is always in one of three systems: Kino, Niarja or Archee |
| Payout, respawn | The moment the reward is paid, and the moment the next site appears (23 minutes later) |
| ISK | The money of the game |
| Killmail | The public record of a destroyed ship. zKillboard is a website that collects them |
| Jita, Perimeter | The biggest market of the game and the system next to it |
| EVE time | The clock of the game, which is UTC |
| 7.62 list | A list of player characters that one Discord forum keeps, each player with several characters |

## Features

### Web panel

- **Accounts and roles:** one login per person, by invite code or sign-up with approval. An account has any number of roles and the roles add up to what that person sees.
- **Live:** where the site is, who is on it, the countdown to the next one and buttons to report, take and finish it. Next to it a chat with photos, emoji, reactions, replies and `@name`, which can be connected to a Discord channel in both directions.
- **Map:** the 27 Pochven systems and their gates, with notes, a second chat and short warnings for a system or a gate (fight, gate camp, need help, ...) that have quick answers. Players who logged in with EVE Online and have the right role see each other on the map.
- **Notifications:** sounds in the page, and push notifications from the browser when the page is closed.
- **Numbers:** Ranking, History, Statistics, a killboard for Pochven, and a market watchlist per account.
- **7.62 list:** the characters of the list in one table, with a daily check of their corporation and activity, and suggestions for new characters from public killmails.
- **For admins:** bot status with start, stop and log, the settings, an activity log, and the Ops dashboard with visits, errors, server load and services.
- The page is in English, Chinese or Russian and has a dark and a light look. The EVE apps page (`/apps`) is open to everybody and links to our other tools.

More in [docs/web-panel.md](docs/web-panel.md).

### Discord bot

**Respawn timers**
- `/timer time:20:20 system:Kino` records a finished site and posts a reminder 23 minutes after the payout. The reminder pings nobody. A payout typed just after midnight correctly counts as the previous day.
- A member can have one timer waiting for its reminder at a time, and a server at most three. Administrators can list and cancel wrong timers with `/cancel-timer`.
- `/stats` and `/rank` show finished sites per system and a leaderboard per server with pages and standard competition ranking (1, 1, 3).
- **Site board** (optional): one channel with Kino / Niarja / Archee buttons. A click pings that system's role, the first pilot to press *I'm running it* takes the site, and *Done* asks for the payout time and starts the same 23-minute reminder. The bot keeps the channel clean, *X done* buttons record a site that was never reported, and a *Fix payout time* button corrects a typo. `/timer` is removed on servers with a working board unless you keep it, and comes back by itself while the board is broken. See [docs/site-board.md](docs/site-board.md).

**Market**
- Hourly report for watched items that combines Jita 4-4 and Perimeter into one market: best buy and sell price, how much is for sale at those prices, the spread, and a *safe volume* above a price floor, with the status SAFE, LOW DEPTH or STOP.
- `/market-analysis` and a button under each report give a 30-day verdict from the public price history: where today's price sits in the month's range, the trend and the best weekday to sell.
- `/market-now` and `/market-status` let admins post a report on demand and check that the data is fresh.
- Item search over CCP's public item data (27,000+ types). It works offline and updates from CCP on request.

**Killmails (PvP)**
- Killmails from Kino, Niarja, Archee or all of Pochven, checked every 30 seconds on zKillboard's R2Z2 feed, each system to its own channel.
- Kills and losses of chosen alliances from anywhere in EVE as cards, with an optional `@here` above a set ISK value.

**Operations**
- Alerts as direct messages to one admin and, if set, to a log channel: a start after a crash, a stopped background task, skipped or uncertain reminders, market or killmail outages and recovery, failed backups, setup problems and a broken site board. The same alert is sent at most once per 30 minutes.
- One bot serves many Discord servers, and each feature can be switched on per server.
- Every message text is editable.

### Windows launcher

The bot can also run on a Windows PC, without the web panel. The launcher starts and stops it and has pages for settings, logs, message texts with a preview, corrections of the statistics and moving the data to another PC.

| Market analysis | Market settings | PvP settings |
|---|---|---|
| ![Market analysis page of the launcher](docs/images/market-analysis.png) | ![Market settings of the launcher](docs/images/market.png) | ![PvP settings of the launcher](docs/images/pvp.png) |

<sub>Launcher of version 1.10.0 with demo data. Newer versions can look different.</sub>

## Technologies

- **Bot and server:** Python 3.11+ with asyncio, `discord.py`, `aiohttp`, `aiosqlite` and SQLite. Every dependency is pinned, including transitive ones.
- **Web page:** plain HTML, CSS and JavaScript modules, no framework and no build step.
- **Running it:** systemd and Caddy (HTTPS) on Debian, Docker Compose for the bot alone, Tkinter and Inno Setup on Windows.
- **Checks:** pytest, Ruff, ESLint and pip-audit in GitHub Actions.

## How it works

Two processes share one data folder. Each has its own SQLite database, and they talk to each other through small files with one writer each.

```
                         ┌────────── bot (wabot run) ──────────┐
Discord commands ──────► │ commands.py, site_board.py          │ ──► bot.sqlite3
                         │ queue.py   reminders, every 5 s     │ ──► transport.py ──► Discord
                         │ market.py  hourly                   │ ◄── ESI (public game data)
                         │ pvp.py     every 30 s               │ ◄── zKillboard
                         │ backup.py  every 24 h               │ ──► backups, also off-site
                         └──────────────────▲──────────────────┘
                                            │ files: chat, site buttons, ...
                         ┌──────────────────▼──────────────────┐
Browsers ──► Caddy ────► │ panel (wabot.panel), aiohttp        │ ──► panel.sqlite3
             (HTTPS)     │ accounts, chats, map, statistics    │ ◄── bot.sqlite3 (read only)
                         └─────────────────────────────────────┘
```

Good places to start reading:

- [docs/architecture.md](docs/architecture.md): both processes, who owns which file, the modules of the panel's server code and of the page, and how the page asks for updates.
- [docs/adr/](docs/adr/): ten short decision records with the reasons and the options that were not taken, for example [no build step](docs/adr/0001-no-build-step-for-the-page.md), [a separate panel database](docs/adr/0002-separate-database-for-the-panel.md) and [one panel process](docs/adr/0008-one-panel-process.md) with the load test behind it.
- [docs/web-panel.md](docs/web-panel.md): running the panel on a server: installation, updates that put the old version back when they fail, security rules, roles, files and commands.

### Reliability

- **Idempotent writes.** Each `/timer` is stored in one transaction keyed by the Discord `interaction_id`, so a re-delivered interaction can't create a second record.
- **Durable queue.** Reminders live in SQLite ([queue.py](src/wabot/queue.py)). Before each request, the record moves atomically from `pending` to `sending`, and on success to `sent` with the message ID.
- **Unclear is not retried.** After a timeout, a broken connection in the middle of a request or a restart while sending, nobody can know if the message arrived. The reminder becomes `delivery_unknown`, is not sent again, and the admin gets an alert. A missing channel or permission is final too (`failed`).
- **Clear failures are retried.** No connection to Discord, HTTP 429 (with its `retry_after`) and Discord's 5xx errors are tried again after 5/15/30/60 s within a five-minute window. If Discord posted the reminder and still answered with a 5xx error, the reminder can appear twice. Killmails and alerts are not retried after a 5xx answer ([transport.py](src/wabot/transport.py)).
- **Late reminders** are labelled `Delayed reminder` after 30 s and skipped after 5 minutes.
- **Single instance.** A file lock stops two bots from using one database.
- **Backups.** Consistent snapshots through the SQLite Backup API at startup and every 24 h, keeping 7, with optional copies to an off-site mount. `restore` checks integrity and schema version, and marks old reminders as skipped before the queue starts.

### Who gets pinged

| Message | Ping |
|---|---|
| Respawn reminder, confirmations, market reports, leaderboards, alerts | nobody |
| Site reported on the site board | the role of that system |
| Killmails | nobody by default; `@everyone` or one role if you set it |
| Alliance kills and losses | `@here` above the ISK value you set |
| Fight and Need help from the map of the web panel | `@everyone` in the Discord channel of the map chat |
| `@name` in the web chat | that one person, if they connected their Discord account |

Player names and other text can't smuggle in pings: Discord may mention nobody unless the bot allows it for that one message.

### Discord permissions

The bot never needs Administrator and never asks for the member list. By default it uses no privileged gateway intent and does not read messages.

| Part | What it needs |
|---|---|
| Timers | View Channel, Send Messages |
| Market reports and killmails | also Embed Links |
| Site board | also Embed Links (on a server with a board the reminder channel needs it too), and Read Message History and Manage Messages in its own channel, to keep it clean |
| Chat connected to the web panel | the privileged Message Content Intent, and Manage Webhooks, Add Reactions, Read Message History and Manage Messages in the chat channels. The bot uses messages only from the channels you set |
| 7.62 list from a forum | the Message Content Intent, and View Channel and Read Message History in the forum |
| `@everyone`, `@here` and roles that are not mentionable | Mention Everyone |

## Installation

| Where | What runs | How |
|---|---|---|
| Linux server (tested on Debian 13) | bot and web panel | `scripts/vps/install.sh` |
| Any host with Docker | bot only | `compose.yaml` |
| Windows PC | bot only, with the launcher | installer you build yourself |

Run a bot with the same token in one place only.

### Linux server with the web panel

Build a zip of the source, copy it to the server together with `scripts/vps/install.sh` and a data package (`.wabot.zip`: settings, token and database) exported from the Windows launcher:

```sh
git archive --format=zip --prefix=WaBotEve/ -o WaBotEve-src.zip HEAD
```

Then on the server, as root, in the folder with these files:

```sh
bash install.sh Wabot-data.wabot.zip                               # private, over Tailscale
bash install.sh --public panel.example.com Wabot-data.wabot.zip    # or public, over HTTPS
```

The script installs the bot, the panel, the firewall rules and nightly backups as system services. Every step, updates and backups are described in [docs/web-panel.md](docs/web-panel.md).

## Deploying with Docker

This starts only the bot: `compose.yaml` has no service for the web panel. It needs Docker with Compose and a host that keeps processes running.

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

The desktop launcher bundles Python and the bot into a per-user installer. No admin rights are needed. The token is stored with Windows DPAPI, tied to your Windows account. The releases on GitHub hold no ready-made installer. See [docs/windows-launcher.md](docs/windows-launcher.md) for building it, installing and moving the bot to another PC.

## Usage

- **Web panel:** open its address and log in as `admin` with the password you set during the installation. Add people or invite codes under Account, and set the Discord channels and features under Settings.
- **Discord, everybody:** `/timer`, `/stats`, `/rank`, `/market-analysis` and, if it is set up, the site board. `/link` with the code from Account on the web panel connects a person's Discord account with their panel account.
- **Discord, admins:** `/cancel-timer`, `/market-now`, `/market-status` and `/site-board`.
- **On the server:** `wabot-cli check`, `sync`, `backup` and `restore FILE`. With Docker, see [Deploying with Docker](#deploying-with-docker).

## Development and tests

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

The suite has about 1,300 tests. They run on a controlled clock, with fake Discord and ESI responses and a real temporary SQLite database, so no token or network is needed. CI runs lint and tests on Windows and Ubuntu with Python 3.11, 3.12 and 3.13. Manual checks against a real Discord server are listed in [docs/acceptance.md](docs/acceptance.md).

## Documentation

- [docs/architecture.md](docs/architecture.md): how the bot, the panel and the page are built
- [docs/adr/](docs/adr/): decision records
- [docs/web-panel.md](docs/web-panel.md): the web panel: pages, roles, security, installation and updates on a Linux server
- [docs/site-board.md](docs/site-board.md): site board setup and rules, admin alerts
- [docs/pvp-and-messages.md](docs/pvp-and-messages.md): killmail channels, channel tests, message templates, statistics corrections
- [docs/windows-launcher.md](docs/windows-launcher.md): installer, launcher, item catalog, moving data
- [docs/acceptance.md](docs/acceptance.md): acceptance test plan for Discord and hosting
- [docs/specification.txt](docs/specification.txt): original requirements (in Polish). The reminder described there still pinged `@everyone`; since 2.9.3 it does not

## License

[MIT](LICENSE). EVE Online and all related data are the property of CCP hf. Killmail data comes from [zKillboard](https://zkillboard.com/). This project is not affiliated with CCP or Discord.
