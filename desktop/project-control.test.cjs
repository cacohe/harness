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

test("native confirmation grants only the chosen folder with the private secret", async () => {
  const requests = [];
  const control = createProjectControl({
    dialog: {
      showOpenDialog: async () => ({ canceled: false, filePaths: ["C:\\work\\project"] }),
      showMessageBox: async () => ({ response: 1 }),
    },
    window: {}, origin: "http://127.0.0.1:8765", nativeSecret: "secret",
    fetcher: async (...args) => {
      requests.push(args);
      return Response.json({ workspace_id: "project", root: "C:\\work\\project" });
    },
  });
  const result = await control.chooseProject("bearer");
  assert.equal(result.project.workspace_id, "project");
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "http://127.0.0.1:8765/v1/projects");
  assert.equal(JSON.parse(requests[0][1].body).root, "C:\\work\\project");
  assert.equal(requests[0][1].headers["X-Harness-Native-Control"], "secret");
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
