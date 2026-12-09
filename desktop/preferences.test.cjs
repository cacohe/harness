const assert = require("node:assert/strict");
const { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");

test("appearance and panels share one user interface preference file", (t) => {
  const { uiPreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-ui-"));
  t.after(() => rmSync(directory, { recursive: true }));
  const first = uiPreferences(directory);
  first.setAppearance("dark", "green");
  first.setPanel("context", true);
  const second = uiPreferences(directory);
  assert.deepEqual(second.getAppearance(), { mode: "dark", accent: "green" });
  assert.equal(second.getPanel("context"), true);
  assert.deepEqual(readdirSync(directory), ["ui.json"]);
});

test("desktop notification preference persists and validates writes", (t) => {
  const { uiPreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-notify-"));
  t.after(() => rmSync(directory, { recursive: true }));
  const first = uiPreferences(directory);
  assert.equal(first.getNotifications(), true);
  assert.equal(first.setNotifications(false), true);
  assert.equal(first.setNotifications("off"), false);
  assert.equal(uiPreferences(directory).getNotifications(), false);
});

test("notification payload contains only a fixed status message", () => {
  const { notificationBody } = require("./notification.cjs");
  assert.equal(notificationBody("session-1", "run-1", "approval"), "A task needs your approval.");
  assert.equal(notificationBody("session-1", "run-1", "completed"), "A task has completed.");
  assert.equal(notificationBody("../../secret", "run-1", "completed"), null);
  assert.equal(notificationBody("session-1", "../../secret", "completed"), null);
  assert.equal(notificationBody("session-1", "run-1", "unknown"), null);
});

test("new desktop installs hide run details but preserve an explicit expanded choice", (t) => {
  const { uiPreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-ui-default-panel-"));
  t.after(() => rmSync(directory, { recursive: true }));
  const first = uiPreferences(directory);
  assert.equal(first.getPanel("sessions"), false);
  assert.equal(first.getPanel("context"), true);
  first.setPanel("context", false);
  assert.equal(uiPreferences(directory).getPanel("context"), false);
});

test("combined preferences import old files once without deleting them", (t) => {
  const { uiPreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-ui-migrate-"));
  t.after(() => rmSync(directory, { recursive: true }));
  writeFileSync(join(directory, "appearance.json"), JSON.stringify({ mode: "light", accent: "orange" }));
  writeFileSync(join(directory, "panels.json"), JSON.stringify({ sessions: true, context: false }));
  const settings = uiPreferences(directory);
  assert.deepEqual(settings.getAppearance(), { mode: "light", accent: "orange" });
  assert.equal(settings.getPanel("sessions"), true);
  assert.equal(JSON.parse(readFileSync(join(directory, "ui.json"), "utf8")).panels.sessions, true);
  assert.equal(readdirSync(directory).length, 3);
});

test("damaged combined preferences do not reread old preferences", (t) => {
  const { uiPreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-ui-damaged-"));
  t.after(() => rmSync(directory, { recursive: true }));
  writeFileSync(join(directory, "appearance.json"), JSON.stringify({ mode: "dark" }));
  writeFileSync(join(directory, "ui.json"), "damaged");
  assert.deepEqual(uiPreferences(directory).getAppearance(), { mode: "system", accent: "blue" });
});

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

test("desktop appearance survives relaunch and rejects unknown values", (t) => {
  const { appearancePreferences } = require("./preferences.cjs");
  const directory = mkdtempSync(join(tmpdir(), "harness-appearance-"));
  t.after(() => rmSync(directory, { recursive: true }));
  const file = join(directory, "appearance.json");
  const first = appearancePreferences(file);
  assert.deepEqual(first.get(), { mode: "system", accent: "blue" });
  assert.equal(first.set("dark", "green"), true);
  assert.equal(first.set("unknown", "green"), false);
  assert.deepEqual(appearancePreferences(file).get(), { mode: "dark", accent: "green" });
  assert.deepEqual(JSON.parse(readFileSync(file, "utf8")), { mode: "dark", accent: "green" });
  writeFileSync(file, JSON.stringify({ mode: "invalid", accent: "orange" }));
  assert.deepEqual(appearancePreferences(file).get(), { mode: "system", accent: "orange" });
});
