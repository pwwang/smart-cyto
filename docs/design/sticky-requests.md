# Sticky request boxes

## Intent

The owner asked: *"when scrolling, I want the request boxes to stay at the top if they are
going to be hidden due to scrolling. Multiple request message boxes should be stacked and
they become anchors to scroll the page to the real position of the request messages."*
Four decisions followed and are what shipped:

| Question | Answer |
|---|---|
| how many stack | the **last 3** pinned requests, the rest behind a **"+N earlier"** pill that expands |
| what a box shows | **one truncated line** of the request plus its **position** ("3 of 5") |
| what a click does | **smooth-scrolls to the real message** — no highlight, no flash |
| where it sits | **in flow at the top of the message area**, above the scroller — the transcript starts below it |

Two revisions since the first version, both the owner's:

1. *"**+N earlier should be on the top**"* — the pill was under the stacked rows; it now
   renders **above** them.
2. *"**I regret this. Don't float**"* — answering the earlier question *"Should the stack
   overlay the message area or occupy space in it?"*, which had been settled as "overlay".
   The stack is now an **in-flow header strip**: it occupies space, pushing the transcript
   down, instead of floating over it. See [Why it is no longer an overlay](#why-it-is-no-longer-an-overlay).

## Behaviour

- Nothing scrolled past → the strip renders **nothing at all** (no element, no border, no
  reserved space), so the first message sits at the top of the message area.
- Each pinned request is one row: its text collapsed to a single line, `text-overflow:
  ellipsis`, and its position among *all* the session's requests at the right edge.
- The `+N earlier` pill renders **above** the rows (it toggles the full pinned list, so it
  reads as the header of what follows). The collapsed stack shows the last three; the pill
  expands the full pinned list in a scrollable region (`max-h-[40vh]`), and toggles back
  (`− hide earlier`, `aria-expanded`).
- A click scrolls the scroller so the message's top lands `8px` below the scroller's own top
  edge — nothing covers the transcript any more, so 8px of air is the whole offset. Arrival
  adds no class and marks nothing.

## Why it is no longer an overlay

The first version floated the stack over the message scroller (absolute, `z-20`) with a 20px
gradient beneath it to make the transcript *recede* instead of being cut off. The owner
reversed that: the strip should take space, not cover content.

With the strip in flow **above** the scroller, the gradient lost its job — there is nothing
sliding under the strip to mask, and the transcript's first visible pixel is the scroller's
own top edge, below the strip. A decorative fade there would only wash out the top of the
transcript for no reason, so it was deleted (with its `data-testid`), not kept as trim.

The strip wears the app's chrome rather than a floating card's: `bg-[var(--secondary)]` (the
same surface as both sidebars), a hairline `border-b border-[var(--border)]` below it, the
existing `--foreground` / `--muted-foreground` / `--font-code` tokens in the rows, and
`--radius-block` on the strip's corners. `shrink-0` keeps it from being squashed by the
flex column; the scroller below it is `flex-1 min-h-0` as before, so the strip can only ever
take room from the transcript — never from the composer, which is sized by its own content
(flex sibling, unchanged: measured 825→883 with the strip hidden *and* shown).

## The oscillation hazard (and why it cannot happen)

An in-flow strip changes the geometry it is judged by: showing it shrinks the scroller by
its own height. If pinning were decided against the scroller's **box on the page** — the
naive "is the request above the viewport's top edge?" reading, with the viewport taken to be
the message *area* — then showing the strip would move the box down, move requests past the
line, add pins, grow the strip, and oscillate at the boundary.

**Route taken: every position is measured in the scroller's own content coordinates.**

```
scrollTop = scroller.scrollTop                       // where the visible part starts
origin    = scroller.getBoundingClientRect().top - scrollTop
top       = element.getBoundingClientRect().top    - origin
bottom    = element.getBoundingClientRect().bottom - origin
computePinned(geometry, scrollTop)                   // pinned ⟺ bottom < scrollTop
```

The predicate is then a function of `(content layout, scrollTop)` and nothing else. The
strip's height cannot enter it — not approximately, by construction: neither operand depends
on where the scroller's box sits on the page. (The `origin` subtraction cancels the scroller's
page position, and `scrollTop` is a content-space number the strip does not touch.) So the
strip appearing cannot change the decision that made it appear.

Measured live, at the first request's boundary (its content bottom is 176):

| probe `scrollTop` | rows | strip | scroller box top |
|---|---|---|---|
| 136 … 176 (5px steps) | 0 | absent | 24 |
| 181 … 216 (5px steps) | 1 | present | 52.3 |

The scroller's top moved down by the strip's height (24 → 52.3) **without** re-pinning
anything, and the transition sits exactly at the request's own content bottom — at 176 its
bottom is still on the line (not pinned, per the pure module's rule), at 181 it has passed.
Sampling each of 176 / 181 / 1451 / 1456 ten times over ~0.8s gave **one distinct state per
probe** — a strip whose height fed back into the decision would flip there with no input at
all. A 21-step sweep from `scrollTop` 0 to the bottom reports rows 0, 1, 1, 1, 1, 1, 2, 2, 3,
3 … 3: never decreasing, and the labels only ever move forward.

## What "pinned" means (the pure module)

`src/lib/sticky-requests.ts` — no DOM access, so its rules are unit-testable under jsdom:

```ts
computePinned(requests, viewportTop = 0) -> { pinned, visible, hiddenCount }
```

`requests` is **every** request in transcript order, each `{id, top, bottom}` in the scroll
container's *content* coordinates (the caller does the conversion above). A request is pinned
when

```
request.bottom < viewportTop          // the scroller's scrollTop
```

i.e. its bottom has passed above the content position the visible part starts at. A request
ending *exactly* at that line (`bottom === scrollTop`) is still fully visible and is **not**
pinned — the label test in `sticky-requests.test.ts` pins that boundary. `visible` is the last
`STICKY_CAP` (3) of `pinned`; `hiddenCount` is the difference. Labels come from the array
index, so they count the position among all requests ("3 of 7" is the third of seven, not the
third pinned).

DOM order is the index source on purpose: `CopilotChatUserMessageProps` receives `message`
but **no** `messages` array and no index, so the slot cannot know a request's position —
the stack reads it from the order of the elements it measures.

## The hook on each request

`MESSAGE_VIEW` in `src/app/page.tsx` gains a `userMessage` slot (its `children` override,
the same supported route the assistant-message override already uses), which renders each
request as

```html
<div class="copilotKitMessage copilotKitUserMessage cpk:flex …" data-message-id="…" data-request-id="…">
```

`data-request-id` is the message id — the hook the stack queries for
(`[data-request-id]` inside the scroller) and the key it later scrolls by. The wrapper's
classes are reproduced verbatim from CopilotKit's default, because a `children` override
*replaces* the wrapper (the same caveat recorded in
[message-blocks.md](message-blocks.md)); the `cpk:` utilities are compiled in this app
(`@copilotkit/react-core/v2/styles.css`, imported in `src/app/layout.tsx`), so they are
load-bearing, not decoration. The default's attachment branch is dropped by the override —
attachments are disabled app-wide (see the note on `CopilotChat` in `page.tsx`).

## Where it is mounted

In `ChatLayout` (`src/components/chat-layout/index.tsx`), as the flex sibling **above** the
message scroller it measures — *not* in `SmartCytoLayout`'s column as the original brief
assumed. The brief pointed at `SmartCytoLayout`'s `overflow-y-auto` div; measured live, that
div does not scroll at all:

| container | `overflowY` | clientHeight | scrollHeight | overflows |
|---|---|---|---|---|
| `SmartCytoLayout` (`… overflow-y-auto pt-6 pb-6`) | auto | 907 | 907 | **no** |
| `ChatLayout` (`flex-1 min-h-0 overflow-y-auto`) | auto | 801 | 5836 | **yes** |

`CopilotChat` is `h-full`, so the layout's scroller has nothing to scroll; the messages
scroll inside `ChatLayout`. Mounting there also means the strip can never reach the composer:
it is the flex sibling *above* the scroller, and the suggestions and the input are `shrink-0`
siblings below it.

The reset on session change rides on `CopilotChat key={currentSessionId}` in `page.tsx`,
which remounts this whole subtree — no session prop is threaded into the component.

## Why a scroll listener and not an IntersectionObserver

Pinning needs each request's *current* position (to label it and to decide the pin), not
just the moment it crosses a line, and the set of request elements changes as messages are
added. So `StickyRequests` measures on:

- **`scroll`** on the container (passive, coalesced through `requestAnimationFrame`), and
- a **`MutationObserver`** on the container subtree (`childList` + `characterData`), which
  is what keeps the stack correct while the agent streams: a message growing moves
  everything below it, and a mutation is the only signal for that — no scroll event fires.

An `IntersectionObserver` would report the crossings, but its entries carry geometry only at
crossing time, and its targets would have to be observed and unobserved as the message list
changes during a stream. A signature guard (`ids + labels + text lengths`) drops the
`setState` when a measured frame changes nothing, so scroll frames do not re-render.

## Measured live (CDP, 1680×1050 window, session with 5 requests)

| | value |
|---|---|
| scroller | top 24, bottom 825 (clientHeight 801, scrollHeight 5836) |
| scrolled to bottom | `scrollTop` 5035 |
| pinned rows | 3 — "3 of 5", "4 of 5", "5 of 5" |
| pill | `+2 earlier` — box 28→50.8, **above** the first row (50.8→78) |
| expanded | 5 rows ("1 of 5" … "5 of 5"), list `max-h-[40vh] overflow-y-auto`, pill `− hide earlier`, `aria-expanded="true"` |
| strip box | 24→133.5 (109.5 tall), `position: static` (in flow) |
| scroller box with the strip shown | **133.5→825** — clientHeight 692, i.e. it gave the strip exactly its 109px while its bottom edge stayed put |
| strip meets scroller | `strip.bottom − scroller.top = 0.0` → nothing under the strip, nothing covered |
| composer box | 825→883 — identical with the strip hidden and shown |
| fade | **absent** — no `[data-testid=sticky-requests-fade]` node exists |
| truncation | a row's text measured `scrollWidth` 1428 vs `clientWidth` 686, `text-overflow: ellipsis` |
| at scrollTop 0 | no strip element at all and no reserved space: the first request sits at the message area's top (24), same as with the feature off |
| partial scroll (900) | exactly one row, "1 of 5", no pill |
| boundary | first request's content bottom = 176: 136…176 → 0 rows, strip absent; 181…216 → 1 row, strip present, scroller top 24 → 52.3 |
| boundary, repeated | 10 samples × 4 probes (176 / 181 / 1451 / 1456) → **1 distinct state each** |
| sweep 0 → 5035 (21 steps) | rows 0,1,1,1,1,1,2,2,3,3,3,3,3,3,3,3,3,3,3,3,3 — monotonic |
| click "3 of 5" | `scrollTop` 5144 → 1752; target box top 87.2 vs scroller top 79.5 → **8px clear, fully visible** (87.2→207.2 inside 79.5→825); every request's `className` unchanged |
| session switch | strip absent before scrolling; after scrolling, "1 of 2" — no stale "of 5" labels |

## Deliberate limits

- **A very long request is one ellipsised line.** The row cannot wrap (that is what keeps
  the stack shallow), so two requests sharing a long prefix are indistinguishable in the
  stack; the full text is in the row's `title` and one click away. No tooltip library was
  added for it.
- **Truncation is the whole affordance.** With 3 rows of one line each, the stack is a map,
  not a substitute for the message — which is why a click scrolls rather than expanding the
  request in place.
- **jsdom has no layout**, so the component test stubs `getBoundingClientRect` per element
  and asserts what the component does with the result; the arithmetic itself (the cap, the
  `+N`, the labels, the unpin) is tested exhaustively in the pure module. Neither test can
  prove the *visual* result — that was measured live, above.
- **Virtualization is a ceiling.** CopilotKit only virtualizes past 50 messages
  (`VIRTUALIZE_THRESHOLD`) and only when the message view has no `children` override — this
  app uses one, so today every request is in the DOM. A future transcript of thousands of
  messages would give the stack only the rendered rows to measure.
- **The expanded region is capped at 40vh** (scrollable inside), so an expanded stack cannot
  reach the composer on a short window.
- **No highlight on arrival** is deliberate (owner's call), and is asserted in the component
  test: the click path changes no class on any request.

## Left alone

The transcript's tool blocks, the artifact panel and the composer are untouched. The strip
uses the tokens already in `globals.css` (`--background` for the row hover, `--secondary` for
the surface, `--border`, `--foreground`, `--muted-foreground`) plus `--radius-block`, so it
matches both sidebars' chrome in light and dark mode without a `dark:` override.
