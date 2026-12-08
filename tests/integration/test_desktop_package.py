from importlib import resources


def test_packaged_desktop_assets_are_available_from_desktop_package():
    root = resources.files("src.desktop").joinpath("ui_dist")
    assert root.joinpath("index.html").is_file()
    assert root.joinpath(".vite", "manifest.json").is_file()
    manifest = root.joinpath(".vite", "manifest.json").read_text(encoding="utf-8")
    assert '"file":"assets/' in manifest.replace(" ", "")
