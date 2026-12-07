const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("harnessDesktop", {
  reconnect: () => ipcRenderer.send("harness:reconnect"),
  openSettings: () => ipcRenderer.send("harness:settings"),
  getPanelCollapsed: (panel) => ipcRenderer.sendSync("harness:read-panel", panel),
  setPanelCollapsed: (panel, value) => ipcRenderer.send("harness:write-panel", panel, value),
  getAppearance: () => ipcRenderer.sendSync("harness:read-appearance"),
  setAppearance: (mode, accent) => ipcRenderer.send("harness:write-appearance", mode, accent),
});
