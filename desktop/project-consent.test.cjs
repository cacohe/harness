const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { createProjectConsent } = require("./project-consent.cjs");

function harness() {
  const windows = [];
  class ConsentWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.webContents = new EventEmitter();
      this.destroyed = false;
      windows.push(this);
    }
    async loadURL(url) { this.url = url; }
    show() { this.shown = true; }
    close() { if (!this.destroyed) { this.destroyed = true; this.emit("closed"); } }
    isDestroyed() { return this.destroyed; }
  }
  const parent = new EventEmitter();
  parent.destroyed = false;
  parent.isDestroyed = () => parent.destroyed;
  return { ConsentWindow, parent, windows };
}

test("only navigation from the isolated consent window can approve the folder", async () => {
  const { ConsentWindow, parent, windows } = harness();
  const confirm = createProjectConsent({ BrowserWindow: ConsentWindow, parent, timeoutMs: 60_000 });
  const pending = confirm("C:\\work\\<private>");
  await new Promise((resolve) => setImmediate(resolve));
  const consent = windows[0];
  const html = decodeURIComponent(consent.url.split(",", 2)[1]);
  assert.match(html, /C:\\work\\&lt;private&gt;/);
  assert.doesNotMatch(html, /C:\\work\\<private>/);
  const event = { prevented: false, preventDefault() { this.prevented = true; } };
  consent.webContents.emit("will-navigate", event, "harness-consent:approve");
  assert.equal(event.prevented, true);
  assert.equal(await pending, true);
});

test("closing either consent window or parent denies access", async () => {
  for (const closeParent of [false, true]) {
    const { ConsentWindow, parent, windows } = harness();
    const confirm = createProjectConsent({ BrowserWindow: ConsentWindow, parent, timeoutMs: 60_000 });
    const pending = confirm("C:\\work\\project");
    await new Promise((resolve) => setImmediate(resolve));
    if (closeParent) {
      parent.destroyed = true;
      parent.emit("closed");
    } else {
      windows[0].close();
    }
    assert.equal(await pending, false);
  }
});

test("consent expires and closes without approval", async () => {
  const { ConsentWindow, parent, windows } = harness();
  let expire;
  let cleared = false;
  const confirm = createProjectConsent({
    BrowserWindow: ConsentWindow,
    parent,
    timeoutMs: 500,
    setTimer: (callback) => { expire = callback; return { unref() {} }; },
    clearTimer: () => { cleared = true; },
  });
  const pending = confirm("C:\\work\\project");
  await new Promise((resolve) => setImmediate(resolve));
  expire();
  assert.equal(await pending, false);
  assert.equal(windows[0].isDestroyed(), true);
  assert.equal(cleared, true);
});

test("failure to load the consent document closes the window and denies access", async () => {
  const { ConsentWindow, parent, windows } = harness();
  ConsentWindow.prototype.loadURL = async function loadURL() {
    throw new Error("ERR_FAILED");
  };
  const confirm = createProjectConsent({ BrowserWindow: ConsentWindow, parent, timeoutMs: 60_000 });
  assert.equal(await confirm("C:\\work\\project"), false);
  assert.equal(windows[0].isDestroyed(), true);
});
