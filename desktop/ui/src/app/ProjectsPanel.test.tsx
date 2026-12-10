import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, afterEach } from "vitest";

import { ProjectsPanel } from "./ProjectsPanel";

beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() { this.open = false; } });
  vi.stubGlobal("harnessDesktop", { chooseProject: vi.fn(), removeProject: vi.fn(), openSettings: vi.fn() });
});
afterEach(() => vi.unstubAllGlobals());

it("adds and removes projects inside the workbench without opening settings", async () => {
  const onChanged = vi.fn();
  const onClose = vi.fn();
  const choose = vi.mocked(window.harnessDesktop!.chooseProject);
  const remove = vi.mocked(window.harnessDesktop!.removeProject);
  choose.mockResolvedValue({ project: { workspace_id: "new", root: "/work/new" } });
  remove.mockResolvedValue({ removed: "old" });
  render(<ProjectsPanel open onClose={onClose} token="desktop-token" workspaces={[{ workspace_id: "old", root: "/work/old" }]} onChanged={onChanged} onNewSession={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  expect(choose).toHaveBeenCalledWith("desktop-token");
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(2));
  expect(remove).toHaveBeenCalledWith("desktop-token", "old");
  expect(window.harnessDesktop?.openSettings).not.toHaveBeenCalled();
});

it("shows a safe project error without Electron remote invocation text", async () => {
  vi.mocked(window.harnessDesktop!.chooseProject).mockRejectedValue(new Error(
    "Error invoking remote method 'harness:choose-project': Error: Choose a specific project folder.",
  ));
  render(<ProjectsPanel open onClose={vi.fn()} token="desktop-token" workspaces={[]} onChanged={vi.fn()} onNewSession={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Choose a specific project folder.");
  expect(screen.getByRole("alert")).not.toHaveTextContent("Error invoking remote method");
});

it("keeps the list unchanged when folder selection or app consent is cancelled", async () => {
  const onChanged = vi.fn();
  vi.mocked(window.harnessDesktop!.chooseProject).mockResolvedValue({ cancelled: true });
  render(<ProjectsPanel open onClose={vi.fn()} token="desktop-token" workspaces={[]} onChanged={onChanged} onNewSession={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  await waitFor(() => expect(window.harnessDesktop?.chooseProject).toHaveBeenCalled());
  expect(onChanged).not.toHaveBeenCalled();
});
