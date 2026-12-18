"""Launcher page for the site board of the selected server."""

from __future__ import annotations

import asyncio
import copy
import threading
import tkinter as tk
from tkinter import ttk

from wabot import desktop_theme as theme
from wabot.channel_test import send_test_dm
from wabot.servers import SiteBoardSettings

FIELDS = (
    ("channel_id", "Site board channel (ID)"),
    ("timer_channel_id", "Reminder channel (ID, empty = the board channel)"),
    ("kino_role_id", "@Kino role (ID)"),
    ("niarja_role_id", "@Niarja role (ID)"),
    ("archee_role_id", "@Archee role (ID)"),
    ("chat_channel_id", "Web panel Live chat channel (ID, empty = off)"),
    ("map_chat_channel_id", "Web panel Map chat channel (ID, empty = off)"),
)
SETUP_TEXT = (
    "On Discord:\n"
    "• create a new channel for the board and the roles @Kino, @Niarja and @Archee;\n"
    "• on the board channel give the bot Manage Messages and Read Message History (only "
    "there), and take Send Messages away from @everyone;\n"
    "• make the three roles mentionable, or give the bot Mention Everyone.\n\n"
    "Leave the reminder channel empty to keep everything in one channel: confirmations and "
    "respawn reminders then appear on the board channel and are removed after an hour.\n\n"
    "After starting the bot, an admin can use /site-board to post or renew the board. "
    "While the board works, /timer is removed from this server so everyone uses the buttons "
    "(/stats and /rank stay). An empty board channel turns the board off and brings /timer back."
)


class SiteBoardPanel(ttk.Frame):
    def __init__(self, parent, launcher):
        super().__init__(parent)
        self.launcher = launcher
        self.vars = {name: tk.StringVar() for name, _ in FIELDS}
        form = theme.card(
            self,
            "Site board",
            "One message with Kino, Niarja and Archee buttons. Pilots call out sites, take "
            "them with “I'm running it” and finish with “Done” and the payout time.",
        )
        form.pack(fill="x")
        grid = ttk.Frame(form, style="Card.TFrame", borderwidth=0)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        for row, (name, label) in enumerate(FIELDS):
            ttk.Label(grid, text=label, style="Card.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 18), pady=5
            )
            ttk.Entry(grid, textvariable=self.vars[name]).grid(
                row=row, column=1, sticky="ew", pady=5
            )
        self.keep_timer = tk.BooleanVar()
        ttk.Checkbutton(
            form,
            text="Keep the /timer command next to the board (off = buttons only)",
            variable=self.keep_timer,
        ).pack(anchor="w", pady=(10, 0))
        self.save_button = ttk.Button(
            form, text="Save site board", style="Accent.TButton", command=self.save
        )
        self.save_button.pack(anchor="w", pady=(10, 0))
        help_card = theme.card(self, "Setup", SETUP_TEXT)
        help_card.pack(fill="x", pady=(14, 0))

    def reload(self):
        server = self.launcher.current_server() or {}
        board = SiteBoardSettings.from_json(server.get("site_board", {}))
        for name, _ in FIELDS:
            self.vars[name].set(getattr(board, name) or "")
        self.keep_timer.set(board.keep_timer_command)

    def values(self) -> SiteBoardSettings:
        return SiteBoardSettings(
            **{name: self.vars[name].get().strip() or None for name, _ in FIELDS},
            keep_timer_command=self.keep_timer.get(),
        )

    def save(self):
        try:
            board = self.values()
            config = copy.deepcopy(self.launcher.config)
            for server in config.get("servers", []):
                if server["id"] == self.launcher.current_guild:
                    server["site_board"] = board.to_json()
            self.launcher._save_config(config)
        except Exception as exc:
            self.launcher._error(exc)
            return
        self.reload()
        self.launcher._log(
            "Site board saved. "
            + (
                "It starts with the bot when Respawn timers are on."
                if board.configured
                else "The board is off."
            )
        )


class AlertsPanel(ttk.Frame):
    """Admin who gets the bot's alerts as direct messages (one for the whole bot)."""

    def __init__(self, parent, launcher):
        super().__init__(parent)
        self.launcher = launcher
        self.admin = tk.StringVar()
        card = theme.card(
            self,
            "Admin alerts (direct message)",
            "The bot sends problems to this Discord user in a private message: a start after a "
            "crash, a stopped background task, a skipped or uncertain respawn reminder, market or "
            "killfeed outages and recovery, failed backups, and setup problems. The same alert is "
            "sent at most once per 30 minutes. The admin must share a server with the bot and "
            "allow direct messages from server members. Empty = alerts off.",
        )
        card.pack(fill="x")
        row = ttk.Frame(card, style="Card.TFrame", borderwidth=0)
        row.pack(fill="x")
        ttk.Label(row, text="Admin user ID", style="Card.TLabel").pack(side="left")
        ttk.Entry(row, textvariable=self.admin).pack(
            side="left", fill="x", expand=True, padx=(18, 10)
        )
        self.save_button = ttk.Button(
            row, text="Save admin ID", style="Accent.TButton", command=self.save
        )
        self.save_button.pack(side="left")
        self.test_button = ttk.Button(row, text="Send test DM", command=self.test)
        self.test_button.pack(side="left", padx=(8, 0))
        ttk.Label(
            card,
            text="In Discord: Settings → Advanced → Developer Mode, then right-click your "
            "name → Copy User ID.",
            style="CardMuted.TLabel",
            wraplength=760,
        ).pack(anchor="w", pady=(8, 0))

    def reload(self):
        self.admin.set(self.launcher.config.get("alerts", {}).get("admin_user_id") or "")

    def save(self):
        try:
            config = copy.deepcopy(self.launcher.config)
            # The alert channels set on the web panel stay as they are.
            config["alerts"] = {
                **(config.get("alerts") or {}),
                "admin_user_id": self.admin.get().strip() or None,
            }
            self.launcher._save_config(config)
        except Exception as exc:
            self.launcher._error(exc)
            return
        self.reload()
        self.launcher._log(
            "Admin for alerts saved." if self.admin.get() else "Admin alerts turned off."
        )

    def test(self):
        """Send one test DM with the saved admin ID, without starting the bot."""
        admin = self.launcher.config.get("alerts", {}).get("admin_user_id")
        if not admin:
            self.launcher._error(ValueError("Save the admin user ID first."))
            return
        try:
            token = self.launcher.profile.token()
        except Exception as exc:
            self.launcher._error(exc)
            return
        if not token:
            self.launcher._error(ValueError("Save the bot token first."))
            return
        self.launcher._log("Sending a test DM to the admin…")

        def work():
            try:
                result = asyncio.run(send_test_dm(token, admin))
            except Exception:
                result = "Test DM failed."
            self.launcher.events.put(("log", result))

        threading.Thread(target=work, daemon=True).start()
