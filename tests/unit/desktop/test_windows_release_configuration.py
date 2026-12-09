from pathlib import Path

ROOT = Path(__file__).parents[3]


def test_packaged_backend_includes_tokenizer_plugins_without_proxy_or_test_modules():
    script = (ROOT / "scripts" / "build-windows-desktop.ps1").read_text(encoding="utf-8")

    assert "--collect-submodules tiktoken_ext" in script
    assert "--exclude-module litellm.proxy" in script
    assert "--exclude-module pytest" in script


def test_installer_smoke_check_allows_slow_windows_security_scanning():
    workflow = (ROOT / ".github" / "workflows" / "windows-desktop.yml").read_text(
        encoding="utf-8"
    )

    assert "WaitForExit(600000)" in workflow
