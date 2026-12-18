# Architecture

Wabot is two processes on one Linux server (or one Windows PC), sharing a data folder.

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
- **Panel** (`src/wabot/panel.py`, `python -m wabot.panel serve`): the web page and its JSON API. It reads the
  bot's database read-only and keeps its own state in `data/panel/panel.sqlite3`
  ([ADR 0002](adr/0002-separate-database-for-the-panel.md), `panel_store.py`, migrations in
  `src/wabot/panel_migrations/`): accounts, logins, both chats, and one row per small panel-only document
  (settings, login blocks, GIF favourites, map notes, push subscriptions, watchlists, Ops day counters).
  Each older JSON file is moved in once and kept next to it as `*.migrated`. `wabot-cli panel-user`
  writes the same database from another process.
- **Panel ↔ bot**: small JSON files in `data/panel/` (`panel_link.py` lists them): the panel writes a request
  (for example a site-board button pressed on the page), the bot answers in another file. Each file has one
  writer.

## The web page

No framework and no build step: the browser loads the files as they are in the repository
([ADR 0001](adr/0001-no-build-step-for-the-page.md)). The scripts are ES modules that import each other
([ADR 0004](adr/0004-es-modules-and-import-map.md)) and start from `main.js`
([ADR 0005](adr/0005-start-up-from-main-and-classes-for-state.md)).

```
src/wabot/panel_static/
  index.html            the page's HTML; links the styles and loads main.js
  main.js               the module the page loads; starts the others in order, then asks who is
                        logged in and draws the page
  core/                 shared by every tab
    base.css, dashboard.css, small-phones.css
    i18n.js             page languages (EN/ZH/RU) and dates
    dom.js              $(), el(), api(), notice()
    login.js, roles.js, refresh.js, status.js, tab-errors.js, page.js
  tabs/<tab>/           one folder per tab, its scripts and styles together
    home/ live/ map/ chat/ kills/ ranking/ list762/ intel/ market/ watchlist/
    bot/ settings/ account/ skillplans/
  i18n/                 words for 中文 and Русский
  sw.js                 service worker (push notifications)
  ops/                  the Ops dashboard, a separate build (OpsBoard)
```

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

## Decisions

Recorded in [docs/adr](adr/): one short file per decision, never edited once accepted; a changed decision
gets a new record that replaces the old one.
