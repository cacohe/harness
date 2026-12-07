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
