"use client";

import { useState } from "react";
import { Settings } from "lucide-react";
import type { AuthUser } from "@/lib/auth";
import { SettingsDialog } from "@/components/settings";
import { LogoutButton } from "./logout-button";

interface AccountFooterProps {
  /** The signed-in user, or null in local/no-auth mode. */
  user: AuthUser | null;
  /** Called once the server has revoked the session, so the caller can reset. */
  onLoggedOut: () => void;
}

/**
 * The sidebar footer: the signed-in account (when there is one) with its
 * sign-out control, plus the Settings gear. Settings is shown in local mode
 * too, where there is no account to sign out of.
 */
export function AccountFooter({ user, onLoggedOut }: AccountFooterProps) {
  const [showSettings, setShowSettings] = useState(false);

  const settingsButton = (
    <button
      type="button"
      onClick={() => setShowSettings(true)}
      className="p-1 rounded hover:bg-stone-200 dark:hover:bg-stone-700 transition-colors"
      title="Settings"
      aria-label="Settings"
      data-testid="settings-button"
    >
      <Settings className="w-4 h-4 text-stone-500 dark:text-stone-400" />
    </button>
  );

  const signedIn = Boolean(user && user.id !== "local");

  return (
    <>
      {signedIn ? (
        <LogoutButton
          user={user}
          onLoggedOut={onLoggedOut}
          settingsButton={settingsButton}
        />
      ) : (
        <div className="shrink-0 border-t border-[var(--border)] px-4 py-3">
          <div className="flex items-center justify-end">{settingsButton}</div>
        </div>
      )}
      {showSettings && <SettingsDialog onClose={() => setShowSettings(false)} />}
    </>
  );
}
