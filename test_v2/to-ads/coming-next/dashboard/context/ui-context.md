# UI context

The visual system, and the reasoning behind it. Every value lives in
`css/tokens.css`; no view declares a raw colour or an arbitrary size.

## Character

A working instrument for people administering public money. Dense enough to answer a
question without scrolling, plain enough that nothing looks like an opinion. Calm by
default, so that when something is coloured red it means something.

## Structure

A dark top bar carries identity and the global counters — how many grants, how many
invoices, how much archive — so the size of what is being looked at is always visible.
A light rail on the left carries navigation, grouped **Programme / Analysis / Action**,
because those are three different reasons to open the page.

The top bar stays dark in both themes. It anchors the page and gives the product a
recognisable edge.

## Colour

| Role | Token | Use |
|---|---|---|
| Accent | `--accent` | Identity and the primary action, nothing else |
| Data | `--data` | Default chart series |
| Status | `--ok` `--warn` `--risk` `--info` | Four states only |
| Grant type | `--type-dre` `--type-educ` `--type-ee` `--type-trcc` | Categorical |
| Ramp | `--ramp-1`…`--ramp-5` | Magnitude |

**Four status colours, not six.** More categories than a reader can hold at once is
noise. Green is settled, amber wants attention, red is wrong, blue is context.

**Grant type keeps one colour everywhere it appears.** The coding is learnable only if
it never moves. Types are separated by hue *and* lightness, so it survives greyscale
printing and the common forms of colour blindness.

**An accent that appears everywhere stops meaning anything**, so the accent is reserved
for identity and the primary action.

## Type

Three families, all self-hosted in `vendor/fonts` — no external request, so the page
renders identically on a server with no outbound internet.

| Family | Use | Why |
|---|---|---|
| Lexend | Headings, stat figures | Designed for reading legibility |
| Source Sans 3 | Body, UI, tables | Neutral and clear at small sizes |
| JetBrains Mono | Grant numbers, identifiers | Unambiguous; distinguishes 0/O and 1/l |

Scale runs `--fs-2xs` (10px, chart ticks) to `--fs-2xl` (34px, stat figures). Every
figure uses `font-variant-numeric: tabular-nums` so columns of numbers align.

## Space and shape

A 4px base, steps `--s-1` through `--s-7`. Anything between them is a mistake.
Radii: `--r-sm` 4px controls, `--r-md` 7px inputs, `--r-lg` 10px cards. Shadows are
almost invisible by design — a border does the work.

## Components

**Stat tile** — label, figure, sub-line, optional fill rail. The figure is the largest
thing on the page because it is what gets read.

**Finding** — the figure that carries a claim, then the claim. An overview is read at a
glance and paragraphs do not survive that.

**Method note** — a `<details>` that folds away. The page stays scannable; the
reasoning stays one click away. Used wherever a figure needs a caveat to be honest.

**Table** — sticky header, right-aligned tabular numerals, no zebra striping. Row
hover, not stripes: stripes add visual noise to every row to help with a few.

**Badge / type badge** — status and grant type. Small, high-contrast, never decorative.

**Notice** — a left border and a tinted ground, in one of the four status colours.

## Charts

Built as inline SVG in `js/chart.js`. No charting library.

**A bar without a scale is decoration.** Every chart carries a labelled axis and
gridlines, so a value can be taken off it rather than guessed from relative heights.
Where a comparison point is meaningful, a dashed reference line is drawn.

Axis maxima round to human numbers — 1, 2, 2.5, 5 or 10 times a power of ten — so ticks
read cleanly.

Two deliberate exclusions from chart scaling, both because a chart that misleads is
worse than no chart:

- **Incomplete periods** are drawn hatched and excluded from the scale. They are
  partial by definition, and including them stretches the axis around a number nobody
  should read.
- **Sparse periods** (fewer than 5 observations) are dropped entirely. Three periods
  holding two invoices each pushed the axis to 500 days and compressed every real value
  into the bottom third.

SVGs carry a `viewBox` and no fixed `height`, so `width: 100%` scales them to fill their
card. With a fixed height, `preserveAspectRatio` fits to height and centres the plot,
leaving dead space either side.

## Themes

Light is defined on `:root`. Dark redefines only the tokens whose *role* changes, under
both `@media (prefers-color-scheme: dark)` (guarded so an explicit light choice wins)
and `:root[data-theme="dark"]` (so the toggle wins in both directions). No colour has
its only definition inside a media query.

The choice persists in `localStorage`, wrapped in `try/catch` — private windows throw,
and the page must still render.

## Accessibility

- Focus is always visible: a 2px accent outline, offset.
- Colour never carries meaning alone — every coloured badge also carries text.
- Charts expose values through `<title>`, so hover and assistive technology read the
  same number.
- Tables use real `<th>` headers.
- Wide content scrolls inside its own container; the page body never scrolls sideways.

## Responsive and print

Below 900px the rail becomes a horizontal strip and the counters hide. Print drops the
chrome and prevents cards breaking across pages.
