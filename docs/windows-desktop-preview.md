# Windows x64 desktop preview

This is an **unsigned internal preview**. The Windows workflow produces an installer artifact for repository collaborators. The installer is not a public release, and Windows SmartScreen may warn when it is opened. Confirm the downloaded installer checksum against `SHA256SUMS.txt` before testing it.

## Install and use

1. Download `harness-windows-x64-preview` from a successful **Windows desktop installer** workflow run and extract its files.
2. On Windows 10 or 11 x64, run `Harness-Setup-0.1.0-x64.exe`. The per-user installer does not require administrator rights. If SmartScreen warns, confirm the file source and SHA-256 before choosing to continue.
3. Open **Harness** from the Start Menu. You do not need Python, uv, Node.js, or a separate Electron install.
4. In **Model settings**, enter an explicitly supported model identifier (`openai/...`, `anthropic/...`, or `deepseek/...`), its API key, and an API base URL if needed. Use **Test connection**, then save. The connection test sends a model request and may use provider credit. In the workbench, open **Projects** or **Add project…** in the sidebar to authorize a folder without restarting the window.
5. Create a session, request a read, review an edit approval, and run a test command. Close the window when finished; this also stops its local service.

The installed backend always reads the current canonical configuration at `%APPDATA%\harness\config.toml`, even if the shortcut starts in a folder containing `harness.toml`. It does not import source-checkout or unreleased legacy configuration formats. Databases and artifacts are under `%LOCALAPPDATA%\harness`. API keys stay in Windows Credential Manager under the current `agent-harness.model` service; the TOML file stores a `keyring:agent-harness.model/<id>` reference. Closing and reopening the app preserves saved settings and history. If that reference cannot be read, Harness asks for a replacement or explicit removal instead of silently treating the model as authenticated.

## Updates and removal

Close Harness before running a newer installer. The installer replaces application files while leaving user configuration, databases, artifacts, and OS credentials in place. Uninstall removes the application and Start Menu shortcut but retains that user data. An older installer may not understand databases written by a newer version; database downgrade is unsupported.

There is no automatic update, signing, or public download channel in this preview. OpenAI, Anthropic, and DeepSeek are the explicitly supported providers. Other LiteLLM providers are not accepted by the model settings interface until they receive provider-specific validation and regression coverage.

## Signed release preparation

The repository contains a separate `windows-release.yml` workflow for a future signed GitHub Release. It does not turn an Actions preview artifact into a supported release. A release requires a protected `windows-release` GitHub Environment with `WINDOWS_CODESIGN_PFX_BASE64` and `WINDOWS_CODESIGN_PASSWORD` secrets, plus a `WINDOWS_CODESIGN_THUMBPRINT` environment variable. The PFX must contain the project's trusted code-signing certificate. Restrict who can approve that environment and who can create `v*` tags.

The release tag must point to a commit on `main`. Stable tags use `vX.Y.Z`; beta tags use `vX.Y.Z-beta.N`. The tag must match `pyproject.toml`, `desktop/package.json`, and `desktop/ui/package.json` (`0.2.0b1` is the Python spelling of `v0.2.0-beta.1`). The release build signs the frozen backend before Electron packages it, asks electron-builder to sign the application and NSIS installer, and verifies all three signatures before uploading. Missing credentials or a wrong certificate fail the workflow. The signed installer undergoes the same install and frozen-backend smoke test as the preview artifact. The publication job creates a GitHub Release only after that test passes.

Before creating the first public release, complete the clean-machine test below, document the signing identity, and verify the certificate trust chain on Windows 10 and 11. Publishing an installer does not itself establish a data migration path or automatic updates; keep new database schemas out of a release until those are implemented and tested.

## Developer build

From a Windows x64 checkout with Python 3.11, uv, and Node.js 24.22.3 installed, run:

```powershell
./scripts/build-windows-desktop.ps1
```

The script checks that the committed renderer matches a fresh build, freezes the backend with PyInstaller, and creates `desktop/release/installer/Harness-Setup-0.1.0-x64.exe` and `SHA256SUMS.txt`. The Windows workflow creates a current-format user configuration and a temporary credential for the runner's Windows user, starts a loopback DeepSeek-compatible provider, installs the artifact silently, and makes the frozen backend read that credential and complete a model request. It repeats the configuration hash and frozen request checks after an overwrite install, then checks installed files, the Start Menu shortcut, and the read-only `--self-test` before upload. The temporary provider never contacts DeepSeek or prints the credential.

Before distributing a preview outside the repository, test on a clean Windows 10/11 machine without developer tools: install; launch from Start Menu; configure and test a model; add a folder; complete a read, approved edit, and test command; close and confirm the service stops; relaunch and confirm saved state; upgrade and check state; uninstall and verify retained user data. Record the signing and SmartScreen result. A public release additionally needs a trusted signing certificate and signed binaries and installer.
