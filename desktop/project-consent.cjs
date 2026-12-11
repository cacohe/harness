function escapeHtml(value) {
  return value.replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

function consentUrl(root) {
  const folder = escapeHtml(root);
  const html = `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; form-action harness-consent:">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Authorize project folder?</title>
  <style>
    :root { color-scheme: light dark; font-family: Inter, "Segoe UI Variable", "Segoe UI", system-ui, sans-serif; }
    body { margin: 0; color: CanvasText; background: Canvas; }
    main { display: grid; gap: 18px; padding: 24px; }
    h1 { margin: 0; font-size: 18px; }
    p { margin: 0; color: GrayText; font-size: 13px; line-height: 1.5; }
    .folder { overflow-wrap: anywhere; padding: 12px; border: 1px solid ButtonBorder; border-radius: 9px; background: ButtonFace; font-family: "Cascadia Code", Consolas, monospace; font-size: 12px; }
    footer { display: flex; justify-content: flex-end; gap: 8px; }
    form { margin: 0; }
    button { border: 1px solid ButtonBorder; border-radius: 8px; padding: 9px 13px; color: ButtonText; background: ButtonFace; font: inherit; cursor: pointer; }
    .primary { border-color: #1769e8; color: white; background: #1769e8; }
    button:focus-visible { outline: 2px solid Highlight; outline-offset: 2px; }
  </style>
</head>
<body>
  <main>
    <div><h1>Authorize project folder?</h1></div>
    <p>Harness can read files in this folder. Requests to change files follow your current approval rules.</p>
    <div class="folder">${folder}</div>
    <footer>
      <form action="harness-consent:cancel"><button type="submit">Cancel</button></form>
      <form action="harness-consent:approve"><button class="primary" type="submit">Authorize project</button></form>
    </footer>
  </main>
</body>
</html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

function createProjectConsent({
  BrowserWindow,
  parent,
  timeoutMs = 2 * 60 * 1000,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
}) {
  return async function confirmProjectFolder(root) {
    if (parent.isDestroyed?.()) return false;
    const consent = new BrowserWindow({
      parent,
      modal: true,
      width: 560,
      height: 330,
      minWidth: 420,
      minHeight: 290,
      show: false,
      resizable: true,
      minimizable: false,
      maximizable: false,
      fullscreenable: false,
      autoHideMenuBar: true,
      backgroundColor: "#ffffff",
      webPreferences: {
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        devTools: false,
      },
    });
    consent.webContents.setWindowOpenHandler?.(() => ({ action: "deny" }));

    let settled = false;
    let timer;
    const result = new Promise((resolve) => {
      const finish = (approved) => {
        if (settled) return;
        settled = true;
        if (timer !== undefined) clearTimer(timer);
        parent.removeListener?.("closed", parentClosed);
        if (!consent.isDestroyed()) consent.close();
        resolve(approved);
      };
      const parentClosed = () => finish(false);
      parent.once("closed", parentClosed);
      consent.once("closed", () => finish(false));
      consent.webContents.on("will-navigate", (event, url) => {
        event.preventDefault();
        if (url === "harness-consent:approve" || url === "harness-consent:approve?") finish(true);
        if (url === "harness-consent:cancel" || url === "harness-consent:cancel?") finish(false);
      });
      timer = setTimer(() => finish(false), timeoutMs);
      timer.unref?.();
    });

    consent.once("ready-to-show", () => { if (!settled) consent.show(); });
    try {
      await consent.loadURL(consentUrl(root));
    } catch {
      if (!consent.isDestroyed()) consent.close();
    }
    return result;
  };
}

module.exports = { createProjectConsent };
