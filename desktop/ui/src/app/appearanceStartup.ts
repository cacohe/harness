const modes = ["system", "light", "dark"];
const accents = ["blue", "violet", "green", "orange"];

export function initializeAppearance() {
  const saved = window.harnessDesktop?.getAppearance?.();
  const storedMode = saved?.mode ?? localStorage.getItem("harness.theme");
  const mode = storedMode && modes.includes(storedMode) ? storedMode : "system";
  const storedAccent = saved?.accent ?? localStorage.getItem("harness.accent");
  const accent = storedAccent && accents.includes(storedAccent) ? storedAccent : "blue";
  const dark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
  const theme = mode === "system" ? (dark ? "dark" : "light") : mode;
  document.documentElement.dataset.theme = theme;
  document.documentElement.dataset.accent = accent;
  document.documentElement.style.colorScheme = theme;
}
