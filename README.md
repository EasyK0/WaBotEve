# Wabot

[![CI](https://github.com/EasyK0/WaBotEve/actions/workflows/ci.yml/badge.svg)](https://github.com/EasyK0/WaBotEve/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/EasyK0/WaBotEve)](https://github.com/EasyK0/WaBotEve/releases)
[![Python 3.11 | 3.12 | 3.13](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Wabot is a Discord bot and a web panel for a group of players in the online game EVE Online. Both are made to run 24/7 on one small Linux server.

The group finishes the same mission (a "site") again and again. It is always in one of three star systems, Kino, Niarja or Archee, and the next one appears 23 minutes after the last was paid out. Everybody has to know where it is now, who is on it, when the next one comes and where enemies were seen. Wabot keeps this on a web page and in the Discord channels the group already uses.

![Live page of the web panel: the current site, the three systems, loot and the chat](docs/images/web-panel-live.png)
<sub>Web panel, Live page. The pictures of the web panel use invented players, chats and numbers.</sub>

## What it does

The web panel has a login for every person, by invite code or by sign-up with approval. An account has any number of roles, and they add up to what that person sees. The main pages:

- Live shows where the site is, who is on it and the countdown to the next one, with buttons to report, take and finish it. The chat next to it can be connected to a Discord channel in both directions.
- The map shows Pochven, the region of 27 systems the group plays in, with notes, a second chat and short warnings ("gate camp", "need help") that have quick answers. Players who logged in with EVE Online and have the right role see each other on it.
- Ranking, History and Statistics count the finished sites. Market follows the prices of items each person picks, and the Killboard lists destroyed ships.
- The 7.62 list is a table of player characters read from a Discord forum, with a daily check of their corporation and activity.
- Admins get the bot's status and log, the settings, an activity log and the Ops dashboard with visits, errors and server load.

The page is in English, Chinese or Russian, has a dark and a light look, and can send push notifications. All pages are described in [docs/web-panel.md](docs/web-panel.md).

| Map with players, notes and warnings | Statistics |
|---|---|
| ![Map page with the 27 systems and the map chat](docs/images/web-panel-map.png) | ![Statistics page with sites per day, busiest hours and a table of pilots](docs/images/web-panel-statistics.png) |
| **Ops dashboard for admins** | **Home** |
| ![Ops page with visits, people online, errors, server load and services](docs/images/web-panel-ops.png) | ![Home page with the numbers of the week and one tile per page](docs/images/web-panel-home.png) |

On Discord, `/timer` records a finished site and posts a reminder when the next one appears. With the optional [site board](docs/site-board.md) this works with buttons instead. The bot also posts an hourly market report for chosen items and the kills of chosen systems and alliances, and it sends an admin a direct message when something breaks. One bot can serve several Discord servers. It never needs the Administrator permission: [docs/discord-setup.md](docs/discord-setup.md) lists what each part needs, whom it may ping, and the commands.

## Installation

Run a bot with the same token in one place only.

### Linux server: bot and web panel

Tested on Debian 13. Build a zip of the source:

```sh
git archive --format=zip --prefix=WaBotEve/ -o WaBotEve-src.zip HEAD
```

Copy it to the server together with `scripts/vps/install.sh` and a data package (`.wabot.zip`: settings, token and database) exported from the [Windows launcher](docs/windows-launcher.md). Then run as root, in the folder with these files:

```sh
bash install.sh Wabot-data.wabot.zip                               # private, over Tailscale
bash install.sh --public panel.example.com Wabot-data.wabot.zip    # or public, over HTTPS
```

The script sets up the bot, the panel, the firewall and nightly backups, and asks for the password of the panel account `admin`. Log in with it, add people or invite codes under Account, and set the Discord channels under Settings. The data package contains the bot token in plain form: treat it like a password. Updates, backups and security are described in [docs/web-panel.md](docs/web-panel.md).

### Bot only, with Docker

```sh
cp config.example.json config.json       # put your server ID in guild_ids
cp .env.example .env && chmod 600 .env   # put your bot token in DISCORD_TOKEN
docker compose build
docker compose run --rm --no-deps bot check   # checks the config, sets up the database
docker compose run --rm --no-deps bot sync    # registers the slash commands
docker compose up -d --scale bot=1
```

The container runs as an ordinary user with a read-only file system. Data, logs and backups are in the `bot-data` volume. Set `LOG_LEVEL` in `.env` for more or less log. To keep copies of the backups elsewhere, mount a folder and name it in `OFFSITE_BACKUP_DIR`. The other variables are in [`.env.example`](.env.example).

`backup` takes a snapshot while the bot runs, `restore <file>` needs it stopped. To upgrade, back up, stop, rebuild, run `check`, run `sync` if commands changed, and start again.

### Bot only, on Windows

A launcher starts and stops the bot and has pages for the settings, the logs and the message texts. The releases on GitHub hold no ready-made installer: [docs/windows-launcher.md](docs/windows-launcher.md) says how to build it.

## Development

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

On Windows the programs are in `.venv\Scripts`. The suite has over 1,300 tests. They use a controlled clock, fake answers of Discord and EVE and a temporary SQLite database, so no token or network is needed. The scripts of the page are checked with `npm ci` and `npx eslint src/wabot/panel_static`; Node is not needed to run anything. CI runs the tests on Windows and Ubuntu with Python 3.11, 3.12 and 3.13.

The bot is written in Python with `discord.py`, the panel with `aiohttp`, and both store their data in SQLite. The page is plain HTML, CSS and JavaScript modules without a framework or build step; only the Ops dashboard is a build of [OpsBoard](https://github.com/EasyK0/OpsBoard). Bot and panel are two processes, each with its own database, that exchange small files:

```
Discord commands ──► bot (wabot run) ──────────► bot.sqlite3
                     timers, site board,    ◄──► Discord, ESI (EVE's public data), zKillboard
                     market, killmails
                          ▲
                          │ files: chat, site buttons, ...
                          ▼
Browsers ──► Caddy ──► panel (wabot.panel) ────► panel.sqlite3
             (HTTPS)   accounts, chats,     ◄─── bot.sqlite3 (read only)
                       map, statistics
```

## Documentation

- [docs/architecture.md](docs/architecture.md): both processes, the modules, how reminders are kept safe, and how the page asks for updates
- [docs/adr/](docs/adr/): decision records with the reasons and the options that were not taken
- [docs/web-panel.md](docs/web-panel.md): pages, roles, security, installation and updates on a Linux server
- [docs/discord-setup.md](docs/discord-setup.md): permissions, pings and commands on Discord
- [docs/site-board.md](docs/site-board.md): site board setup and rules, admin alerts
- [docs/pvp-and-messages.md](docs/pvp-and-messages.md): killmail channels, channel tests, message templates, statistics corrections
- [docs/windows-launcher.md](docs/windows-launcher.md): installer, launcher, item catalog, moving data
- [docs/acceptance.md](docs/acceptance.md): manual checks on a real Discord server
- [docs/specification.txt](docs/specification.txt): original requirements (in Polish). The reminder described there still pinged `@everyone`; since 2.9.3 it does not

## License

[MIT](LICENSE). The Ops dashboard contains React and Tailwind CSS, see [their licences](src/wabot/panel_static/ops/THIRD_PARTY_LICENSES.txt).

EVE Online and all related data are the property of CCP hf. Killmail data comes from [zKillboard](https://zkillboard.com/). This project is not affiliated with CCP or Discord.
