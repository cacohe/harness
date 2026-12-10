function createProjectControl({ dialog, window, origin, nativeSecret, fetcher = fetch }) {
  async function request(token, method, path, body) {
    const response = await fetcher(`${origin}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${token}`,
        Origin: origin,
        "X-Harness-Native-Control": nativeSecret,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    if (!response.ok) {
      let message = "Project change could not be saved.";
      try {
        const payload = await response.json();
        if (typeof payload?.error?.message === "string") message = payload.error.message.slice(0, 240);
      } catch { /* Keep a bounded generic error. */ }
      throw new Error(message);
    }
    return response.status === 204 ? null : response.json();
  }

  async function chooseProject(token) {
    const chosen = await dialog.showOpenDialog(window, {
      title: "Add project folder", properties: ["openDirectory"],
    });
    if (chosen.canceled || chosen.filePaths.length !== 1) return { cancelled: true };
    const root = chosen.filePaths[0];
    const consent = await dialog.showMessageBox(window, {
      type: "question", message: "Authorize project folder?",
      detail: `Allow Harness tools to read and request changes to files in this folder?\n\n${root}`,
      buttons: ["Cancel", "Authorize"], defaultId: 0, cancelId: 0,
    });
    if (consent.response !== 1) return { cancelled: true };
    return { project: await request(token, "POST", "/v1/projects", { root }) };
  }

  async function removeProject(token, workspaceId) {
    if (typeof workspaceId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,255}$/.test(workspaceId)) {
      throw new Error("Invalid project identity.");
    }
    const context = await request(token, "GET", "/v1/context");
    const project = context?.workspaces?.find((item) => item.workspace_id === workspaceId);
    if (!project || typeof project.root !== "string") throw new Error("Project is unavailable.");
    const consent = await dialog.showMessageBox(window, {
      type: "warning", message: "Remove project folder?",
      detail: `Remove access to this folder? Conversations will remain in history.\n\n${project.root}`,
      buttons: ["Cancel", "Remove project"], defaultId: 0, cancelId: 0,
    });
    if (consent.response !== 1) return { cancelled: true };
    await request(token, "DELETE", `/v1/projects/${encodeURIComponent(workspaceId)}`);
    return { removed: workspaceId };
  }

  return { chooseProject, removeProject };
}

module.exports = { createProjectControl };
