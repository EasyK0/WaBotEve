# 9. EVE login and characters in the panel

Status: accepted (2026-12-22)

## Decision

The panel logs in to EVE (SSO) and reads ESI itself, in `panel_esi.py`, as a background task of
the one panel process (ADR 0008). Rules on who may see what are only in `panel_players.py`.

- **Uses, not scopes.** `FEATURES` lists what a character can be used for, with the scopes each
  use needs. The page and the login are built from it, so a new use is one more entry.
- **Encrypted logins.** Refresh tokens and the Client Secret are stored with AES-GCM
  (`cryptography`, already a dependency). The key is a file of its own that the backup leaves out.
- **The way back from EVE.** The session cookie is `SameSite=Strict`, so it is not sent when EVE
  redirects back. `/esi/callback` only passes the code on after the `#`; the page then sends it in
  a normal request with the cookie. The `state` works once, for one account, for 15 minutes.
- **No answer is not "offline".** Only EVE saying so makes a character offline. Errors, time-outs
  and rate limits change nothing; a refused login is "needs a new login".
- **The filtered answer has the version number.** The page asks with `since=<version>`; the version
  is made from what this viewer is sent, so it does not change for things they are not sent.
- **Memory first.** Characters live in memory and are written after each round. Only the last
  position is stored; daily numbers are kept for 30 days.

## Why

- The bot process has no web login, and the rights belong to the panel's accounts.
- Polling every 5 seconds is how the rest of the page works. A push channel would be a second way.
- One place for the rules can be tested on its own, and no route can forget a check.

## Other options

- **A library for SSO**: two requests and one signature check do not need one.
- **A relaxed cookie (`Lax`)**: it would weaken every other page for one redirect.
