const test = require("node:test");
const assert = require("node:assert/strict");
const { createProjectControl } = require("./project-control.cjs");

test("cancelled picker never asks for consent or sends a project grant", async () => {
  const requests = [];
  let consentCalls = 0;
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: true, filePaths: [] }) },
    confirmProjectFolder: async () => { consentCalls += 1; return true; },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async (...args) => { requests.push(args); throw new Error("unexpected request"); },
  });
  assert.deepEqual(await control.chooseProject("bearer"), { cancelled: true });
  assert.equal(consentCalls, 0);
  assert.equal(requests.length, 0);
});

test("project grant waits for approval from the isolated app consent window", async () => {
  const requests = [];
  let approve;
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }) },
    confirmProjectFolder: () => new Promise((resolve) => { approve = resolve; }),
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async (...args) => {
      requests.push(args);
      return Response.json({ workspace_id: "project", root: "C:\\work\\project" });
    },
  });

  const pending = control.chooseProject("bearer");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests.length, 0);
  approve(true);

  const result = await pending;
  assert.equal(result.project.workspace_id, "project");
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "http://127.0.0.1:8765/v1/projects");
  assert.equal(JSON.parse(requests[0][1].body).root, "C:\\work\\project");
  assert.equal(requests[0][1].headers["X-Harness-Native-Control"], "secret");
});

test("declined app consent never sends a project grant", async () => {
  const requests = [];
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }) },
    confirmProjectFolder: async () => false,
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async (...args) => { requests.push(args); throw new Error("unexpected request"); },
  });
  assert.deepEqual(await control.chooseProject("bearer"), { cancelled: true });
  assert.equal(requests.length, 0);
});

test("folder picker result is discarded when the parent window was destroyed", async () => {
  let consentCalls = 0;
  const control = createProjectControl({
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }) },
    confirmProjectFolder: async () => { consentCalls += 1; return true; },
    window: { isDestroyed: () => true }, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async () => { throw new Error("unexpected request"); },
  });
  assert.deepEqual(await control.chooseProject("bearer"), { cancelled: true });
  assert.equal(consentCalls, 0);
});

test("removal confirms the server's folder and uses native control", async () => {
  const requests = [];
  const prompts = [];
  const control = createProjectControl({
    dialog: { showMessageBox: async (_window, options) => { prompts.push(options); return { response: 1 }; } },
    confirmProjectFolder: async () => false,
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
