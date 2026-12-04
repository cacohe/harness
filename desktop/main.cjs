const { app, BrowserWindow, Menu, session } = require("electron");
const { readFileSync } = require("node:fs");

function readLaunchUrl() {
  const input = readFileSync(0, "utf8").trim();
  if (input.length > 512) throw new Error("Invalid launch request");
  const url = new URL(input);
  if (
    url.protocol !== "http:" ||
    url.hostname !== "127.0.0.1" ||
    !url.port ||
    url.username ||
    url.password ||
    url.pathname !== "/" ||
    url.search !== "?desktop=1" ||
    !/^#bootstrap=[A-Za-z0-9_-]{43}$/.test(url.hash)
  ) throw new Error("Invalid launch request");
  return url;
}

async function openWindow() {
  const launchUrl = readLaunchUrl();
  await app.whenReady();
  const browserSession = session.fromPartition("harness-desktop");
  browserSession.setPermissionCheckHandler(() => false);
  browserSession.setPermissionRequestHandler((_contents, _permission, respond) => respond(false));
  browserSession.webRequest.onBeforeRequest(({ url }, respond) => {
    respond({ cancel: new URL(url).origin !== launchUrl.origin });
  });

  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "File", submenu: [{ role: "close" }] },
    { role: "editMenu" },
    { label: "View", submenu: [{ role: "zoomIn" }, { role: "zoomOut" }, { role: "resetZoom" }] },
  ]));

  const window = new BrowserWindow({
    title: "Harness",
    width: 1260,
    height: 840,
    minWidth: 800,
    minHeight: 560,
    backgroundColor: "#101317",
    show: false,
    webPreferences: {
      session: browserSession,
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      devTools: false,
    },
  });
  window.webContents.on("will-frame-navigate", (event) => event.preventDefault());
  window.webContents.on("will-redirect", (event) => event.preventDefault());
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  await window.loadURL(launchUrl.href);
  window.show();
}

app.on("window-all-closed", () => app.quit());
openWindow().catch(() => {
  // Navigation errors can contain the one-time grant.
  console.error("Harness could not open the desktop window.");
  app.exit(1);
});
