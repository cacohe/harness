import pytest
from src.desktop.settings import DesktopSettings, missing_key_notice
from src.desktop.settings_dialog import _form_settings, _select_workspace
from src.service.config import WorkspaceConfig


def test_folder_requires_consent_and_keeps_existing_identity(tmp_path):
    existing = WorkspaceConfig("my-project", tmp_path)
    approvals = []

    def decline(path):
        approvals.append(path)
        return False

    assert _select_workspace(str(tmp_path), (existing,), decline) == (existing,)
    assert approvals == []
    assert not _select_workspace(str(tmp_path), (), decline)
    assert approvals == [tmp_path]


def test_new_folder_has_stable_identity_bound_to_directory(tmp_path):
    first = tmp_path / "folder one"
    second = tmp_path / "folder two"
    first.mkdir()
    second.mkdir()
    (a,) = _select_workspace(str(first), (), lambda _: True)
    (b,) = _select_workspace(str(second), (), lambda _: True)
    assert a.root == first
    assert a.workspace_id != b.workspace_id
    assert _select_workspace(str(first), (), lambda _: True) == (a,)


def test_cancelled_folder_picker_never_requests_consent():
    assert _select_workspace("", (), lambda _: pytest.fail("unexpected prompt")) == ()


def test_saved_credential_is_scoped_to_provider_and_endpoint():
    initial = DesktopSettings(
        model="openai/original", api_base=None, api_key="stored", workspaces=()
    )

    def build(model, base="", key="", remove=False):
        return _form_settings(initial, model, base, key, remove, ())

    assert build("openai/other").api_key == "stored"
    assert build("openai/original", remove=True).api_key is None
    assert build("anthropic/other").api_key is None
    assert build("openai/original", "https://example.org/v1").api_key is None
    assert build("openai/other", "https://example.org/v1", "replacement").api_key == "replacement"


def test_deepseek_without_a_key_requests_its_environment_variable(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = DesktopSettings("deepseek/deepseek-chat", None, None, ())

    assert missing_key_notice(settings) == (
        "Enter a provider API key, set DEEPSEEK_API_KEY, or choose another model."
    )


@pytest.mark.parametrize(
    "reject, feedback", [(False, "model replied"), (True, "provider rejected")]
)
def test_native_form_masks_keys_and_saves_tested_model_and_authorized_folder(
    monkeypatch, tmp_path, reject, feedback
):
    tk = pytest.importorskip("tkinter")
    from time import monotonic, sleep
    from tkinter import filedialog, messagebox, ttk

    from src.adapters.model.litellm import ModelAuthenticationError
    from src.desktop import settings_dialog
    from src.service.config import load_service_config

    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk requires a graphical display")
    config_path = tmp_path / "base.toml"
    config_path.write_text('model = "openai/existing"')
    config = load_service_config(config_path)
    initial = DesktopSettings(config.model, None, "prior-key", ())
    monkeypatch.setattr(tk, "Tk", lambda: window)
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: str(tmp_path))
    monkeypatch.setattr(messagebox, "askyesno", lambda *args, **kw: True)
    checked = []

    async def check(settings):
        checked.append(settings)
        if reject:
            raise ModelAuthenticationError("raw provider detail: replacement-key")

    monkeypatch.setattr(settings_dialog, "check_connection", check)

    def visit(widget):
        for child in widget.winfo_children():
            yield child
            yield from visit(child)

    def interact():
        widgets = list(visit(window))
        model, base, key = [w for w in widgets if isinstance(w, ttk.Entry)]
        buttons = {w.cget("text"): w for w in widgets if isinstance(w, ttk.Button)}
        labels = [w for w in widgets if isinstance(w, ttk.Label)]
        assert any("Missing provider key" in str(w.cget("text")) for w in labels)
        assert key.get() == "" and key.cget("show") == "*"
        model.delete(0, "end")
        model.insert(0, "openai/new")
        base.insert(0, "http://localhost:8000/v1")
        key.insert(0, "replacement-key")
        buttons["Add folder…"].invoke()
        buttons["Test connection"].invoke()
        end = monotonic() + 3
        while buttons["Test connection"].instate(["disabled"]) and monotonic() < end:
            window.update()
            sleep(0.01)
        assert any(feedback in str(w.cget("text")) for w in labels)
        assert all("replacement-key" not in str(w.cget("text")) for w in labels)
        buttons["Save"].invoke()

    monkeypatch.setattr(window, "mainloop", interact)
    result = settings_dialog.edit_settings(initial, config, notice="Missing provider key")
    assert result and checked == [result]
    assert result.model == "openai/new" and result.api_key == "replacement-key"
    assert result.workspaces[0].root == tmp_path


def test_unavailable_credential_requires_explicit_replacement_or_removal():
    initial = DesktopSettings(
        "openai/old", None, None, (), credential_unavailable=True, revision="source-revision"
    )

    def edit(key="", remove=False):
        return _form_settings(initial, "openai/new", "https://changed.example/v1", key, remove, ())

    assert edit().credential_unavailable
    assert edit().revision == "source-revision"
    assert not edit(remove=True).credential_unavailable
    replacement = edit(key="replacement")
    assert replacement.api_key == "replacement" and not replacement.credential_unavailable
