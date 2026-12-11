const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

async function desktopMain(writeText) {
  const handlers = new Map();
  const webContents = {
    mainFrame: { url: `http://127.0.0.1:8765/desktop#bootstrap=${"a".repeat(43)}` },
    on() {},
    setWindowOpenHandler() {},
  };
  const window = {
    webContents,
    loadURL: async () => {},
    show() {},
  };
  const electron = {
    app: { whenReady: async () => {}, getPath: () => "/tmp", on() {}, quit() {}, exit() {} },
    BrowserWindow: class { constructor() { return window; } },
    clipboard: { writeText },
    dialog: {},
    ipcMain: { on() {}, handle(channel, listener) { handlers.set(channel, listener); } },
    Menu: { buildFromTemplate: () => ({}), setApplicationMenu() {} },
    nativeTheme: { themeSource: "system" },
    Notification: class {},
    session: { fromPartition: () => ({
      setPermissionCheckHandler() {},
      setPermissionRequestHandler() {},
      webRequest: { onBeforeRequest() {} },
    }) },
  };
  const context = {
    require(name) {
      if (name === "electron") return electron;
      if (name === "node:path") return { join };
      if (name === "node:fs") return { readFileSync: () => webContents.mainFrame.url };
      if (name === "./preferences.cjs") return { uiPreferences: () => ({ getAppearance: () => ({ mode: "system" }) }) };
      if (name === "./notification.cjs") return { notificationBody: () => null };
      if (name === "./launch-request.cjs") return { parseLaunchRequest: (address) => ({ url: new URL(address), nativeSecret: "test-secret" }) };
      if (name === "./project-control.cjs") return { createProjectControl: () => ({ chooseProject: async () => ({}), removeProject: async () => ({}) }) };
      if (name === "./project-consent.cjs") return { createProjectConsent: () => async () => false };
      throw new Error(`Unexpected require: ${name}`);
    },
    URL,
    __dirname,
    process: { platform: "win32" },
    console,
  };
  runInNewContext(readFileSync(join(__dirname, "main.cjs"), "utf8"), context);
  await new Promise(setImmediate);
  return { handlers, webContents };
}

test("desktop clipboard IPC writes the exact message only for the workbench frame", async () => {
  const copied = [];
  const { handlers, webContents } = await desktopMain((text) => copied.push(text));
  const copy = handlers.get("harness:copy-text");
  assert.equal(typeof copy, "function");
  const trusted = { sender: webContents, senderFrame: webContents.mainFrame };
  assert.equal(await copy(trusted, "  First line\nSecond line  "), true);
  assert.equal(await copy({ sender: webContents, senderFrame: {} }, "private"), false);
  assert.equal(await copy(trusted, { text: "private" }), false);
  assert.deepEqual(copied, ["  First line\nSecond line  "]);
});

test("desktop clipboard IPC returns failure when the OS write fails", async () => {
  const { handlers, webContents } = await desktopMain(() => { throw new Error("clipboard unavailable"); });
  const copy = handlers.get("harness:copy-text");
  assert.equal(typeof copy, "function");
  assert.equal(await copy({ sender: webContents, senderFrame: webContents.mainFrame }, "message"), false);
});

test("workbench renderer has no IPC channel that can authorize a project folder", async () => {
  const { handlers } = await desktopMain(() => {});
  assert.equal(handlers.has("harness:choose-project"), true);
  assert.equal(handlers.has("harness:authorize-project"), false);
  assert.equal(handlers.has("harness:cancel-project-selection"), false);
});

test("preload exposes an asynchronous copy action to the renderer", async () => {
  let desktop;
  const calls = [];
  runInNewContext(readFileSync(join(__dirname, "preload.cjs"), "utf8"), {
    require(name) {
      assert.equal(name, "electron");
      return {
        contextBridge: { exposeInMainWorld(_name, value) { desktop = value; } },
        ipcRenderer: { invoke: async (...args) => { calls.push(args); return true; } },
      };
    },
  });
  assert.equal(await desktop.copyText("Message"), true);
  assert.deepEqual(calls, [["harness:copy-text", "Message"]]);
});
