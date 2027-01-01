# Discord permissions and pings

## Permissions of the bot

The bot never needs Administrator and never asks for the member list. By default it uses no privileged gateway intent and does not read messages. What it needs depends on the parts you switch on:

| Part | What it needs |
|---|---|
| Timers | View Channel, Send Messages |
| Market reports and killmails | also Embed Links |
| Site board | also Embed Links (on a server with a board the reminder channel needs it too), and Read Message History and Manage Messages in its own channel, to keep it clean |
| Chat connected to the web panel | the privileged Message Content Intent, and Manage Webhooks, Add Reactions, Read Message History and Manage Messages in the chat channels. The bot uses messages only from the channels you set |
| 7.62 list from a forum | the Message Content Intent, and View Channel and Read Message History in the forum |
| `@everyone`, `@here` and roles that are not mentionable | Mention Everyone |

## Who gets pinged

| Message | Ping |
|---|---|
| Respawn reminder, confirmations, market reports, leaderboards, alerts | nobody |
| Site reported on the site board | the role of that system |
| Killmails | nobody by default; `@everyone` or one role if you set it |
| Alliance kills and losses | `@here` above the ISK value you set |
| Fight and Need help from the map of the web panel | `@everyone` in the Discord channel of the map chat |
| `@name` in the web chat | that one person, if they connected their Discord account |

Names and other text typed by players cannot ping anybody: Discord may mention nobody unless the bot allows it for that one message.

## Commands

- Everybody: `/timer`, `/stats`, `/rank`, `/market-analysis` and, if it is set up, the [site board](site-board.md). `/link` with the code from Account on the web panel connects a person's Discord account with their panel account.
- Administrators: `/cancel-timer`, `/market-now`, `/market-status` and `/site-board`.

A member can have one timer waiting for its reminder at a time, and a server at most three.
