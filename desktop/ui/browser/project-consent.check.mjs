import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { EventEmitter } from "node:events";
import { test } from "node:test";

import { chromium } from "playwright";

const require = createRequire(import.meta.url);
const { createProjectConsent } = require("../../project-consent.cjs");

function consentHarness() {
  const windows = [];
  class ConsentWindow extends EventEmitter {
    constructor() {
      super();
      this.webContents = new EventEmitter();
      this.destroyed = false;
      windows.push(this);
    }
    async loadURL(url) { this.url = url; }
    show() {}
    close() {
      if (!this.destroyed) {
        this.destroyed = true;
        this.emit("closed");
      }
    }
    isDestroyed() { return this.destroyed; }
  }
  const parent = new EventEmitter();
  parent.isDestroyed = () => false;
  return { ConsentWindow, parent, windows };
}

for (const [button, expected] of [["Authorize project", true], ["Cancel", false]]) {
  test(`the real ${button} form navigation settles consent`, async () => {
    const browser = await chromium.launch({
      executablePath: process.env.CHROME_BIN || undefined,
      args: ["--no-sandbox"],
    });
    const { ConsentWindow, parent, windows } = consentHarness();
    const confirm = createProjectConsent({ BrowserWindow: ConsentWindow, parent, timeoutMs: 60_000 });
    const pending = confirm("C:\\work\\project");

    try {
      const page = await browser.newPage();
      await page.goto(windows[0].url);
      const navigation = page.waitForRequest((request) => request.url().startsWith("harness-consent:"));
      await page.getByRole("button", { name: button }).click({ noWaitAfter: true });
      const request = await navigation;

      const event = { prevented: false, preventDefault() { this.prevented = true; } };
      windows[0].webContents.emit("will-navigate", event, request.url());
      const outcome = await Promise.race([
        pending,
        new Promise((resolve) => setTimeout(() => resolve("unsettled"), 100)),
      ]);

      assert.equal(event.prevented, true);
      assert.equal(outcome, expected, `navigation ${request.url()} did not settle consent`);
    } finally {
      if (!windows[0].isDestroyed()) windows[0].close();
      await browser.close();
    }
  });
}
