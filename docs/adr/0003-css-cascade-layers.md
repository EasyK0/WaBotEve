# 3. CSS cascade layers decide which style wins

Status: replaced by [ADR 0005](0005-css-layers-tokens-and-one-file-per-place.md)

## Decision

The page's styles are put in named layers, declared once in this order:
`@layer base, layout, components, tabs, theme;`. A rule wins because of its layer, not because it was
added later in the file.

## Why

The 1.21.0 dashboard look was added as a block at the end that overrides older rules, and later reviews
added more blocks after it. Which rule wins depended on where it stood, so moving a rule into its tab's
file could change the look.

## Other options

- **Hand-merge every override into the rule it replaces**: the same end result, but each move has to be
  checked against everything above and below it.
- **Higher specificity or `!important`**: makes the next change harder.

## Consequences

- Every rule must be in a layer: CSS outside any layer wins over all layers.
- `!important` turns the layer order around, so the few uses are removed first.
- Each tab's styles can live in its own folder next to its script.
