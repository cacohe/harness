const test = require("node:test");
const assert = require("node:assert/strict");
const { createProjectControl } = require("./project-control.cjs");

test("cancelled picker never sends a project grant", async () => {
  const requests = [];
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: true, filePaths: [] }) },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async (...args) => { requests.push(args); throw new Error("unexpected request"); },
  });
  assert.deepEqual(await control.chooseProject("bearer"), { cancelled: true });
  assert.equal(requests.length, 0);
});

test("chosen folder stays pending until its opaque selection is authorized", async () => {
  const requests = [];
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }) },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    makeSelectionId: () => "selection-1", now: () => 1_000, selectionTtlMs: 60_000,
    fetcher: async (...args) => {
      requests.push(args);
      return Response.json({ workspace_id: "project", root: "C:\\work\\project" });
    },
  });
  assert.deepEqual(await control.chooseProject(), {
    selection: { id: "selection-1", root: "C:\\work\\project", expiresAt: 61_000 },
  });
  assert.equal(requests.length, 0);
  const result = await control.authorizeProject("bearer", "selection-1");
  assert.equal(result.project.workspace_id, "project");
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "http://127.0.0.1:8765/v1/projects");
  assert.equal(JSON.parse(requests[0][1].body).root, "C:\\work\\project");
  assert.equal(requests[0][1].headers["X-Harness-Native-Control"], "secret");
  await assert.rejects(
    control.authorizeProject("bearer", "selection-1"),
    /selection is no longer available/i,
  );
  assert.equal(requests.length, 1);
});

test("cancelled project selection cannot be authorized", async () => {
  const requests = [];
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }) },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    makeSelectionId: () => "selection-1", now: () => 1_000,
    fetcher: async (...args) => { requests.push(args); throw new Error("unexpected request"); },
  });
  await control.chooseProject();
  assert.deepEqual(control.cancelProjectSelection("selection-1"), { cancelled: true });
  await assert.rejects(
    control.authorizeProject("bearer", "selection-1"),
    /selection is no longer available/i,
  );
  assert.equal(requests.length, 0);
});

test("expired project selection cannot be authorized", async () => {
  let currentTime = 1_000;
  const requests = [];
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }) },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    makeSelectionId: () => "selection-1", now: () => currentTime, selectionTtlMs: 500,
    fetcher: async (...args) => { requests.push(args); throw new Error("unexpected request"); },
  });
  await control.chooseProject();
  currentTime = 1_501;
  await assert.rejects(
    control.authorizeProject("bearer", "selection-1"),
    /selection has expired/i,
  );
  assert.equal(requests.length, 0);
});

test("removal confirms the server's folder and uses native control", async () => {
  const requests = [];
  const prompts = [];
  const control = createProjectControl({
    dialog: { showMessageBox: async (_window, options) => { prompts.push(options); return { response: 1 }; } },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async (url, options) => {
      requests.push([url, options]);
      return url.endsWith("/context")
        ? Response.json({ model: "test", workspaces: [{ workspace_id: "project", root: "C:\\work\\project" }] })
        : new Response(null, { status: 204 });
    },
  });
  assert.deepEqual(await control.removeProject("bearer", "project"), { removed: "project" });
  assert.match(prompts[0].detail, /C:\\work\\project/);
  assert.equal(requests[1][0], "http://127.0.0.1:8765/v1/projects/project");
  assert.equal(requests[1][1].method, "DELETE");
});
