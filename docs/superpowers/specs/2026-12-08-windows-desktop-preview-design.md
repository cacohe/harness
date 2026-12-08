# Windows Desktop Preview Design

## Intent

Ship a downloadable Windows installer for a limited Harness preview. A user on a clean Windows 10/11 machine can install, open, configure a model and project, complete a local task, close, and reopen Harness without installing Python, uv, Node.js, or Electron. This is a distribution milestone, not a public production release.

## Current state and constraints

- `harness desktop` is the existing owner of configuration, Tk settings, the loopback service, and Electron's lifetime. Electron receives a one-time URL on stdin and exits with distinct codes for settings and reconnect.
- The desktop renderer is packaged under `src/desktop/ui_dist`. The local service mounts it only during desktop startup.
- User configuration defaults to `%APPDATA%/harness/config.toml`; databases and Artifacts default to `%LOCALAPPDATA%/harness`. The installer must never place writable state under Program Files.
- Model credentials remain in the OS credential store or a referenced environment variable. No credentials or launch grants go into installer logs, process arguments, support files, or artifacts.
- Windows x64 is the only installer target in this preview. Source launchers for other platforms remain available. The preview acceptance flow uses the configured default OpenAI model or a compatible endpoint; other LiteLLM providers remain available but are not individually certified by this package check.

## Alternatives considered

1. **Python owned lifecycle with PyInstaller and electron-builder (selected).** Freeze the existing Python CLI as a GUI process. An NSIS shortcut launches it; it opens the installed Electron executable. This preserves settings, approvals, session recovery, and shutdown behavior with a small runtime change. Cost: two executables in one installation and an NSIS shortcut customization.
2. Electron owns a frozen Python child. This gives a conventional Electron shortcut, but requires a new bidirectional process protocol and rewrites the settings and reconnect lifecycle. Defer until there is a product reason to reverse ownership.
3. Bundle a relocatable Python environment and run `python -m src.cli.main`. This avoids PyInstaller analysis but requires maintaining a Python runtime, dependency layout, and relocation rules. It is not the fastest reliable Windows preview path.

## Installed layout and launch

`electron-builder` creates an NSIS per-user installer. Installed files are:

```text
Harness.exe                             Electron shell
resources/app.asar                      desktop/main.cjs, preload.cjs, preferences.cjs
resources/backend/HarnessBackend.exe    frozen Python launcher
resources/backend/...                   frozen Python dependencies and desktop UI assets
```

The Start Menu shortcut points to `resources/backend/HarnessBackend.exe` with the Electron executable as its icon. A simple placeholder Harness icon is acceptable for this internal preview; public branding needs a separately approved asset. The shortcut passes no model secret or bootstrap grant. The backend entry calls the existing `desktop` command. In a frozen process, `desktop_launcher()` resolves the installed `Harness.exe` relative to `sys.executable`, checks that it is a regular file, and launches it without a source directory argument. The existing source launcher remains unchanged. The backend supplies the one-time URL over Electron stdin. The desktop window close causes the backend's local service to stop.

The installer does not start Harness automatically after installation and does not implement automatic updates. A later installer may replace binaries only after Harness is closed; configuration and data outside the installation remain. Uninstall removes installed binaries and shortcuts, not user data or OS credentials. A user can reinstall or downgrade binaries, but database schema downgrades are not promised; the preview must state this clearly.

## Build and distribution

- Pin the Windows packaging tools. Build the Python executable with PyInstaller in one-directory mode, including Tk, LiteLLM dynamic modules, keyring's Windows backend, and `src/desktop/ui_dist`.
- Build the Electron shell with electron-builder and NSIS. Package only the desktop shell files, not `desktop/ui` source or local `node_modules` beyond what the shell needs.
- Add a Windows workflow for relevant pull requests and manual runs. It builds and uploads the installer and a SHA-256 file as workflow artifacts for internal testers with repository access. It runs the frozen backend's dependency/resource self-check and validates installed layout and shortcut targets where automation permits. It does not publish a GitHub Release or automatically download/run model credentials. After signing and manual acceptance, an operator may attach the installer to a draft GitHub Release and publish that release as a separate authorized action.
- The first preview artifact may be unsigned and must be labelled as such. Public release requires a trusted signing certificate, signed binaries/installer, and a clean-machine installation check.

## Failure and recovery behavior

- If the Electron executable is missing or invalid, the backend exits with a useful, secret-free failure; it never launches a different executable supplied through a user-controlled path.
- If a second process holds the service databases or the configured port, startup fails without modifying the first process. Existing `doctor` and service lock behavior remain authoritative.
- If settings are absent or a credential is unavailable, the existing native settings dialog guides repair before the workbench opens.
- A failed model call remains visible in the workbench. No installer diagnostic should expose provider keys, launch grants, prompts, or full command arguments.

## Verification and release gates

Automated checks: frozen path resolution and command construction, source launch compatibility, backend self-check, renderer tests/build, Python tests, wheel assets, and a Windows packaging workflow that uploads a nonempty `.exe` and checksum. No live provider request is required in CI.

Manual clean Windows 10/11 check before distributing the preview: install without developer tools; launch from Start Menu; configure a model and folder; complete one read, one approved edit, and a test command; close and confirm the service exits; relaunch and confirm history and settings; install a newer build and confirm data survives; uninstall and confirm user data remains. Capture the installer signature state and SmartScreen behavior. If these checks are not completed, the artifact remains an internal build rather than a downloadable preview.

## Later work

Signing, trusted download page or release channel, automatic update and rollback, crash/support bundle UX, and macOS/Linux installers are follow-on release projects. They do not block implementing and validating the Windows packaging pipeline, but they gate a broad public release.
