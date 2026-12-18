# 2. A separate SQLite database for the panel

Status: accepted (2026-12-18)

## Decision

State that belongs to the panel alone (accounts, sessions, chats, map notes, push subscriptions, small
settings) moves from JSON files in `data/panel/` to `data/panel/panel.sqlite3`, with its own numbered
migrations like the bot's. The files the panel and the bot use to talk to each other stay files.

## Why

- A JSON file is read whole and written whole: every chat message rewrote the full chat file, and several
  requests could read and write the same file at once.
- SQLite writes one row, keeps changes atomic and is already used by the bot (Python's `sqlite3`, nothing
  new to install).

## Other options

- **Tables in the bot's database**: one file to back up, but two processes would write to it and the
  bot's migrations would have to know about the panel.
- **Keep JSON**: no work, but the problems above stay.

## Consequences

- WAL mode, a busy timeout of a few seconds and `BEGIN IMMEDIATE` for writes.
- The nightly backup copies the database with SQLite's backup, not as a file.
- Each file is moved by the panel at start-up the first time and kept next to it as `*.migrated`.
