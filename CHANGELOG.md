# Changelog

All notable changes to Wabot. Adding a new version at the top publishes a GitHub release for it.

## [Unreleased]

## [2.21.0] - 2027-01-02

- **Price alerts on Market:** "+ Alert line" under the chart, then click the chart or type a price like 1.25b. Choose the best sell or the best buy price, and whether it rises or falls to yours. The line is drawn on the chart, and the watchlist shows a bell at the item.
- The server looks at the prices every 5 minutes, also when the page is closed, and sends a notification with the item, the price now and your price. Each browser turns notifications on by itself, and the page says whether this one rings. A phone that was offline gets the notification up to 12 hours later.
- An alert rings once, then its line turns grey and the page shows when it rang and at what price. "Turn on again" starts it anew.
- Up to 20 alerts per account, seen only by their owner. Do Not Disturb keeps them quiet, and without the right to Market they wait. An item you stop following takes its alerts with it.
- The panel database stays at version 7. Going back to 2.20.0 needs only the old zip; 2.20.0 rings no alerts and drops them when a watchlist is saved.

## [2.20.0] - 2027-01-02

- **Market, new look:** your watchlist, the price chart, the order book and a sell calculator are on one screen. On a phone you see the list first, and a tap opens the item.
- **Watchlist:** each item has one row with its 30-day line, the units sold a day, the best sell price and the change since yesterday.
- **Chart:** 1M and 3M show one bar per day from the lowest to the highest price with the average, 6M and 1Y one bar per week, with the units sold behind them. Pointing, tapping or the arrow keys show the numbers.
- **1D and 1W:** EVE publishes one price per day, so the server now saves the best sell and buy price of every followed item every 30 minutes and keeps them for 90 days. Right after the update these two charts are empty and fill up by themselves.
- **Sell calculator:** type how many you have, and it shows what you get from the buy orders now and what you get when you list at the best sell price. Your own sales tax and broker fee are saved to your account. Buy orders below half of the best price do not count.
- **Trade hubs:** the best sell price in Jita, Amarr and Dodixie with the difference to Jita.
- **PLEX** has prices again. It is traded on one market for all of EVE, and the page asked for it in Jita.
- The verdict has its own card with the reasons. Its period follows the chart: 1D and 1W look at 7 days. The 14 days you could choose before are now 1M.
- The prices renew by themselves every few minutes while the tab is open. The bot's report is folded at the bottom.
- The panel database gets version 7 (the table of the prices). 2.19.2 and older cannot open it: going back needs the full backup from before the update, not only the old zip.
- **Moving the bot:** the data package (`.wabot.zip`) no longer contains the bot token. After an import you paste the token in the launcher, and the first install on a server asks for it. Packages from before still work.
- **Statistics:** the tab has its own script, so it still opens when the script of the 7.62 list could not be loaded.
- **Documents:** docs/pvp-and-messages.md says which form config.example.json has, and that two market settings in .env need it.

## [2.19.2] - 2027-01-01

- **Documents:** a shorter README for people who do not play EVE, with new pictures of the web panel. The permissions, pings and commands on Discord are in docs/discord-setup.md, and the page list in docs/web-panel.md has sections. Corrected: the reminder pings nobody, the waits after wrong passwords, and what the chat connected to the web panel needs.
- **Licences:** the licences of React and Tailwind CSS, which the Ops dashboard contains, are in its folder.
- **Tests:** the files are named by what they test.
- **Ops:** the page no longer asks for or lists a service that is not part of WaBotEve.
- **Windows installer:** Windows shows the real version of the program (it said 1.26.5), and the manual next to the installer is called Manual.md.
- **Log of the web panel:** it now says when the audit log, the blocked logins or an alert for the admin could not be saved, and when the audit log could not be read.
- **Alert about a blocked login:** it names only the place to lift the block on the page, Account → Blocked logins.

## [2.19.1] - 2026-12-30

- **Loot on Live, honest prices:** an item nobody sells in Jita is still priced by The Forge or by its buy price, and the page now says so: a small mark next to the price and a line under the list. Before, such a price stood under "Jita sell" like the others.
- **Save run keeps what you saw:** the saved run is the count that was on the page, also when the prices changed since then.
- Lines you leave out: the page warns that the loot shows too much when one of them is an item you had before the site.
- A count that was still running when you changed the boxes is no longer shown under the new cargo.
- An item without any price is asked for again after 5 minutes instead of an hour. One count prices at most 300 different items.

## [2.19.0] - 2026-12-30

- **Loot on Live:** a new card **Loot from the site** for everyone who sees Live. Copy your cargo before the site and again after it, paste both, and the page shows what dropped and what it is worth in Jita. Ammo and paste you used are not taken off, blueprints are not counted.
- **Your own runs:** Save run keeps the loot in your account. The card shows your typical loot, your best and your last run, the list of your runs and what dropped how often. Only you see your runs; they are not part of Ranking, History or Statistics. The pasted cargo itself is not kept.
- Prices come from Fuzzwork's Jita 4-4 summary, and from The Forge for what Jita does not sell. The idea and the rules for reading the cargo come from the World Ark Loot Tracker a friend made for this site.
- **Chats:** more messages of one person in a row stand under the first one without the avatar and the name again, as on Discord: within 7 minutes, and not for a reply or a ping. The time shows when the pointer is on the message, on a phone after a tap.
- The panel database gets version 6 (the table of the runs). 2.18.4 and older cannot open it: going back needs the full backup from before the update, not only the old zip.

## [2.18.4] - 2026-12-26

- **GIFs in the chats:** big GIFs from KLIPY no longer stay a link. The page now shows every KLIPY GIF straight from KLIPY, so its size does not matter: the ones sent on Discord and the ones picked with the GIF button, which sometimes said "This GIF could not be loaded".
- The server keeps no copies of KLIPY GIFs any more, as KLIPY's rules ask. On Discord a GIF picked on the site is sent as its address, and Discord shows it as a GIF. GIFs from Tenor and Giphy and GIF files from Discord work as before.

## [2.18.3] - 2026-12-25

- Shorter code comments. Nothing changes on the site or in the bot.
- Newer libraries: cryptography 51.0.1, multidict 7.3.0 and filelock 4.7.0; for the tests pytest-asyncio 1.5.0, pluggy 1.7.0 and setup-node 7.2.0. Nothing changes on the site or in the bot.

## [2.18.2] - 2026-12-25

- **EVE apps:** the button of LivePreviewSwitcher opens the newest release on GitHub, like the one of PochvenFleetMaker, instead of downloading the file at once.

## [2.18.1] - 2026-12-24

- **EVE apps:** LivePreviewSwitcher 2.0.0 is one program, so the page links its new file `EVE-X-Preview.exe`. The second link is the old version 1.5.2. The text says that it has the fleet functions of PochvenFleetMaker, too.

## [2.18.0] - 2026-12-23

- **Statistics:** the Pilots table shows **% of sites**: how many of all the sites done in the chosen period this person did. It replaces the column Fastest.

## [2.17.1] - 2026-12-23

- **Need help pings @everyone:** a Need help ping on the map now pings @everyone in the Discord map chat channel, the same way as Fight. The other pings stay quiet.

## [2.17.0] - 2026-12-23

- **Rename keeps the login:** Rename under Account → Accounts now changes only the name people see. The login and the password stay the same, so nobody is locked out by a rename. The name can have spaces, and it is shown everywhere: on Home, at the top of the page, in the chat (older messages too), on the map and in the list of accounts. Where the login is different, the profile shows it, and the search finds both.
- People who were renamed before keep the login they have now.
- **Reset password:** a new button for admins next to Rename. It makes a random password and shows it once, with the login and a button that copies both. The person is logged out everywhere, and a wait after wrong passwords ends.
- **Activity log:** a failed login with an unknown name says which account it is close to: `unknown login, close to mira99`. It also knows the shown names and the logins from before a rename. What was typed is never in the log, because it may be a password.

## [2.16.0] - 2026-12-23

Roles work like on Discord: a person can have any number of them, and each one opens a part of the site.

Also new since 2.12.1, the last version published here: players on the map with EVE login, online statuses, the Activity page and a new look. Versions 2.12.2 to 2.15.0 in CHANGELOG.md have the details.

- **Roles:** Map intel, Live, Statistics, Site runner, Fleet map, FC, 7.62 editor and Moderator. Each one says in a sentence what it gives. Fleet map and FC replace the switches Approved and FC (from 2.13.0).
- **New accounts** start without roles. Without a role you see Home, EVE apps, Account, My characters, the Killboard, the 7.62 list and the map without its notes.
- **Everybody keeps their access:** the first start turns the old role of each account and each invite code into the new ones. The old roles stay readable in the panel's database.
- **Accounts:** a list of people on the left and the open profile on the right. Roles are given with "+ Add role" and taken with ×. Tick several people to give one role to all of them, or take it from them. The search also finds roles.
- **Moderators** give and take roles, also Fleet map. FC, 7.62 editor and Moderator are given only by an admin, and only an admin makes or changes roles.
- **Own roles:** an admin makes roles with a name, a description and the parts of the site they open, up to 250 in all.
- **Invite codes** and the shared code can give several roles.
- **Account** shows your own roles and what they give. The role is no longer next to your name at the top.
- **Safer:** a request that arrives slowly is checked against the rights you have when it is complete. The invite codes of an admin stop when that admin is removed or loses the admin right. A moderator can change at most 2000 accounts an hour, so nobody can flood the logs.
- **Fixed:** a message no longer moves the page under your finger.

After this update the previous version cannot open the database any more: going back needs a backup made before it.

## [2.15.0] - 2026-12-22

- **Map:** you see all of your own connected characters, also the offline ones, with their last system and ship. Before, it was only one of them. Other players still see one of your characters, and only while it is in game.
- **Map:** the list of players can be filtered for everybody, also by **My characters**.

## [2.14.12] - 2026-12-22

Bug fixes.

- **Russian:** the numbers of pilots, notes and kills in the System window are no longer cut off, and the headings of the 7.62 list no longer run into each other.

## [2.14.11] - 2026-12-22

Bug fixes.

- **Chat:** someone who is muted, or may write again, sees it within seconds, without F5. What you type while a message is being sent stays in the box.
- **Map:** a note being written is left alone while players move. The list of notes is drawn again only when it changed, so its text can be marked and copied.
- **Map:** a ping from the map is sent at once, also while a photo is on its way.
- **Page:** a second window no longer resets the map windows arranged in the first one. The keyboard stays where it was on My characters and on the filters of the accounts.

## [2.14.10] - 2026-12-22

Bug fixes.

- **Accounts:** a new sign-up stands at the top under "Waiting for approval" and is counted there.
- **Activity:** days without an answer from EVE no longer count as days in the same system.
- **Update:** when an update is cut off, `install.sh` also puts the panel database back if the new version had already changed its format. Before, the previous version could not start with it.
- **Map on a phone:** the legend no longer covers the lowest systems, and the names Archee and Niarja are readable. A pinch no longer ends in an error.
- **Keyboard:** it stays on the switch after Approved or FC, and on the button after an answer in the chat.
- **Chat:** without a connection, sending a photo says so in the language of the page.

## [2.14.9] - 2026-12-22

Bug fixes.

- **Map:** on a laptop, beside the docked panel, the systems have their names again. Reset layout resets the width of the side panel at once.
- **Map:** an error of EVE's servers makes nobody disappear, however few characters it reaches. Someone who has just connected a character is not told of an outage from before.
- **Page:** two open windows no longer undo each other's settings (sounds, page size, layout). The page that starts again by itself waits for a half-filled password form.
- **Page:** the Russian Market shows its prices in full. On an enlarged page an open kill no longer covers the killboard, and the 7.62 list scrolls instead of being cut off. Without a connection the page says so in its own language.
- **Settings:** when two admins save the EVE login settings at the same time, the second one is told to reload the page.

## [2.14.8] - 2026-12-22

The windows of the map are docked from the start. Bug fixes.

- **Map:** players, chat and notes sit in the side panel from the start. "Dock windows in a side panel" under ··· lets them float again; the choice is kept in the browser.
- **Map:** nobody disappears while EVE answers only now and then, or after it refused everybody for a while.
- **Map:** the side panel never takes more than 60% of the map, also when a wide one was set on a bigger screen. The invitation to connect a character always shows its button.
- **Roles:** the page that starts again for a new role waits until you have finished typing and keeps an unsent chat message. Leaving "View as" no longer reloads the page.
- **Page:** on an enlarged page the message box of Live stays in the window, the site card keeps its room, and the accounts table scrolls instead of being cut off. The kill details, the 7.62 list and the ping menu fit the window too.

## [2.14.7] - 2026-12-22

Bug fixes.

- **Map:** nobody disappears when only a part of EVE's data is missing, or when EVE's login server refuses the panel for a while. A character EVE has refused for long does not come back with its old place.
- **Map:** on an enlarged page the System window opens at a useful height. The Russian cards leave out the word "Край", and a kill less than a minute old says "1m ago", not "now ago".
- **Roles:** a new role, or other pages for a role, shows on every open page within seconds, without F5.
- **Chat:** Esc closes an open panel and leaves the cursor in the message being written.
- **Page:** on an enlarged page, a narrow window or in Russian the tables of Activity and Live and the cards of the three systems are no longer cut off.
- **Languages:** the numbers on Home, the hint about linking Discord on Live and the tooltips of the Statistics bars are translated in full.

## [2.14.6] - 2026-12-22

Bug fixes.

- **Login:** when the session ends on the map, the login form comes for everybody. Without a connected character the page stayed open and dead.
- **EVE login:** nobody disappears from the map in the minute after an outage, or while only EVE's login server is down. A short wait EVE asks for no longer cuts a longer one.
- **Accounts:** a deleted account loses its EVE login first, whatever happens to the rest, and leaves the online list of the chat at once.
- **Map chat:** unfolded, or after a picker is closed, the chat stands at the newest message, and what came in meanwhile is under "New messages" instead of silently read.
- **Map chat:** Esc closes the open emoji, GIF, ping or sound panel, not the System window behind it.
- **Map:** the title "Outside Pochven" is no longer cut, the System window always has room for its × and Ping, and on a low, narrow map the chat keeps its Send button.
- **Page:** the keyboard stays where it was after the status menu and the ping menu. My characters are there again after a new login. Pressing F twice quickly no longer leaves the browser in full screen.

## [2.14.5] - 2026-12-22

Bug fixes for the whole page.

- **Languages:** Chinese and Russian work again, and system names in the chat are links again (broken since 2.13.0).
- **Map:** a click on a system always opens its window, and that window lies in front. Windows no longer cover each other on a narrow map, a folded chat window really folds, and the docked map no longer jumps.
- **Map:** on a phone the invitation to connect a character is in the list under the map. After "View as" the notes are the ones of your own role again.
- **Map:** full screen shows the ping menu, photos and notices too. Esc closes only the topmost thing. The mouse wheel scrolls an open menu instead of zooming the map. Notices no longer cover Kino, and errors go away after 12 seconds.
- **Map:** when the players cannot be loaded, the map says so. The legend is readable over the systems, long names stay inside the list, and the keyboard stays on its row when the lists refresh.
- **Map chat:** messages count as read only when the chat can be seen.
- **Status:** a change in one window reaches your other open windows within seconds, Do Not Disturb too. A notification already on its way is dropped as well.
- **FC:** given or taken away, it shows on every open page within seconds.
- **EVE login:** one character EVE refuses no longer looks online for hours, a new signing key of EVE needs no restart, a character bought from another player can be connected, and a slow or failing EVE is asked less often. A login finished while an admin renames or removes the account ends up in the right place.
- **Accounts:** admins need no approval to be seen on the map.
- **Activity:** a character 60 days old says "60 days"; unknown ages come last.
- **Page:** nothing of the last account stays on the page after the session ends. The page has no needless scroll bar when it is enlarged. My characters and Activity are in the menu of Ops.

## [2.14.4] - 2026-12-22

- **Chat:** a kill card shared from the map has the same orange skull as the map. The mark it leaves on the system is a skull too; crossed swords now always mean the Fight ping.

## [2.14.3] - 2026-12-22

- **Map:** kills are easy to see: a larger orange mark with a skull, a colour nothing else on the map has. A gang has a white frame and a glow, kills older than 15 minutes only an orange frame. The same skull is in the legend, in the window of a system and on the map zoomed far out.

## [2.14.2] - 2026-12-22

- **Page:** the bar at the top (View as, bot state, your name) is at the right edge of the window on wide screens too, in line with the map.

## [2.14.1] - 2026-12-22

- **Map:** a click on a player in the list, or a player found with the find box, always moves the map to the system they are in, and zooms in when the cards are too small.
- **Map:** the window of a system remembers its tab: after a change from Pilots to Kills or Notes, the next systems open on that tab too, also after the page is loaded again.

## [2.14.0] - 2026-12-22

The other pages get the look of the new map.

- **Page:** larger text (16 px, nothing important below 14), stronger contrast, flat cards without frames and shadows, fields and buttons at least 44 px high, tables that mark the row under the mouse. The same in the dark and the light theme.
- **Live:** on a wide screen the chat is always in view on the right, next to the site and the tables. The message field has its own line.
- **Account:** the forms are in two columns on a wide screen; tables use the full width. Lines in Settings are no longer longer than comfortable.
- **Phone:** the bot's state is no longer in the header (it is on the Bot page), so your name and "View as" fit in one line.

## [2.13.0] - 2026-12-22

- **Map:** players on the map. Connect an EVE character under **My characters** and share where you are; approved players then see each other: name, system, ship, status and the time of the last update. Several people in one system are a group with a number. Who is elsewhere in New Eden is in the list "Outside Pochven".
- **Map:** a new look: every system is a card with its players, kills, notes and pings on it, readable at any zoom. Players, chat and notes share one window; a click on a system opens its pilots, notes and kills. What the map shows is under **Show**, everything else under **...**.
- **My characters:** connect, change and disconnect up to 5 characters with EVE's own login. You choose what a character is used for, and EVE asks only for that. Disconnecting deletes the login, position and ship at once.
- **Status:** click your name in the top right corner: Online, Idle (AFK), Do Not Disturb (no notifications and sounds from the page) or Invisible.
- **Accounts:** the list shows who has connected a character, with a counter, a search and a filter. Admins approve players for the map and choose FCs; both are off at first, and every change is written down.
- **Activity:** a new page for admins and FCs: who plays, when they last logged in and who is worth a check, always with the reason.
- **Settings:** EVE login (Client ID and Client Secret of an app from developers.eveonline.com) and our corporations and alliances.
- **Server:** `install.sh` makes a key for the stored EVE logins, `/etc/wabot/esi.key`. The nightly backup leaves it out.

## [2.12.2] - 2026-12-22

- **Page:** Account (avatar, Discord, language, password, log out) is now in the sidebar for every role. Your name in the top right corner still opens it too.

## [2.12.1] - 2026-12-22

- **Map:** a note typed for one system no longer moves to the next system you click, and a sent note no longer comes back into the field.
- **Map chat:** "Clear" and the other non-red pings can be sent again after the ping was removed, or after something new was pinged about the same place. Only a real repeat within 2 minutes is refused.
- **Page:** a slow or hanging answer no longer holds up the tab you open next or the chat; a question without an answer ends after 30 seconds and is asked again.
- **Killboard:** the page no longer jumps back to an open row every few seconds.
- **Market:** a card removed while another change is being saved no longer comes back.
- **7.62 list:** summary posts no longer show the word "null".
- **Statistics:** where an admin had already corrected a duplicate payout by hand, the clean-up in 2.12.0 took one site too many from the pilot; the count set by the admin is restored at startup.

## [2.12.0] - 2026-12-21

Bug fixes.

- **Map:** a note you are typing no longer disappears when the map refreshes, and the letters you type no longer trigger map shortcuts.
- **Map:** searching for a system that doesn't exist says so; Fit keeps systems out from under the floating windows.
- **Map:** the same scout, fleet or other non-red ping about the same system from the same person is refused for 2 minutes, so Discord doesn't get the same card several times.
- **Messages:** notices are always visible, even when the page is scrolled a little; plain info notices go away after a few seconds.
- **Discord link:** no /link code is given out while the bot is off, and the page stops waiting for the link if the bot goes down.
- **Chat:** a counter shows near the 500-character limit, and longer messages are refused instead of being cut silently. The edit bar closes if the message you are editing is removed, and the chat stays at the newest message when a photo fails to load.
- **Page:** the page and the chat never ask the server twice at once, so a slow answer can't show messages or ring pings twice. A tab you switch to starts at the top.
- **Site board:** a second payout less than 23 minutes after another one, in Kino, Niarja or Archee (they share one site), is refused as the same site. Exact duplicate payouts already saved (same system, minute and pilot) are removed once at startup, logged and kept in a backup table.
- **Killboard:** the "Last week" chart shows last week's days. "Biggest kill" covers the same 24 hours as the cards next to it, and in the 7.62, ISEEU and Texas views shows only their kills, never a loss. Rows open with the keyboard.
- **Statistics:** the "All time" daily chart says it shows the last 30 days; the month arrows stop at the first month with data and at the current month; the month name always matches the numbers; fast clicks no longer show an older month; tooltips say "1 site".
- **Ranking:** switching periods quickly no longer shows the wrong period.
- **History:** a pilot who changed the case of their name ("mira" / "Mira") is one pilot, as in Ranking.
- **Ops:** Live events scroll, and events from the same minute are listed newest first. Logging in from /ops brings you back to /ops.
- **7.62 list:** summary and inactive/banned posts no longer show an empty owner card; the table can be sorted with the keyboard; when a character's killmails could not be fetched, the check tries again the next day instead of a week later.
- **Settings:** "Save list" reports the whole 7.62 list, not just the extra names.
- **Market:** opening the Market tab several times in a row no longer blocks the cards with "Slow down a little"; answers the server already has don't count against the limit, and a held-back card loads again by itself.
- **Market:** the 7-day period works: items with a few days without trades still get an analysis (3 trading days are enough, also for the bot's /market-analysis and the desktop app), the trend compares the last 3 days with the week, the two averages have different labels, and "Best day" shows a weekday (from at least the last four weeks).
- **Market:** quick adds and removes in the watchlist are no longer lost, and a removed card keeps its place until you move away. Item search shows the exact name first (Hel, Sin, Thor are found), and an apostrophe typed on a phone (Zorya’s) finds the item.
- **Accounts:** setting a new password no longer removes an account's admin right or approves a waiting account; changing admin rights asks first.
- **Accounts:** moderators no longer see buttons for accounts and roles they may not change; a refused change puts the select back. Saving roles that fails shows the saved roles again; role names are checked; "View as" only for saved roles.
- **Accounts:** deleting an invite code asks first and clears the shown new code.
- **Sign-up:** accounts made without an invite code start as "user"; give higher roles by hand.
- **Login:** passwords that are only spaces, the same as the login, or simple runs like 1234567890 are refused; unusable characters get a clear message. Blocked logins mark made-up logins; the text about waits and the daily address block is corrected.
- **Bot:** Restart asks first, like Stop; the Start/Restart/Stop buttons are off while a request is waiting, and Start while the bot runs.
- **Settings:** saving an empty GIF or DeepL key field keeps the saved key; new "Remove key" buttons; key fields are hidden like passwords.
- **Settings:** server names with control characters are refused; a new board channel needs Respawn timers on; too much text gives a readable message; skipped shortcut lines are counted; the shortcut list limit is 20,000 characters. Empty or broken saves no longer write "saved" to the activity log, and a missing admin ID no longer wipes the alert admin.
## [2.11.0] - 2026-12-21

- **7.62 list, more exact peak hours:** the peak is now the shortest run of hours holding 70% of a pilot's or pack's recent killmails (2 to 12 hours, "all day" beyond), shown with that share, e.g. "20–23 · 72%". Older killmails weigh less (half after 60 days). Every listed pilot and pack gets its own peak from the killmails the daily check already reads (a killmail counts once for a pack); the forum's peak stays as the fallback below 10 killmails. The tooltip says where the peak comes from. Automatic adding compares with the pack's own peak.
- **Peak history:** after the update the bot also reads the pack corporations' killmails of the last 90 days, about 3,000 every 3 hours until done (hours only, no new candidates); the 7.62 list shows the progress.

## [2.10.0] - 2026-12-21

- **7.62 list, a corporation as a pack:** under New characters, admins and roles with Edit 7.62 list can add a whole corporation (ID or zKillboard link) to an owner as a pack. Its characters waiting on the check list go into the pack at once, and the daily check puts every other character of it there too, also with automatic adding off. Remove stops the adding; characters already added stay until taken out one by one. The Discord forum is not edited.

## [2.9.3] - 2026-12-20

- **No @everyone in the reminder:** the respawn reminder ("New site expected") never pings @everyone any more; the bot no longer needs Mention Everyone for /timer. The fight ping from the map still pings @everyone, and role pings for a found site stay.
- **One shared site:** a system with an open or claimed report cannot be reported again after the 5-minute cooldown; "X done" closes the reports in all three systems; a claim nobody finished ends after 1 hour (its pilot can still press Done); the busy message points at Gone or Done.
- **Reminder buttons:** they respect a board that is switched off, and a failed report answers instead of leaving "thinking…".
- **Map ping cards:** a note or name can no longer hide where a link goes; answer reactions follow the same mute and rate rules as buttons and queue at most one card edit; a second click within 15 s no longer takes the answer back; a click answers "Sent" at once; older cards keep updating.
- **Live:** holding ▲ or ▼ stops when Live redraws the buttons, so the payout time no longer runs on by itself.
- **Translation settings:** saving the shortcut list never brings back a DeepL key another admin replaced meanwhile.

## [2.9.2] - 2026-12-20

- **Respawn reminder card:** an older copy of the default reminder text (saved without the mention slot) also counts as unchanged, so the reminder card with the Kino, Niarja and Archee buttons replaces the old plain text.

## [2.9.1] - 2026-12-20

- **Respawn reminder and Done card:** a text saved in the config word for word as the default (the old desktop app wrote all texts there) no longer counts as an edited text, so the reminder card with the Kino, Niarja and Archee buttons and the Done card show up. Texts that were really changed stay as they are.

## [2.9.0] - 2026-12-20

- **Site calling on Discord:** the site board, site pings, the Done confirmation and the bugged notice are colour cards: blurple board, green free site, amber site being run, green Done, grey bugged. Role pings and @everyone stay in the message text, so notifications work as before. An existing board message switches to the new look on the next bot start, without a re-post.
- **Respawn reminder:** the 23-minute reminder is a card with Kino, Niarja and Archee buttons on servers with a site board. Pressing one reports the site to the board, like the board's own buttons. The card no longer mentions /timer (the command still works).
- **Map pings on Discord:** new pings arrive as a coloured card (kind, system, gate, count, note) instead of one text line. Fight pings still ping @everyone.
- **Answers from Discord:** ping cards have quick-answer buttons and a Map link. A click counts like an answer on the site (one per person, the same again takes it back, the pinger gets a push). Members without a linked site account can answer too and show with their Discord name. The card updates with who answered what.
- Reminder or confirmation texts changed under Messages are still sent as plain text. Older ping messages already on Discord stay as they are.

## [2.8.0] - 2026-12-20

- **Live:** the payout time next to Done has ▲ ▼ buttons: one click is one minute, holding one keeps going. The mouse wheel and the ↑ ↓ keys change the minutes too, but only while the field is selected, so scrolling the page never changes it. Going past midnight works (00:02 − 5 = 23:57).
- **Live:** until the pilot changes it, the payout time follows the EVE clock, so at Done it shows the current time instead of the time the run started. A new run starts from the clock again.

## [2.7.2] - 2026-12-19

- **Site reports:** Kino, Niarja and Archee share one site, so while a report is open or being run in one of them, a report in another is refused, on Discord and on the site, with a note to press Gone or Release there first.
- **Chat:** a Discord mention typed by hand in the web chat (`<@id>`) no longer pings anyone on Discord; only @name of linked users does.
- **Settings:** saving the DeepL key or shortcut list no longer undoes other settings changed at the same moment (an invite used, roles, sign-up mode).
- **Site bugged:** removing a user or changing roles takes the Site bugged button on Discord away at once, not only after someone opens Live.
- **Site buttons:** when the bot has not answered in time, the site no longer says the action failed; it asks to check Discord first.
- **Map:** the System window no longer saves an automatic height as your own. Heights saved too short by mistake go back to the default once more, and "What's happening" moves below the System window if they overlap.
- **7.62:** "Last seen" counts EVE days (UTC): a pilot seen at 23:50 shows "1 day ago" after the day changes. "Not found in EVE" on the Killboard and in Settings counts the same pilots the 7.62 list shows.
- **Statistics and Home:** periods without sites show "–" instead of "0.00" for ISK and LP. The current month and the "next month" button follow EVE time on the server's clock, not the browser's.
- **History:** "Show more" starts again at 30 sites when you switch server or "View as" role.
- **Ranking:** Live's today and this-week tables line up on medium screens (601–860 px wide).
- **Translations:** the killboard month buttons, the menu label, the DeepL "Translate into" choice and the 7.62 owner filter are translated in Chinese and Russian.
- **EVE apps page:** follows the browser's language order (q-values), so "ru;q=0" no longer gives Russian. Its styles are cached like the panel's, and Chinese pages say `zh-CN`.
- **404:** a wrong address shows a page in the site's look, in English, Russian or Chinese, with a link to the home page, instead of a bare "404: Not Found".
- The Killboard's 24 h totals use the panel's clock like the rest of the site.

## [2.7.1] - 2026-12-19

- **Map:** the map fills the whole area again; fitting it between the side windows made it too small, and wrong when the page was zoomed. A System window saved before 2.7.0 grows once to the new size, so the note form fits; without map notes the window stays short.
- **Times:** the bot log is written in EVE time (UTC), like the rest of the site. Account → Activity shows times like "19 Dec 16:28:45". The note under Live says all times are EVE time.
- **7.62:** the daily check line says how many characters' killmails it read, so it no longer reads like a different count of new characters. "Not found in EVE" counts only names ESI answered for, so it stays right while ESI is down.
- **Ranking:** on a phone the tables size their columns themselves again.

## [2.7.0] - 2026-12-19

- **Times:** every date and time on the site is EVE time (UTC), with month names in the page's language (English, Russian or Chinese) instead of the browser's. This covers Live, History, 7.62, Account, Killboard, chat, the Bot page ("Running since" in UTC) and `/ops`.
- **Killboard:** the 24 h cards count every Pochven kill of the last 24 hours, no longer capped at the 150 on the board. On the 7.62, ISEEU and Texas filters the cards show Pochven today, and the title names the group. Kills on the board and in Live are newest first. "1 pilot" instead of "1 pilots".
- **7.62 pilots:** Killboard and Settings say how many forum names are not found in EVE, so their count adds up to the 7.62 list's. The **New characters** tab counts characters, and the card shows packs and characters.
- **Market:** the bot report names structures "Perimeter structure …5771" instead of showing the raw ID.
- **History:** a **Show more** button loads older sites. The paid time is in the **Paid** column, and a new **Payout** column shows the fixed payout.
- **Home:** the site and ISK cards say "last 7 days". Ranking's "This week" starts on Monday, which is why the numbers differ. The Map card only mentions notes, pings and the map chat to roles that have them.
- **Statistics:** empty values show "–" instead of "0.00". The text says the payout is fixed. Live's two top pilot tables line up.
- **Live:** under Kino, Niarja and Archee a line says "Maybe here", "Respawning", "Bugged here" or "No site here" instead of a lone dash.
- **Roles:** editor gets the site buttons without a Discord link, like trusted+. "View as editor" shows the accounts list instead of an error. The roles are in the same order everywhere: user, user+, trusted, trusted+, editor.
- **Map:** no more "null" in the System window for the user role. The map fits under the preview bar. The System window is tall enough for the note form. The map leaves room for open side windows. The GIF picker closes on a click outside. Long quotes wrap. The windows stay dark over the map in the light theme.
- **/ops:** the sidebar matches the panel (EVE apps, no Skill plans). The page is named Cartel Pochven. The status and Errors card are green when all is fine. The traffic week runs Monday to Sunday.
- **Look:** the EVE apps tab has a title. In Account, Rename is a secondary button and Remove the red one. Password fields filled in by Chrome keep the page's style. Settings says "for Statistics", and a server without a name says so instead of showing its ID.

## [2.6.1] - 2026-12-19

- **EVE apps** now looks like the rest of the site. Logged in, it is a tab of the panel (sidebar, header, theme), and `/apps` opens that tab. Visitors get the public page in the site's frame: the sidebar with the logo, EVE apps and Log in, the language switch top right, and the same cards.

## [2.6.0] - 2026-12-19

- New public page **EVE apps** at `/apps`, open without a login: EVE Remap Planner, LivePreviewSwitcher and PochvenFleetMaker, each with a screenshot, a short "how it works" and download links to the latest GitHub release. In English, Russian and Chinese (from `?lang=` or the browser's language). The page is built on the server and runs no script.
- The list of apps is fixed; a new Settings card **EVE apps page** hides an app and shows it again.
- Links to the page on the login screen, in the sidebar and as a Home tile.
- The **Skill plans** tab is gone: the Remap Planner is on the EVE apps page instead, and the page no longer allows frames from GitHub Pages.

## [2.5.1] - 2026-12-19

- Translate: short chat lines no longer fail with "No dictionary found". DeepL guessed lines like "o7 gf all" as Welsh; the panel now tells DeepL the language itself (Chinese characters = Chinese, Cyrillic = Russian, otherwise English). A message already in the reader's language is shown as it is, without using characters.

## [2.5.0] - 2026-12-19

- Live chat and Map chat messages get a **Translate** button (文A). It shows the message in the reader's page language (English, Chinese or Russian), with **Show original** to switch back. Nothing is translated unless someone presses the button. Messages that came from Discord have it too.
- Translation uses the DeepL API. Each message is translated once per language and kept with the message, so the next reader gets it without a new call; an edit translates again. Only the message text goes to DeepL, never names.
- New Settings card **Translation in the chats**: the DeepL API key (the free Developer plan has 1,000,000 characters in total), the characters used so far, and a list of chat shortcuts (`shortcut | English | Chinese | Russian`, about 150 EVE and chat shortcuts to start with). The list goes to DeepL as a glossary, so "gf", "o7", "scram" or "x up" come out the way players say them, and Pochven system names stay in Latin letters. Without a key there is no button.

## [2.4.3] - 2026-12-18

- A **Fight** ping on the site map now pings **@everyone** in the Discord map chat channel. Other pings stay quiet, and typing @everyone in a chat message still pings nobody.
- If the channel does not let its webhook ping @everyone (most servers forbid it for the @everyone role), the bot answers the fight ping with a short @everyone of its own, and removes it when the ping is cleared. The bot needs **Mention @everyone, @here and All Roles** in that channel; without it the log says so.

## [2.4.2] - 2026-12-18

- Live and the Home tile show **Bugged** as the site status after a site was marked bugged (system, who marked it and when), instead of "Up somewhere". It stays until the next site is reported or finished, at most 3 hours, like the old "Last site marked bugged" line it replaces.

## [2.4.1] - 2026-12-18

- The payout per site is fixed: 1,608,750,000 ISK and 128,704 LP for one finished site, the same in Kino, Niarja and Archee. Settings shows it but nobody can change it any more; the ISK form and the wallet calculator are gone, and `PUT /api/isk` no longer exists. Values saved by an older version are ignored. Statistics (Intel) always count with the fixed payout.

## [2.4.0] - 2026-12-18

- New alert: when a pilot from the 7.62 list is on a Pochven killmail, the bot posts one short message in the 7.62 list alerts channel: owner and pack, system, KILL or LOSS for them, which listed pilots in which ships, EVE time and the zKillboard link. At most one post per pack and system per 30 minutes, so a fight does not flood the channel. No pings, no direct message.
- Off by default: switch it on with **Also post there when a listed 7.62 pilot is on a Pochven killmail** under Settings → Admin alerts on the web panel, or `alerts.list_pochven: true` in `config.json`. It needs the 7.62 list alerts channel and the daily 7.62 list check.

## [2.3.0] - 2026-12-18

- Admin alerts can also go to a Discord channel: `alerts.log_channel_id` in `config.json`, or **Settings → Admin alerts** on the web panel. The direct message to the admin stays, the same alert still goes out at most once per 30 minutes and channel posts ping nobody.
- The daily 7.62 list alerts (new characters and packs) can go to their own channel, `alerts.list_channel_id`; without it they go to the log channel. Without either setting everything works as before.

## [2.2.3] - 2026-12-18

- Discord: empty capsules (10k ISK or less) no longer get a kill alert, neither in the Pochven system channels nor in the alliance feed. A pod with implants in it is still posted.

## [2.2.2] - 2026-12-18

- Empty capsules (worth 10k ISK or less) are left off the killboard, the Pochven map, its kill markers and gang alerts, and the "Share" kill card. A pod with implants in it still shows, the same rule as the ISK stats. Discord kill alerts are unchanged.

## [2.2.1] - 2026-12-18

- Killboard: the ARK button is now called Texas (the alliance Texas., ticker ARK). Nothing else changes; its stats keep loading where they were.

## [2.2.0] - 2026-12-18

- Killboard: two new buttons next to 7.62, **ISEEU** (Observatory Great Bear) and **ARK** (Texas.), with the same view: their kills and losses in Pochven, marked KILL or LOSS for them, and the same ISK card (today, this week, last week, any month; Pochven, the rest of EVE and the whole of EVE).
- The bot keeps their ISK sums apart from 7.62's, with the same rules, and loads their last 12 months from zKillboard after the update, the same way as for 7.62. The two alliances are set in the code (`ISK_GROUPS` in `panel_data.py`).

## [2.1.1] - 2026-12-18

- 7.62 ISK card: the history from zKillboard now loads newest month first, so today and this week show within a minute or two instead of at the end. A history load already running after 2.1.0 switches order by itself.
- While it loads, the card says how many months are left.

## [2.1.0] - 2026-12-18

- Killboard, 7.62 view: a new "ISK · 7.62" card with the ISK the 7.62 alliances killed and lost anywhere in EVE, for today, this week, last week or any month (arrows go back month by month). It shows ISK killed, ISK lost, the balance and the ISK efficiency, a table split into Pochven, the rest of EVE and the whole of EVE, and the days as bars. It replaces the "Kills / losses · 24 h" tile.
- Days and weeks are EVE time (UTC), weeks Monday to Sunday. The value is the whole killmail's zKillboard value (ship, fit and cargo at Jita prices). A pod counts only when it was worth more than 10k ISK (implants). A killmail with 7.62 on both sides counts once, as a loss.
- The bot sums every 7.62 killmail from its live feed into its EVE day (about 60 bytes a day, kept in the bot's state). After the update it loads the last 12 months from zKillboard's API in the background, a couple of pages every 30 seconds, oldest month first; the card fills in while that runs.
- The 7.62 alliances are the ones chosen for the Discord alliance feed. An alliance added later counts from then on.
- Dependency updates: aiohttp 3.14.5, idna 3.22; for development pytest 9.2.0 and ruff 0.17.7.
- CI: actions/checkout 7.0.1 and actions/setup-python 7.1.0 (pinned by commit).

## [2.0.0] - 2026-12-18

The rebuild of the web panel's code, done in steps since 1.28.0. The page looks and works the same (checked on 48 screenshots and a click-through against 1.29.0). Nothing to do by hand: install it as usual; going back to 1.29.0 is described in `docs/web-panel.md`.


- The panel keeps its own data in one SQLite database, `/var/lib/wabot/panel/panel.sqlite3`: accounts, logins, both chats, map notes, push subscriptions, watchlists, GIF favourites, login blocks, the Ops day counters and the panel settings. A chat message or a changed account now writes one row instead of a whole file.
- The first start after the update reads `panel-auth.json` and the panel's JSON files into the database, each file once. The files are left as they were and nothing writes them any more, so going back to 1.29.0 finds accounts, logins, chats and settings as they were at the update; editing them afterwards has no effect. When they can be deleted, how to go back to 1.29.0 and how to restore an older full backup is in `docs/web-panel.md`. Nothing to do by hand; `wabot-cli panel-user` and `panel-users` work as before.
- A damaged chat, map-notes, login-blocks or GIF-favourites file is read from its last good copy (`.bak`), as before.
- `install.sh` asks for the first admin password only while the panel has no account (it used to look for `panel-auth.json`). When `panel-auth.json` is there but no account could be read from it, or the new panel cannot open its database, the update stops and puts the previous version back instead of making a new `admin`.
- A database error on the panel's first read of the logins, a chat, the map notes or its settings fails that request instead of keeping an empty state that the next save would write over the stored data.
- An account change writes only the accounts it changed: `wabot-cli panel-user` at the same moment as a sign-up on the page no longer deletes the new account, and a change to the same account at the same moment is refused with "Try again".
- A panel database made by a newer version stops the panel with one line saying what to do, and `python -m wabot.panel` refuses to run as root in the `wabot` user's folder.
- The nightly full backup holds the panel database; how to put it back is in `docs/web-panel.md`.
- The page's scripts are ES modules: each file imports what it uses from the others, and `index.html` loads `main.js` only. They run in the same order as before, and the page looks and works the same (checked on the 48 screenshots and by clicking through the tabs).
- The server writes an import map into the page that gives every module the build in its address, so browsers keep the modules until the next update. The page's security policy allows this one inline script by its hash.
- ESLint checks the page's scripts in CI (`eslint.config.js`, the recommended rules). Its findings are fixed: unused variables and catch parameters, and errors thrown without the error that caused them. Node is still not needed to run the bot or the panel.
- New decision record: `docs/adr/0004-es-modules-and-import-map.md`.
- The panel's server code is split by feature: `panel.py` keeps the panel's state, the access checks, the route table and the command line; the handlers of each feature (login, accounts, chat, map, 7.62 list, market, ...) are in their own `panel_routes_*.py` module, shared helpers in `panel_core.py`. Nothing changes for the page or for `python -m wabot.panel` and `wabot-cli panel-user`: the same addresses, answers and headers (checked route by route, on the 48 screenshots and with a load test).
- The app keeps the panel under a typed aiohttp key (`web.AppKey`); the middleware and the background work read it from there.
- New decision record: `docs/adr/0005-panel-modules.md`.
- The page's styles are rewritten in four cascade layers (base, layout, components, tabs) with one file per place: `core/tokens.css` (the colours of both themes), `core/base.css`, `core/layout.css`, `core/components.css` and one file per tab. The 1.21.0 dashboard overrides, `small-phones.css` and the letter-spacing reset are merged into the rules they changed; `!important` is left only for hiding. The page looks the same (checked on the 48 screenshots and element by element in 133 page states).
- A disabled button no longer lights up when the mouse is over it.
- New decision record: `docs/adr/0006-css-layers-tokens-and-one-file-per-place.md`, which replaces 0003.
- The page's modules no longer do anything when they load: each one's start-up (its buttons, its saved settings) is an `init` that `main.js` calls in the same order as before, so the order of the imports no longer matters. A test checks that every module is started once and that none does work at load.
- The chat, the Pochven map and the chat sounds are each one object (`Chat`, `PochvenMap`, `SoundPlayer`) that keeps their state, instead of variables spread over several files and changed through setters. The page looks and works the same (48 screenshots and a click-through of the chat, sounds, GIFs, map pings, notes, kill marks and windows).
- New decision record: `docs/adr/0007-start-up-from-main-and-classes-for-state.md`.
- A tab whose script fails to load or to start no longer leaves a blank page: `main.js` loads each tab's own module on its own (`core/tabs.js`) and runs every start-up step separately, so the login form and the other tabs still work, as with the classic scripts of 1.29.0. The browser console names what failed.
- The eye in the password boxes darkens again while it is pressed.
- The Live tab asks for the ranking, the history and the killfeed beside the site board only when they may have changed: at once when the board shows another finished site or after a change of server, "View as" or login, otherwise once a minute (the killfeed every 30 s, like the kill marks on the map). The site board, both chats and the bot status come as often as before, so the chat is as quick as before. An open Live tab sends 47 requests a minute instead of 90; a page in the background still sends only the chat checks.
- The panel does much less per request: it reads the logged-in account instead of copying all accounts up to nine times (half of its time at 200 open pages), works out who may press Site bugged only after an account or role changed instead of on every Live refresh, finds the open site through the status index instead of reading every site a system ever had, and reads the shared ranking and history once when many pages ask at the same moment.
- Load test on one core: 200 open Live tabs were at the limit (about 300 requests a second, p95 630 ms); now 400 open tabs, twice the accounts the panel allows, are answered in 3 ms at the 95th percentile, and the server handles 1,200 requests a second.
- New decision record: `docs/adr/0008-one-panel-process.md`: the panel stays one process, with the measurements and when to look at it again.

## [1.29.0] - 2026-12-18

Kills on the Pochven map.

- Systems with kills from zKillboard get a small mark: how many kills and how long ago. A gang (3+ kills in 10 minutes or 8+ pilots on one kill) shows in amber with the number of pilots and pulses three times. Marks turn grey after 15 minutes and go away after the chosen time.
- The new Kills button next to "Notes on map" (or the K key) turns it off. Its menu: all kills or only gangs, keep 15/30/60 minutes, pulse, a sound for gangs (off at first), hide our own alliances' fights. Saved per browser.
- Clicking a system shows its kills: numbers, a time line from the first kill to now, what the attackers fly and who they are, and the kills (a click opens it on the Killboard).
- Share puts a card about the fight into the map chat, with a short note and the same quick answers as pings. On Discord it shows as a card with links to the map and the battle on zKillboard.
- Quick answers under map pings and Discord reactions now go both ways: 🚀 on Discord is "On my way" on the site, and the bot reacts for the answers given on the site.

## [1.28.0] - 2026-12-18

Code clean-up, first part. The page looks and works exactly as before (checked on 48 screenshots: every tab, light and dark, desktop and phone).

- The page's one 4,000-line script and 600 lines of styles are split into files: shared code in `core/`, one folder per tab in `tabs/` (map, chat, 7.62 list, ...), each with its scripts and styles.
- A test fails when a name is defined twice in the page's scripts or a script asks for an element the page does not have.
- New `docs/architecture.md` (how the bot, the panel and the page fit together) and `docs/adr/` with the first three recorded decisions.

## [1.27.1] - 2026-12-18

- Ships from a new EVE patch showed as a number (#95630) on the Killboard and the 7.62 list. A ship or item the item list does not know yet is now named by ESI once and kept.
- The server downloads CCP's item list again every week, so new ships and items also show in the Market search.

## [1.27.0] - 2026-12-16

Bug fixes and hardening.

- Cancelled timers (spam or mistakes) no longer count in Live, History, Ranking, crab badges or Intel, so the panel and /rank agree.
- Faster pages: accounts, settings and options are read once per change, Ranking and History are shared for 5 seconds, new database indexes (upgrade to version 6, the old database is kept as a copy), online pictures are reused, hidden browser tabs stop reloading tables.
- Chat with Discord: a deleted webhook is made again, one failing channel does not stop the others, photos from Discord no longer go missing, web messages show where links go.
- GIF favourites follow a renamed account and are removed with a deleted one.
- A payout time typed up to 3 minutes ahead counts as today.
- An error in the 7.62 list check no longer stops the bot.
- Intel counts and dates follow the page language. The link to another app on the same server is gone.
- Ops (OpsBoard 0.4.0): a failed answer is shown in red and retried instead of made-up "all OK" numbers; a widget with odd data no longer blanks the page.
- Passwords use stronger scrypt settings; older hashes are replaced at the next login.
- The site address comes from the server settings, not from request headers. Moderators cannot change the 7.62 list or no-Discord rights.
- install.sh: firewall on, panel never on every address, daily security updates, Caddy from its own repository, SSH with keys only (when root has a key), the export package is deleted after the install, and a full backup every night in /var/backups/wabot.
- CI: Python 3.13, dependency audit, Dependabot.

## [1.26.5] - 2026-12-15

Home: the numbers of a role with Live no longer stay on the page when the view changes to a role without it (View as, or another account in the same window).

## [1.26.4] - 2026-12-15

Chats: coming back to the tab always lands on the newest message (it used to stop at the first unread one or at the old reading place) and stays there while pictures load.

## [1.26.3] - 2026-12-15

Ops: Online now shows the profile pictures from the site instead of letter circles (OpsBoard 0.3.1).

## [1.26.2] - 2026-12-15

Chats: a button to jump to the newest message shows whenever the chat is scrolled up.

## [1.26.1] - 2026-12-15

Statistics: Month is a calendar month (EVE time) with buttons to go back month by month. The GIF window says clearly when the search has no key yet.

## [1.26.0] - 2026-12-15

GIF picker in the Live and Map chat: search KLIPY (key under Settings, kept on the server), send a GIF to the chat and to Discord, star GIFs as favourites in the picker and in the chat.

## [1.25.4] - 2026-12-15

Statistics periods are named 7-day average, Month and All time.

## [1.25.3] - 2026-12-15

- Chats on Discord, GIFs from Discord's search (Klipy): the bot waits for Discord's preview a second time when it is not there yet, also takes Klipy's moving WebP picture, and writes to the bot log what the preview held when no picture could be kept.

## [1.25.2] - 2026-12-15

- Chats on Discord: GIFs from Discord's GIF search show as GIFs on the web again. Discord moved its search from Tenor to Klipy and Giphy; a Klipy link has no file address in it, so the bot now reads the file from Discord's own preview of the link (two seconds after the message) and downloads it under the same limits as before. A GIF link that stays a link is noted in the bot log.

## [1.25.1] - 2026-12-15

- The running version is written next to the light / dark button (on phones: on Home).

## [1.25.0] - 2026-12-15

Layout fixes:

- Map: the Send button of the map chat in the side panel is whole again (the message field has its own row there). On a phone, full screen gives the whole screen to the map. On windows up to 1300 px wide the map windows start docked in the side panel instead of floating over the systems (your own choice in Windows is kept); the legend hides in a low window.
- Home: after switching the server or the previewed role, the week's numbers are read again at once instead of showing the other server's for a minute.
- Phones and tablets: the 7.62 table turns into cards up to 860 px, tables in Account stay on one line and scroll sideways with a shadow at the cut edge, market status pills and prices no longer break in two, long names without spaces wrap.
- Light theme: loss and final blow frames and the damage bar are red, not indigo; the "@" counters are readable. The counter at the logo sits on its corner, counters in the icons-only sidebar show their number, and the icons have tooltips.
- The login page no longer scrolls, an unknown address opens Home, the active sidebar entry is scrolled into view in a low window, Top pilots no longer stretches to the height of its neighbour.
- Tests: the Discord rate-limit tests no longer fail now and then on Windows, where the clock's float rounding could put the wait a hair over the limit.
- README: web panel screenshots of Home, Live, Map and Ranking and the short GIF show the new look, all on made-up demo data.

## [1.24.1] - 2026-12-15

- The crab badge shows only in the Live chat, not in the map chat.

## [1.24.0] - 2026-12-15

- Chats on Discord: reactions go both ways. A reaction given on Discord shows on the same message in the web chat with the person's name (a linked account counts once), also emoji the panel does not offer itself; those can be joined on the web. A reaction given on the web shows on Discord as one reaction from the bot, which stands for everyone on the web. `o7` on the web is the salute emoji on Discord. Server (custom) emoji are skipped.
- The bot needs the Add Reactions and Read Message History permissions in the chat channels.

## [1.23.0] - 2026-12-15

- Live chat: the three pilots with the most sites this week (the Ranking tab, This week) wear a crab badge with their place next to their name, in gold, silver and bronze. It follows the linked Discord account or the Trusted+ account, also for messages that come from Discord, and is read again every 5 minutes.
- Live: the Top pilots card shows two lists, today and this week.

## [1.22.0] - 2026-12-15

- Chats on Discord: a GIF sent on Discord shows as a moving GIF in the web chat instead of a link. This covers GIF files, GIFs from Discord's picker (Tenor), Giphy links and links to a `.gif` file on Discord.
- How it is kept safe and light: the bot downloads the GIF itself (only from Discord, Tenor and Giphy, also after a redirect, at most 6 MB, 15 seconds) and the panel keeps it like a chat photo: checked by its first bytes, comments and hidden data removed, deleted after 30 days. The page loads nothing from other sites, so nobody's address reaches Tenor or Giphy. Pictures load only when scrolled into view and are cached by the browser. A bigger GIF stays a link.
- Phones: the Blocked logins table scrolls sideways instead of overlapping. Map with docked windows on a narrow window: the map and the side panel line up again.

## [1.21.1] - 2026-12-15

Layout fixes for the new look:

- Map: with "Floating windows over the map" off, the map collapsed to a thin strip (the sidebar colour had taken the name of the side panel's width). Full screen covers the screen again in floating mode. A notice no longer covers the map toolbar.
- Light theme: readable text in the bot log and the activity log, on secondary buttons (Restart, Log out, Copy code...) and on the selected system of the map; warnings (LOSS, Banned, Stop, wrong password, hostiles) are red again instead of the accent colour.
- Phones: Home numbers and tiles, market cards and wide tables no longer run past the edge (tables scroll sideways), the chat Send button stays on the line of the message box.
- 7.62 list: long pilot names end with "..." instead of running over the next column; under 1400 px the forum list sits above the table so the columns are not cut.
- Sidebar: the menu no longer slides under the logo or the theme button on low windows; unread badges are pills; the open Bot and Settings entries are white.
- Mentions are highlighted on every message, not every second one; round rank badges; sound and check boxes use the theme colour.
- Ops: its sidebar is the same menu as the rest of the panel (the "O" tile is gone), and light / dark is shared with the panel.
- Live: the site card is called World Ark Sites.

## [1.21.0] - 2026-12-15

- New look for the whole web panel, in the style of the Ops dashboard: a sidebar menu on the left instead of the top bar (icons only on narrow windows and on the Map page, so the map keeps its width), rounded cards, plain-case headings and a light theme next to the dark one. The switch is at the bottom of the sidebar (on a phone: a round button on Home) and is remembered in the browser. The map, the bot log and the site banner stay dark in the light theme.
- Home greets you and shows four numbers above the tiles: sites done today, sites this week with a small chart, ISK this week and the busiest hour (the last three for roles that see Statistics).
- The sidebar also has Home and, for admins, Ops.
- Only the look changed: pages, buttons, the map and the chats work as before.

## [1.20.2] - 2026-12-15

- Ops dashboard: the icons in its sidebar did nothing. They now open the panel's pages: Home, Live, Map, Killboard, 7.62 list and Settings.

## [1.20.1] - 2026-12-15

- Ops dashboard: events from an earlier day show their date under the time (the list is newest first, so "09:53" under "20:18" was from today and "19:53" after it from yesterday, which looked mixed up).

## [1.20.0] - 2026-12-15

- New admin tile **Ops** on Home: a dashboard of the server, the site and its services at `/ops/`, for panel admins only. It is the [OpsBoard](https://github.com/EasyK0/OpsBoard) page built into the panel, and the cards can be moved, resized, added, removed and renamed (the layout is kept in the browser). Light and dark theme.
- What it shows, refreshed every 5 seconds from the new admin-only `/api/ops`: CPU, RAM, disk, load and uptime of the VPS; the site's response time (through Caddy); visits and logged-in people per day for the last 7 days; logins (from the activity log) and chat messages per day; who is on the site now; errors in the last 24 hours (bot log ERROR lines and panel answers with HTTP 500); the last activity-log entries and bot errors; the state of the `wabot`, `wabot-panel` and `caddy` services and of another app on the same server; and how many days the HTTPS certificate has left.
- Disk use is counted like `df` and also works on Windows (the desktop panel).
- Visit and people counters are kept for 14 days in `ops-stats.json` in the panel folder. No new libraries; nothing is sent anywhere.

## [1.19.3] - 2026-12-15

- Security updates: aiohttp 3.14.3 → 3.14.4 (17 advisories), multidict 6.8.0 → 6.9.1 (1 advisory) and filelock 3.32.7 → 4.3.0 (40 advisories). `pip-audit` finds nothing left in `requirements.txt`. Updating the server reinstalls them.
- Messages sent straight to Discord carry the User-Agent Discord asks bots for (`DiscordBot (https://github.com/EasyK0/WaBotEve, 1.19.3)`) instead of `Wabot/1.0`.
- Tests: on a Python without Tk (a Linux server, say) the desktop tests are skipped instead of the whole run stopping at `import tkinter`.

## [1.19.2] - 2026-12-12

- 7.62 list, all pilots table: a long pack name (like "Caldari Citizen 2115348426") no longer runs into the corporation column. The pack is in normal letters and the hunting area goes under it when there is no room. Ship names no longer break in the middle of a word, and long corporation names end with "…" (full name on hover). Column widths rebalanced so "days ago" fits.

## [1.19.1] - 2026-12-12

- 7.62 list, all pilots table: rows are compact again. Owner on one line, pack and hunting area on a small second line (it was three lines), fixed column widths, and links are no longer underlined until you point at them.
- Phone: the all-pilots table no longer runs off the right side. Each pilot is a card (pilot and status, owner and last seen, corporation, ship and TZ), and the column headers stay as sort buttons.

## [1.19.0] - 2026-12-11

- 7.62 list: an owner's page has a new look. A banner on top shows the owner, their status, number of packs and where they hunt, with pilots, last seen and peak hours as big numbers. Under it each pack has its own table (pilot, corporation, ship, peak, last seen), newest first. Admins and editors can drag a row onto another pack to move the pilot.
- The forum post text with the pack buttons (mark banned, remove empty pack) is still there, folded under the tables.
- Phone: the owner list is hidden while an owner is open, and the pack tables drop the corporation and ship columns so nothing runs off the screen.

## [1.18.0] - 2026-12-11

- Web panel: the top bar is back, as an icon bar. Every page has its icon and name in the header (Bot and Settings for admins), the open page is underlined in red and the Live and Map chat counts show on their icons. On narrower screens the bar gets its own row under the header.
- Phone: a bar at the bottom of the screen with Live, Map, Killboard, 7.62 list and More. More opens the Home tiles with all pages.
- Your name in the header opens Account. The Home tiles stay as they were.

## [1.17.6] - 2026-12-10

- Chat on Discord: messages from the web panel no longer get a "(web)" tag after the name. Everyone shows under their plain panel name.

## [1.17.5] - 2026-12-10

- Fix: a web message from an account linked to Discord could show the default Discord avatar on Discord. The bot keeps no member list, so a pilot it had not seen lately was missing from its cache. It now asks Discord for that pilot's avatar, at most once a day per pilot.

## [1.17.4] - 2026-12-10

- Server install: the Caddy site of the public panel now imports `/etc/caddy/wabot-site.d/*.caddy`, so other apps on the same domain keep their settings when WaBotEve is updated.
- Home: admins get a tile that opens another app on the same server.

## [1.17.3] - 2026-12-10

- Avatars both ways: a chat message copied to Discord now shows the picture the person chose on the web panel (an uploaded picture or the default one). Accounts linked to Discord that did not upload a picture keep their Discord avatar. Discord loads the picture from the public panel at `/pub/avatars/<random name>`, which needs no login. Only uploaded pictures are served there, and only by their random file names.
- Someone writing in a Discord chat channel without a panel account now shows with their Discord avatar in the panel chat instead of a default picture. The bot saves it at most once a day and removes it after 30 days without messages.

## [1.17.2] - 2026-12-10

- Fix: a chat channel set on a server without a site board (for example Map chat on a second server) was ignored by the bot, so those messages never reached Discord. Every server of the bot can now carry a Live or Map chat channel.
- The bot log says when a chat message has no Discord channel to go to.

## [1.17.1] - 2026-12-10

- Map chat on Discord: the Map chat can now be shared with its own Discord channel too (**Map chat channel ID** in Settings). An intel ping goes over as one line, for example **🚧 Gate camp** · Kino → Otela ×5, and clearing the pings in a system removes them on Discord as well. Messages written in that channel show in the Map chat.
- Settings: each Discord server card is split into clear parts: name and features, **Site board** (board and reminder channel, the three roles, /timer), and **Chats on Discord** (Live and Map chat channels). Shorter labels, hints inside empty fields, and the server cards and admin alerts come first, before the 7.62 list and payouts.

## [1.17.0] - 2026-12-10

- Live chat on Discord: the web panel's Live chat can be shared with a Discord channel, both ways, through the bot. Set **Live chat on Discord (channel ID)** per server in Settings (or the launcher's Site board page) and restart the bot; empty keeps it off. It needs its own channel, not the board's.
- Messages from the panel are posted through a webhook under the person's name, with their Discord avatar when the account is linked; accounts without a Discord link (Trusted+) show as "Name (web)" (removed in 1.17.6). Photos go as images, a reply as a short quote, and @name pings the linked person on Discord. @everyone and roles never ping.
- Messages from Discord show in the Live chat: a pilot who used /link shows as their panel account (so @mentions, sounds and push work), anyone else with their Discord name and a small Discord tag. Photos up to 2 MB are copied in without EXIF/GPS, other files come as a link.
- Edits and removals follow both ways. Messages from muted accounts, bots and webhooks are not copied. With more than one server set, a message from one Discord channel is copied to the others too.
- The bot needs **Message Content Intent** switched on in the Discord Developer Portal (Bot page) and **Manage Webhooks** in the chat channel. Switch the intent on before setting the channel: without it Discord refuses the bot's login.

## [1.16.0] - 2026-12-10

- Web panel: a Home page with tiles replaces the row of tabs at the top. It opens after login and shows one tile per page the account can see (Live, Map, Ranking, History, Killboard, 7.62 list, Statistics, Market, Skill plans, Account), with a line on what each page is for; admins get Bot and Settings in their own Admin row. The Live tile says where the site is now, and Live and Map show their unread chat count.
- Web panel: the header is now only the red triangle, the bot status and your name. Clicking the triangle goes back Home, and it carries the unread chat count. **Log out** and the page size buttons (A− 100% A+) moved to the bottom of the Account page. The tabs no longer run under "View as" and the size buttons on narrower screens.
- Home page texts in Russian and Chinese.

## [1.15.1] - 2026-12-09

- README: a Web panel section (Live and its chat, Map with intel pings, push notifications, the 7.62 list, languages) with a screenshot of the Map tab on demo data; the test count and the CI systems are up to date.
- docs/web-panel.md: Live chat, Map, intel pings and quick answers, sounds and push, languages, avatars and the roles (user, user+, trusted, editor, trusted+). docs/site-board.md: Site bugged and the current database version.

## [1.15.0] - 2026-12-09

Everything planned as 1.11.0 to 1.15.0 comes in this one release: admin alerts, the site board, the web panel with its tabs, map and chat, and the 7.62 list.

- Security: `/timer` refuses a new timer while the same member already has one waiting for its reminder, and a server can have at most 3 waiting timers, so one member cannot queue a pile of @everyone pings.
- New `/cancel-timer` for server administrators: without an ID it lists the waiting timers, with an ID it cancels that reminder. A cancelled timer no longer counts in `/stats` and `/rank` (database migration 005; it keeps the site board's links to timers). A cancelled timer does not block a new report of the same site.
- Launcher: the sidebar footer shows the bot version and the time of the last successful ESI call (from the bot or the Market analysis page).
- 7.62 list, new packs (2026-12-04): when an owner starts another pack in the same corporation, its characters attack mostly with each other and at most with a few listed pilots. The daily check used to suggest (or add by itself) them to the owner's old pack. Now a killmail where 3+ unlisted characters of the packs' corporations attack and outnumber the listed pilots counts as their own; such characters are shown under **Possible new packs** (grouped by who flies together), never auto-added and never "likely" for the old pack. **Add as new pack** takes an owner and a name; every row's pack list also has **New pack…**. A pack made on the site is drawn under the forum post as "only on the site" until the forum has it. The check reads the killmails again once (scoring 4).
- 7.62 list, undo (2026-12-04): **Added on the site** lists characters put into a pack on the site with **Undo**; automatic ones get **Undo** next to Remove. Undo takes the character out of its pack (and any drag) and it waits on the list again as it was; the bot does not add it again by itself.
- 7.62 list, empty packs (2026-12-04): admins and editors (the 7.62 list right) can remove a pack with 0 accounts from the site (**Remove empty pack** in the forum post); the forum is not edited, **Show removed packs** brings them back and a pack that gets pilots again shows again.
- 7.62 list, banned players (2026-12-04): admins and editors mark a whole player banned on the site with **Mark player banned** at the top of their forum post: every pack, also ones added later; **Player not banned** takes it off (with the single-pack marks).
- 7.62 list, banned packs (2026-12-04): admins and editors mark a pack banned on the site (**Mark banned** / **Not banned** at the pack in the forum post); its pilots show as banned on the list and an owner whose packs are all banned gets 🚫. The forum is not edited.
- 7.62 forum post view (2026-12-04): a site-made pack no longer vanishes when a forum pilot is dragged into it. The post's descriptions follow the list: accounts and packs counted again, favourite ships from the pilots' ships, and each pack-list line written from its pilots (count, corporation and "now mostly in" when they moved, peak, last seen, banned/inactive), with site-made packs added.
- 7.62 forum (2026-12-04): only the post author's messages are read from a forum post; replies of other people no longer show up in the pack list.

- Site bugged (2026-12-03): a site that broke in the game can be taken off the board with **⚠️ Site bugged**, on Discord (its own row under the site ping) and on Live (its own line under the site buttons). The first click only asks; **Yes, it is bugged** closes the site with nothing recorded (like Gone, same rules: an open site anyone, a run only its pilot or a moderator/admin), removes the ping and posts an unpinged notice in the board channel. Live shows "Last site marked bugged" for up to 3 hours, until the next site is reported or finished. Only Trusted and higher (Trusted, Trusted+, Editor, admins; any role that sees every tab) can mark a site bugged: on Live the button shows only for them, and on Discord the pilot must have linked a panel account with such a role (the panel keeps the list in site-bug-rights.json); Discord moderators always can.

### Web panel, site board and admin alerts

**Web panel (Linux server)**
- A web page next to the bot: bot status, start / stop / restart, live log, servers and features, site board settings and the admin ID for alerts.
- Reachable through Tailscale only, or publicly over HTTPS (`install.sh --public`, automatic certificate).
- Every person has their own login. Panel admins add and remove accounts and see an activity log of logins and changes.
- Pochven look, in English. Everyone sees Live (what the Discord board shows: site in progress, respawn countdown, done today), Ranking (today / week / month / all time, per system), History, Killboard, Market (the last market report) and Intel (run time, wait for a runner, respawn pickup, sites reported and done per day, ISK per site / day / pilot, busiest hours, daily trend).
- Anyone can create an account on the login page; by default an admin approves it first (Account → Sign-up: approval, invite code, open or off).
- Market → My watchlist: every account follows its own items (search the EVE catalogue) and picks the history period (7, 14, 30, 90, 180 or 365 days) for the sell-timing verdict, with low/high, position, trend, volume, best weekday, instant vs listing and a price line.
- Only panel admins start / stop the bot, read the log, change settings, set ISK per site and manage accounts; other accounts only look.
- Killboard: our own zKillboard for all of Pochven (victim, final blow, value, attackers with ships, weapons and damage), plus a 7.62 tab with the kills and losses of the chosen alliances.
- Live shows the one shared site of Kino, Niarja and Archee instead of three separate ones; respawn pickup in Intel counts from the last respawn in any of the three.
- Site board from the web page: link your Discord account once (`/link CODE`, code from Account → Discord), then report, take, finish (with the payout time), release or clear the site on the Live tab, from a phone too. The bot acts as the linked Discord user, exactly like its buttons.
- Role Trusted+: everything Trusted sees, and the site buttons on Live work without linking Discord. The bot posts the report, the run and the finished site on Discord under the pilot name from Account (the login by default), as if a Discord account were linked. Admins can give this right to other roles too ("Site buttons without Discord").
- Live has a chat for everyone who sees the Live tab. Messages stay on the server (last 500), so a refresh or another device shows the history; panel admins can remove a message.
- Live chat: photos (📎 or paste a screenshot) and an emoji list. The browser makes a photo smaller (about 1600 px) before sending, so the server only stores it; at most 2 MB, JPEG/PNG/WebP only, removed after 30 days, the folder never passes 2 GB.
- Live chat: emoji like on Discord: type `:` and part of a name (`:fi`) for suggestions (arrows, Enter or Tab), or a whole `:fire:` to get 🔥.
- Live chat: the Live tab shows how many messages are new (amber "@" when someone wrote your name), also from other tabs; the page title shows the count too.
- Live chat: `@name` (with suggestions after `@`) highlights the message for that person and plays a short sound; with 🔔 Notify me the browser also shows a notification.
- Live chat: reactions (👍 🔥 o7 😂 ❤️ 👀 💀 ✅, pressed again to take back), replies with a quote of the message, and editing or removing your own message in its first 5 minutes.
- Live chat: "Online on Live" lists who has the Live tab open (last 30 seconds).
- Web page: the red triangle from the header is the browser tab icon.
- Accounts: an admin can rename an account (Rename next to it). Its role, password, Discord link, watchlist, chat messages and reactions move to the new name and it stays logged in; a Trusted+ pilot keeps its board stats, and the old name cannot be given to a new account.
- Web page: new tab Skill plans with the EVE Remap Planner (loaded from GitHub Pages only when the tab is opened; it runs in the browser, so the server does no extra work). The Intel tab is now called Statistics.
- Web page: new tab Map (first draft): all 27 Pochven systems of Krai Perun, Svarog and Veles with their 30 gates, drag to move, scroll or pinch to zoom, full screen or its own window for a second monitor. Click a system to see its gates and pin a note (Hostiles, Caution, Friendly, Info) that stays 1, 3, 6 or 24 hours or until removed; everyone with the map sees the notes at once. Authors remove their own notes, admins any. Map is a role tab. Role User sees the bare map (no notes); the new built-in role User+ has everything User has plus the map notes; Trusted, Editor, Trusted+ and roles saved before see the map with notes (right "Map notes").
- Web page in English, Chinese and Russian. The language comes with the invite code (or the shared sign-up code) an admin makes, invite links open the page in that language, and everyone can change it under Account → Language; admins can set it per account. Translations use EVE player slang. Chat messages and notes stay as people wrote them.
- Map chat: a chat on the Map tab like the one on Live (photos, emoji, replies, @names), for roles with the map notes. 📡 Ping sends one of 17 intel pings picked for Pochven rules (no cynos, no capitals: fight, hostiles, gate camp, bubbles, tackled, reinforcements needed, site taken by hostiles, …) for a system, with an optional count, or one of 6 general pings for the whole map (fleet forming, undock now, get on comms, reship, stand down, FC ping). Everyone reads a ping in their own language and hears a sound; the system blinks on the map for 5 minutes and keeps the ping mark for 20. Anyone on the map can remove a ping or a map note.
- Map: system and Krai names as the EVE client shows them in the page language (Chinese client names; the Russian client keeps Latin system names and translates the Krai). System names typed in chats or notes in any language are shown in the reader's language and open the system on the map.
- Web page: icons on the tabs, map buttons, note types and chat headers.
- Web page: page size A− / A+ in the header (70-160 %), a drag handle to make the panel next to the map wider or narrower and one under the chat to make it taller (double-click resets); kept in this browser.
- Accounts: renaming an account also moves its messages in the map chat.
- Map: right-click a system (long-press on a phone) for a menu that pings it at once, with an optional count, or opens it to pin a note.
- Map: "Clear the pings here" in the right-click menu (and 🧹 in the system panel) removes every intel ping about that system at once, e.g. after a fight; anyone on the map can.
- Map: windows like Wanderer. System, map chat and notes float over a full-size map: drag a window by its bar (it snaps to edges and other windows), resize it from the corner, fold it (–) or hide it (×). The Windows menu shows hidden ones, switches back to the docked side panel, or resets the layout. Kept per browser; phones keep the panel under the map.
- Every password box (log in, sign up, change password, new account) has an eye button that shows or hides what you typed.
- Map: the map fills the whole window under the menu, edge to edge (no frame or page margins), like Wanderer; messages float on top instead of pushing it down.
- Accounts: the editor role is now a moderator (new role right "users"): it approves, renames and removes accounts, gives roles and changes what each role can do. Admin accounts, sign-up, invite codes, the bot and settings stay admin only.
- Login: wrong passwords now wait longer each time (30 s, 1, 3, 5, 10, 15 min after 5 wrong per address or 10 per account); one more blocks it until an admin unblocks it under Account → Blocked logins, and the admin gets a Discord DM from the bot. A good login resets it.
- Chat: like Discord, a message shows only your 3 most used reactions; the smiley button (☺+) opens all of them.
- Avatars: everyone has a round picture in the chat, the online list, the header and the account list. Your own upload comes first (Account → Avatar, cut to a square), then your Discord avatar (the bot saves it after /link and refreshes it daily), else one of 12 Cartel triangle emblems, always the same per account. Moderators and admins can reset an uploaded picture. Uploads must really be PNG, JPEG or WebP (checked from the bytes, at most 512 KB and 1024 px), metadata and anything after the picture is cut off, files get random names and are served only as pictures (nosniff, sandboxed, never as a page); at most 10 changes an hour.
- Map: the note text under a system is white (bold, with a dark outline), so it is readable on the dark map; before it took the colour of the note kind and red was hard to see.
- Chat: a message starts with the avatar, then the name, then the time.
- Phones: the Map tab opens scrolled to the map with the map chat (and its input) right under it on one screen, no full screen needed; the map is shorter there, the legend is hidden and the menu bar no longer sticks to the top on small screens.
- Chat sounds and notifications: @your name plays a short chime, Fight, Need help, I'm tackled and Reinforcements needed on the map play an alarm (other red pings beep three times), on every tab. Fixed: the sound often stayed silent because each beep made a new sound player before the page was clicked; one player is now kept and unlocked by the first click. Also fixed: when the open tab could not load its data, the chat (and its pings) stopped being checked. With 🔔 on, the browser also gets these as push notifications with the system sound when the page is minimized or closed (phones and PCs; iPhone after Add to Home Screen). Pushes carry no text (the page's worker asks the panel with your login), go only to the known browser push services, skip you while the page is on screen, and logging out takes the browser off the list. New dependency: cryptography (for the push key).
- Chat: 🔔 Sounds opens sound settings for this browser: @your name (chime), Fight / Need help alarm, other pings (beep), every new message (soft tick, off by default), volume, a sound test and "Send me a test notification" (a test Fight push only to your own browsers, so you can check it with the page minimized). It also says when the site's notifications are blocked in the browser. Your own messages and pings never ring for you. Fixed: the Live tab stopped checking the chat (and its pings) when its other data failed to load. The 🔔 is also next to the chat input (📎 📡 🔔), because the map's chat window hides the chat title with the first button.
- Chat: the online list shows everyone who has the page open, on any tab (Live, Map, Ranking…), the same list in both chats, headed just "Online"; before it showed only people looking at that chat right now. Someone leaves the list about a minute after closing the page.
- Map: Gate camp and Bubbles on the gate can sit on one gate (for example Kino, gate to Otela) instead of the whole system. Right-click a gate line (the end nearer the system you mean), or right-click a system and pick the gate, or choose the gate next to the system in the 📡 ping box. The gate line turns red with the ping on it, the chat shows "Kino → Otela", and the notification too. Only real gates are accepted; general pings no longer take a system.
- Chat: switching tabs keeps your place: the chat opens at the first message you have not read, under a "New messages" line, or at the very bottom when everything is read. Before it opened slightly above the bottom, and a new message rebuilt the list and could move what you were reading.
- Accounts: a removed account takes its Discord link and unused /link codes with it, its chat messages and map notes stay but belong to nobody who can log in, and its login is kept from sign-ups for 30 days; when an admin gives the login to someone new, that account gets its own board ID, so it never inherits stats. A role that is gone opens no tabs (before: full Trusted), and roles still given to accounts or invite codes cannot be removed (the panel says who has them); a code for a role that no longer exists is refused. Wrong passwords: an account only ever waits (at most 15 minutes) and is never blocked, so nobody can lock out an admin by guessing from many addresses; a browser that logged in to the account before skips those waits; an address is blocked for a day instead of for good; IPv6 addresses count per /64. Sign-up checks everything before an account is written and every try counts (per hour), so a broken request cannot make accounts; a list or object sent instead of a word gives a clear error instead of a server error. Each account keeps at most 20 logins. Password checks run off the main loop, the audit log cannot get fake lines and rotates at 2 MB, View as cannot change anything, and a wrong current password when changing it counts like a wrong login.
- Map: right-clicking a gate ping (the round marker on a gate line) or the gate line opens the gate menu, which can clear the pings on that gate (both ends). Before, the marker took the right-click and nothing opened.
- Push: each push now carries the ping or @mention itself, encrypted so only that browser can read it (Web Push standard, RFC 8291); there are no more empty wake-ups, and if a push ever comes without anything to show, a short "New activity in the chat" note is shown so phones keep the permission. Browsers send their keys the next time the page is open (older ones still ask the panel). A fight gives one notification per system and ping kind that counts up ("(3×)") instead of a pile; the open page no longer shows its own copy when the push brings it. Pushes go out all at once with one connection. A subscription ends with the login it was made with (logout, password change or reset, expiry), a new login in the same browser takes it over, a replaced server key renews it on the next visit, and the key is only made again when its file is really missing. Only fcm.googleapis.com is used of Google. Limits: 20 chat messages a minute per person (both chats), and the same red ping about the same system (and gate) once every 10 seconds per person.
- Map and phone: the map chat's Send button is always visible (the text box shrinks and the buttons wrap to a second row in a narrow window; the chat window is at least 300 px wide); on a phone the map, the 7.62 list and the account tables fit the screen or scroll sideways instead of being cut off. One failed request while logging in no longer leaves a dead page: the timers start first and each start-up step retries by itself; a double click on Log in logs in once. The open tab is kept in the address (#map, #account…), so F5 stays there. The reaction menu stays open when a new message arrives. "Online:" is translated, and changing the language while logged in reloads the page so the map changes too. A new device starts with the chat read instead of "150 new", and the ping menu no longer opens the phone keyboard.
- Map chat: quick answers under every ping, fitted to the ping (2026-12-02): Fight 🚀 On my way / 🎯 Sending tackle / ❌ Can't come, Need a scout 🔭 Sending scout / ❌ Can't come, Site here 🏴 Taking the site / 🛡️ Coming to help, Gate camp ↩️ Avoiding it / 🚀 / 👀 Checking, Fleet forming ➕ Joining, Get on comms 🎧 On comms, Reship 🔧 Reshipping, Get out / Dock up / Clear 👍 Got it, and so on. Everyone can answer, also the one who pinged. One answer per person (another one changes it, the same again takes it back), everyone sees who answered what, in their own language. The one who pinged hears a chime and gets a short line at the top ("🚀 mira: On my way"), or a notification when the page is minimized.
- Web page: after an update on the server every open page reloads itself within about 10 seconds (it waits while someone is typing a message, and reloads at once when the page is hidden), so nobody has to press F5. Pages opened before this update still need one F5.
- Logging in: parallel wrong passwords are counted one by one, so a burst can no longer slip past the waits; when many logins are checked at once the panel answers "busy, try again" instead of slowing down for everyone. An account someone keeps guessing makes only new browsers in new places wait (at most 15 minutes, forgotten after an hour without guesses); browsers and home addresses it logged in from before get straight in, and an admin can end the wait under Account → Blocked logins. A good login only clears the address's wrong tries when they were all for that account. Login alerts to the admin come at most once an hour. Sign-ups count per IPv6 /64 and at most 20 an hour in total; after 50 wrong invite codes in an hour codes stop for the hour and the admin is told. Wrong current passwords when changing the password are counted for the account (one at a time) and no longer block the address for others. A new password (own change or admin reset) forgets the remembered browsers and ends the other logins, also for an admin resetting their own. One browser stays known for every account used in it. Logging out works with an expired login too, and setting a password no longer holds up the page.
- Web page: a notice no longer scrolls the page to the top; when the top of the page is out of sight it floats over the screen for a few seconds (tap to close). After an update the "page was updated" line shows once, and an unsent chat message survives the reload (also when the phone is locked or another app is opened). A half-written map note holds the reload back. Answers to your pings are not shown again as new after switching accounts in the same tab, and a page opened just before an update reloads too.
- Map on phones: a long press on a system or gate opens the ping menu on every phone, iPhones too, and lifting the finger no longer presses a button in it; a tap on a gate-camp marker opens that gate's menu (with Clear). The markers are easier to hit and the answer buttons under pings are taller on touch screens. The map keeps the toolbar's height free at the top, so Kino is no longer under the Notes button on short screens. Live and map chat go back to where you were reading when you return to the tab and nothing new came in.
- Chat: photos count in the 20-a-minute limit with messages (and at most 100 MB of photos a day per person); quick answers at most 10 a minute, and changing an answer back and forth sends the pinger one notification a minute, not urgent, and none for pings older than 6 hours or to someone who lost the map. At most 5 red pings in 30 seconds per person, and at most 10 clears a minute. A muted account can no longer clear or remove pings or pin map notes. Two accounts cannot use the same board name (or someone else's login). Who an @mention meant is kept with the message, so a later rename does not change it. Clearing a system leaves the gate camps on its gates (they have their own Clear), and two gate camps in one system give two notifications. The map chat needs the map itself, not only the notes right. Messages of only invisible characters are refused, removing your own message is no longer logged as moderation, and the answer counter goes past 20.
- Safe files: the panel's and the 7.62 check's own files keep their last good copy (.bak); a damaged file is read from that copy and kept aside as .broken instead of being overwritten, so the map notes, the chat and the automatically added 7.62 characters are no longer wiped by one bad write. A map note with a broken end time no longer breaks the map for everyone, and when there are too many notes the ones that end anyway go first, permanent ones last. A killmail ESI did not return is read again at the next check (a pilot seen only there is no longer missed), a broken answer from ESI no longer stops the whole check, and a failed check is tried again the same day after 30 minutes, 1 and 2 hours. Saving ISK per site keeps the LP (and the other way round), and 1.500 is read as 1500 like 1,500. Disk errors while saving the chat or the notes are written to the log.
- Statistics and bot: Ranking for a day, week or month counts the sites paid in it, like Live, History and Intel, so a Done clicked the next morning no longer lands on another day; admins' corrections only change the all-time ranking. Ranking and Intel show the same (newest) pilot name, Intel never shows a row without a name, 7d and 30d charts include the first part day, per-day numbers of a new bot divide by the days it has really run, and Intel says ISK is at today's payout. Intel is fast on a year of data (one read of the respawns instead of one per site) and the same numbers are shared for a minute. The bot writes a heartbeat: site buttons say the bot is off instead of queueing requests that pile up, and a 7.62 check the bot did not finish is not shown as running. A /link code links once, also after Unlink. Two people saving their market watchlist at once both keep it; failed market lookups wait a minute and lookups are limited per person. Start / stop / restart takes one request at a time. Only an admin switches 7.62 automatic adding, others can ask for a check at most every 30 minutes, and the hand-added 7.62 list is capped like the others. Web pilots (web:<login>) can be corrected in the statistics editor. The killboard no longer fails on an empty saved list.
- Web safety: security headers on every answer (also errors), the page script moved to app.js so scripts no longer run inline, a crash in a handler gives a plain 500, odd numbers and deep JSON are refused, the status for non-admins shows only the version, push sign-ups only from this site, a 403 from every push service keeps the subscriptions, pushes stop after a login ends, the log view notices a rotated log, the audit log is in UTC, photo-only mentions and the fallback notice are translated.
- Web page: when the tabs do not fit in one row they wrap to a second row; before, Account and Settings could be hidden off the right edge.
- Logins can have capital letters and digits (unique ignoring case; logging in ignores case too).
- Live chat: panel admins can mute an account in the chat (🔇 on its message); it can still read but not write, react or send photos.
- Live chat photos: the server removes EXIF/GPS, XMP and text metadata from every JPEG, PNG and WebP before saving it, also for photos sent past the page; a damaged file is refused.
- Site board: Release on your own report, in its first 10 minutes and before anyone runs it, takes a misclick back on Discord and on the web page: the ping is removed and nothing is counted, as if the system was never pressed.
- Site board: panel admins (on the web page) and moderators (on Discord) can Release or Gone anyone's site and take back anyone's report at any time.
- Site board: a reported site no longer expires after an hour; it stays until someone clicks Claim, Gone or Done.
- 7.62 list, daily check: after 12:00 UTC (or on Check now) the bot reads the killmails of the packs' corporations and adds Corp now (moved pilots marked) and Last seen with the ship to the table; packs with no killmail for 30 days turn inactive. Characters flying in those corporations but not on the list appear for admins to Add to a pack or Ignore. Changes of the last 7 days are listed on the tab and sent once a day as a DM to the admin. The forum is not edited.
- 7.62 daily check: ESI and zKillboard errors (5xx, 420/429, dropped connections) are retried 3 times (3, 10, 30 s); characters' corporations are asked in batches of 250 and one failed batch no longer stops the check.
- 7.62 daily check: character IDs come from the panel's name cache first and the rest are asked 100 at a time (ESI answered 504 to 500 names); a failed ID or name batch waits for the next check instead of stopping it, and the error names the endpoint.
- 7.62 daily check: the panel says when a check is running or waiting to start, so an old error is not read as a new one.
- 7.62 list table: Status, TZ and Last seen stand right after the pilot; pack sits under the owner and a moved corporation under the listed one, so the table fits without scrolling sideways.
- 7.62 new characters: Add and Ignore are always visible; the pack list starts with the packs of the character's corporation and no pack is picked unless the killmails or the corporation point to one.
- 7.62 list has its own sub-tabs: List, Changes (last 7 days) and New characters with a counter.
- Roles get the right **Edit 7.62 list**: an account with it sees New characters and can Add, Ignore and Check now without being an admin. Built-in role `editor` = everything `trusted` sees plus this right; `trusted` does not have it.
- 7.62 new characters, less to click: the bot counts the killmails on which a character attacks together with a pack (2+ of its listed pilots) in the pack's ship. 5 or more: added to that pack automatically (Remove takes it off; a switch turns this off). 2 or more: *Likely alts* with the pack picked, Add all / Ignore all in one click. Everyone else of the corporations is folded away under *Others*. The first check after the update reads the killmails again with these rules.
- 7.62 list: a pilot renamed in EVE shows the new name (with "was <listed name>" under it), on the list, in the forum posts and on the Killboard's 7.62 tab. The forum does not have to be edited; the current names are asked from ESI again every 6 hours.
- 7.62 list: every pack shows where it usually hunts: its part of Pochven (Veles, Svarog or Perun; another region outside Pochven) and, less important, its most common system, from the newest 200 killmails the pack attacked on together (2+ of its pilots). Shown under the pack in the table and under each pack in the forum post view. The first check after the update reads the corporations' killmails again for it.
- 7.62 daily check: ESI is asked for 4 killmails at a time instead of 8, and after a 429 every request waits as long as ESI asks (Retry-After), so a full re-read is no longer slowed down by hundreds of 429 answers.
- Killboard: the killmail opens next to the list instead of below it. On a wide screen it stands on the right and stays in view while the list scrolls; on a tablet or phone it slides in over the list. Close it with ×, Esc, a click outside or a second click on the kill. Ship and weapon of each attacker are written under the pilot.
- Web page menu: on screens too narrow for one line the tabs get a row of their own under the name and the account bar, instead of breaking in the middle (seen with the admin tabs).
- Web page, under the hood: every colour is a named value in one place, the page can no longer scroll sideways, disabled buttons look disabled (grey fill and a not-allowed cursor) instead of only faded, buttons react to a press, and links show a focus outline for keyboard use.
- 7.62 list, drag and drop: in an owner's forum post, admins and roles with *Edit 7.62 list* drag a pilot onto another pack of the same owner. The table, the search and the daily check use the new pack; the Discord forum is not edited, and pilots moved or added on the site are written into the post like on the forum.
- 7.62 list: characters added or moved on the site get their pack's description. In the owner's post they stand in the ship group of what they fly (a new group when the pack has none), with a dashed frame, and the account numbers of the groups, packs, pack list and owner are counted again. In the table they take the pack's corporation, peak hours, status and the owner's note.
- 7.62 check, character analysis: for characters added on the site and for likely alts the bot reads their own last 100 killmails (40 characters per check, again after a week) and works out the ship they fly most, other ships and their 6-hour peak (EVE time). Added characters show that in the table and in the owner's post; candidates show it next to the pack's hours. A character that plays at other hours than the pack is not added automatically.
- Invite codes can make several accounts (1-100 or no limit) and work 1-90 days.
- Site colours: Kino blue, Niarja red, Archee green.
- Shared sign-up code with its own role (for a public post), skips approval.
- Invite codes: admins generate one-time codes (7 days) for a chosen role; the code or link creates an account at once. Built-in role `user` (Killboard + 7.62 list). The page is named Cartel // Pochven.
- 7.62 list: side list of the forum posts; a post opens split like on Discord with every pilot linked. Killboard rows from older versions ("Ship · Kill") are hidden and refetched.
- 7.62 list tab: the multibox forum as a searchable table (pilot, owner, pack, corporation, ship, peak, status). Killboard keeps 150 kills and fills itself from zKillboard after a start with a short board.
- 7.62 pilots: the bot copies the 7.62 list from a Discord forum to the web panel; the Killboard's 7.62 tab lists them and counts their Pochven kills and losses; multibox pack posts (`- **Ship** (N): names`) are read character by character (`wabot-cli forum-check CHANNEL_ID` to test).
- Roles: admins decide which tabs each role sees (default role trusted = everything a normal account saw before) and preview the page as any role with View as.
- Remember me: a login lasts 30 days, renews itself while used and survives panel updates.
- `python -m wabot reset-stats` (`wabot-cli reset-stats`, bot stopped) backs up the database and starts statistics from zero; waiting reminders and sites on the board stay.
- The token is never shown or read by the panel. Wrong passwords lock the address (and, after ten, the account) out for 15 minutes; sessions without Remember me end after 12 hours.
- `scripts/vps/install.sh` installs or updates the bot and the panel as systemd services on Debian. See [docs/web-panel.md](docs/web-panel.md).

**Admin alerts**
- Alerts arrive as direct messages to one admin (launcher: Bot token & alerts, admin user ID). Empty ID = alerts off. A Send test DM button checks that the bot can reach the admin.
- Alerts for: a start after a crash, killed process or power loss; a stopped background task; a respawn reminder that was skipped, failed or may not have arrived; market reports or the killfeed failing for 15 minutes (plus a message when they work again); a failed database backup; the bot missing from a server, or a feature without its channel; a site board that cannot work; system roles that are missing or cannot be pinged; a timer channel the bot cannot write in.
- The same alert is sent at most once per 30 minutes.

**Site board (part of Respawn timers)**
- A board channel with one message and Kino / Niarja / Archee buttons. A click pings that system's role and shows who found the site; another click on the same system within 5 minutes does not ping again.
- Under the ping: I'm running it (first click wins, others are told privately), Release, and Done with a payout-time pop-up. The 23 minutes count from the payout, the system comes from the board, the reminder goes to the timer channel, and the site counts toward /stats and /rank.
- Done more than 23 minutes after the payout records the site without a ping. A second entry for the same system and payout is rejected, also for /timer.
- The bot keeps the board channel clean: other messages are deleted (also ones sent while it was off), unclaimed pings disappear after about an hour and every ping disappears after Done.
- While the board works on a server, /timer is removed there so everyone uses the buttons (/stats and /rank stay). A launcher switch keeps /timer if wanted.
- Gone button under a ping removes a site that another group finished, without statistics or a timer.
- A second row of buttons (Kino done / Niarja done / Archee done) records a finished site that was never reported, without pinging a role.
- Every recorded site is confirmed in the timer channel with a Fix payout time button. Only the pilot who recorded it or a moderator can use it, within 3 hours and before the respawn reminder is sent.
- If the board stops working (channel deleted, permissions taken away), /timer comes back on that server by itself and the admin is told; when the board works again, /timer is removed again.
- A board message deleted by hand is posted again; a deleted ping closes its site.
- On servers where the board replaces /timer, the default respawn reminder points to the board instead of /timer.
- Everything can live in one channel: with an empty reminder channel, confirmations and respawn reminders go to the board channel and are removed after an hour.
- New admin command /site-board posts or renews the board. Per-server settings: board channel, optional reminder channel and the three role IDs. The board is off when its channel is empty or shared with market or PvP.
- Before migrating an older database, the bot keeps a copy next to it (`bot.sqlite3.before-upgrade-v3`).

- Example config and docs no longer contain real Discord IDs; market reports stay off until a channel is set.
- README and docs rewritten in English (architecture, reliability guarantees, deployment) with screenshots.
- MIT license; CI runs with a read-only token.
- CI: every push runs ruff and the full test suite on Windows with Python 3.11 and 3.12.

## [1.10.0] - 2026-10-27

- Market analysis: 30-day verdict per item from ESI price history.
- New `/market-analysis` command for everyone, with a public reply.
- Verdict line in the market report and persistent 📈 buttons under it; a click shows the analysis privately.
- New "Market analysis" page in the launcher with a price chart, 5-minute refresh and saved sales tax / broker fee.

## [1.9.0] - 2026-10-25

- "All Pochven" feed: every Pochven kill can go to one channel.

## [1.8.1] - 2026-10-19

- Kills older than 1 hour are skipped, so a restart does not replay the feed backlog.

## [1.8.0] - 2026-10-19

- All bot, launcher and installer texts translated to English.

## [1.7.2] - 2026-10-18

- The PvP tab now has per-system entries.

## [1.7.1] - 2026-10-18

- Per-server alliance killmail feed with value thresholds.

## [1.7.0] - 2026-10-18

- One bot serves many Discord servers; timers, market and PvP can be turned on per server.
- Old single-server settings move over automatically.
- Redesigned launcher with a sidebar and server picker.

## 1.6 and earlier

- Pochven killmails every 30 seconds, system-to-channel assignments, channel test messages.
- Fix: fresh kills were skipped when the PC clock was behind.
