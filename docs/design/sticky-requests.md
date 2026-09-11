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
| where it sits | **floats over the transcript**, with a **soft fade** beneath it — no layout space |

## Behaviour

- Nothing scrolled past → the stack renders **nothing at all** (no box, no fade), so the
  first message is never covered.
- Each pinned request is one row: its text collapsed to a single line, `text-overflow:
  ellipsis`, and its position among *all* the session's requests at the right edge.
- The collapsed stack shows the last three; `+N earlier` expands the full pinned list in a
  scrollable region (`max-h-[40vh]`), and toggles back (`− hide earlier`, `aria-expanded`).
- A click scrolls the scroller to that message, stopping `8px` below the stack so the
  message lands *beside* the stack, not under it. Arrival adds no class and marks nothing.

## What "pinned" means (the pure module)

`src/lib/sticky-requests.ts` — no DOM access, so its rules are unit-testable under jsdom:

```ts
computePinned(requests, viewportTop = 0) -> { pinned, visible, hiddenCount }
```

`requests` is **every** request in transcript order, each `{id, top, bottom}` already
measured against the scroll container's own top edge. A request is pinned when

```
request.bottom < viewportTop          // viewportTop is 0 in that coordinate space
```

i.e. its bottom has passed above the viewport's top edge. A request ending *exactly* at the
top edge (`bottom === 0`) is still fully visible and is **not** pinned — the label test in
`sticky-requests.test.ts` pins that boundary. `visible` is the last `STICKY_CAP` (3) of
`pinned`; `hiddenCount` is the difference. Labels come from the array index, so they count
the position among all requests ("3 of 7" is the third of seven, not the third pinned).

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

In `ChatLayout` (`src/components/chat-layout/index.tsx`), absolutely positioned over the
message scroller it owns — *not* in `SmartCytoLayout`'s column as the brief assumed. The
brief pointed at `SmartCytoLayout`'s `overflow-y-auto` div; measured live, that div does not
scroll at all:

| container | `overflowY` | clientHeight | scrollHeight | overflows |
|---|---|---|---|---|
| `SmartCytoLayout` (`… overflow-y-auto pt-6 pb-6`) | auto | 907 | 907 | **no** |
| `ChatLayout` (`flex-1 min-h-0 overflow-y-auto`) | auto | 801 | 5836 | **yes** |

`CopilotChat` is `h-full`, so the layout's scroller has nothing to scroll; the messages
scroll inside `ChatLayout`, whose root is already `relative`. Mounting there also means the
overlay can never reach the composer: the scroller is the flex sibling *above* the
suggestions and the input, so the stack's box (24→134px) sits 692px clear of the composer
(825→883px) in the measured 1680×1050 window.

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
| pill | `+2 earlier` |
| expanded | 5 rows ("1 of 5" … "5 of 5"), list `max-h-[40vh] overflow-y-auto`, pill `− hide earlier` |
| stack box | 24→134 (110 tall), left 492 → right 1252 |
| composer box | 825→883 — **692px clear** |
| fade | 134→154, `pointer-events: none` (computed) |
| truncation | a row's text measured `scrollWidth` 1428 vs `clientWidth` 684, `text-overflow: ellipsis` |
| at scrollTop 0 | no stack element and no fade; the first request sits at container top 0 |
| partial scroll (900) | exactly one row, "1 of 5", no pill |
| click "3 of 5" | `scrollTop` 5035 → 1642; arrival at container top 118, classes unchanged on every request |
| session switch | stack absent before scrolling; after scrolling, "1 of 2" — no stale "of 5" labels |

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

The transcript's tool blocks, the artifact panel and the composer are untouched. The fade
uses the tokens already in `globals.css` (`--background`, `--secondary`, `--border`,
`--foreground`, `--muted-foreground`) plus `--radius-block`, and matches the chat column's
`dark:bg-stone-950` in dark mode.
