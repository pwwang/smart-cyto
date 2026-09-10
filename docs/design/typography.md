# Transcript typography

## Intent

The owner reported that the transcript "looks a little messy, especially when codes are embedded
between plain text; fonts look unaligned well", and picked **JetBrains Mono** and **15px** for the
transcript body from a type specimen. This file records the scale, the metric rules, and the
measurements that show the misalignment is gone.

## What was actually there (measured, not assumed)

Three findings, none of them "the font is missing":

1. **The prose's inline code was in a system font the app never chose.** `code` computes to
   `ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New",
   monospace` — the OS monospace. Spline Sans Mono was loaded and used, but only by the tool rows
   (`--font-code` applied as an inline style in `src/components/tool-rendering.tsx`); it never
   reached the prose. CopilotKit routes every `code`/`kbd`/`samp`/`pre` inside `[data-copilotkit]`
   through `--cpk-default-mono-font-family`, and that token defaulted to the system stack. The app
   overrode `--cpk-default-font-family` but not its monospace counterpart.
2. **Inline code was sized in absolute units, with its own leading.** It carried streamdown's
   `text-sm` — `font-size: 0.875rem` (14px, i.e. *browser-root* relative) and `line-height: 1.25rem`
   (20px). Against a 16px/24px paragraph that is 0.875× in size and 0.83× in leading, so the code's
   inline box did not sit inside the paragraph's strut.

The leading is what "unaligned" measured as. In a paragraph carrying inline code, the line boxes
were **not all the same height**:

| | plain lines | lines carrying inline code |
|---|---|---|
| line-box pitch, before | 24px | **25.5px** |
| line-box pitch, after | 24.75px | 24.75px |

Every line that carried code pushed the rest of the paragraph down by 1.5px. (Measured on the live
transcript with CDP: pitch between consecutive line tops, from the paragraph's own text runs, with
each `<code>` rect mapped onto the line whose band contains its centre.)

The paragraph's own size was set **nowhere**: it inherited the browser's 16px straight through
`<body>`, and CopilotKit's `[data-copilotkit] { line-height: 1.5 }` supplied the leading.

## The scale

| Element | Size | Leading | Face |
|---|---|---|---|
| Transcript body | `--text-body` 15px | `--leading-body` 1.65 (24.75px) | Plus Jakarta Sans |
| Inline code | `0.9em` (13.5px at body) | inherit | JetBrains Mono |
| Code block | `--text-code-block` 12.5px | 1.6 | JetBrains Mono |
| Tool-row name | 12px (semibold) | — | JetBrains Mono |
| Tool-row summary | 11.5px | — | JetBrains Mono |
| Detail rows in a tool block | 12px | — | JetBrains Mono |

Mono is JetBrains Mono (400/500/600, from the same Google Fonts import as Plus Jakarta Sans) via
`--font-code`. Spline Sans Mono is gone from both the import and the stack; a repo-wide grep found
it referenced in exactly two places, both in `src/app/globals.css` (the `@import` and the
`--font-code` stack), so nothing else depended on it.

## The one place the body size is set

```css
[data-copilotkit] .copilotKitMessages,
[data-copilotkit] .copilotKitMessage,
[data-copilotkit] .copilotKitUserMessage {
  font-size: var(--text-body);
  line-height: var(--leading-body);
}
```

Three selectors, one rule, and the second and third are load-bearing:

- The **per-message** selector is the one that lands. CopilotKit nests a **second**
  `[data-copilotkit]` element inside the scroller and re-declares `line-height: 1.5` on it, which
  silently undoes the scale one level down: with only the scroller selector, the prose measured
  15px / 22.5px (×1.5) instead of 15px / 24.75px (×1.65). If a future CopilotKit version stops
  nesting that element, the scroller selector still covers it.
- The **user bubble** is in the same transcript and carries CopilotKit's own `cpk:prose`
  typography, which sets its size and leading *directly on the bubble* (measured: 16px / 24px
  before) — a direct declaration beats anything inherited from the message around it, so without
  this selector a user turn renders a size larger than the assistant turn it answers.

Everything else hangs off the same kind of hook the libraries own — `[data-copilotkit]` for the
chat, streamdown's `data-streamdown` attributes for the markdown it renders. The rules are
**unlayered** so they beat CopilotKit's layered typography rules and Tailwind's utilities on the
cascade alone; no `!important` anywhere.

## Why each metric rule exists

- **Inline code is sized relative to its paragraph (`0.9em`), not to the root.** The mono's x-height
  is smaller than the body face's, so a root-relative size never lands with the prose around it —
  it is what made code read as a smaller, lighter run inside its own sentence.
- **`line-height: inherit`.** This is the other half of the alignment fix, and it only works because
  `--leading-body` is a **unitless** number: inline code inherits the number `1.65` and re-resolves
  it against its own 13.5px → a 22.275px inline box, which fits inside the paragraph's 24.75px
  strut. Had the leading been an absolute `24.75px`, the code's box (deeper descent, because
  JetBrains Mono's descent is proportionally larger) would overflow the strut and the line would
  grow again — the same bug, moved.
- **`vertical-align: baseline`** is stated rather than left to the default, because a `top`/`middle`
  alignment on inline code is the other common way a code line grows.
- **`font-variant-ligatures: none`.** JetBrains Mono ships many programming ligatures (`=>`, `!=`,
  `-->`). A ligature draws one glyph where there were two, which changes an advance — precisely the
  class of shift this pass exists to remove.
- **`letter-spacing: 0`.** The app sets no tracking, but stating it here keeps a future prose-level
  letter-spacing rule from landing inside code, where it would break the mono rhythm.
- **`overflow-wrap: anywhere`** (rather than `break-word`) because it also shrinks the element's
  min-content width. Both only break a token that cannot fit on a line of its own; `anywhere` is
  what keeps a long path from blowing out a table cell or a flex child, both of which occur in this
  transcript — `./workdir/prepared-data` and `r:c(0.4, 0.5, 0.8)` are real payloads here.
- **`font-variant-numeric: tabular-nums`** wherever digits are read down a column: the transcript's
  sample tables, and — in the sidebar — the artifact panel's sizes and times and the session list's
  timestamps. Proportional digits make a column of numbers ragged; tabular digits stack. The
  transcript rule hangs off `[data-streamdown="table-wrapper"]` — streamdown puts that attribute on
  the `<table>` element itself, not on a wrapper `<div>`, and the cells inherit from it (the first
  version of this rule targeted `[data-streamdown="table"]` and matched nothing). The sidebar spots
  take the Tailwind `tabular-nums` utility instead.
- **`border-radius: var(--radius-block)`** on inline code and on the code block's wrapper and body,
  the same 2px token the transcript's tool blocks use (see
  [message-blocks.md](message-blocks.md)). Retuning it is still a one-value change.

## Measured, before and after

Live dev server driven over CDP; computed styles read from the rendered DOM. The **before** column
was captured by restoring `src/app/globals.css` from `HEAD` for the duration of one measurement run
and putting this pass's file back afterwards (checked byte-identical by hash) — the numbers were
reproduced twice, in two separate runs.

| | before | after |
|---|---|---|
| prose `font-size` | 16px (the browser default, inherited) | **15px** |
| prose `line-height` | 24px (×1.5) | **24.75px (×1.65)** |
| user bubble | 16px / 24px (its own `cpk:prose`) | **15px / 24.75px** |
| inline code size | 14px = 0.875 of its paragraph | **13.5px = 0.9em** |
| inline code face | `ui-monospace, …` (system) | **JetBrains Mono** |
| inline code `line-height` | 20px (its own) | **22.275px (inherited, re-resolved)** |
| inline code background | `rgba(0, 0, 0, 0)` — the `bg-muted` class streamdown ships is never compiled | **`var(--muted)`** |
| inline code padding / radius | 6px / 4px | **4.7px / 2px (`--radius-block`)** |
| inline code wrap / ligatures | `normal / normal` | **`anywhere` / `none`** |
| line pitch, paragraph with code | 24, 24, **25.5, 25.5** | **24.75, 24.75, 24.75** |
| line pitch, plain paragraph | 24, 24, 24 | 24.75, 24.75, 24.75 |
| tool-row name / summary | 12px / 11.5px (Spline Sans Mono) | 12px / 11.5px (**JetBrains Mono**) |
| table `font-variant-numeric` | `normal` (cells too) | **`tabular-nums`** (cells inherit) |
| code block body | 14px (`text-sm`), `ui-monospace`, 0 padding | **12.5px / 20px, JetBrains Mono, 12×14px padding** |
| code block radius | 12px (`rounded-xl`) on the wrapper, 0 on the body | **2px on both (`--radius-block`)** |

`--font-code`, `--font-mono` (Tailwind's own token, behind its `font-mono` utility) and
`--cpk-default-mono-font-family` all resolve to the same JetBrains Mono stack afterwards, so the
two mono tokens cannot drift apart again.

## What the measurements do not cover

The current session contains **no fenced code block** — `document.querySelectorAll("pre").length`
is 0. The code-block numbers above were measured by injecting streamdown's exact markup
(`div[data-streamdown="code-block"]` + `pre[data-streamdown="code-block-body"]`, classes included)
into the live transcript and reading the computed styles back. It is a real measurement of the real
rule against the real markup, but it is not a screenshot of a real block. The first session that
produces one should confirm it, and the code-block radius in particular is worth a look: the
wrapper is retuned from streamdown's `rounded-xl` to `--radius-block`, which no screenshot has yet
shown.
