"use client";

import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import {
  Bot,
  Check,
  ListTodo,
  MessageCircleQuestion,
  type LucideIcon,
} from "lucide-react";
import { AGENT_MODES, MODE_HINTS, MODE_LABELS, type AgentMode } from "@/lib/agent-mode";

/** One icon per mode: bot / todo list / question bubble. */
const MODE_ICONS: Record<AgentMode, LucideIcon> = {
  agent: Bot,
  plan: ListTodo,
  ask: MessageCircleQuestion,
};

/**
 * The composer's mode control: an icon button showing the selected mode, seated
 * flush left of the send button, with which it shares an edge — where it lands,
 * and both halves' radii, live in the `.composer-with-mode` block of
 * globals.css, since the card it sits in is CopilotKit's element.
 *
 * The list opens upward (the composer is at the bottom of the window) and is a
 * listbox whose options never take focus: the button keeps it and
 * `aria-activedescendant` points at the highlighted row, which is what makes
 * the arrow keys mean something to a screen reader.
 */
export function ModeSelector({
  mode,
  onChange,
}: {
  mode: AgentMode;
  onChange: (mode: AgentMode) => void;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(() => AGENT_MODES.indexOf(mode));
  const rootRef = useRef<HTMLDivElement>(null);
  const listId = useId();
  const Icon = MODE_ICONS[mode];

  // Close on Escape and on a click outside. Escape is bound on the window
  // because focus is one Tab away from the composer's textarea; the outside
  // click is a document listener rather than a backdrop, which would swallow
  // the click it closes on.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    const onDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);

  function choose(value: AgentMode) {
    onChange(value);
    setOpen(false);
  }

  function toggle() {
    if (open) {
      setOpen(false);
      return;
    }
    // Highlight the mode we're showing, so the check mark and the highlight agree.
    setActive(AGENT_MODES.indexOf(mode));
    setOpen(true);
  }

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (!open) return; // Enter and Space open the list through the button itself
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((index) => (index + step + AGENT_MODES.length) % AGENT_MODES.length);
    } else if (event.key === "Enter") {
      // Beat the button's own Enter → click, which would only close the list.
      event.preventDefault();
      choose(AGENT_MODES[active]);
    }
  }

  return (
    <div ref={rootRef} className="agent-mode-control" onKeyDown={onKeyDown}>
      <button
        type="button"
        aria-label={`Agent mode: ${MODE_LABELS[mode]}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={MODE_HINTS[mode]}
        onClick={toggle}
        className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-l-[18px] bg-[rgba(0,0,0,.08)] text-[#0d0d0d] transition-colors hover:bg-[rgba(0,0,0,.13)]"
      >
        <Icon className="h-[18px] w-[18px]" />
      </button>

      {open && (
        <div
          role="listbox"
          aria-label="Agent mode"
          aria-activedescendant={`${listId}-${AGENT_MODES[active]}`}
          className="absolute right-0 bottom-[calc(100%+10px)] z-50 w-72 rounded-[10px] border border-[var(--border)] bg-white p-1 shadow-[0_8px_24px_rgba(0,0,0,.1)]"
        >
          {AGENT_MODES.map((value, index) => {
            const RowIcon = MODE_ICONS[value];
            return (
              <div
                key={value}
                id={`${listId}-${value}`}
                role="option"
                aria-selected={value === mode}
                onClick={() => choose(value)}
                onMouseEnter={() => setActive(index)}
                className={`flex cursor-pointer items-start gap-[9px] rounded-[7px] px-2 py-[7px] ${
                  index === active ? "bg-[var(--accent)]" : ""
                }`}
              >
                <span className="flex h-[18px] items-center text-[#0d0d0d]">
                  <RowIcon className="h-4 w-4" />
                </span>
                <span className="flex min-w-0 flex-1 flex-col gap-px">
                  <span className="text-[12.5px] font-semibold">{MODE_LABELS[value]}</span>
                  <span className="text-[11px] text-[var(--muted-foreground)]">
                    {MODE_HINTS[value]}
                  </span>
                </span>
                {value === mode && (
                  <span className="flex h-[18px] items-center text-[#0d0d0d]">
                    <Check className="h-3.5 w-3.5" />
                  </span>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
