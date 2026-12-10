const { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, nativeTheme, Notification, session } = require("electron");
const { join } = require("node:path");
const { uiPreferences } = require("./preferences.cjs");
const { readFileSync } = require("node:fs");
const { notificationBody } = require("./notification.cjs");
const { parseLaunchRequest } = require("./launch-request.cjs");
const { createProjectControl } = require("./project-control.cjs");

async function openWindow() {
  const { url: launchUrl, nativeSecret } = parseLaunchRequest(readFileSync(0, "utf8"));
  await app.whenReady();
  const ui = uiPreferences(app.getPath("userData"));
  nativeTheme.themeSource = ui.getAppearance().mode;
  const browserSession = session.fromPartition("harness-desktop");
  browserSession.setPermissionCheckHandler(() => false);
  browserSession.setPermissionRequestHandler((_contents, _permission, respond) => respond(false));
  browserSession.webRequest.onBeforeRequest(({ url }, respond) => {
    respond({ cancel: new URL(url).origin !== launchUrl.origin });
  });

  const window = new BrowserWindow({
    title: "Harness",
    width: 1260,
    height: 840,
    minWidth: 360,
    minHeight: 560,
    backgroundColor: nativeTheme.shouldUseDarkColors ? "#15191f" : "#fcfcfb",
    show: false,
    autoHideMenuBar: process.platform !== "darwin",
    webPreferences: {
      session: browserSession,
      preload: join(__dirname, "preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      devTools: false,
    },
  });
  window.webContents.on("will-frame-navigate", (event) => event.preventDefault());
  window.webContents.on("will-redirect", (event) => event.preventDefault());
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  function fromWorkbench(event) {
    const frame = event.senderFrame;
    return event.sender === window.webContents && frame && frame === window.webContents.mainFrame
      && new URL(frame.url).origin === launchUrl.origin;
  }
  const projects = createProjectControl({ dialog, window, origin: launchUrl.origin, nativeSecret });
  ipcMain.handle("harness:choose-project", async (event) => {
    if (!fromWorkbench(event)) throw new Error("Unauthorized project request");
    return projects.chooseProject();
  });
  ipcMain.handle("harness:authorize-project", async (event, token, selectionId) => {
    if (!fromWorkbench(event) || typeof token !== "string" || token.length > 256) throw new Error("Unauthorized project request");
    return projects.authorizeProject(token, selectionId);
  });
  ipcMain.handle("harness:cancel-project-selection", async (event, selectionId) => {
    if (!fromWorkbench(event)) throw new Error("Unauthorized project request");
    return projects.cancelProjectSelection(selectionId);
  });
  ipcMain.handle("harness:remove-project", async (event, token, workspaceId) => {
    if (!fromWorkbench(event) || typeof token !== "string" || token.length > 256) throw new Error("Unauthorized project request");
    return projects.removeProject(token, workspaceId);
  });
  ipcMain.handle("harness:copy-text", (event, text) => {
    if (!fromWorkbench(event) || typeof text !== "string") return false;
    try {
      clipboard.writeText(text);
      return true;
    } catch {
      return false;
    }
  });
  ipcMain.on("harness:read-panel", (event, panel) => {
    event.returnValue = !!fromWorkbench(event) && typeof panel === "string" && ui.getPanel(panel);
  });
  ipcMain.on("harness:write-panel", (event, panel, value) => {
    if (!fromWorkbench(event) || typeof panel !== "string") return;
    try {
      ui.setPanel(panel, value);
    } catch {
      console.error("Harness could not save the panel layout.");
    }
  });
  ipcMain.on("harness:read-appearance", (event) => {
    event.returnValue = fromWorkbench(event) ? ui.getAppearance() : { mode: "system", accent: "blue" };
  });
  ipcMain.on("harness:write-appearance", (event, mode, accent) => {
    if (!fromWorkbench(event)) return;
    try {
      if (!ui.setAppearance(mode, accent)) return;
      nativeTheme.themeSource = mode;
      window.setBackgroundColor(nativeTheme.shouldUseDarkColors ? "#15191f" : "#fcfcfb");
    } catch {
      console.error("Harness could not save the appearance preference.");
    }
  });
  ipcMain.on("harness:read-notifications", (event) => {
    event.returnValue = !!fromWorkbench(event) && ui.getNotifications();
  });
  ipcMain.on("harness:write-notifications", (event, enabled) => {
    if (fromWorkbench(event)) ui.setNotifications(enabled);
  });
  const notified = new Set();
  ipcMain.on("harness:notify-run", (event, sessionId, runId, status) => {
    if (!fromWorkbench(event) || !ui.getNotifications() || window.isFocused() || !Notification.isSupported()) return;
    const body = notificationBody(sessionId, runId, status);
    if (!body) return;
    const key = `${sessionId}:${runId}:${status}`;
    if (notified.has(key)) return;
    if (notified.size > 512) notified.clear();
    notified.add(key);
    const notice = new Notification({ title: "Harness", body });
    notice.on("click", () => {
      window.show();
      window.focus();
      window.webContents.send("harness:open-session", sessionId);
    });
    notice.show();
  });

  let confirming = false;
  async function confirmAction(settings) {
    if (confirming) return;
    confirming = true;
    try {
      const action = settings ? "Open settings" : "Reconnect";
      const { response } = await dialog.showMessageBox(window, {
        type: "question",
        message: settings ? "Open Harness settings?" : "Reconnect to Harness?",
        detail: settings
          ? "This closes the workbench and stops the local service. Finish active runs and copy unsent drafts before continuing."
          : "This revokes the local window session, then authorizes a new window. Provider API keys are kept. Copy unsent drafts before continuing; active runs continue.",
        buttons: ["Cancel", action],
        defaultId: 0,
        cancelId: 0,
      });
      if (response === 1) app.exit(settings ? 42 : 43);
    } finally {
      confirming = false;
    }
  }
  ipcMain.on("harness:settings", (event) => {
    if (fromWorkbench(event)) void confirmAction(true);
  });
  ipcMain.on("harness:reconnect", (event) => {
    if (fromWorkbench(event)) void confirmAction(false);
  });
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(process.platform === "darwin" ? [{ role: "appMenu" }] : []),
    { label: "File", submenu: [
      { label: "Settings…", click: () => void confirmAction(true) },
      { label: "Reconnect…", click: () => void confirmAction(false) },
      { type: "separator" },
      { role: "close" },
    ] },
    { role: "editMenu" },
    { label: "View", submenu: [{ role: "zoomIn" }, { role: "zoomOut" }, { role: "resetZoom" }] },
  ]));
  await window.loadURL(launchUrl.href);
  window.show();
}

app.on("window-all-closed", () => app.quit());
openWindow().catch(() => {
  // Navigation errors can contain the one-time grant.
  console.error("Harness could not open the desktop window.");
  app.exit(1);
});
