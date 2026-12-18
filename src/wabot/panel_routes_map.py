"""Notes pinned on the Pochven map."""

from __future__ import annotations

import sqlite3

from aiohttp import web

from wabot import panel_map
from wabot.panel_core import (
    CLEARS_PER_MINUTE,
    LOG,
    PANEL_ACCESS,
    PANEL_PREVIEW,
    PANEL_USER,
    error,
    json_body,
    load_users,
    plain_number,
    shown_name,
)

# Map notes one account may add (audit 5, 5A-2).
NOTES_PER_MINUTE = 10


class MapRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    # Pochven map ----------------------------------------------------------------

    def map_notes(self) -> dict:
        """{"version", "next_id", "notes"}; read once from the database (`map-notes.json`
        before 1.30.0), then kept here."""
        if self._map is None:
            try:
                data = self.store.document("map-notes", self.map_path) if self.map_path else None
            except sqlite3.Error as exc:
                LOG.warning("map notes not read: %s", exc)
                data = None
            data = data if isinstance(data, dict) else {}
            notes = panel_map.valid_notes(data)
            version, next_id = data.get("version"), data.get("next_id")
            last = max([0, *(n["id"] for n in notes)])
            self._map = {
                "version": version if type(version) is int else 0,
                "next_id": next_id if type(next_id) is int and next_id > last else last + 1,
                "notes": panel_map.trim_notes(notes, panel_map.NOTE_KEEP),
            }
        state = self._map
        kept = panel_map.drop_expired(state["notes"], self.clock())
        if len(kept) != len(state["notes"]):
            state["notes"] = kept
            self._save_map()
        return state

    def _save_map(self) -> None:
        state = self._map
        state["version"] += 1
        state["notes"] = panel_map.trim_notes(state["notes"], panel_map.NOTE_KEEP)
        if self.map_path is not None:
            try:
                self.store.save_document("map-notes", state)
            except sqlite3.Error as exc:
                LOG.warning("map notes not saved: %s", exc)

    def _map_view(self, request: web.Request) -> dict:
        name = request[PANEL_USER]
        if "mapnotes" not in request[PANEL_ACCESS][1]:
            return {"version": 0, "can_write": False, "notes_hidden": True, "notes": []}
        state = self.map_notes()
        return {
            "version": state["version"],
            "can_write": not request.get(PANEL_PREVIEW),
            "notes": [
                {
                    "id": n["id"],
                    "system": n["system"],
                    "kind": n["kind"],
                    "text": n["text"],
                    "name": n.get("name") or n.get("user") or "?",
                    "at": n.get("at"),
                    "until": n.get("until"),
                    "mine": n.get("user") == name,
                    "can_delete": True,
                }
                for n in state["notes"]
            ],
        }

    async def map_get(self, request: web.Request) -> web.Response:
        since = request.query.get("since", "")
        version = self.map_notes()["version"] if "mapnotes" in request[PANEL_ACCESS][1] else 0
        if plain_number(since) and int(since) == version:
            return web.json_response({"version": int(since), "same": True})
        view = self._map_view(request)
        if request.query.get("layout") == "1":
            view["layout"] = panel_map.layout()
        return web.json_response(view)

    async def map_note_post(self, request: web.Request) -> web.Response:
        if "mapnotes" not in request[PANEL_ACCESS][1]:
            return error("Your role cannot see the map notes.", 403)
        refused = self._chat_guard(request)  # preview, and muted people (package 4)
        if refused:
            return refused
        body = await json_body(request)
        system = panel_map.system_name(body.get("system"))
        if system is None:
            return error("Pick a Pochven system.", 400)
        kind = body.get("kind", "info")
        if kind not in panel_map.NOTE_KINDS:
            return error("Unknown note type.", 400)
        hours = body.get("hours", panel_map.NOTE_DEFAULT_HOURS)
        if type(hours) is not int or hours not in panel_map.NOTE_HOURS:
            return error("Pick how long the note stays.", 400)
        text = panel_map.clean_note(body.get("text"))
        if not text:
            return error("Write something first.", 400)
        if len(text) > panel_map.NOTE_MAX_TEXT:
            return error(f"A note has at most {panel_map.NOTE_MAX_TEXT} characters.", 400)
        state = self.map_notes()
        if sum(n["system"] == system for n in state["notes"]) >= panel_map.NOTES_PER_SYSTEM:
            return error(f"{system} already has {panel_map.NOTES_PER_SYSTEM} notes.", 400)
        name, now = request[PANEL_USER], int(self.clock())
        # One account cannot fill the map: a cap per person, and a full map refuses new
        # notes instead of cutting other people's (audit 5, 5A-2).
        if len(state["notes"]) >= panel_map.NOTE_KEEP:
            return error(f"Pochven already has {panel_map.NOTE_KEEP} notes.", 400)
        admin = request[PANEL_ACCESS][0] is None
        if not admin and (
            sum(n.get("user") == name for n in state["notes"]) >= panel_map.NOTES_PER_USER
        ):
            return error(
                f"{shown_name(load_users(self.store), name)} already has "
                f"{panel_map.NOTES_PER_USER} notes.",
                400,
            )
        if not self._spend("note", name, NOTES_PER_MINUTE, 60):
            return error("Slow down a little and try again.", 429)
        state["notes"].append(
            {
                "id": state["next_id"],
                "system": system,
                "kind": kind,
                "text": text,
                "user": name,
                "name": self.board_name(name),
                "at": now,
                "until": now + hours * 3600 if hours else None,
            }
        )
        state["next_id"] += 1
        self._save_map()
        self.audit(request, f"added a map note in {system}")
        return web.json_response(self._map_view(request))

    async def map_note_delete(self, request: web.Request) -> web.Response:
        if "mapnotes" not in request[PANEL_ACCESS][1]:
            return error("Your role cannot see the map notes.", 403)
        if request.get(PANEL_PREVIEW):
            return error("Preview: this role cannot do this.", 403)
        try:
            note_id = int(request.match_info["note_id"])
        except ValueError:
            note_id = None
        state = self.map_notes()
        note = next((n for n in state["notes"] if n["id"] == note_id), None)
        if note is None:
            return error("Unknown note.", 404)
        # Everyone with the map notes removes any note, e.g. once the hostiles left (2026-12-01),
        # but not when muted, and no faster than clearing pings (audit 3, M6).
        if note.get("user") != request[PANEL_USER] and request[PANEL_ACCESS][0] is not None:
            refused = self._chat_guard(request)
            if refused:
                return refused
            if not self._spend("clear", request[PANEL_USER], CLEARS_PER_MINUTE, 60):
                return error("Slow down a little: at most 10 clears a minute.", 429)
        state["notes"] = [n for n in state["notes"] if n["id"] != note_id]
        self._save_map()
        if note.get("user") != request[PANEL_USER]:
            self.audit(
                request, f"removed a map note by {note.get('user', '?')} in {note['system']}"
            )
        return web.json_response(self._map_view(request))
