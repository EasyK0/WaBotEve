# Site board and admin alerts

## Site board

The site board is part of Respawn timers. It runs only on servers with Respawn timers on and a board channel set. With an empty board channel, timers work as before.

While the board works on a server, `/timer` is removed from that server so everyone uses the buttons; `/stats` and `/rank` stay. To keep `/timer` next to the board, tick **Keep the /timer command** on the Site board page. The launcher registers the changed command list on the next start.

If the board stops working (its channel is deleted, or the bot loses *View Channel*, *Send Messages*, *Read Message History* or *Manage Messages* there), `/timer` comes back on that server by itself and the admin gets an alert. When the board works again, `/timer` is removed again. A Discord outage does not count as a broken board.

### Discord setup

1. Create a channel for the board.
2. Create the roles `@Kino`, `@Niarja` and `@Archee`. Make them mentionable, or give the bot *Mention Everyone*.
3. On the board channel only, give the bot *Manage Messages* and *Read Message History*, and take *Send Messages* away from `@everyone`.

### Launcher setup

On **Timers → Site board** enter the board channel ID and the three role IDs, then click **Save site board**. Leave the reminder channel empty (or enter the board channel again) to keep everything in one channel: confirmations and respawn reminders then appear on the board channel, and the bot removes them after an hour. Enter another channel ID to send them there instead. The board channel can't be the market or PvP channel. Start the bot: it posts the board by itself. An admin can renew it any time with `/site-board`.

### How it works

- **Report:** a click on Kino, Niarja or Archee pings that system's role and shows who found the site. Another click on the same system within 5 minutes does not ping again; the clicker is told privately who already reported it. Kino, Niarja and Archee share one site, so while a report is open or being run, a new report in any of the three (the same system included) is refused until Gone, Done or the claim ends.
- **Claim:** *I'm running it* under the ping. Only the first click gets the site; others are told privately that it's taken. The pilot running it can press *Release* to put it back. A claim ends by itself 1 hour after *I'm running it*: the ping goes and the systems can be reported again; the pilot can still press *Done* on it.
- **Done:** the pilot running the site presses *Done* and types the payout time in EVE time (for example `20:20`), as in `/timer`.
  - The 23 minutes count from the payout time, not from the click, so a late click doesn't move the timer.
  - The system comes from the board; only the time is typed.
  - The site counts toward `/stats` and `/rank` like `/timer`.
  - A malformed time is rejected with the same message as `/timer`.
  - Done more than 23 minutes after the payout records the site for the statistics, without a respawn reminder.
  - A second entry for the same system and payout time is rejected, whether it comes from Done or `/timer`.
  - The respawn reminder goes to the reminder channel (the board channel unless you set another one).
  - The statistics point goes to the pilot who pressed Done.
- **X done (second row on the board):** for a site that was finished without being reported first. The pilot presses *Kino done*, *Niarja done* or *Archee done* and types the payout time. Nobody is pinged; everything else works like Done. Every open or claimed ping in Kino, Niarja and Archee is closed, since the three share one site.
- **Fix payout time:** every recorded site is confirmed in the reminder channel with this button. The pilot who recorded the site, or someone with *Manage Messages*, can correct a mistyped payout time within 3 hours, as long as the respawn reminder was not sent yet. The reminder moves with the corrected time.
- **Gone:** if another group finished the site, anyone presses *Gone* under the ping. The ping is removed at once, nothing is recorded and no timer starts. A claimed site can be closed this way only by the pilot running it or by someone with *Manage Messages* on the board channel. The 5-minute no-repeat rule for pings also applies after Gone. If the site respawns in another system, press that system on the board.
- **Clean channel:** the bot deletes every other message on the board channel, also messages sent while it was off. A reported site stays until someone clicks: Claim, Gone or Done (an unclaimed one never expires on its own; a claim ends after 1 hour); any ping disappears after Done. If someone deletes the board message by hand, the bot posts it again; a deleted ping closes its site.

### Site bugged

A site that broke in the game can be taken off the board with **⚠️ Site bugged**, on Discord (a row under the site ping) and on the web page's Live tab. The first click only asks; **Yes, it is bugged** closes the site with nothing recorded, removes the ping and posts a notice without a ping in the board channel. The same rules as Gone apply: an open site anyone may close, a site being run only its pilot or a moderator. Only people with the **Live** role (or another role that lets them mark a site bugged) and admins can use it: on Live the button shows only for them, and on Discord the pilot must have linked a web panel account with such a role. Discord moderators always can; without the web panel only they can. Live then shows **Bugged** as the site status (system, who marked it and when) instead of "Up somewhere", for up to 3 hours or until the next site is reported or finished.

## Admin alerts

Alerts arrive as direct messages from the bot. On **Bot token & alerts** enter the admin's Discord user ID (Discord: Settings → Advanced → Developer Mode, then right-click your name → Copy User ID) and click **Save admin ID**. Empty = alerts off. The admin must share a server with the bot and allow direct messages from server members; **Send test DM** checks this without starting the bot. An alerts channel saved by an earlier beta is ignored.

On the web panel (**Settings → Admin alerts**) two channels can be set as well, or in `config.json` under `alerts`:

- `log_channel_id`: every admin alert is also posted in this channel.
- `list_channel_id`: the daily 7.62 list alerts (new characters and packs) are posted in this channel instead of the log channel.
- `list_pochven` (`true`/`false`, default off): a short post in that channel when a pilot from the 7.62 list is on a Pochven killmail, at most once per pack and system per 30 minutes. Only in the channel, never as a direct message.

```json
"alerts": {"admin_user_id": "123…", "log_channel_id": "456…", "list_channel_id": "789…"}
```

Both are optional; the direct message to the admin stays. Channel posts never ping anyone, and the same alert still goes out at most once per 30 minutes. The bot needs to see and write in both channels. Restart the bot after saving.

The bot writes when:

- it starts again after a crash, a killed process or a power loss;
- a background task stops (the bot then shuts down so it can be restarted);
- a respawn reminder was skipped, could not be sent, or may not have arrived;
- market reports or the killfeed (zKillboard/ESI) have failed for 15 minutes, and again when they work;
- a database backup failed;
- the bot isn't on a configured server, or a feature has no channel, or the site board channel is shared;
- the site board cannot work (and again when it works), a system role is missing or cannot be pinged, or the bot cannot write in the reminder channel.

The same alert is sent at most once per 30 minutes.

## Testing a beta

Use a separate test bot, or stop the main bot first: two bots with the same token send every ping twice. A new version can upgrade the database. Before upgrading, the bot keeps a copy that the older version can open, next to the database, for example `bot.sqlite3.before-upgrade-v7`, where the number is the older database version. You can also export a data package from the old launcher first.
