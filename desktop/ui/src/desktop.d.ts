interface Window {
  harnessDesktop?: {
    copyText(text: string): Promise<boolean>;
    openSettings(): void;
    chooseProject(token: string): Promise<{ project: { workspace_id: string; root: string } } | { cancelled: true }>;
    removeProject(token: string, workspaceId: string): Promise<{ removed: string } | { cancelled: true }>;
    reconnect(): void;
    getPanelCollapsed(panel: "sessions" | "context"): boolean;
    setPanelCollapsed(panel: "sessions" | "context", collapsed: boolean): void;
    getAppearance(): { mode: "system" | "light" | "dark"; accent: "blue" | "violet" | "green" | "orange" };
    setAppearance(mode: "system" | "light" | "dark", accent: "blue" | "violet" | "green" | "orange"): void;
    getNotificationsEnabled(): boolean;
    setNotificationsEnabled(enabled: boolean): void;
    notifyRun(sessionId: string, runId: string, status: "approval" | "completed" | "failed"): void;
    onOpenSession(callback: (sessionId: string) => void): () => void;
  };
}
