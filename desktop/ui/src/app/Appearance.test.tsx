import { fireEvent, render, screen } from "@testing-library/react";
import { Appearance } from "./Appearance";

it("stores appearance choices and follows system changes in system mode", () => {
  let dark = false;
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", () => ({
    get matches() { return dark; },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));

  render(<Appearance />);
  fireEvent.click(screen.getByLabelText("Appearance settings"));
  expect(document.documentElement.dataset.theme).toBe("light");
  dark = true;
  listeners.forEach((listener) => listener());
  expect(document.documentElement.dataset.theme).toBe("dark");

  fireEvent.click(screen.getByRole("button", { name: "Light" }));
  fireEvent.click(screen.getByRole("button", { name: "Green" }));
  expect(localStorage.getItem("harness.theme")).toBe("light");
  expect(localStorage.getItem("harness.accent")).toBe("green");
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(document.documentElement.dataset.accent).toBe("green");
  vi.unstubAllGlobals();
});

it("restores and updates desktop appearance through the native bridge", () => {
  const setAppearance = vi.fn();
  vi.stubGlobal("harnessDesktop", {
    getAppearance: () => ({ mode: "dark", accent: "violet" }),
    setAppearance,
  });
  render(<Appearance />);
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(document.documentElement.dataset.accent).toBe("violet");
  fireEvent.click(screen.getByLabelText("Appearance settings"));
  fireEvent.click(screen.getByRole("button", { name: "Light" }));
  expect(setAppearance).toHaveBeenCalledWith("light", "violet");
  vi.unstubAllGlobals();
});

it("closes appearance choices with Escape and restores focus", () => {
  render(<Appearance />);
  const summary = screen.getByLabelText("Appearance settings");
  fireEvent.click(summary);
  expect(summary.closest("details")).toHaveAttribute("open");
  fireEvent.keyDown(screen.getByRole("button", { name: "Light" }), { key: "Escape" });
  expect(summary.closest("details")).not.toHaveAttribute("open");
  expect(summary).toHaveFocus();
});
