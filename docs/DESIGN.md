# ALICE Lumière's design language

Every screen of ALICE, on the desktop (`index.html`) and on the phone (`m.html`), is drawn with one set of tokens and
components in [`alice/app/static/atelier.css`](../alice/app/static/atelier.css). The language grew out of the phone's
Prism screen (#1035, then called Create) and Computer screen (#1040): calm surfaces, one tint per kind mixed into them, rounded groups of
rows, a serif display title, motion that rises in and then stays still.

**The rule:** a new screen, or a screen you change, takes its colours, radii, sizes and motion from `atelier.css` and
builds with its components. Don't write a hex colour, a radius or a duration in a screen's own stylesheet when a token
says it; if something is missing, add it to `atelier.css` and to this page first, then use it.
`tests/test_design_language.py` checks the parts that can be checked: every `--at-*` token a stylesheet or script uses
is defined, every component class is described here, and the tint palette lives only in `atelier.css`.

It is ALICE's own look. Don't copy another product's name, logo or exact screens into it.

## Tokens

All tokens are CSS custom properties on `:root`, prefixed `--at-`. Light is the default; `<html data-mode="dark">`
(set by `mode.js` on both pages from the Appearance setting) switches the ones that change.

| Group | Tokens | Use |
| --- | --- | --- |
| Ink | `--at-text`, `--at-text-2`, `--at-text-3` | Main text; secondary text (descriptions, values, small headings); a field's hint, a time. |
| Paper | `--at-surface`, `--at-surface-2`, `--at-side`, `--at-card`, `--at-raised` | The page; the area behind it; the list on the left and the phone's tab bar; a box to write in, a card; a chip or menu that sits above. |
| Talk | `--at-mine`, `--at-hers` | The user's bubble (warm); ALICE's sheet (quiet). |
| Prism | `--at-prism` | The ground of Prism's opening, and only there. |
| Fills | `--at-ghost`, `--at-ghost-sel` | The soft fill of groups, fields and buttons; the same when chosen or pressed. |
| Lines | `--at-line` | Hairlines between rows and around cards. |
| Primary | `--at-primary`, `--at-on-primary` | The one main act on a screen (a button, a switch that is on), and its text. |
| States | `--at-red`, `--at-green`, `--at-yellow`, `--at-blue`, `--at-run` | Errors and removal; running and fine; warnings; links and focus; what ALICE is doing now (the ring round her picture, a task's steps). |
| State ink | `--at-ink-blue`, `-orange`, `-green`, `-yellow`, `-violet`, `-aqua`, `-pink`, `-peach`, `-red`, `-gray`, `--at-ink-mix` | The same colours dark enough to read as a word or an icon, and how much of one goes into the tile behind it. |
| Overlay | `--at-scrim`, `--at-shadow`, `--at-shadow-near` | Behind a window or sheet; under a window; under something that lies almost on the page. |
| Layers | `--at-z-frame` < `--at-z-pop` < `--at-z-banner` < `--at-z-window` < `--at-z-setup` < `--at-z-viewer` < `--at-z-dialog` < `--at-z-menu` < `--at-z-palette` < `--at-z-drop` < `--at-z-toast` < `--at-z-stop` | What opens over what. Anything fixed to the window takes its `z-index` from here, so what opens from inside a window is never behind it. |
| Tints | `--at-tint-blue`, `-orange`, `-aqua`, `-yellow`, `-violet`, `-pink`, `-green`, `-red`, `-gray` | One colour per kind or section. |
| Radii | `--at-r-xs` 8, `--at-r-sm` 10, `--at-r-md` 13, `--at-r-lg` 16, `--at-r-xl` 18, `--at-r-2xl` 24, `--at-r-full` | Chips and options; buttons; fields and thumbnails; groups; cards; heroes; pills. |
| Space | `--at-s-1` 4 … `--at-s-6` 28 | A 4px step: 8 inside a row, 12 between a row's parts, 22 between parts of a page. |
| Type | `--at-font`, `--at-font-serif`, `--at-font-mono`, `--at-fs-display` 24, `--at-fs-head` 17, `--at-fs-row` 15, `--at-fs-body` 14, `--at-fs-small` 13, `--at-fs-tiny` 12 | The serif is only for display titles. Rows are 15px, their description 13px. |
| Controls | `--at-h-control` 36, `--at-h-row` 56 | A button's height; a row's least height (big enough for a finger). |
| Motion | `--at-ease`, `--at-spring`, `--at-ease-in`, `--at-fast` .15s, `--at-base` .24s, `--at-slow` .36s, `--at-out` .18s, `--at-step` 35ms, `--at-from` 24px | See Motion below. |

### Tints

A tint is a name, not a colour: put `data-tint="blue"` (or orange, aqua, yellow, violet, pink, green, red, gray) on an
element and `--k` carries that colour to everything inside it. Components mix `--k` into the surfaces with
`color-mix()` instead of painting it flat, so a tint reads the same on light and dark. Give each kind or section one tint
and keep it everywhere that kind appears (Prism's document is always blue, a web page always orange).

`data-k="blue"` does the same with the state inks: `--k` is then a colour for a word or an icon. A task that waits for the
user is orange, one that runs blue, one that is ready green.

## The pages

| File | What it holds |
| --- | --- |
| `index.html`, `lumiere.css`, `lumiere.js` | The desktop page: the list on the left, the conversation, the side pane, Focus, the search. |
| `m.html`, `dm.css`, `dm.js`, `dm-*.css/js` | The phone page. |
| `parts.css`, `parts.js` | What both draw the same way: ALICE's picture and its ring, bubbles, tiles, a task's row, file cards. |
| `prism.css`, `prism.js` | Prism on both: the six kinds and their glass pictures, a look into a file. |
| `icons.js` | The icons (Lucide, see `LUCIDE-LICENSE.txt`) by name; `<i data-ic="name">` in the markup draws one. |

The places have names of their own: **ALICE** (the main chat, in capitals in every language), **Scenes** (a chat for one
topic), **Focus** (the tasks) and **Prism** (making things, and the files made). In Turkish: Sahneler, Odak, Prizma. One job
is still a task; code, the API and stored data keep their older words (`channel`, `work`, `created`).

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

* `.at-group`: rows in one rounded ghost block with hairlines between them, under one `.at-sec`. Settings doesn't
  use it: see [Settings](#settings).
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
* `.at-file`, `.at-file-k`, `.at-file-t`, `.at-file-x`, `.at-file-p`: a file attached to a message, above the message box:
  its kind (PDF, ZIP) on a tinted tile, its name over its size, a button that takes it back, and a line along the bottom
  that fills while it is uploaded (`is-up`).
* `.at-stats`, `.at-stat`: a few numbers side by side in one strip.
* `.at-i`: an icon (a 24-unit stroke SVG): 18px, round caps, the text colour.

### Waiting and nothing yet

* `.at-empty`: what a list says when it has nothing yet: a picture or icon, then one grey sentence and an action.
* `.at-skel`: a shimmering placeholder row while the first answer comes.

### Motion

Every screen moves the way the phone's Prism screen does: things arrive by rising a little and settling, small
things pop with a slight overshoot, and then everything stays still. Motion says where something came from; it never
loops and never makes anyone wait (a shimmer is the only thing that repeats: a placeholder's, and the line in ALICE
Live that says what ALICE is doing while she works).

**Lengths and curves.** Take them from the tokens, never write a duration in a screen's stylesheet.

| Token | Value | For |
| --- | --- | --- |
| `--at-fast` | .15s | A colour or background changing, a press, a menu opening. |
| `--at-base` | .24s | Something opening over the page: a sheet, a dialog, a view fading in. |
| `--at-slow` | .36s | Parts of a page rising in. |
| `--at-out` | .18s | Anything leaving. Leaving is quicker than arriving. |
| `--at-step` | 35ms | The gap between parts that follow one another. |
| `--at-from` | 24px | Where a slide starts; set it to -24px on something that lives on the left. |
| `--at-shimmer` | 1.2s | One pass of a shimmer: a placeholder (`.at-skel`), or ALICE Live's line saying what ALICE is doing. |
| `--at-ease` | settle | Arriving and moving (Prism's curve). |
| `--at-spring` | overshoot | Small things that pop: a chip, a badge, a knob. |
| `--at-ease-in` | accelerate | Leaving. |

**What moves.** Only `transform` and `opacity`, so the browser never lays the page out again for an animation.
Don't animate height, width, margins or `top`/`left`; to show or hide a part, fade and lift it.

**Entrances.**

* `.at-enter`: a page or view opening rises in. Don't put it in the markup: call `atEnter(node, key)` (in
  `atelier.js`) when the page opens. It adds the class, takes it off when the entrance is over, and with a `key`
  plays only when the key changes. Give the key whatever means "a new opening" (the tab opened, the chat shown, the
  data arrived for the first time), so a page that redraws every few seconds doesn't jump again. By default the page
  rises; a modifier on the same node changes how: `is-slide` slides it in from the side, `is-grow` grows it into
  place, `is-fade` only fades it (for a whole view whose parts have their own entrances or that holds something fixed).
  `atEnter(node, key, "slide")` (or `"grow"`, `"fade"`) sets the modifier for you.
* `.at-stagger`: on a list (or the page itself), its rows rise in one after another, `--at-step` apart, while the page
  around it is entering. The first twelve arrive in turn, the rest with the twelfth. Mark the list once in the markup
  or where it is built; it does nothing on a redraw. `.at-stagger.is-grow` is for a grid of cards: each card grows
  into place instead of rising.
* `.at-in`: a part rises in by itself as soon as it is added; set `--i` (0, 1, 2…) to have parts follow one another.
  Use it for something that is added once, not for a list that redraws.
* `.at-pop`: something small appears with a little overshoot (a chip, a badge).
* `.at-press`: a tap sinks the thing a little.
* `.at-reveal`: a picture fades in when it has loaded: add `is-ready` to it (or to its frame) from its load event.

**Each screen its own movement.** The tokens are shared; the movement is chosen for what the screen is and how it
is used, so screens don't all open the same way. Ask where the thing comes from and what the eye should read first.

| The screen is… | It moves… | Like |
| --- | --- | --- |
| A list of rows to scan | the rows follow one another (`.at-stagger`), the newest or most urgent first | Focus, a settings page |
| A grid of cards or files | the cards grow into place one after another (`.at-stagger.is-grow`) | Prism's files |
| A page that opens with a hero or a big choice | the hero rises, then its parts follow (`.at-in` with `--i`) | Prism, Computer |
| A panel or a page pushed over another | it slides in from the side it lives on (`is-slide`; from the right, or set `--at-from: -24px` on something that lives on the left) | a detail page, the side pane |
| A whole view swapped by a tab | it only fades (`is-fade`); its own parts bring the movement | the phone's tabs |
| A conversation | each new message rises from where it was sent; switching chats only fades | Chat |
| A picture, a preview | it grows in once it has loaded (`.at-reveal`, `is-grow`) | the photo viewer, thumbnails |
| Something over the page | sheet, dialog or menu, below | pickers, confirmations |

**Things that open over the page.** They play each time they are shown.

* `.at-scrim`: the shade behind a sheet or window fades in.
* `.at-sheet`: a sheet rises from the bottom.
* `.at-dialog`: a window settles in from a little below.
* `.at-menu`: a menu grows from its top edge.

**Leaving.** Where the element stays in the page and is only hidden (a sheet, a viewer), call
`atLeave(node, done)`: it adds `is-leaving` to the node, which plays the way out of the node (or of the sheet or
dialog right inside it), and calls `done` when that is over, where you hide it. If it opens again before it has gone,
call `atStay(node)` first. A page that is removed and redrawn needs no way out. A page pushed over another (the
phone's detail pages) goes back the way it came: `at-slide-out` on `.is-leaving`, and `done` removes it.

**Redrawn pages.** A page whose parts rise in with `.at-in` and that is drawn again as data comes (a task's page, the
side pane's This chat, the phone's task pages) calls `atParts(host, key)` after each draw, with the task's or chat's id
as the key. A new key rises, the same key stays still, and a redraw that comes while the parts are still rising picks
the rise up where it was, so nothing snaps or starts over. When the page closes, `atPartsForget(host)` lets the next
opening rise again. A list that comes in with `.at-stagger` takes `atEnter(list, key)` with a key made of the opening
and the tab, never of its rows, so a refresh doesn't move it.

**Less motion.** `prefers-reduced-motion` turns all of this off in `atelier.css`, and `atEnter`/`atLeave` then do
nothing (`done` runs at once). A screen that adds an animation of its own turns it off there too.

## Settings

Settings reads like a document, not a dashboard. The desktop window (`settings*.js`, `settings.css`, the `sx-`
pieces) draws its pages in four groups (ALICE, Automations, Connections, System; `SX_PAGES` in `settings.js`). The
phone shows the same pages, with the same names, inside its More screen: `m-settings.js` gives the same builders what
they need on the phone and `m-settings.css` fits them in, so a page is written once. The More screen's own pages
(`dm-more.js`, `dm-more.css`, the `mx-` pieces) follow the same rules:

* A serif title and one plain sentence under it. Figures go in that sentence ("12 requests today, no warnings."),
  not in stat boxes.
* Sections are a small bold heading over a hairline. No card around a section, no card inside a card.
* One line per setting: its name and a short help line on the left, the control or the current value on the right.
  A line that opens something ends in a thin chevron. Lines are split by hairlines, never boxed.
* No icon tiles and no tinted squares. State is a small dot (green, yellow, red, hollow) before the name.
* A choice between a few values is underlined text, a switch is the only pill. A switch says its new state to a
  screen reader and goes back when the change fails.
* A warning is a sentence with a thin coloured rule on its side, with at most one button.
* A field is an underline; Enter saves.
* Colours come from the tokens only; check light, dark and a narrow window. CI takes screenshots of every page
  (`.github/workflows/ui-shots.yml`): look at them before merging a change to these screens.

## ALICE Live

The computer-control bar (`live.html`, `live.css`, drawn by `live-view.js`, #1538) sits over other programs, so it is
small and says little: a dark bar, 384 by 56 pixels, with light on its edge. It is dark on every desktop
(`<html data-theme="dark">`). In it are ALICE's picture, one line of words and one round white button.

* The line is the field to type in; while nothing is written it says what ALICE hears or does. Never two things at once.
* The round button is the microphone; it is a square while she listens, and Stop while she works. Four thin strokes
  beside it show what it hears.
* Everything there is to choose is in one menu behind her picture. A new option goes there, not into the bar.
* What there is to answer or to read opens out of the bar, as one surface with it, and leaves by itself. Only what is
  said now stands there; the conversation is in ALICE's own window.
* Colour is for what waits for the user (orange), for a step to allow (the mode's tint) and for what failed (red).
  The arc round her picture turns while she works; nothing else moves but the strokes.

## Writing a screen

* Build from the components; put the screen's own rules in its own stylesheet, named after the screen, and use the
  tokens there.
* Text is English through `_()`, with Turkish in `alice/locales/tr.json` (see [AGENTS.md](../AGENTS.md)).
* Check both themes and a narrow window; the phone gets the same pieces at its own sizes.
