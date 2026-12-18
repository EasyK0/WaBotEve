# 8. One panel process

Status: accepted (2026-12-18)

## Decision

The panel stays one aiohttp process on one core. No worker processes, no load balancer in front
of several panels, no shared store for the state the panel keeps in memory (logins, both chats,
who is online, rate limits, the shared answers). Instead the page asks for less and the server
does less per request:

- The Live tab asks for the ranking, history and killfeed only when they may have changed: at once
  when the site board shows another finished site or the view changed, otherwise once a minute
  (the killfeed every 30 s). The site board, both chats and the bot status keep their pace.
- Each request reads the one logged-in account instead of copying all accounts three to nine times.
- The Site bugged rights for the bot are worked out again only after the panel database changed,
  not on every Live refresh.
- The open site on the board is found through the status index instead of reading every site the
  system ever had.
- Ranking and History, shared by everyone for 5 s, are read once when many pages ask at the same
  moment (after an update every open page reloads within seconds).

## Measurements

Load test on one core (the panel pinned with `taskset`, the load from other cores), 60 s per
row: N logged-in accounts with the Live tab open, a bot database with 30,402 timers and 5,000
board sites, 1,001 panel accounts. "Old mix" is the earlier test: 7 requests every 5 s (overview,
ranking week and day, history, kills, both chats with `since=0`) plus the status every 10 s, 90 a
minute. "Page" sends what the page sends: both chats with `since=<version>`; the old page 90 a
minute, the new one 47.

Before (code-cleanup, cd90330):

| pages | mix     | req/s | p50 ms | p95 ms | max ms | errors |
|------:|---------|------:|-------:|-------:|-------:|-------:|
|    25 | old mix |  37.5 |      3 |      9 |     35 |      0 |
|   100 | old mix | 150.0 |      3 |      8 |     68 |      0 |
|   200 | old mix | 300.0 |      4 |     26 |    193 |      0 |
|   300 | old mix | 293.8 |    661 |   2517 |   5353 |      0 |
|   400 | old mix | 270.1 |   1137 |   4457 |   8582 |      0 |
|   200 | page    | 300.0 |    140 |    630 |   1086 |      0 |
|   400 | page    | 273.2 |   1119 |   3616 |   6167 |      0 |

After:

| pages | mix     |  req/s | p50 ms | p95 ms | max ms | errors |
|------:|---------|-------:|-------:|-------:|-------:|-------:|
|   200 | old mix |  300.0 |      1 |      2 |     29 |      0 |
|   400 | old mix |  599.9 |      1 |      2 |     31 |      0 |
|   800 | old mix | 1199.4 |      1 |     17 |    278 |      0 |
|   200 | page    |  156.7 |      1 |      3 |     41 |      0 |
|   400 | page    |  313.3 |      1 |      3 |     42 |      0 |
|   600 | page    |  469.9 |      1 |     36 |    282 |      0 |
|   800 | page    |  626.4 |      2 |    333 |   1519 |      0 |

Before, one core gave about 300 requests a second, which the old page reached at 200 open pages;
the copying of the accounts was half of that time. After, the same core answers 1,200 requests a
second with a p95 of 17 ms, and 400 open pages of the new page (twice the 200 accounts the panel
allows) are answered in 3 ms at the 95th percentile. At 800 pages the test opens every page in the
same 5 s, so their once-a-minute requests come together; that is where the p95 grows.

## Why

- The panel allows 200 accounts; even with every account open twice the measured p95 stays at a
  few milliseconds on one core.
- Several processes would need every piece of state the panel keeps in memory moved to a shared
  place first: logins, both chats and their versions, who is online and on screen, the login
  waits and rate limits, pending site actions, the map notes and the shared answers. That is a
  large change for load the panel does not have.

## When to look again

- More than 400 pages open at the same time, or more than 600 requests a second for minutes.
- The panel's p95 above 100 ms, or the panel process above half a core for minutes, on the Ops
  dashboard while people use the page normally.
- A new feature that every open page polls with a database read of its own per request.

Then repeat this test with both mixes, on one machine, before and after a change.

## Other options

- **Several worker processes** behind one address: see above; nothing to gain at this load.
- **One combined Live endpoint**: one request instead of five, but a new answer to keep in step
  with five existing ones and their role checks, for little more than the cadence change gives.
- **ETag / 304 answers**: still one request per table every 5 s, and the server still builds the
  answer to know whether it changed; the cadence change removes the requests instead.
