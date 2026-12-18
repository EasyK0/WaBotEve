# 7. Start-up from main.js, and classes for the parts with state

Status: accepted (2026-12-18). Replaces the load order chain of [ADR 0004](0004-es-modules-and-import-map.md).
Note (2026-12-18): main.js loads the tabs' own modules with `import()`, each on its own (`core/tabs.js`),
and runs each start-up step in a `try`, so a tab whose module fails to load or start is left out and
the login and the other tabs still work; other modules call those tabs through `tabs.<name>`.

## Decision

No module does anything when it loads: it only imports, declares and exports. What a file did at load
time (wiring its buttons, reading saved settings, building the ping and emoji buttons) is in one exported
`init...()` function (`initPings()`, `initMapWindows()`, ...) or in the `init()` method of its class, and
`main.js` calls them in the order the files used to run, then asks the server who is logged in. The `import '/<previous file>';` lines
are gone; a test checks that main.js starts every module once and that no module does work at load.

Three parts of the page with real state are classes, each with one instance that the other files import:

- `Chat` (`chat`, `tabs/chat/chat.js`): the room shown, both rooms' data, sending, reply or edit mode,
  my name in the chat, answers already noticed, push on and checked; switching rooms, polling, unread
  counts and mention sounds. What more than one chat file uses lives on `chat`; what one file uses alone
  (the photo being sent, the emoji suggestions, the GIF picker) stays in that file.
- `PochvenMap` (`map`, `tabs/map/map.js`): layout, notes, selection, zoom and the saved map settings,
  and also the state of the map's windows (`map.windows`) and of the kills on it (`map.kills`); drawing,
  selecting, moving and zooming. The windows and the kill marks keep their own files of functions.
- `SoundPlayer` (`sounds`, `tabs/chat/sounds.js`): the browser's sound player and the chat sounds.

The setters ADR 0004 added for the chat (`setChatData()`, `setPushOn()`, ...) are gone: other files
change the instance's fields. The tabs without state worth a class stay plain functions.

## Why

- The chain made the order of the imports matter: a new import in the wrong place changed what ran
  first. With start-up in one place the order is written once, and a module can be imported anywhere.
- The chat's and the map's state was spread over module variables in several files, changed through
  setters. One object per part shows what belongs to it and where it is changed.

## Other options

- **Every file a class**: no state to keep in most tabs, so only more code.
- **One class split over several files** (methods added to the prototype from the windows and kills
  files): one object, but its methods would be hard to find. The state is in one place, the code stays
  in the files it was in.

## Consequences

- A new file with buttons or settings exports an `init...()` and main.js calls it; the test fails when
  one is missing or called twice.
- `main.js` lists the start-up order; moving a line there changes the order in which buttons are wired
  and listeners added.
