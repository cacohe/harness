import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

import { chromium } from "playwright";

const appCss = await readFile(new URL("../src/app/app.css", import.meta.url), "utf8");
const workbenchCss = await readFile(new URL("../src/workbench/workbench.css", import.meta.url), "utf8");

function workbenchPage({ sidebar = false } = {}) {
  const messages = Array.from({ length: 100 }, (_, index) => `
    <article class="interaction interaction--assistant_message">
      <p class="interaction__role">Harness</p>
      <p>Message ${index}: ${"Long conversation text. ".repeat(16)}</p>
    </article>`).join("");

  return `<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
    <style>${appCss}\n${workbenchCss}</style></head><body><div id="root">
    <main class="shell shell--desktop">
      <header class="shell__bar"><div class="shell__brand"><h1>Harness</h1></div>
        <div class="desktop-context"><span>Project</span></div>
        <div class="shell__actions"><button>Settings</button></div></header>
      <div class="workbench ${sidebar ? "" : "workbench--sessions-collapsed"} workbench--context-collapsed">
        ${sidebar ? '<aside class="workbench__sessions"><div style="height: 2000px">Sessions</div></aside>' : ""}
        <div class="workbench__primary"><div class="workbench__toolbar">Conversation</div>
          <section class="conversation"><div class="conversation__scroll">
            <div class="conversation__timeline">${messages}</div></div>
            <form class="composer"><textarea aria-label="Message"></textarea></form>
          </section></div></div></main>
    <!-- Simulate a stray overflow source so root clipping is observable. -->
    <div style="height: 200px" aria-hidden="true"></div>
    </div></body></html>`;
}

test("the sessions sidebar does not pass wheel input to the document", async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_BIN || undefined,
    args: ["--no-sandbox"],
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    await page.setContent(workbenchPage({ sidebar: true }));
    await page.addStyleTag({ content: `
      html:has(.shell--desktop), html:has(.shell--desktop) body,
      html:has(.shell--desktop) #root { height: auto; overflow: visible; }
    ` });
    const sidebar = page.locator(".workbench__sessions");
    await sidebar.hover();
    await page.mouse.wheel(0, 20_000);
    await page.waitForFunction(() => {
      const element = document.querySelector(".workbench__sessions");
      return element.scrollTop > 0 && element.scrollTop + element.clientHeight >= element.scrollHeight - 1;
    });
    await page.mouse.wheel(0, 2_000);
    await page.waitForTimeout(100);
    assert.equal(await page.evaluate(() => window.scrollY), 0);
  } finally {
    await browser.close();
  }
});

for (const viewport of [
  { width: 1280, height: 800 },
  { width: 480, height: 700 },
  { width: 1920, height: 1080 },
]) {
  test(`desktop scroll stays inside the workbench at ${viewport.width}×${viewport.height}`, async () => {
    const browser = await chromium.launch({
      executablePath: process.env.CHROME_BIN || undefined,
      args: ["--no-sandbox"],
    });
    try {
      const page = await browser.newPage({ viewport });
      await page.setContent(workbenchPage());
      const conversation = page.locator(".conversation__scroll");
      await conversation.hover();
      await page.mouse.wheel(0, 20_000);
      await page.waitForFunction(() => {
        const element = document.querySelector(".conversation__scroll");
        return element.scrollTop > 0 && element.scrollTop + element.clientHeight >= element.scrollHeight - 1;
      });
      for (let index = 0; index < 3; index += 1) await page.mouse.wheel(0, 2_000);
      await page.waitForTimeout(100);

      const position = await page.evaluate(() => ({
        page: window.scrollY,
        html: document.documentElement.scrollTop,
        body: document.body.scrollTop,
        shell: document.querySelector(".shell--desktop").getBoundingClientRect().top,
      }));
      assert.deepEqual(position, { page: 0, html: 0, body: 0, shell: 0 });
      await page.locator(".shell__bar").hover();
      await page.mouse.wheel(0, 2_000);
      await page.waitForTimeout(100);
      assert.equal(await page.evaluate(() => window.scrollY), 0);

      // Exercise scroll chaining independently of the root overflow guard.
      await page.addStyleTag({ content: `
        html:has(.shell--desktop), html:has(.shell--desktop) body,
        html:has(.shell--desktop) #root { height: auto; overflow: visible; }
      ` });
      await conversation.hover();
      await page.mouse.wheel(0, 2_000);
      await page.waitForTimeout(100);
      assert.equal(await page.evaluate(() => window.scrollY), 0);
    } finally {
      await browser.close();
    }
  });
}
