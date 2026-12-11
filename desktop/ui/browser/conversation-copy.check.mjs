import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

import { chromium } from "playwright";

const appCss = await readFile(new URL("../src/app/app.css", import.meta.url), "utf8");
const workbenchCss = await readFile(new URL("../src/workbench/workbench.css", import.meta.url), "utf8");
const markup = `<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><style>${appCss}\n${workbenchCss}</style></head><body>
  <div class="conversation__timeline">
    <article class="interaction interaction--user_message">
      <p class="interaction__role">You</p><p class="interaction__body">A user message</p>
      <div class="interaction__actions interaction__actions--user"><button class="interaction__copy" aria-label="Copy user message"><svg viewBox="0 0 20 20"></svg></button></div>
    </article>
    <article class="interaction interaction--assistant_message">
      <p class="interaction__role">Harness</p><p class="interaction__body">An assistant response</p>
      <div class="interaction__actions interaction__actions--assistant"><button class="interaction__copy" aria-label="Copy Harness message"><svg viewBox="0 0 20 20"></svg></button></div>
    </article>
  </div></body></html>`;

test("desktop copy actions reveal on mouse hover and keyboard focus without moving messages", async () => {
  const browser = await chromium.launch({ args: ["--no-sandbox"] });
  try {
    const page = await browser.newPage({ viewport: { width: 900, height: 700 } });
    await page.setContent(markup);
    const user = page.locator(".interaction--user_message");
    const userCopy = user.getByRole("button", { name: "Copy user message" });
    const assistantCopy = page.getByRole("button", { name: "Copy Harness message" });
    const initialBox = await user.boundingBox();

    assert.equal(await userCopy.evaluate((node) => getComputedStyle(node).opacity), "0");
    assert.equal(await assistantCopy.evaluate((node) => getComputedStyle(node).opacity), "1");
    await user.hover();
    assert.equal(await userCopy.evaluate((node) => getComputedStyle(node).opacity), "1");
    await page.mouse.move(800, 400);
    await page.keyboard.press("Tab");
    assert.equal(await userCopy.evaluate((node) => getComputedStyle(node).opacity), "1");
    assert.deepEqual(await user.boundingBox(), initialBox);

    const error = await user.locator(".interaction__actions").evaluate((actions) => {
      const feedback = document.createElement("span");
      feedback.className = "interaction__copy-announcement interaction__copy-announcement--error";
      feedback.textContent = "Could not copy message";
      actions.append(feedback);
      return { clip: getComputedStyle(feedback).clip, box: feedback.getBoundingClientRect().toJSON() };
    });
    assert.equal(error.clip, "auto");
    assert.ok(error.box.width > 100);
    assert.deepEqual(await user.boundingBox(), initialBox);
  } finally {
    await browser.close();
  }
});

test("user copy action stays visible on touch screens", async () => {
  const browser = await chromium.launch({ args: ["--no-sandbox"] });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 700 }, isMobile: true, hasTouch: true });
    await page.setContent(markup);
    assert.equal(await page.evaluate(() => matchMedia("(hover: none)").matches), true);
    assert.equal(await page.getByRole("button", { name: "Copy user message" }).evaluate((node) => getComputedStyle(node).opacity), "1");
  } finally {
    await browser.close();
  }
});
