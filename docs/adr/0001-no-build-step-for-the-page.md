# 1. No build step for the web page

Status: accepted (2026-12-18)

## Decision

The panel page stays plain HTML, CSS and JavaScript that the browser loads as written. It is split into
files by tab (`panel_static/core/`, `panel_static/tabs/<tab>/`) and the server adds the build to each
address for caching. No npm, bundler or framework is needed to run or change it.

## Why

- One `app.js` of 4,000 lines and one `<style>` of 600 lines were hard to read, and a second function with
  the same name once replaced the first without any error.
- A bundler would add a Node toolchain to the server and the Windows build for a page of about 40 files.
  Browsers load that many small files fine over HTTP/2 (Caddy).
- Every change can still be checked by reading the file the browser runs.

## Other options

- **Bundler (Vite, esbuild)**: smaller downloads and imports checked at build time, but a toolchain to
  install, pin and audit, and code in the browser that differs from the repository.
- **A framework (React, Vue)**: a rewrite of every tab, far more risk than the gain for this page.

## Consequences

- The files share one scope for now (classic scripts in a fixed order). The next step is ES modules with
  `import`/`export`, where the server writes an import map with the build of each file, so the browser
  cannot mix old and new modules after an update.
- `tests/test_frontend_structure.py` fails when a top-level name is defined twice or the script asks for an
  `#id` the page does not have.
