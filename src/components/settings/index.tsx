"use client";

import { useEffect, useRef, useState } from "react";
import { useTheme, type Theme } from "@/hooks/use-theme";
import {
  AGENT_MODES,
  DEFAULT_MODE,
  MODE_HINTS,
  MODE_LABELS,
  type AgentMode,
} from "@/lib/agent-mode";
import {
  ARTIFACT_PANEL_COLLAPSED_KEY,
  MODE_STORAGE_KEY,
  readPreference,
  writePreference,
} from "@/lib/preferences";

const THEMES: Array<{ value: Theme; label: string }> = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "System" },
];

function storedAgentMode(): AgentMode {
  const raw = readPreference(MODE_STORAGE_KEY);
  if (raw && (AGENT_MODES as readonly string[]).includes(raw)) {
    return raw as AgentMode;
  }
  return DEFAULT_MODE;
}

function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (value: T) => void;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex shrink-0 rounded-md border border-stone-200 p-0.5 dark:border-stone-700"
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={`rounded px-2.5 py-1 text-xs font-medium transition-colors ${
            option.value === value
              ? "bg-stone-200 text-stone-900 dark:bg-stone-700 dark:text-stone-100"
              : "text-stone-500 hover:bg-stone-100 dark:text-stone-400 dark:hover:bg-stone-800"
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

interface SettingsDialogProps {
  onClose: () => void;
}

export function SettingsDialog({ onClose }: SettingsDialogProps) {
  const { theme, setTheme } = useTheme();
  const [mode, setModeState] = useState<AgentMode>(DEFAULT_MODE);
  const [collapsed, setCollapsedState] = useState(false);
  const dialogRef = useRef<HTMLDivElement>(null);

  // Read after mount like the other preference consumers.
  useEffect(() => {
    setModeState(storedAgentMode());
    setCollapsedState(readPreference(ARTIFACT_PANEL_COLLAPSED_KEY) === "1");
  }, []);

  useEffect(() => {
    dialogRef.current?.focus();
  }, []);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  function chooseMode(next: AgentMode) {
    setModeState(next);
    writePreference(MODE_STORAGE_KEY, next);
  }

  function chooseArtifacts(nextCollapsed: boolean) {
    setCollapsedState(nextCollapsed);
    writePreference(ARTIFACT_PANEL_COLLAPSED_KEY, nextCollapsed ? "1" : "0");
  }

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center bg-black/40 dark:bg-black/60"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Settings"
        tabIndex={-1}
        data-testid="settings-dialog"
        className="w-full max-w-md rounded-xl border border-stone-200 bg-white p-4 shadow-2xl dark:border-stone-700 dark:bg-stone-900"
      >
        <h2 className="text-sm font-semibold text-stone-800 dark:text-stone-100">
          Settings
        </h2>

        <div className="mt-4 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-xs font-medium text-stone-700 dark:text-stone-300">
                Theme
              </p>
              <p className="text-[11px] text-stone-500 dark:text-stone-400">
                System follows the OS setting.
              </p>
            </div>
            <Segmented label="Theme" value={theme} options={THEMES} onChange={setTheme} />
          </div>

          <div className="space-y-1.5">
            <div>
              <p className="text-xs font-medium text-stone-700 dark:text-stone-300">
                Default chat mode
              </p>
              <p className="text-[11px] text-stone-500 dark:text-stone-400">
                {MODE_HINTS[mode]}
              </p>
            </div>
            <Segmented
              label="Default chat mode"
              value={mode}
              options={AGENT_MODES.map((value) => ({ value, label: MODE_LABELS[value] }))}
              onChange={chooseMode}
            />
          </div>

          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-xs font-medium text-stone-700 dark:text-stone-300">
                Artifacts sidebar
              </p>
              <p className="text-[11px] text-stone-500 dark:text-stone-400">
                The state the artifacts sidebar starts in when the page loads.
              </p>
            </div>
            <Segmented
              label="Artifacts sidebar"
              value={collapsed ? "collapsed" : "open"}
              options={[
                { value: "open", label: "Open" },
                { value: "collapsed", label: "Collapsed" },
              ]}
              onChange={(value) => chooseArtifacts(value === "collapsed")}
            />
          </div>
        </div>

        <div className="mt-4 flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md bg-stone-200 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-300 dark:bg-stone-700 dark:text-stone-200 dark:hover:bg-stone-600"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
