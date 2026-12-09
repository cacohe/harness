const { randomUUID } = require("node:crypto");
const { existsSync, readFileSync, renameSync, rmSync, writeFileSync } = require("node:fs");
const { join } = require("node:path");

function uiPreferences(directory) {
  const filename = join(directory, "ui.json");
  function read(path) {
    try { return JSON.parse(readFileSync(path, "utf8")); }
    catch { return null; }
  }
  function appearance(value) {
    return {
      mode: ["system", "light", "dark"].includes(value?.mode) ? value.mode : "system",
      accent: ["blue", "violet", "green", "orange"].includes(value?.accent) ? value.accent : "blue",
    };
  }
  function panels(value) {
    return { sessions: value?.sessions === true, context: value?.context !== false };
  }
  const legacyAppearance = join(directory, "appearance.json");
  const legacyPanels = join(directory, "panels.json");
  const saved = read(filename);
  let values = existsSync(filename)
    ? { appearance: appearance(saved?.appearance), panels: panels(saved?.panels), notifications: saved?.notifications !== false }
    : { appearance: appearance(read(legacyAppearance)), panels: panels(read(legacyPanels)), notifications: true };
  function persist(next) {
    const temporary = filename + "." + randomUUID();
    try {
      writeFileSync(temporary, JSON.stringify(next), { flag: "wx", mode: 0o600 });
      renameSync(temporary, filename);
      values = next;
    } finally {
      rmSync(temporary, { force: true });
    }
  }
  if (!existsSync(filename) && (existsSync(legacyAppearance) || existsSync(legacyPanels))) {
    persist(values);
  }
  return {
    getAppearance() { return { ...values.appearance }; },
    setAppearance(mode, accent) {
      if (!["system", "light", "dark"].includes(mode) ||
          !["blue", "violet", "green", "orange"].includes(accent)) return false;
      persist({ ...values, appearance: { mode, accent } });
      return true;
    },
    getPanel(panel) { return Object.hasOwn(values.panels, panel) && values.panels[panel]; },
    setPanel(panel, collapsed) {
      if (!Object.hasOwn(values.panels, panel) || typeof collapsed !== "boolean") return;
      persist({ ...values, panels: { ...values.panels, [panel]: collapsed } });
    },
    getNotifications() { return values.notifications; },
    setNotifications(enabled) {
      if (typeof enabled !== "boolean") return false;
      persist({ ...values, notifications: enabled });
      return true;
    },
  };
}

function panelPreferences(filename) {
  let saved;
  try {
    saved = JSON.parse(readFileSync(filename, "utf8"));
  } catch {
    // A new installation or damaged preferences file uses the default layout.
  }
  const values = { sessions: saved?.sessions === true, context: saved?.context === true };
  return {
    get(panel) {
      return Object.hasOwn(values, panel) && values[panel];
    },
    set(panel, collapsed) {
      if (!Object.hasOwn(values, panel) || typeof collapsed !== "boolean") return;
      values[panel] = collapsed;
      const temporary = filename + "." + randomUUID();
      try {
        writeFileSync(temporary, JSON.stringify(values), { flag: "wx", mode: 0o600 });
        renameSync(temporary, filename);
      } finally {
        rmSync(temporary, { force: true });
      }
    },
  };
}

function appearancePreferences(filename) {
  let saved;
  try {
    saved = JSON.parse(readFileSync(filename, "utf8"));
  } catch {
    // Use system appearance when no preference has been saved.
  }
  const modes = ["system", "light", "dark"];
  const accents = ["blue", "violet", "green", "orange"];
  let values = {
    mode: modes.includes(saved?.mode) ? saved.mode : "system",
    accent: accents.includes(saved?.accent) ? saved.accent : "blue",
  };
  return {
    get() { return { ...values }; },
    set(mode, accent) {
      if (!modes.includes(mode) || !accents.includes(accent)) return false;
      const next = { mode, accent };
      const temporary = filename + "." + randomUUID();
      try {
        writeFileSync(temporary, JSON.stringify(next), { flag: "wx", mode: 0o600 });
        renameSync(temporary, filename);
        values = next;
        return true;
      } finally {
        rmSync(temporary, { force: true });
      }
    },
  };
}

module.exports = { panelPreferences, appearancePreferences, uiPreferences };
