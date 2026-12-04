import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from scutum import FileLock, LockConflict
from scutum.lock import UNREADABLE_LOCK_GRACE_SECONDS


def test_file_lock_retries_then_acquires(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    path.write_text("holder", encoding="utf-8")
    slept: list[float] = []

    lock = FileLock(path, attempts=3, backoff_seconds=0.25, sleep=slept.append)

    def release_holder(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 2:
            path.unlink()

    lock = FileLock(path, attempts=3, backoff_seconds=0.25, sleep=release_holder)
    lock.acquire()
    try:
        assert path.exists()
        assert slept == [0.25, 0.5]
    finally:
        lock.release()


def test_file_lock_raises_retryable_conflict(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    path.write_text("holder", encoding="utf-8")
    with pytest.raises(LockConflict, match="lock busy"):
        FileLock(path, attempts=2, backoff_seconds=0, sleep=lambda _: None).acquire()


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


@pytest.mark.skipif(os.name == "nt", reason="owner liveness is not probed on Windows")
def test_lock_left_by_a_dead_process_is_taken_over(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    path.write_text(f"pid={_dead_pid()}\nhost={socket.gethostname()}\n", encoding="utf-8")
    slept: list[float] = []

    with FileLock(path, attempts=1, sleep=slept.append):
        assert f"pid={os.getpid()}" in path.read_text(encoding="utf-8")

    assert slept == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="owner liveness is not probed on Windows")
def test_old_format_lock_of_a_dead_process_is_taken_over(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    path.write_text(f"pid={_dead_pid()}\n", encoding="utf-8")

    with FileLock(path, attempts=1):
        assert path.exists()


def test_lock_held_by_a_live_process_conflicts_and_names_its_owner(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    held = f"pid={os.getpid()}\nhost={socket.gethostname()}\n"
    path.write_text(held, encoding="utf-8")

    with pytest.raises(LockConflict, match=f"held by process {os.getpid()}"):
        FileLock(path, attempts=2, backoff_seconds=0, sleep=lambda _: None).acquire()

    assert path.read_text(encoding="utf-8") == held


def test_lock_owned_on_another_host_is_never_taken_over(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    path.write_text(f"pid={_dead_pid()}\nhost=some-other-host\n", encoding="utf-8")

    with pytest.raises(LockConflict, match="on some-other-host"):
        FileLock(path, attempts=1).acquire()

    assert path.exists()


def test_unreadable_lock_is_taken_over_only_after_the_grace_period(tmp_path: Path) -> None:
    path = tmp_path / "dataset.lock"
    path.write_text("", encoding="utf-8")

    with pytest.raises(LockConflict, match="owner is unknown"):
        FileLock(path, attempts=1).acquire()

    old = time.time() - UNREADABLE_LOCK_GRACE_SECONDS - 5
    os.utime(path, (old, old))
    with FileLock(path, attempts=1):
        assert f"pid={os.getpid()}" in path.read_text(encoding="utf-8")
