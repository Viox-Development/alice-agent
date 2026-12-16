# ALICE Atelier's design language

Every screen of ALICE, on the desktop (`index.html`) and on the phone (`m.html`), is drawn with one set of tokens and
components in [`alice/app/static/atelier.css`](../alice/app/static/atelier.css). The language grew out of the phone's
Create screen (#1035) and Computer screen (#1040): calm surfaces, one tint per kind mixed into them, rounded groups of
rows, a serif display title, motion that rises in and then stays still.

**The rule:** a new screen, or a screen you change, takes its colours, radii, sizes and motion from `atelier.css` and
builds with its components. Don't write a hex colour, a radius or a duration in a screen's own stylesheet when a token
says it; if something is missing, add it to `atelier.css` and to this page first, then use it.
`tests/test_design_language.py` checks the parts that can be checked: every `--at-*` token a stylesheet or script uses
is defined, every component class is described here, and the tint palette lives only in `atelier.css`.

It is ALICE's own look. Don't copy another product's name, logo or exact screens into it.

## Tokens

All tokens are CSS custom properties on `:root`, prefixed `--at-`. Light is the default; `<html data-mode="dark">`
(set by `duet-mode.js` on both pages from the Appearance setting) switches the ones that change. Where the page has
its theme tokens (`--cds-*`) the colours follow them, so ALICE's screens match the shell around them.

| Group | Tokens | Use |
| --- | --- | --- |
| Ink | `--at-text`, `--at-text-2` | Main text; secondary text (descriptions, values, small headings). |
| Paper | `--at-surface`, `--at-surface-2`, `--at-raised` | The page; the area behind it; a chip or menu that sits above. |
| Fills | `--at-ghost`, `--at-ghost-sel` | The soft fill of groups, fields and buttons; the same when chosen or pressed. |
| Lines | `--at-line` | Hairlines between rows and around cards. |
| Primary | `--at-primary`, `--at-on-primary` | The one main act on a screen (a button, a switch that is on), and its text. |
| States | `--at-red`, `--at-green`, `--at-yellow`, `--at-blue` | Errors and removal; running and fine; warnings; links and focus. |
| Overlay | `--at-scrim`, `--at-shadow` | Behind a window or sheet; under a window. |
| Tints | `--at-tint-blue`, `-orange`, `-aqua`, `-yellow`, `-violet`, `-pink`, `-green`, `-red`, `-gray` | One colour per kind or section. |
| Radii | `--at-r-xs` 8, `--at-r-sm` 10, `--at-r-md` 13, `--at-r-lg` 16, `--at-r-xl` 18, `--at-r-2xl` 24, `--at-r-full` | Chips and options; buttons; fields and thumbnails; groups; cards; heroes; pills. |
| Space | `--at-s-1` 4 … `--at-s-6` 28 | A 4px step: 8 inside a row, 12 between a row's parts, 22 between parts of a page. |
| Type | `--at-font`, `--at-font-serif`, `--at-font-mono`, `--at-fs-display` 24, `--at-fs-head` 17, `--at-fs-row` 15, `--at-fs-body` 14, `--at-fs-small` 13, `--at-fs-tiny` 12 | The serif is only for display titles. Rows are 15px, their description 13px. |
| Controls | `--at-h-control` 36, `--at-h-row` 56 | A button's height; a row's least height (big enough for a finger). |
| Motion | `--at-ease`, `--at-spring`, `--at-fast`, `--at-slow` | Settling movement; a small overshoot for things that pop; colour changes; parts rising in. |

### Tints

A tint is a name, not a colour: put `data-tint="blue"` (or orange, aqua, yellow, violet, pink, green, red, gray) on an
element and `--k` carries that colour to everything inside it. Components mix `--k` into the surfaces with
`color-mix()` instead of painting it flat, so a tint reads the same on light and dark. Give each kind or section one tint
and keep it everywhere that kind appears (Create's document is always blue, a web page always orange).

## Components

Every class is prefixed `.at-`. Modifiers are `is-*` classes on the same element.

### Page

* `.at-head`, `.at-title`: a page's head line: its title (17px, medium) and its buttons.
* `.at-display`: the serif display title, for a hero or a page that opens with one sentence.
* `.at-sec`, `.at-sec-t`: a part's small grey heading (13px, an `h3` or `.at-sec-t`), with room for an action at its end.
* `.at-note`: a grey line of help under a part.
* `.at-muted`, `.at-mono`: secondary text; code, paths and keys inline.
* `.at-hero`, `.at-hero-p`: a tinted card that opens a page or a choice: a soft glow of the tint from the top corner
  over a ghost fill, a display title and a short line under it.

### Rows

* `.at-group`: rows in one rounded ghost block with hairlines between them. Put related settings in one group, under
  one `.at-sec`.
* `.at-row`: one row: an optional `.at-ic`, then `.at-row-t` (its `b` or `.at-row-l` title, its `small` or
  `.at-row-d` description), then `.at-row-c` (the control) or `.at-row-v` (a value) and `.at-chev` (a row that opens
  something is a `button.at-row`). `is-warn` / `is-bad` colour the value; `is-stack` puts a wide control under the
  title.
* `.at-ic`: the icon tile at a row's start, a section's mark: the tint, softened.

### Controls

* `.at-seg`, `.at-seg-o`, `.at-seg-th`: a segmented choice. Options are `role="radio"` with `aria-checked`; the chosen
  one sits on a raised chip, and when script adds a `.at-seg-th` thumb (and `has-thumb` on the group) the chip slides.
* `.at-switch`: an on/off switch: a `button` with `role="switch"` and `aria-checked`. On is the primary ink.
* `.at-btn`: a button: ghost by default; `is-p` for the one main act, `is-d` for what removes, `is-sm` for small.
* `.at-ib`: a round icon button (`is-on` when its thing is open).
* `.at-field`: an input or textarea: a soft well that rings in the tint (or blue) when it has focus.
* `.at-chip`: a small tinted label: a state, a kind, a count.
* `.at-tiles`, `.at-tile`: quick actions as icons over short labels.
* `.at-stats`, `.at-stat`: a few numbers side by side in one strip.
* `.at-i`: an icon (a 24-unit stroke SVG): 18px, round caps, the text colour.

### Waiting and nothing yet

* `.at-empty`: what a list says when it has nothing yet: a picture or icon, then one grey sentence and an action.
* `.at-skel`: a shimmering placeholder row while the first answer comes.

### Motion

* `.at-in`: a part rises in; set `--i` (0, 1, 2…) to have parts follow one another 35ms apart.
* `.at-pop`: something small appears with a little overshoot (a chip, a badge).
* `.at-press`: a tap sinks the thing a little.

Motion is short and stops: nothing loops except a placeholder while it waits. `prefers-reduced-motion` turns all of it
off in `atelier.css`; a screen that adds its own animation turns it off there too.

## Writing a screen

* Build from the components; put the screen's own rules in its own stylesheet, named after the screen, and use the
  tokens there.
* Text is English through `_()`, with Turkish in `alice/locales/tr.json` (see [AGENTS.md](../AGENTS.md)).
* Check both themes and a narrow window; the phone gets the same pieces at its own sizes.
