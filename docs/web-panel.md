# Linux server and web panel

The bot can run 24/7 on a small Linux server (tested on Debian 13 with Python 3.13) with a web panel next to it. The panel runs in one of two modes:

- **Tailscale only** (default): reachable only through [Tailscale](https://tailscale.com), a private network between your own devices.
- **Public**: `https://<server name>` in any browser, with an automatic HTTPS certificate (Caddy). Install with `bash install.sh --public [DOMAIN]`; `--tailscale-only` closes it again. The choice is remembered for updates.

Every person logs in with their own account.

## Pages

What an account sees depends on its roles ([Roles](#roles)). Home, EVE apps, Account, My characters, Killboard, 7.62 list and the map without its notes are open to every account.

- **Home** opens after login: one tile per page the account may see, with a line on what it is for (admins also get Bot and Settings in an Admin row). The Live tile shows where the site is, Live and Map their unread chat. The header has only the red triangle (it leads back Home), the bot status and your name; Account is in the sidebar and opens from your name too. **Log out** and the page size buttons are at the bottom of Account.
- **Live** (role Live or Site runner): the one site that Kino, Niarja and Archee share: where it is reported or being run, or the respawn countdown from the last finished site in any of the three; per system the last finish and done today; top pilots of the week; recent finishes and kills.
- **Loot on Live**: everyone who sees Live pastes the cargo hold from before and after the site; the page shows what was gained and its Jita value (Fuzzwork's summary for Jita 4-4, The Forge for what Jita does not sell). Used ammo is listed and never taken off, blueprints are left out, lines that cannot be read are named, a price that is not the Jita sell price is marked. Save run keeps the loot, not the pasted cargo, in the table `loot_runs` of `panel.sqlite3` under the account: the last 500 runs. Only the account itself reads its runs, they go when the account is removed, and Ranking, History and Statistics do not use them.
- **Ranking** (role Statistics): finished sites per pilot and system, today / this week / this month / all time (EVE time).
- **History** and **Market** (role Statistics): the finished sites, and the last report the bot sent to Discord, written to `/var/lib/wabot/panel/market.json`.
- **Statistics** (role Statistics): average and median run time (I'm running it → payout), wait for a runner, respawn pickup (respawn → next report), sites reported and done per day, ISK and LP per site / day / pilot from the fixed payout per site (1,608,750,000 ISK and 128,704 LP, shown under Settings), busiest hours and a daily trend.
- **My watchlist** (on Market): each account searches EVE items and follows up to 30. The opened item shows its chart, the order book, the best prices in Jita, Amarr and Dodixie, a sell calculator with the account's own sales tax and broker fee, and the sell-timing verdict over the chart's period (7 to 365 days). The panel reads ESI itself: Jita 4-4 and Perimeter for the current prices, the whole region for the daily history, and for PLEX its own market for all of EVE. ESI has one price per day, so the panel records the best prices of all followed items every 30 minutes for the 1D and 1W charts and keeps them for 90 days. Lists, taxes, alerts and prices live in the panel database, `/var/lib/wabot/panel/panel.sqlite3`.
- **Price alerts** (on Market): up to 20 lines per account on the charts of followed items, for the best sell or best buy price rising or falling to a price. The panel checks them every 5 minutes, also with the page closed, and sends a Web Push notification to the account's browsers that have notifications on. An alert rings once and is then off until it is switched on again. Do Not Disturb keeps the notification back (the page still shows that it rang); an account without the right to Market is not checked.

**View as** in the header shows an admin the page as somebody with one role, or without any, sees it (the server then also applies only those rights), with an Exit preview bar.

People create their own account on the login page. By default it waits until an admin or a moderator approves it under Account (other modes: invite code, open, off).

### Site buttons and Discord

After linking Discord, the Live tab shows the site board's buttons: Kino / Niarja / Archee when the site is found, I'm running it, Gone, and Done with the payout time or Release for the pilot running it. To link, press Get a code under Account → Discord and type `/link CODE` on the Discord server with the site board.

The bot does exactly what the Discord buttons do, as the linked Discord user, and checks that this user is still on the server. Codes work once for 10 minutes and are stored as hashes; only the bot writes the links (`/var/lib/wabot/panel/discord-links.json`). Unlink at any time on the same card. A new `/link` command needs `wabot-cli sync`, which the update script runs.

### Invite codes

Admins make them under Account → Invite codes. Generate code makes a code like `ABCD-2345` with the roles you pick (or none), for 1, 5, 10, 25, 100 or unlimited accounts and 1, 7, 30 or 90 days (and a note for whom). The person types it when creating an account, or opens the link `https://…/#invite=ABCD-2345`, and gets in at once with those roles, also when sign-up needs approval.

The list shows each waiting code in full with Copy code and Copy link, and how many accounts it has made. A code stops when it is used up, expires or is deleted, or when the admin who made it is removed or is no admin any more. Every admin sees every code: delete the others and change the shared code when you remove an admin you do not trust.

One-time codes also work when sign-up is set to "Only with a one-time code" (closed); the login page then shows "I have an invite code". With sign-up set to "Only with an invite code", nobody gets in without one. An optional shared code works many times and has its own roles (Sign-up → Roles for the shared code), so one code in a Discord post can let many people in; it also skips approval.

## Killboard

Our own killboard keeps the last 150 Pochven killmails: victim ship, pilot, corporation and alliance, final blow, system, value and attackers. Click a kill for the attackers with ships, weapons and damage, and destroyed / dropped value. The killmail opens on the right of the list and stays in view while the list scrolls; on screens narrower than 1100 px it slides in over the list (full width on a phone). ×, Esc, a click outside or a second click on the kill closes it.

When the bot starts with fewer than 75 killmails, it fills the board once from zKillboard's latest Pochven killmails (details from ESI). Kills saved by older versions (without victim and attackers) are hidden and fetched again. Names come from the EVE item catalogue and ESI and are kept in `/var/lib/wabot/panel/names.json`; pictures load from `images.evetech.net`.

The **7.62** tab keeps the kills and losses of the alliances chosen for the Discord alliance feed. It also shows the pilots of the 7.62 list with portraits; their kills and losses in Pochven count there, and their names are highlighted.

## 7.62 list

The list holds player characters that one Discord forum keeps, several per player ("multibox packs"). The site reads the forum and never edits it.

### Reading the forum

The bot reads the forum every 15 minutes (Settings → forum channel ID, Read the forum now; extra names can be typed below). When the forum lists packs (lines like `- **Barghest** (10), also **Raven**: Name One, Name Two`), the bot takes the characters from those lines only; otherwise it takes one name per line and leaves out lines that are not EVE characters.

The forum needs Message Content Intent for the bot (Discord Developer Portal → Bot); without it the panel says so. `wabot-cli forum-check CHANNEL_ID` reads the forum once, prints what it found and points the panel at it.

### The table and the posts

Every character is in one table with owner, pack, corporation (zKillboard link), ship, peak hours (*TZ*) and status (active, inactive, banned). Search matches pilot, owner, pack, corporation and ship; filter by status or owner; click a column to sort.

A side list shows the forum posts (owners, largest first, 🚫 banned and 💤 inactive marked). Clicking one shows the post split like on Discord: pack headings, ship groups and every pilot as a chip that opens zKillboard. Searching the side list for a pilot opens the owner's post with that pilot highlighted, and clicking an owner in the table opens the post too.

Next to **List** there are two more tabs. **Changes** shows what the daily check found in the last 7 days. **New characters**, with the number waiting, is for admins and people with the **7.62 editor** role (or another role that opens *Edit 7.62 list*): they can Add, Ignore and Check now, and nothing else an admin can. Every decision is in the activity log.

### Peak hours

The peak is the shortest run of hours, 2 to 12 and over midnight too, that holds 70% of a pilot's recent killmails (EVE time; a killmail 60 days old counts half), shown with that share, e.g. `20–23 · 72%`, or *all day* when 70% needs more than 12 hours.

It comes from the killmails the daily check reads anyway (no extra requests): the pilot's own once it is on 10 killmails, else its pack's (a killmail counts once for the pack however many of its pilots are on it; also 10 needed), else the forum's peak, shown without a share. The cell's tooltip says which. The owner's post, its pack list and the owner's *peak EVE* use the pack's peak the same way.

To have peaks from the start, the bot also reads each pack corporation's older zKillboard pages back to 90 days (hours only, at most 3,000 killmails a run, a round every 3 hours until done); until then a line next to the forum and check times shows how many corporations are done.

### Daily check

Once a day after 12:00 UTC (after downtime) the bot checks the listed characters in EVE and writes `roster-watch.json` to the panel folder. Data comes from ESI and zKillboard (one request per second, at most 200 new killmails per corporation per day). The first run only sets the starting point. The bot sends a short summary of the day's changes as a DM to the alert admin (Settings → admin ID). **Check now** asks the bot for a run within 5 minutes.

The table then shows **Last seen**: the days since the last killmail, linking to it, with the ship. Under the corporation it says "now: …", marked *moved*, when the pilot left it. A pack with a killmail in the last 30 days is active; after 30 days without one it turns inactive (banned stays banned).

**New characters** sorts the characters that are on the killmails of the packs' corporations but not on the list. The bot counts the killmails on which such a character attacks together with at least two listed pilots of one pack, flying the same ship as most of them (shown as *in the pack's ship / with the pack / all killmails*):

- With 5 or more such killmails, making up most of what the character was seen on, and in the pack's corporation, the character is **added automatically** to that pack (listed with a **Remove** button; the checkbox *Add the sure ones automatically* turns this off).
- With 2 or more it is a **likely alt**: the pack is picked, **Add** or **Ignore** one by one, or *Add all to the suggested packs* / *Ignore all*.
- Everyone else is under **Others in the same corporations**, folded away, with its own *Ignore all*.

Added characters show a note on the list ("Added automatically" or "Added from the daily check"); ignored or removed ones are never proposed again.

**Add a corporation as a pack** (owner, pack name, corporation ID or zKillboard link) makes a whole corporation of one player's alts an owner's pack: every character of it is put into that pack, the waiting ones at once and the ones later checks find even with automatic adding off; **Remove** stops that. Decisions are kept in `roster-review.json`.

### Character analysis

For the characters added on the site and for the likely alts, the daily check reads each one's own last 100 killmails from zKillboard and ESI: the ship flown most, other ships with a fair share (the forum's "also") and the peak hours by the rule above.

An added character shows its own ship and peak in the table and stands in that ship's group in the owner's post. A candidate shows *Flies · TZ* next to the pack's hours (the pack's own peak, else the forum's), in red when they share no hour, and is then never added automatically; *all day* fits any pack.

To stay light on a small server and inside zKillboard's limit of one request per second, at most 40 characters are analysed per check and each again after 7 days; the status line says how many wait.

### Moving pilots between packs

Admins and people with the 7.62 editor role open an owner's post from the side list and drag a pilot onto another pack of the same owner (with a mouse, not on a phone). Dragging it back undoes the move.

The pilot takes the new pack's corporation, peak hours and status in the table and in the daily check. In the post it is drawn like the forum would have it: in the new pack, in the group of its ship (a new group when the pack has none, from the ship on its last killmail for added characters), with a dashed frame; the numbers in the group, the pack heading, the pack list and *Accounts* are counted again. Characters added from the daily check are shown the same way and take the pack's corporation, peak hours, status and the owner's note.

Moves are kept in `roster-review.json`, so a pilot later moved on the forum itself should be dragged back here.

## Live chat, map and notifications

- **Live chat**: everyone who sees Live can write. Messages stay on the server (last 500). Photos (📎 or paste, made smaller in the browser, at most 2 MB, removed after 30 days), emoji (`:fire:` or `:` for suggestions), reactions, replies with a quote, and editing or removing your own message in its first 5 minutes. `@name` highlights the message for that person. "Online" lists everyone who has the page open.
- **Map**: the 27 Pochven systems of Krai Perun, Svarog and Veles with their gates. Drag to move, scroll or pinch to zoom, full screen or a separate window. Click a system for its gates and pin a note (Hostiles, Caution, Friendly, Info) for 1, 3, 6 or 24 hours. The shared window with players, chat and notes sits in a side panel; the system window floats over the map. Undocked under ··· they all float (drag, resize, fold, hide; kept per browser); on a phone they sit under the map.
- **Players on the map**: see [EVE characters](#eve-characters).
- **Status**: a click on your name sets Online, Idle (AFK), Do Not Disturb (no sounds and notifications from the page) or Invisible. It stays until you change it.
- **Map chat and intel pings**: 📡 Ping (or right-click a system or gate, long-press on a phone) sends one of 17 Pochven pings for a system or a gate (fight, hostiles, gate camp, bubbles, tackled, need help, reinforcements needed, site taken by hostiles, ...) or one of 6 general pings (fleet forming, undock now, get on comms, reship, stand down, FC ping). The system blinks for 5 minutes and keeps a mark for 20. Every ping has quick answers fitted to it (for example Fight: On my way / Sending tackle / Can't come); one answer per person, everyone sees who answered what. On Discord, Fight and Need help ping `@everyone`; the other pings stay quiet. "Clear the pings here" removes the pings of a system or gate.
- **Sounds and push**: `@your name` plays a chime, Fight, Need help, I'm tackled and Reinforcements needed play an alarm, other red pings beep. 🔔 Sounds sets this per browser and sends a test. With notifications on, the browser also gets these as Web Push notifications (encrypted per browser) when the page is minimized or closed. Price alerts of Market use the same notifications.
- **Languages**: the page is in English, Chinese or Russian. The language comes with the invite code or the shared sign-up code, invite links open the page in it, and everyone can change it under Account → Language. System names show as the EVE client shows them in that language; chat messages and notes stay as written.
- **Avatars**: an uploaded picture (Account → Avatar, PNG / JPEG / WebP, checked and cleaned on the server), else the Discord avatar after `/link`, else one of 12 emblems.

## Roles

An account has any number of roles, and each role opens a part of the site ([ADR 0010](adr/0010-roles-add-up.md)). A new account has none.

- **Everybody, without a role:** Home, EVE apps, Account, My characters, Killboard, 7.62 list and the map without its notes.
- **Built-in roles** never change, so what they say about themselves is always true:

| Role | Opens | Given by |
|---|---|---|
| Map intel | notes, pings and the chat on the map | admin, moderator |
| Live | Live with its chat, marking a site bugged (here and on Discord) | admin, moderator |
| Statistics | Ranking, History, Statistics, Market | admin, moderator |
| Site runner | Live, and its site buttons without linking Discord; the bot posts under the pilot's name from Account | admin, moderator |
| Fleet map | the other players on the map, and being seen by them | admin, moderator |
| FC | every player on the map, and Activity | admin |
| 7.62 editor | editing the 7.62 list | admin |
| Moderator | approving, renaming and removing accounts, and giving roles | admin |

- **Own roles** (Account → Roles, admins): a name, a sentence on what the role gives and the parts of the site it opens. There can be 250 roles. A role that opens *Edit 7.62 list*, *Moderator* or *Every player on the map* is given only by an admin. Deleting a role takes it from everybody and from the invite codes.
- **Giving roles** (Account → Accounts, admins and moderators): pick a person, then **+ Add role**; the × on a role takes it away. Tick several people to give one role to all of them, or take it from them. It works at once, also on a page that is open.
- **A moderator** cannot change admins, other moderators or themselves, and cannot make or change roles.
- **An admin** has every right and needs no roles.
- The server checks the roles on every request; what they do not open answers 403.
- The first start of 2.16.0 turns the one role of each account into these roles. Nobody loses a page. The old roles stay readable in the table `roles_before` of `panel.sqlite3`.

## EVE characters

A player can connect up to 5 EVE characters under **My characters** and share where they are.

- **Set up once**: register an application at [developers.eveonline.com](https://developers.eveonline.com) with the callback address `https://<server name>/esi/callback` and the scopes `esi-location.read_location.v1`, `esi-location.read_ship_type.v1` and `esi-location.read_online.v1`. Paste its Client ID and Client Secret under Settings → EVE login.
- **Connecting**: the player ticks what the character is used for (now only the map) and logs in on EVE's own page. EVE is asked only for the scopes of the ticked uses.
- **Fleet map**: an admin or a moderator gives a player this role (Account → Accounts). Players with it who share their position see each other while they are in game. Without the role a player sees only themselves. Everybody sees all of their own characters, also the offline ones at their last position; other players see one of them, and only while it is in game. The **FC** role is for the map only: an FC sees the map as an admin does and can open **Activity**. Only an admin gives it. Both can be taken back at any time.
- **Fresh data**: whether a character is in game is asked every minute, its system and ship every 10 seconds while it is. When EVE sends nothing for two minutes, the map says so and keeps the last state.
- **Activity**: time in game, last login, last system and how often someone opened the map, with a mark on accounts worth a check and the reason for it. The mark blocks nobody. Settings → *Our corporations and alliances* adds a mark for characters from elsewhere.
- **What is kept**: the last position and ship, never a history. Daily numbers are deleted after 30 days. Disconnecting a character deletes its login, position and ship and tells EVE to end the login.
- **Stored logins** are encrypted with `/etc/wabot/esi.key`; no page, log or answer of the server shows them. The key is not in the nightly backup: after a restore on another server, save the Client Secret again and the players log in again.

## What admins do

- **Status**: version, running or stopped, since when, restarts, and a pending start/stop request.
- **Start / Restart / Stop** the bot (Stop asks first).
- **Logs**: the bot log, live, with a Follow switch.
- **Servers & site board**: server name, features (timers, market, PvP), board channel, reminder channel (empty = the board channel), Kino / Niarja / Archee role IDs and the keep /timer switch.
- **Alerts**: the admin user ID that receives alert DMs (empty = alerts off).
- **Accounts**: change your own password. Panel admins also add and remove accounts (a removed account is logged out at once) and see the activity log: logins, failed logins, start/stop/restart and saved settings, with login and address. A failed login with an unknown name says which account it is close to, never what was typed.
- **Rename** (admins and moderators) changes the name people see. The login and the password stay the same; where the login is different, the profile shows it.
- **Reset password** (admins) makes a random password and shows it once, with the login. The person is logged out everywhere, and a wait after wrong passwords ends.

Saved settings take effect after a restart; the panel offers one right after saving.

## Security

- The panel never reads or shows the Discord token. The token stays in `/etc/wabot/wabot.env`, readable only by root.
- Tailscale mode: only Tailscale addresses (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) and the server itself may connect. The firewall opens the panel port only on the `tailscale0` interface.
- Public mode: the panel listens on `127.0.0.1` only, Caddy serves it over HTTPS on ports 80/443, and the session cookie is `Secure` with HSTS.
- Passwords are stored as scrypt hashes (at least 10 characters). After five wrong passwords an address has to wait before the next try: 30 seconds, then 1, 3, 5, 10 and 15 minutes with every further wrong password. One more blocks the address for 24 hours, and the admin gets an alert; an admin can lift the block under Account → Blocked logins. After ten wrong passwords for one account, from any address, that account waits in the same steps, never longer than 15 minutes, and is never blocked. A browser that logged in to the account before skips the account's waits and the block of the address, and a network the account logged in from before skips the account's waits. An unknown login waits in the same way, so the answer does not show which logins exist. With **Remember me** (on by default) a login lasts 30 days and renews itself while the account is used; it survives browser restarts and panel updates. Without it the login ends when the browser closes, at the latest after 12 hours. Only SHA-256 hashes of the login cookies are stored (in `/var/lib/wabot/panel/panel.sqlite3`, mode 600, like the accounts); a removed or password-changed account is logged out everywhere.
- Every viewer route is read-only; admin routes answer 403 to other accounts. All pages are built with text nodes (no HTML from data), with a strict Content-Security-Policy, no framing, no referrer and no server version in the headers.
- The panel runs as the unprivileged `wabot` user. Start / stop / restart go through a request file that a small root service (`wabot-control`) turns into `systemctl` calls; it accepts only those three words. The helper never trusts the panel folder (it belongs to the `wabot` user): it reads the request in place only if it is a plain file, never following a link and never more than 64 bytes, then deletes it. A request not taken within a minute is shown to admins as stale and no longer blocks new ones. After updating the code, run the new `install.sh` once so the server gets the new helper.
- Run the bot with a given token in one place only. Stop the Windows launcher's bot before the server bot starts.

## Install

1. On the server: `curl -fsSL https://tailscale.com/install.sh | sh && tailscale up --hostname=wabot-vps`, then log in with the link it prints.
2. Install Tailscale on your PC and phone and log in with the same account.
3. In the Windows launcher, export a package (`.wabot.zip`: settings and database). Have the bot token ready: it is not in the package.
4. Copy `scripts/vps/install.sh`, a source zip of the bot (`WaBotEve-src.zip`) and the package to `/root/` and run as root:

   ```
   bash /root/install.sh /root/Wabot-data.wabot.zip
   ```

   Add `--public` for the public panel. The script asks for the bot token; what you paste is not shown. While the panel has no account yet, the script asks for the password of the panel account `admin` (at least 10 characters). It also asks whether the Windows bot is stopped.
5. The script deletes the package from the server once the install went through (it holds your settings and the database). Delete it from the PC too, or keep it somewhere private. A package made before 2.20.0 also contains the token in plain form; the script takes it from there and does not ask.
6. Open `https://<server name>` (public) or `http://wabot-vps:8787` (Tailscale) and log in as `admin`. Add other people under Accounts.

## Update

Copy a new `WaBotEve-src.zip` and `install.sh` to `/root/` and run `bash /root/install.sh` without a package. Settings, token, database and the panel accounts stay as they are (the update to 2.0.0 reads the accounts from `panel-auth.json` into the panel database, see below).

- The new code is prepared while the bot still runs; the bot and the panel stop only for the swap. The previous code stays in `/opt/wabot/app.old` and `venv.old` until the bot has started on the new one. If anything fails before that (a failed check, Ctrl+C, a dropped SSH connection), the previous code is put back and whatever was running starts again. A swap cut off by a power loss is put back by the next run.
- A bot you stopped yourself (`systemctl stop wabot`) stays stopped after an update; start it with `wabot-cli sync && systemctl start wabot`.
- After a crash or a Discord or DNS outage the bot is started again once a minute, for as long as it takes.
- `wabot-cli` reads only `DISCORD_TOKEN`, `LOG_LEVEL`, `BACKUP_DIR` and `OFFSITE_BACKUP_DIR` from `/etc/wabot/wabot.env`, as plain values (the file is never run as a script). The installer accepts a token of letters, digits, `.`, `_` and `-` only.

### The update to 2.0.0: the panel database

Since 2.0.0 the panel keeps its own data in `/var/lib/wabot/panel/panel.sqlite3`. Nothing has to be done by hand:

- The first time the new panel needs something, it reads the file older versions kept it in: `/etc/wabot/bot/panel-auth.json` (accounts; `install.sh` reads it while listing the accounts), and in `/var/lib/wabot/panel/` `sessions.json`, `chat.json`, `map-chat.json`, `map-notes.json`, `options.json`, `login-blocks.json`, `gif-favourites.json`, `push.json`, `watchlists.json` and `ops-stats.json`. A damaged chat, map-notes, login-blocks or GIF-favourites file is read from its last good copy (`.bak`), as 1.29.0 did.
- Each file is read once. The database records which files it read (table `imports`), so a file is not read again, also when its part of the database is empty later (every login ended, say).
- The files are only read, never changed, renamed or deleted, and nothing writes them any more. After the update they are a frozen copy of the panel as it was at the update: editing them has no effect. They are kept so that a downgrade to 1.29.0 still works.
- When `panel-auth.json` is there but no account could be read from it (a damaged file), `install.sh` stops and puts the previous version back instead of making a new `admin` account: repair the file or take it from a full backup and run `install.sh` again; if those accounts are not needed any more, move the file away first. The update also stops when the new panel cannot open its database.
- The old files can be deleted once you are sure you will not go back to 1.29.0 and a full backup was made on 2.0.0 (`wabot-fullbackup`): `/etc/wabot/bot/panel-auth.json` and in `/var/lib/wabot/panel/` the files listed above with their `.bak` copies. Keep `push-vapid.pem` and the other files. Without `panel-auth.json`, a downgrade asks for a new admin password.
- A panel that stops with "The panel database … has version N, made by a newer WaBotEve" was started on a database of a newer version (after going back to older code). Install the newer version again. To stay on the older version, stop the panel and put back the `panel.sqlite3` of a full backup made before the newer version was installed (what changed since is lost), or, for 1.29.0, follow the downgrade below. `python -m wabot.panel` refuses to run as root where the folder belongs to the `wabot` user (files root makes there the panel service could not open); use `wabot-cli`.

### Downgrade to 1.29.0

1. Put the `WaBotEve-src.zip` and `install.sh` of 1.29.0 in `/root/` and run `bash /root/install.sh`.
2. 1.29.0 reads the old files, so accounts, logins, chats, map notes and panel settings are back as they were when 2.0.0 was installed. What changed on 2.0.0 is not there (new accounts and passwords, chat messages, notes, settings). `panel.sqlite3` stays as it is; 1.29.0 does not use it.
3. Back to 2.0.0 later: install it as usual. It goes on from `panel.sqlite3` as it was before the downgrade and does not read the files again, so what changed under 1.29.0 is not taken over. To take the 1.29.0 state instead, run `systemctl stop wabot-panel && mkdir -p /root/panel-db-old && mv /var/lib/wabot/panel/panel.sqlite3* /root/panel-db-old/` before installing 2.0.0: the files are then read in again, as at the first update.

### A full backup from before 2.0.0 on a 2.0.0 server

An archive of 1.29.0 or older has the panel's JSON files and no `panel.sqlite3`. The panel reads the files only into a database that has not read them yet, so the current database is moved aside first:

```
systemctl stop wabot-panel wabot
mkdir -p /root/panel-db-old && mv /var/lib/wabot/panel/panel.sqlite3* /root/panel-db-old/
tar -xzf FILE -C /
wabot-cli restore /bot.sqlite3
systemctl start wabot-panel wabot
```

The new database reads the restored files at the first start. An archive made on 2.0.0 is restored as described under `wabot-fullbackup` below: its `panel.sqlite3` already knows the files it read, so the old files in it are not read again.

## Files and commands

| Path | What |
|---|---|
| `/opt/wabot/app`, `/opt/wabot/venv` | code and Python environment |
| `/etc/wabot/wabot.env` | `DISCORD_TOKEN` (root only) |
| `/etc/wabot/bot/config.json` | settings (edited by the panel) |
| `/etc/wabot/esi.key` | key of the stored EVE logins, made by `install.sh`; not in the nightly backup |
| `/etc/wabot/panel-domain` | public panel address (absent = Tailscale only) |
| `/var/lib/wabot/panel/audit.log` | panel activity log |
| `/var/lib/wabot/panel/panel.sqlite3` | the panel's own database: accounts (password hashes), logins, chats, map notes, push subscriptions, watchlists with their price alerts, recorded market prices, panel settings (mode 600). The JSON files older versions kept there and `/etc/wabot/bot/panel-auth.json` are read in once and left as they were (see the update to 2.0.0) |
| `/var/lib/wabot/bot.sqlite3` | database; `logs/` and `backups/` next to it |
| `/var/backups/wabot/` | full copy every night (database, panel files, settings, token), root only, newest 14 |

The installer also switches on the firewall (SSH, 80/443 in public mode, the panel port only on Tailscale), daily Debian security updates, Caddy from its own repository, and SSH with keys only once root has a key.

- `systemctl status wabot` / `wabot-panel`: the services.
- `wabot-cli check | sync | backup | restore FILE`: bot commands as the `wabot` user.
- `wabot-fullbackup`: a full copy now; it prints the archive's path. To bring one back, stop both services and unpack it with `tar -xzf FILE -C /`. The two databases are at the top of the archive: restore `/bot.sqlite3` with `wabot-cli restore`, and put the panel's back with `rm -f /var/lib/wabot/panel/panel.sqlite3-wal /var/lib/wabot/panel/panel.sqlite3-shm && install -m 600 -o wabot -g wabot /panel.sqlite3 /var/lib/wabot/panel/`.

- `systemctl stop wabot && wabot-cli reset-stats && systemctl start wabot`: back up the database and start statistics from zero.
- `wabot-cli panel-user NAME [--admin]`: add an account or set its password; `wabot-cli panel-users` lists them; `wabot-cli panel-password` sets the `admin` password (for a forgotten password).
