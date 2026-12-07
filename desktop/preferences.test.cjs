const assert = require("node:assert/strict");
const { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");

test("a fresh window restores only boolean panel preferences", (t) => {
  const { panelPreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-panels-"));
  t.after(() => rmSync(directory, { recursive: true }));
  const file = join(directory, "panels.json");
  const first = panelPreferences(file);
  first.set("context", true);
  first.set("sessions", true);
  first.set("sessions", false);
  first.set("context", "secret");
  first.set("credential", true);
  const reopened = panelPreferences(file);
  assert.equal(reopened.get("context"), true);
  assert.equal(reopened.get("sessions"), false);
  assert.deepEqual(JSON.parse(readFileSync(file, "utf8")), { sessions: false, context: true });
  assert.deepEqual(readdirSync(directory), ["panels.json"]);
  writeFileSync(file, "broken");
  assert.equal(panelPreferences(file).get("context"), false);
});
