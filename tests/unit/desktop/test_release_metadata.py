from __future__ import annotations

import pytest
from scripts.check_desktop_release import check_release


@pytest.mark.parametrize(
    ("tag", "python_version", "desktop_version"),
    [
        ("v0.1.0", "0.1.0", "0.1.0"),
        ("v0.2.0-beta.1", "0.2.0b1", "0.2.0-beta.1"),
    ],
)
def test_matching_release_versions_are_accepted(
    tag: str, python_version: str, desktop_version: str
) -> None:
    check_release(tag, python_version, desktop_version)


@pytest.mark.parametrize(
    ("tag", "python_version", "desktop_version"),
    [
        ("main", "0.1.0", "0.1.0"),
        ("v٠.1.0", "٠.1.0", "٠.1.0"),
        ("v0.2.0-beta.1٠", "0.2.0b1٠", "0.2.0-beta.1٠"),
        ("v0.1.0", "0.1.1", "0.1.0"),
        ("v0.1.0", "0.1.0", "0.1.1"),
        ("v0.2.0-beta.1", "0.2.0", "0.2.0-beta.1"),
    ],
)
def test_release_rejects_invalid_or_mismatched_versions(
    tag: str, python_version: str, desktop_version: str
) -> None:
    with pytest.raises(ValueError, match="release version"):
        check_release(tag, python_version, desktop_version)
