# 10. Roles add up

Status: accepted (2026-12-23)

## Decision

An account has any number of roles, as on Discord. What it may open is `BASE_TABS` (everybody)
plus what each of its roles adds. `Panel.rights` works this out for the guard, the push messages
and the bot's file with the *Site bugged* rights. The map and Activity also need to know since when
somebody sees the others, so `EsiRoutes._people` reads that from the roles that open the Fleet map.

- **Only adding.** No role takes anything away, so the order of the roles does not matter.
- **Closed by default.** A new account has no roles. A role that is gone opens nothing.
- **Built-in roles are fixed**, so the text a moderator reads when giving one is always true.
  An admin makes roles of their own for any other mix.
- **Stored by id with the time it was given** (`"roles": {"live": 1766448000.0}`). A role can be
  renamed, and Activity needs to know since when somebody sees the others on the map.
- **Approved and FC are roles too** (Fleet map, FC). They were two switches next to the role.
- **Some roles only an admin gives:** those that open the 7.62 list for editing, the accounts, or
  every player on the map. Otherwise a moderator could make moderators.

## Before 2.16.0

One role per account, each with a list of pages the admin could change:

| Role | Opened | Becomes |
|---|---|---|
| user | Killboard, 7.62 list, map without notes | no roles |
| user+ | user and the map notes, pings and chat | Map intel |
| trusted (default) | every tab and the map notes | Map intel, Live, Statistics |
| trusted+ | trusted and the site buttons without Discord | the same and Site runner |
| editor | trusted+, editing the 7.62 list, accounts and roles | the same and 7.62 editor, Moderator |
| Approved, FC | switches next to the role | Fleet map, FC (with their dates) |

`panel_old_roles.py` changes the accounts and the codes at the first start. A role with other pages
gives the built-in roles that fit into it, and what is left over becomes a role of its own under the
old name. Accounts waiting for approval start without roles. The old state is kept in the table
`roles_before` and in the document `roles-before`. The one thing taken away is that moderators no
longer change what a role opens.

## Why

- One ladder forced a choice between giving too much and making one more role for every mix.
- Everybody here knows how roles work on Discord.

## Other options

- **Rights ticked per person**: nobody could say later why someone has what they have.
- **Roles that also forbid**: the order would matter, and "why can I not see this" gets hard.
