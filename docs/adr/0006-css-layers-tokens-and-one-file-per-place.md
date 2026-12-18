# 6. CSS layers, colour names and one style file per place

Status: accepted (2026-12-18). Replaces [ADR 0003](0003-css-cascade-layers.md).

## Decision

The page's styles are in four cascade layers, declared once at the top of `core/tokens.css`, the first
style file the page loads: `@layer base, layout, components, tabs;`. A later layer wins over an earlier
one whatever the selectors, so a rule wins because of what it styles, not because of where it stands.

| File | Layer | What it styles |
|---|---|---|
| `core/tokens.css` | base | the colours and shadows of the dark and the light theme |
| `core/base.css` | base | plain elements (text, forms, tables) and small helpers such as `.hidden` |
| `core/layout.css` | layout | the page frame: header, side bar, dock on phones, main column |
| `core/components.css` | components | parts used on several pages: cards, buttons, chips, notices, login |
| `tabs/<tab>/<tab>.css` | tabs | one tab; the map has a second file for its kills |

Each file is one `@layer` block. A screen-size rule (`@media`) stands in the file of the part it changes,
after that part's normal rules.

Shared colours have names for what they are used for (`--accent`, `--card`, `--field`, `--danger-line`,
`--on-accent`, ...), defined in `core/tokens.css` once for the dark theme and once for `:root.light`.
A colour that only one rule uses stays in that rule.

`!important` is kept for hiding only: `.hidden`, a map window that is switched off or not available, and
a minimised map window, which must drop the height the script set while resizing.

## Why

The 1.21.0 dashboard look was added as a block at the end that overrides older rules, and later reviews
added more blocks after it (`dashboard.css`, `small-phones.css`, a `*:not(.krai)` reset). Which rule won
depended on where it stood, so moving a rule into its tab's file could change the look. Each override is
now merged into the rule it changed, so every part has its styles in one place.

ADR 0003 planned a fifth `theme` layer. The light theme only changes colours, so it is one `:root.light`
block of colour names in `core/tokens.css` and needs no layer of its own.

## Other options

- **Keep the override files and only wrap them in layers**: less work, but each part's look still came
  from two or three places.
- **A build step that merges the files**: against [ADR 0001](0001-no-build-step-for-the-page.md).

## Consequences

- A test checks that every style file is linked, is one layer block, and that `!important` is used for
  hiding only.
- Merging the overrides was checked with a cascade comparison for every element in 133 page states and on
  the 48 screenshots. One look change was meant: a disabled button no longer lights up on hover.
