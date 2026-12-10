const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("harnessDesktop", {
  copyText: (text) => ipcRenderer.invoke("harness:copy-text", text),
  reconnect: () => ipcRenderer.send("harness:reconnect"),
  openSettings: () => ipcRenderer.send("harness:settings"),
  chooseProject: () => ipcRenderer.invoke("harness:choose-project"),
  authorizeProject: (token, selectionId) => ipcRenderer.invoke("harness:authorize-project", token, selectionId),
  cancelProjectSelection: (selectionId) => ipcRenderer.invoke("harness:cancel-project-selection", selectionId),
  removeProject: (token, workspaceId) => ipcRenderer.invoke("harness:remove-project", token, workspaceId),
  getPanelCollapsed: (panel) => ipcRenderer.sendSync("harness:read-panel", panel),
  setPanelCollapsed: (panel, value) => ipcRenderer.send("harness:write-panel", panel, value),
  getAppearance: () => ipcRenderer.sendSync("harness:read-appearance"),
  setAppearance: (mode, accent) => ipcRenderer.send("harness:write-appearance", mode, accent),
  getNotificationsEnabled: () => ipcRenderer.sendSync("harness:read-notifications"),
  setNotificationsEnabled: (enabled) => ipcRenderer.send("harness:write-notifications", enabled),
  notifyRun: (sessionId, runId, status) => ipcRenderer.send("harness:notify-run", sessionId, runId, status),
  onOpenSession: (callback) => {
    const listener = (_event, sessionId) => callback(sessionId);
    ipcRenderer.on("harness:open-session", listener);
    return () => ipcRenderer.removeListener("harness:open-session", listener);
  },
});
