import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, afterEach } from "vitest";

import { ProjectsPanel } from "./ProjectsPanel";

beforeEach(() => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.open = true; } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() { this.open = false; } });
  vi.stubGlobal("harnessDesktop", {
    chooseProject: vi.fn(),
    authorizeProject: vi.fn(),
    cancelProjectSelection: vi.fn(),
    removeProject: vi.fn(),
    openSettings: vi.fn(),
  });
});
afterEach(() => vi.unstubAllGlobals());

function renderPanel(overrides: { onChanged?: () => void; onClose?: () => void } = {}) {
  const onChanged = overrides.onChanged ?? vi.fn();
  const onClose = overrides.onClose ?? vi.fn();
  render(<ProjectsPanel
    open
    onClose={onClose}
    token="desktop-token"
    workspaces={[{ workspace_id: "old", root: "/work/old" }]}
    onChanged={onChanged}
    onNewSession={vi.fn()}
  />);
  return { onChanged, onClose };
}

it("shows an in-app confirmation before authorizing the selected folder", async () => {
  const choose = vi.mocked(window.harnessDesktop!.chooseProject);
  const authorize = vi.mocked(window.harnessDesktop!.authorizeProject);
  choose.mockResolvedValue({ selection: { id: "selection-1", root: "C:\\work\\new", expiresAt: 61_000 } });
  authorize.mockResolvedValue({ project: { workspace_id: "new", root: "C:\\work\\new" } });
  const { onChanged } = renderPanel();

  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));

  expect(await screen.findByRole("heading", { name: "Authorize project folder?" })).toBeVisible();
  expect(screen.getByText("C:\\work\\new")).toBeVisible();
  expect(authorize).not.toHaveBeenCalled();
  expect(onChanged).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Authorize project" }));
  await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
  expect(choose).toHaveBeenCalledWith();
  expect(authorize).toHaveBeenCalledWith("desktop-token", "selection-1");
});

it("cancels a pending selection inside the app without changing projects", async () => {
  vi.mocked(window.harnessDesktop!.chooseProject).mockResolvedValue({
    selection: { id: "selection-1", root: "C:\\work\\new", expiresAt: 61_000 },
  });
  vi.mocked(window.harnessDesktop!.cancelProjectSelection).mockResolvedValue({ cancelled: true });
  const { onChanged } = renderPanel();
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  await screen.findByRole("heading", { name: "Authorize project folder?" });

  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

  await waitFor(() => expect(window.harnessDesktop?.cancelProjectSelection).toHaveBeenCalledWith("selection-1"));
  expect(await screen.findByRole("heading", { name: "Projects" })).toBeVisible();
  expect(onChanged).not.toHaveBeenCalled();
});

it("revokes a pending selection when the Projects dialog is closed", async () => {
  vi.mocked(window.harnessDesktop!.chooseProject).mockResolvedValue({
    selection: { id: "selection-1", root: "C:\\work\\new", expiresAt: 61_000 },
  });
  vi.mocked(window.harnessDesktop!.cancelProjectSelection).mockResolvedValue({ cancelled: true });
  const { onClose } = renderPanel();
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  await screen.findByRole("heading", { name: "Authorize project folder?" });

  fireEvent.click(screen.getByRole("button", { name: "Close projects" }));

  await waitFor(() => expect(window.harnessDesktop?.cancelProjectSelection).toHaveBeenCalledWith("selection-1"));
  expect(onClose).toHaveBeenCalledTimes(1);
});

it("shows the safe project error without Electron remote invocation text", async () => {
  vi.mocked(window.harnessDesktop!.chooseProject).mockResolvedValue({
    selection: { id: "selection-1", root: "C:\\work\\new", expiresAt: 61_000 },
  });
  vi.mocked(window.harnessDesktop!.authorizeProject).mockRejectedValue(new Error(
    "Error invoking remote method 'harness:authorize-project': Error: Choose a specific project folder.",
  ));
  renderPanel();
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  await screen.findByRole("heading", { name: "Authorize project folder?" });

  fireEvent.click(screen.getByRole("button", { name: "Authorize project" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Choose a specific project folder.");
  expect(screen.getByRole("alert")).not.toHaveTextContent("Error invoking remote method");
});

it("keeps the list unchanged when the native folder picker is cancelled", async () => {
  const onChanged = vi.fn();
  vi.mocked(window.harnessDesktop!.chooseProject).mockResolvedValue({ cancelled: true });
  render(<ProjectsPanel open onClose={vi.fn()} token="desktop-token" workspaces={[]} onChanged={onChanged} onNewSession={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Add project…" }));
  await waitFor(() => expect(window.harnessDesktop?.chooseProject).toHaveBeenCalled());
  expect(onChanged).not.toHaveBeenCalled();
});
