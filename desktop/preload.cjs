const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("harnessDesktop", {
  reconnect: () => ipcRenderer.send("harness:reconnect"),
  openSettings: () => ipcRenderer.send("harness:settings"),
  getPanelCollapsed: (panel) => ipcRenderer.sendSync("harness:read-panel", panel),
  setPanelCollapsed: (panel, value) => ipcRenderer.send("harness:write-panel", panel, value),
});
