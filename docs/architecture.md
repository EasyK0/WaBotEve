# Architecture

Wabot is two processes on one Linux server, sharing a data folder. On Windows and in Docker only the
bot runs, without the panel.

```
                 Discord                      zKillboard / ESI
                    │                                │
          ┌─────────▼─────────┐            ┌─────────▼─────────┐
          │  bot  (wabot run) │            │ panel (wabot.panel)│◄── browsers
          │  discord.py       │            │ aiohttp, one       │    (Caddy in front
          │  timers, site     │            │ process            │     for HTTPS)
          │  board, PvP feed, │            └──┬──────────────┬──┘
          │  7.62 roster      │               │ read only    │ read/write
          └──┬─────────────┬──┘               │              │
             │ read/write  │ files      ┌─────▼─────┐  ┌─────▼──────────────┐
             │             └───────────►│ bot.sqlite3│  │ data/panel/        │
             └─────────────────────────►│ (bot owns) │  │ panel.sqlite3,     │
                                        └───────────┘  │ exchange files     │
                                                       │ with the bot       │
                                                       └────────────────────┘
```

- **Bot** (`src/wabot/bot.py`, `wabot run`): owns `bot.sqlite3` and its migrations (`src/wabot/migrations/`).
- **Panel** (`python -m wabot.panel serve`): the web page and its JSON API. It reads the
  bot's database read-only and keeps its own state in `data/panel/panel.sqlite3`
  ([ADR 0002](adr/0002-separate-database-for-the-panel.md), `panel_store.py`, migrations in
  `src/wabot/panel_migrations/`): accounts, logins, both chats, and one row per small panel-only document
  (settings, login blocks, GIF favourites, map notes, push subscriptions, watchlists, recorded market prices, Ops day counters).
  Each JSON file of 1.29.0 and older is read in once (recorded in the table `imports`) and left as it
  was, so a downgrade still finds it. `wabot-cli panel-user` writes the same database from another
  process; an account save writes only the accounts the caller changed.
- **Panel ↔ bot**: small JSON files in `data/panel/` (`panel_link.py` lists them): the panel writes a request
  (for example a site-board button pressed on the page), the bot answers in another file. Each file has one
  writer.

## Reminders, messages and backups

A reminder must not be lost and must not come twice. Each `/timer` is stored in one transaction keyed by
the Discord `interaction_id`, so an interaction Discord delivers again cannot make a second record. The
reminders wait in SQLite (`queue.py`): before each request the record moves from `pending` to `sending`,
and on success to `sent` with the message ID. A file lock stops two bots from using one database.

After a timeout, a broken connection in the middle of a request or a restart while sending, nobody can
know if the message arrived. The reminder becomes `delivery_unknown`, is not sent again, and the admin
gets an alert. A missing channel or permission is final too (`failed`).

When it is clear that the message did not arrive, it is tried again: no connection to Discord, HTTP 429
(with its `retry_after`) and Discord's 5xx errors, after 5, 15, 30 and 60 s within a five-minute window.
If Discord posted the reminder and still answered with a 5xx error, the reminder can appear twice.
Killmails and alerts are not sent again after a 5xx answer (`transport.py`). A reminder more than 30 s
late is labelled `Delayed reminder`, and after 5 minutes it is skipped.

Backups are consistent snapshots through the SQLite Backup API: one at startup unless the last one is
under a day old, then daily. The newest 7 are kept and the newest one of each of the last 7 days, with
an optional copy on another mounted folder (`backup.py`). `restore` checks integrity and schema version,
and marks old reminders as skipped before the queue starts.

## The panel's server code

One module per feature ([ADR 0005](adr/0005-panel-modules.md)); the route table is in one place.

```
src/wabot/
  panel.py              the Panel class (state, sessions, access, audit, rate budgets), the guard
                        middleware and security headers, create_app() with every route, the command line
  panel_core.py         constants and helpers the modules share: error(), json_body(), accounts, passwords
  panel_routes_auth.py      login, logout, sign-up, waits after wrong passwords, own password
  panel_routes_users.py     accounts, roles, invites, renames, page languages (admins, moderators)
  panel_old_roles.py        the one role per account before 2.16.0, turned into roles that add up
  panel_routes_bot.py       bot status, start/stop/restart, log, settings
  panel_routes_stats.py     Live overview, Ranking, History, Statistics, ISK per site, Killboard
  panel_routes_site.py      site board buttons on the page, Discord link
  panel_routes_chat.py      Live chat and map chat, the bridge to Discord
  panel_routes_media.py     avatars, chat photos, GIFs
  panel_routes_push.py      web push
  panel_routes_translate.py the Translate button of the chats and its settings
  panel_routes_map.py       notes on the Pochven map
  panel_routes_esi.py       EVE characters, players on the map, statuses, Activity
  panel_routes_loot.py      Loot on Live and one's own runs
  panel_routes_market.py    Market report, watchlists, price alerts, recording prices, the item list update
  panel_routes_roster.py    the 7.62 list and its daily check
  panel_routes_apps.py      the public EVE apps page and its settings
  panel_routes_page.py      index.html, the page's files, i18n, sw.js, the Ops dashboard
  panel_store.py, panel_data.py, panel_chat.py, panel_map.py, ...   logic and storage the handlers use
```

Each `panel_routes_*` module holds one class of handlers (`ChatRoutes`, ...) that `Panel` mixes in, so a
handler is a method and uses the panel's state through `self`. `create_app()` keeps the panel
under the typed key `app[PANEL]` for the middleware and the background work.

## The web page

No framework and no build step: the browser loads the files as they are in the repository
([ADR 0001](adr/0001-no-build-step-for-the-page.md)). The scripts are ES modules that import each other
([ADR 0004](adr/0004-es-modules-and-import-map.md)) and start from `main.js`
([ADR 0007](adr/0007-start-up-from-main-and-classes-for-state.md)).

```
src/wabot/panel_static/
  index.html            the page's HTML; links the styles in layer order and loads main.js
  main.js               the module the page loads; loads the tabs, starts every module in order,
                        then asks who is logged in and draws the page
  core/                 shared by every tab
    tokens.css          colour names of both themes; declares the cascade layers
    base.css, layout.css, components.css
    i18n.js             page languages (EN/ZH/RU) and dates
    dom.js              $(), el(), api(), notice()
    figures.js          tiles, bar charts, pictures and names that several tabs draw
    login.js, roles.js, refresh.js, status.js, tab-errors.js, page.js, guilds.js,
    player-status.js
    tabs.js             loads the tab modules one by one with import(): a tab that fails to
                        load is left out and the rest of the page still starts
  tabs/<tab>/           one folder per tab, its scripts and styles (<tab>.css) together
    home/ live/ map/ chat/ kills/ ranking/ list762/ intel/ market/ watchlist/
    loot/ esi/ activity/ bot/ settings/ account/ apps/
  apps.html             the public EVE apps page (/apps, no login); panel_apps.py fills it in
  i18n/                 words for 中文 and Русский
  sw.js                 service worker (push notifications)
  ops/                  the Ops dashboard, a separate build (OpsBoard)
```

The styles are in four cascade layers, `base, layout, components, tabs`: a later layer wins whatever the
selectors, and each file is one layer block ([ADR 0006](adr/0006-css-layers-tokens-and-one-file-per-place.md)).

The server adds `?v=<build>` to every script and style address, where the build is a hash of all page
files, so browsers keep them until the next update and open pages reload themselves after one. The
modules import each other by their plain address; an import map the server writes into the page adds the
build to those too, and the CSP allows that one inline script by its hash.

No module does anything when it loads. Each one with buttons or saved settings has an `init...()`
(or its class an `init()`), and `main.js` calls them in a fixed order: the look and the language first,
the map's windows after the map, the password eyes and the map's keys last. The parts with state are one
object each: `chat` (`Chat`, both chat rooms), `map` (`PochvenMap`, with its windows and kill marks)
and `sounds` (`SoundPlayer`); the other tabs are plain functions. `tests/page_source.py` reads the
scripts in the order the browser loads them and the styles in the order the page loads them, for the
tests. ESLint checks the scripts in CI (`eslint.config.js`, `package.json`); nothing of Node is needed
to run the bot or the panel.

## Polling and load

The page asks; the server never pushes to it (web push aside). An open page runs one step every
5 s (`core/refresh.js`): the data of the tab on screen and both chat rooms (the chats ring on
every tab), plus the bot status every 10 s. A page in the background asks only for the chats and
catches up the moment it is shown again. The chats send `since=<version>` and get a short
"same" answer while nothing is new; they also tell the server who is online.

On the Live tab the site board (`/api/overview`) comes every 5 s. The ranking, history and
killfeed beside it are asked for only when they may have changed: at once when the board shows
another finished site or the view changed (server, "View as", login), otherwise once a minute,
the killfeed every 30 s like the kill marks on the map (`tabs/live/live.js`). An open Live tab
sends about 47 requests a minute, a hidden page 24.

The server answers from memory where it can: the accounts (one account per check, not a copy of
all), Ranking and History shared by everyone for 5 s and read once when many pages ask at the
same moment, Statistics for 60 s, the online list's pictures for 10 s. The panel is one process on one core; the load test and the numbers that keep it so are
in [ADR 0008](adr/0008-one-panel-process.md).

## Decisions

Recorded in [docs/adr](adr/): one short file per decision, not rewritten once accepted. A
changed decision gets a new record; the old one may get a dated note that points to it.
