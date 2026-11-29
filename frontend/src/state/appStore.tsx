import React, { createContext, useContext, useEffect, useMemo, useState } from "react";

interface AppStoreValue {
  /** The run the user last opened. Used by the Details section as its default run. */
  activeRunId: string;
  setActiveRunId: (id: string) => void;
  theme: "light" | "dark";
  toggleTheme: () => void;
}

const AppStoreContext = createContext<AppStoreValue | null>(null);

const DEFAULT_SEEDED_RUN_ID = "run_20261124_093000_mmix";

function readStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // storage can be unavailable (private mode); the app works without it
  }
}

export function AppStoreProvider({ children }: { children: React.ReactNode }) {
  const [activeRunId, setActiveRunIdState] = useState<string>(
    () => readStorage("wop_active_run_id") || DEFAULT_SEEDED_RUN_ID
  );

  const [theme, setTheme] = useState<"light" | "dark">(() =>
    readStorage("wop_theme") === "dark" ? "dark" : "light"
  );

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    writeStorage("wop_theme", theme);
  }, [theme]);

  const value = useMemo(
    () => ({
      activeRunId,
      setActiveRunId: (id: string) => {
        setActiveRunIdState(id);
        writeStorage("wop_active_run_id", id);
      },
      theme,
      toggleTheme: () => setTheme((prev) => (prev === "light" ? "dark" : "light")),
    }),
    [activeRunId, theme]
  );

  return <AppStoreContext.Provider value={value}>{children}</AppStoreContext.Provider>;
}

export function useAppStore(): AppStoreValue {
  const ctx = useContext(AppStoreContext);
  if (!ctx) throw new Error("useAppStore must be used inside AppStoreProvider");
  return ctx;
}
