from importlib import resources


def test_packaged_web_assets_are_available_from_service_package():
    root = resources.files("src.service").joinpath("web_dist")
    assert root.joinpath("index.html").is_file()
    assert root.joinpath(".vite", "manifest.json").is_file()
    manifest = root.joinpath(".vite", "manifest.json").read_text(encoding="utf-8")
    assert '"file":"assets/' in manifest.replace(" ", "")
