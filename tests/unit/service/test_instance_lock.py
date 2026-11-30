import pytest
from src.service.instance_lock import SingleInstanceLock


def test_instance_lock_rejects_second_holder_and_allows_restart(tmp_path):
    path = tmp_path / "daemon.lock"
    first = SingleInstanceLock(path)
    second = SingleInstanceLock(path)
    with first, pytest.raises(RuntimeError, match="instance lock"):
        second.acquire()
    with second:
        assert path.is_file()


def test_instance_lock_preserves_existing_non_file_path(tmp_path):
    with pytest.raises(RuntimeError, match="invalid"):
        SingleInstanceLock(tmp_path).acquire()
    assert tmp_path.is_dir()
