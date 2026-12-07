const { randomUUID } = require("node:crypto");
const { readFileSync, renameSync, rmSync, writeFileSync } = require("node:fs");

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

module.exports = { panelPreferences, appearancePreferences };
