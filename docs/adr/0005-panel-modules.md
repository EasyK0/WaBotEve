# 5. One module per feature for the panel's server code

Status: accepted (2026-12-18)

## Decision

`src/wabot/panel.py` (6,000 lines, one `Panel` class with every handler) is split by feature, in the flat
`panel_*.py` style the package already uses:

- `panel.py`: the `Panel` dataclass with its state and the methods every feature uses (sessions and
  cookies, `access()` and roles, the audit log, rate budgets, panel settings, queries of the bot's
  database), the `guard` middleware and the security headers, `create_app()` with the whole route table,
  `panel_from_env()` and the command line (`python -m wabot.panel serve|user|users`).
- `panel_routes_<feature>.py`: the handlers of one feature and the helpers only they use, as a class that
  `Panel` mixes in (`ChatRoutes`, `MapRoutes`, ...): `auth`, `users`, `bot`, `stats`, `site`, `chat`,
  `media`, `push`, `map`, `market`, `roster`, `page`.
- `panel_core.py`: constants and functions used by more than one of these modules (`error()`,
  `json_body()`, accounts and password hashing, the request keys).

The route table stays in one place, `create_app()`, in the order it had, so every address the panel
answers and its handler can be read in one list, next to the rules in `guard` (admin paths, tab paths).

The app keeps the panel as `app[PANEL]`, an `aiohttp.web.AppKey` (no string keys). The middleware, the
headers and the background work (item catalogue, Discord chat) read it from there; the background work
lives in its feature's module.

## Why

- One 6,000-line file was hard to read and review, and every change touched the same file.
- Mixins keep `self.chat()`, `self.audit()` and the like working unchanged, so the code moves without a
  rewrite and the behaviour stays the same. The other ways need every handler rewritten.
- aiohttp warns about string keys on an application; a typed key also tells a type checker what it holds.

## Other options

- **A `wabot/panel/` package**: `wabot.panel` becomes a folder with `__main__.py`, but the helper modules
  (`panel_chat.py`, `panel_store.py`, ...) would sit outside it or move too, and `panel/chat.py` next to
  `panel_chat.py` reads as the same thing twice.
- **Handlers as functions that take `request.app[PANEL]`**: no mixins, but every `self.` in 5,000 lines
  changes, and so do the tests that patch `Panel` methods.
- **One `web.RouteTableDef` per module**: each module lists its own addresses, but the full table, and the
  order the router tries it in, is then spread over twelve files.

## Consequences

- A handler or helper is added to its feature's module; `Panel` gets new state only in `panel.py`.
- A method name must be unique across the mixins (Python would quietly take the first).
- A feature module imports from `panel_core` (and `panel_routes_bot` takes `page_build()` from
  `panel_routes_page`), never from `panel.py`, so there is no import cycle.
- Tests import each name from the module it lives in and patch it where the code reads it (for example
  `panel_routes_auth.check_password`, `panel_core.SCRYPT`).
- All panel modules log as `wabot.panel`, as before.
