interface Window {
  harnessDesktop?: {
    openSettings(): void;
    reconnect(): void;
    getPanelCollapsed(panel: "sessions" | "context"): boolean;
    setPanelCollapsed(panel: "sessions" | "context", collapsed: boolean): void;
    getAppearance(): { mode: "system" | "light" | "dark"; accent: "blue" | "violet" | "green" | "orange" };
    setAppearance(mode: "system" | "light" | "dark", accent: "blue" | "violet" | "green" | "orange"): void;
  };
}
