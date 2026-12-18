# 4. ES modules and an import map for the web page

Status: accepted (2026-12-18). The load order chain and the chat's setters are replaced by
[ADR 0007](0007-start-up-from-main-and-classes-for-state.md).

## Decision

The page's scripts are native ES modules. Each file `import`s what it uses from the others and lists what
it gives them in one `export { ... }` near the top. `index.html` loads `main.js` only
(`<script type="module">`); there is still no bundler and no build step ([ADR 0001](0001-no-build-step-for-the-page.md)).

Modules import each other by their plain address (`'/core/dom.js'`). The server writes an import map into
the page that maps each address to the same address with the build (`/core/dom.js?v=<build>`), so every
module is kept by the browser until the next update, like the files `index.html` names. The import map is
the page's only inline script; the Content-Security-Policy allows it by its SHA-256 hash.

The files still do work when they load (wire buttons, read saved settings), in the order they had as
classic scripts. To keep that order, each module's first import is the module that runs before it
(`import '/core/dom.js';  // runs before this file`). A test checks the chain and that every file is in it.

A variable that other files change stays where it is declared and gets a small setter next to it
(`setMe()`, `setTab()`, ...): an imported name can be read but not assigned. Variables that only one file
used move into that file.

## Why

- With one shared scope, any file could change any name, and a name defined twice replaced the first one
  without an error. Imports show where each name comes from, and ESLint (CI only) finds names that are
  used but never defined.
- Without the build in the address of each module, a browser could keep an old module next to new ones
  after an update.

## Other options

- **The server rewrites the import lines in each file to add `?v=`**: no inline script, but the browser
  would run code that differs from the repository.
- **A nonce for the import map**: a new value for every page answer; the map only changes with the build,
  so a hash computed once is enough.
- **One `init()` per file, called from `main.js` in order**: no order chain, but every file's top-level
  code moves into a function. A later step can do this file by file and drop the chain.

## Consequences

- Browsers need import maps: Chrome/Edge 89, Firefox 108, Safari 16.4 or newer.
- The page's own functions are no longer on `window`: the browser console cannot call `openTab()` and the
  like.
- A new script file must be imported by another module; the tests fail if a file is not part of the chain.
