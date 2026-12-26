# Design system

Source of truth for the look of `apps/web`. Tokens live in `apps/web/app/globals.css`; fonts load in
`app/layout.tsx`. Components use tokens only, never raw colours.

## Direction: cut stone

A quarry is where solid material is cut out and checked before use. Cool stone and slate greys, one accent the
colour of quarry water, and sturdy type. The one bold element is the **slab**: SQL always sits on dark slate, in
both themes, because it is what the user must inspect before trusting an answer. Everything else stays quiet.

## Principles

1. The SQL and the data are the content; the interface recedes.
2. Colour means something: accent = action, selection or focus; green, amber, red = state. Never decoration.
3. State is never colour alone: always pair it with words.
4. Borders separate surfaces, not shadows or gradients.
5. Sentence case, plain verbs. No all-caps labels.

## Colour

Each token holds both themes through `light-dark()`. The system decides; `data-theme="light|dark"` on `<html>`
forces one: the header button sets it and an inline script in `layout.tsx` restores it before the first paint.
Never write a separate dark rule: fix the token.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#eef1f1` | `#172126` | page |
| `--surface` | `#ffffff` | `#1f2b31` | cards, inputs, buttons, modal |
| `--sunken` | `#e3e8e8` | `#26343b` | table head, inline code, hover, disabled |
| `--fg` / `--muted` | `#18262b` / `#526167` | `#e6edee` / `#a3b2b7` | text / secondary text |
| `--border` / `--control` | `#ccd5d6` / `#738287` | `#36474f` / `#71848c` | separators / control outlines |
| `--accent` | `#0b6478` | `#6cc5d9` | primary button, links, focus |
| `--accent-soft` | `#d9ebef` | `#1d4450` | selected, pressed |
| `--ok` / `--warn` | `#3b6b1e` / `#8a5200` | `#9ccb75` / `#efb356` | success / caution |
| `--error` / `--info` | `#b3261e` / `#4a55b5` | `#ff9a8d` / `#aab4ff` | failure / neutral step |
| `--slab` / `--on-slab` | `#1b2a30` / `#e2eaeb` | `#10181c` / `#e2eaeb` | SQL and code blocks |
| `--on-slab-accent` | `#6cc5d9` | `#6cc5d9` | the parts of the SQL a check refers to |
| `--sql-keyword/string/number/comment` | same | same | SQL highlighting, only on the slab (at least 6:1) |

Also: `--accent-hover`, `--accent-active`, `--on-accent`, `--slab-border`, `--scrim`.

- Contrast: text is at least 4.5:1 on `--bg`, `--surface`, `--sunken` and `--accent-soft` (lowest pair 4.8:1);
  `--control` is at least 3:1 on the first three. `--border` is decorative, so never the only edge of a control.
- Charts: `--series-1` to `--series-8`, in fixed order, checked for colour blindness in each theme. Four light
  steps are under 3:1 on white, so the data table must stay available. Legend and axis text use `--muted`.

## Type

- **Archivo** for the interface. Headings use weight 650 and width 115%: the width axis gives the brand its voice
  without a second family. A wide Arial (`Archivo Wide Fallback`) holds its place while it loads, so no line moves. **Red Hat Mono** only for SQL, code and identifiers, never for labels.
- Self-hosted by `next/font`, so visitors make no request to Google. The build needs network access.
- Sizes: `--text-xs` 13, `--text-sm` 14, `--text-base` 16, `--text-lg` 20, `--text-xl` 26, `--text-2xl` 40 px.
  Buttons and tables use 14, SQL 13, inputs 16 (smaller makes iOS zoom). Nothing below 12.
- Numbers in tables are tabular and right-aligned.

## Space and shape

- Spacing: `--space-1/2/3/4/6/8` = 4, 8, 12, 16, 24, 32 px.
- Radius grows with the element: `--radius-sm` 4 (code), `--radius-md` 6 (controls), `--radius-lg` 8 (cards, modal).
- Controls are 36 px high, 44 px on touch screens (`--control-height`).
- Pages work from 320 px and with text at 200%: the header hides the name under 375 px and wraps if it must.

## Interactive states

| State | Rule |
|---|---|
| Hover | Only with a real pointer. Neutral buttons go `--sunken`, primary `--accent-hover`, links thicken |
| Focus | `:focus-visible`: 2 px `--accent` ring with a 2 px gap, on everything. Never remove it |
| Active | Neutral `--accent-soft`, primary `--accent-active` |
| Selected | `--accent-soft` with `--accent` text, plus `aria-pressed` |
| Disabled | `--sunken` with `--muted` text, still readable; no hover |

One primary button (`type="submit"`) per group; `.danger` is outlined. Colour changes take 120 ms
(`--transition`), or none with reduced motion. Windows contrast themes drop our backgrounds: anything that means
something only through its fill needs a line in the `forced-colors` block at the end of `globals.css`.

## Motion

Each animation has a purpose; without one, there is no animation. All of it is in `globals.css`, on `--ease-out`.

| What moves | Purpose | Time |
|---|---|---|
| A pressed button shrinks to 97% (not full-width rows or joined pairs) | the press was heard | `--time-press` 160 ms |
| A new agent step fades in | shows what has just arrived | `--time-step` 200 ms |
| The answer, or its notice, rises 8 px | takes the eye to the result | `--time-in` 240 ms |
| Dialog and "Jump to latest" rise 12 and 8 px, and leave faster | a layer comes and goes | `--time-in`, `--time-out` 150 ms |
| The dot of a live run pulses | it is still working | 1.2 s loop |
| The page scrolls to a new question | shows where the last answer went | browser |

- Only `opacity`, `transform` and `scale`. Transitions with `@starting-style`, not keyframes, so they reverse from where
  they are and do not replay when a class changes. The pulse is the only keyframe.
- Reduced motion keeps the fades; nothing travels, scales or loops.
- Never animated: charts, tables, cost bars, page changes, folding sections, anything on page load.

## Chat

- Order is question (heading), answer (card), agent steps (one folded line). Steps open only while live or after a failure.
- What arrives late goes below what is already there: on the empty page the database notice comes last.
- A question over 160 characters reads as text and folds after three lines. Steps show words, never API codes.
- One automatic scroll per question, to bring it to the top; nothing follows the stream.

## Results

- One measure per category: horizontal bars with the value at the tip. Dates: columns or lines. Measures more than
  10 times apart get one panel each, never a second axis. Nulls are gaps. Too many bars or series: only the table.
- Series names and cells are untrusted text: never object keys, never HTML. Charts do not animate.
- Table: identifiers and years keep their digits, other numbers get separators, long text folds after three lines.
- A button reports its own result in place (`FeedbackButton`), for two seconds and without changing width.

## Approval and notices

- Everything that is not an answer is a `Notice`: title, reason, next step. Red = it went wrong, amber = it waits for the
  user, grey = information or the user's own choice (a rejection is not an error). Texts live in `lib/notices.ts`.
- Approval: cost and threshold as two bars on one scale, and one line per choice saying what it causes. It opens with
  the focus on the title, never on a button. Closing without deciding keeps the edited SQL.

## Case study

- Accuracy is drawn as one block per question: full = right, half = right rows in an order nobody asked for, hollow =
  missed. It shows the rate and the sample size at once, and the shape works without colour. All blocks share one scale.
- Results come first and the method last; a caveat is a grey `Notice` next to the numbers it limits, never a footnote.
- Few things with many measures: the things are the columns, so the table fits a phone. A table that must scroll does it
  in its own focusable box, with the first column fixed.
