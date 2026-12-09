import { useEffect, useState } from "react";

type ThemeMode = "system" | "light" | "dark";
type Accent = "blue" | "violet" | "green" | "orange";

const THEME_KEY = "harness.theme";
const ACCENT_KEY = "harness.accent";
const modes: ThemeMode[] = ["system", "light", "dark"];
const accents: Accent[] = ["blue", "violet", "green", "orange"];

function storedMode(): ThemeMode {
  const value = window.harnessDesktop?.getAppearance?.().mode ?? localStorage.getItem(THEME_KEY);
  return modes.find((mode) => mode === value) ?? "system";
}

function storedAccent(): Accent {
  const value = window.harnessDesktop?.getAppearance?.().accent ?? localStorage.getItem(ACCENT_KEY);
  return accents.find((accent) => accent === value) ?? "blue";
}

function applyAppearance(mode: ThemeMode, accent: Accent) {
  const systemDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
  document.documentElement.dataset.theme = mode === "system" ? (systemDark ? "dark" : "light") : mode;
  document.documentElement.dataset.accent = accent;
  document.documentElement.style.colorScheme = document.documentElement.dataset.theme;
}

export function Appearance() {
  const [mode, setMode] = useState<ThemeMode>(storedMode);
  const [accent, setAccent] = useState<Accent>(storedAccent);
  const [notifications, setNotifications] = useState(() => window.harnessDesktop?.getNotificationsEnabled?.() ?? true);

  useEffect(() => {
    applyAppearance(mode, accent);
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (mode !== "system" || !media) return;
    const update = () => applyAppearance(mode, accent);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [mode, accent]);

  function selectMode(value: ThemeMode) {
    localStorage.setItem(THEME_KEY, value);
    window.harnessDesktop?.setAppearance?.(value, accent);
    setMode(value);
  }

  function selectAccent(value: Accent) {
    localStorage.setItem(ACCENT_KEY, value);
    window.harnessDesktop?.setAppearance?.(mode, value);
    setAccent(value);
  }

  return <details className="appearance" onKeyDown={(event) => {
    if (event.key !== "Escape") return;
    event.stopPropagation();
    event.currentTarget.open = false;
    event.currentTarget.querySelector("summary")?.focus();
  }}>
    <summary aria-label="Appearance settings">Appearance</summary>
    <div className="appearance__panel">
      <h2>Appearance</h2>
      <fieldset>
        <legend>Theme</legend>
        <div className="appearance__modes">
          {modes.map((value) => <button key={value} type="button" aria-pressed={mode === value} onClick={() => selectMode(value)}>
            {value[0].toUpperCase() + value.slice(1)}
          </button>)}
        </div>
      </fieldset>
      <fieldset>
        <legend>Accent color</legend>
        <div className="appearance__accents">
          {accents.map((value) => <button key={value} type="button" className={`appearance__swatch appearance__swatch--${value}`}
            aria-label={value[0].toUpperCase() + value.slice(1)} aria-pressed={accent === value} onClick={() => selectAccent(value)} />)}
        </div>
      </fieldset>
      <fieldset>
        <legend>Desktop notifications</legend>
        <label><input type="checkbox" checked={notifications} onChange={(event) => { setNotifications(event.target.checked); window.harnessDesktop?.setNotificationsEnabled?.(event.target.checked); }} /> Notify when a task completes or needs approval</label>
      </fieldset>
    </div>
  </details>;
}
