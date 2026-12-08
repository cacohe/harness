from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from src.core.context.model import ModelProviderError
from src.core.execution.errors import RunErrorCode
from src.desktop.settings import DesktopSettings, check_connection
from src.service.config import LocalServiceConfig, WorkspaceConfig

_CONNECTION_HELP = {
    RunErrorCode.MODEL_CREDENTIAL_MISSING: "Enter a provider API key, then test the connection again.",
    RunErrorCode.MODEL_AUTHENTICATION_FAILED: "The provider rejected the key. Check or replace it and test again.",
    RunErrorCode.MODEL_CONNECTION_FAILED: "Could not reach the provider. Check the API base URL and network connection.",
    RunErrorCode.MODEL_TIMED_OUT: "The provider timed out. Check the network connection and try again.",
    RunErrorCode.MODEL_NOT_FOUND: "The provider could not find the model. Check the model ID and API base URL.",
}
_CONNECTION_FAILED = "Connection test failed. Check the model and provider settings and try again."


def _select_workspace(
    directory: str,
    current: tuple[WorkspaceConfig, ...],
    authorize: Callable[[Path], bool],
    original: tuple[WorkspaceConfig, ...] = (),
) -> tuple[WorkspaceConfig, ...]:
    if not directory:
        return current
    root = Path(directory)
    if any(workspace.root == root for workspace in current) or not authorize(root):
        return current
    for workspace in original:
        if workspace.root == root:
            return (*current, workspace)
    digest = hashlib.sha256(os.fsencode(os.path.normcase(root))).hexdigest()[:24]
    return (*current, WorkspaceConfig(f"folder-{digest}", root))


def _form_settings(
    initial: DesktopSettings,
    model: str,
    base: str,
    key: str,
    remove_key: bool,
    workspaces: tuple[WorkspaceConfig, ...],
) -> DesktopSettings:
    model = model.strip()
    base_url = base.strip() or None
    # A bare model ID may implicitly select a different provider.
    source = initial.model.partition("/")
    target = model.partition("/")
    same_provider = initial.model == model or (source[1] and target[1] and source[0] == target[0])
    credential = None if remove_key else key.strip() or None
    if not credential and not remove_key and same_provider and base_url == initial.api_base:
        credential = initial.api_key
    return DesktopSettings(
        model=model,
        api_base=base_url,
        api_key=credential,
        workspaces=workspaces,
        credential_unavailable=initial.credential_unavailable and not (credential or remove_key),
        revision=initial.revision,
    )


def edit_settings(
    settings: DesktopSettings, config: LocalServiceConfig, *, notice: str | None = None
) -> DesktopSettings | None:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError:
        raise RuntimeError("Install Python with Tk support to open desktop settings.") from None

    try:
        window = tk.Tk()
    except tk.TclError:
        raise RuntimeError(
            "Open Harness in a graphical desktop session to edit settings."
        ) from None

    window.title("Harness settings")
    form = ttk.Frame(window, padding=16)
    form.grid(sticky="nsew")
    window.columnconfigure(0, weight=1)
    window.rowconfigure(0, weight=1)
    form.columnconfigure(0, weight=1)
    model = tk.StringVar(value=settings.model)
    base = tk.StringVar(value=settings.api_base or "")
    key = tk.StringVar()
    remove_key = tk.BooleanVar(value=False)
    workspaces = settings.workspaces
    result: DesktopSettings | None = None

    def field(row: int, title: str, variable: tk.StringVar, masked: bool = False) -> ttk.Entry:
        ttk.Label(form, text=title).grid(row=row, column=0, sticky="w", pady=(8, 2))
        entry = ttk.Entry(
            form,
            textvariable=variable,
            width=55,
            show="*" if masked else "",
            exportselection=not masked,
        )
        entry.grid(row=row + 1, column=0, sticky="ew")
        return entry

    model_entry = field(0, "Model (for example, openai/gpt-4o-mini)", model)
    field(2, "API base URL (optional)", base)
    key_entry = field(4, "Provider API key", key, masked=True)
    key_hint = tk.StringVar()
    ttk.Label(form, textvariable=key_hint, wraplength=420).grid(row=6, column=0, sticky="w")

    def update_key_hint(*_: object) -> None:
        retained = _form_settings(settings, model.get(), base.get(), "", False, ()).api_key
        if remove_key.get():
            key_hint.set("Saving will remove the stored key.")
        elif settings.credential_unavailable:
            key_hint.set(
                "The stored key is unavailable. Enter a replacement or select Remove stored key."
            )
        elif retained:
            key_hint.set("A key is stored for this provider and URL. Leave blank to keep it.")
        elif settings.api_key:
            key_hint.set(
                "Provider or URL changed. Enter a key for this destination. Saving replaces the old key."
            )
        else:
            key_hint.set(
                "New keys are saved in your system credential store. Enter a key for a custom URL."
            )
        key_entry.state(["disabled"] if remove_key.get() else ["!disabled"])

    base.trace_add("write", update_key_hint)
    model.trace_add("write", update_key_hint)
    if settings.api_key or settings.credential_unavailable:
        ttk.Checkbutton(
            form, text="Remove stored key", variable=remove_key, command=update_key_hint
        ).grid(row=7, column=0, sticky="w")
    update_key_hint()

    ttk.Label(form, text="Authorized project folders").grid(
        row=8, column=0, sticky="w", pady=(12, 2)
    )
    folders = tk.Listbox(form, height=4, exportselection=False)
    folders.grid(row=9, column=0, sticky="nsew")
    form.rowconfigure(9, weight=1)
    folder_actions = ttk.Frame(form)
    folder_actions.grid(row=10, column=0, sticky="w", pady=(4, 8))

    def refresh_folders() -> None:
        folders.delete(0, tk.END)
        for workspace in workspaces:
            folders.insert(tk.END, str(workspace.root))

    def add_folder() -> None:
        nonlocal workspaces
        directory = filedialog.askdirectory(
            parent=window, mustexist=True, title="Choose project folder"
        )

        def authorize(root: Path) -> bool:
            return messagebox.askyesno(
                "Authorize project folder",
                f"Allow Harness tools to read and request changes to files in this folder?\n\n{root}",
                parent=window,
                default="no",
            )

        try:
            workspaces = _select_workspace(directory, workspaces, authorize, settings.workspaces)
        except (OSError, ValueError):
            messagebox.showerror(
                "Invalid project folder", "Choose an existing local directory.", parent=window
            )
        refresh_folders()

    def remove_folder() -> None:
        nonlocal workspaces
        indices = folders.curselection()
        if indices:
            workspaces = tuple(item for i, item in enumerate(workspaces) if i not in indices)
            refresh_folders()

    refresh_folders()
    ttk.Button(folder_actions, text="Add folder…", command=add_folder).pack(side="left")
    ttk.Button(folder_actions, text="Remove selected", command=remove_folder).pack(
        side="left", padx=6
    )
    status = tk.StringVar(value=notice or "")
    ttk.Label(form, textvariable=status, wraplength=420).grid(row=11, column=0, sticky="w")
    actions = ttk.Frame(form)
    actions.grid(row=12, column=0, sticky="ew", pady=(8, 0))

    for variable in (model, base, key, remove_key):
        variable.trace_add("write", lambda *_: status.set(""))

    def form_values() -> DesktopSettings:
        return _form_settings(
            settings, model.get(), base.get(), key.get(), remove_key.get(), workspaces
        )

    def candidate() -> DesktopSettings | None:
        edited = form_values()
        try:
            edited.apply(config)
        except ValueError as error:
            status.set(str(error))
            return None
        except (OSError, RuntimeError):
            status.set("A project folder is unavailable. Remove it or choose it again.")
            return None
        return edited

    def save() -> None:
        nonlocal result
        if (edited := candidate()) is not None:
            result = edited
            window.destroy()

    def test() -> None:
        if (edited := candidate()) is None:
            return
        test_button.state(["disabled"])
        status.set("Sending a short test message…")
        responses: Queue[str] = Queue()

        def run() -> None:
            try:
                asyncio.run(check_connection(edited))
            except ModelProviderError as error:
                responses.put(_CONNECTION_HELP.get(error.code, _CONNECTION_FAILED))
            except Exception:
                responses.put(_CONNECTION_FAILED)
            else:
                responses.put("The model replied to the test message.")

        def finish() -> None:
            try:
                outcome = responses.get_nowait()
            except Empty:
                window.after(80, finish)
                return
            test_button.state(["!disabled"])
            if form_values() == edited:
                status.set(outcome)
            else:
                status.set("Settings changed. Test again to check the current values.")

        Thread(target=run, daemon=True).start()
        window.after(80, finish)

    test_button = ttk.Button(actions, text="Test connection", command=test)
    test_button.pack(side="left")
    ttk.Button(actions, text="Save", command=save).pack(side="right")
    ttk.Button(actions, text="Cancel", command=window.destroy).pack(side="right", padx=6)
    window.bind("<Escape>", lambda _: window.destroy())
    model_entry.focus_set()
    window.mainloop()
    return result
