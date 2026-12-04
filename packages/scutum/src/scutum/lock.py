"""Small cross-process file lock with bounded retry/backoff.

The lock file records its owner's process id and host. A lock whose owner is no longer
running on this host is taken over, so a run that was killed does not block the next one.
A lock that is unreadable (its owner died before writing it) is taken over once it is older
than ``UNREADABLE_LOCK_GRACE_SECONDS``. On Windows, and for an owner on another host, the
lock is never taken over: it has to be removed by hand.
"""

from __future__ import annotations

import os
import socket
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path

from arsenal_core.errors import RetryableError

UNREADABLE_LOCK_GRACE_SECONDS = 60.0


class LockConflict(RetryableError):
    """The lock remained held after the configured retry budget."""


def _process_is_running(pid: int) -> bool:
    """Whether ``pid`` exists on this host. Unknown counts as running, so nothing is stolen."""
    if os.name == "nt" or pid <= 0:
        # os.kill(pid, 0) terminates the process on Windows; there is no cheap, safe probe.
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # it exists but belongs to another user
    return True


def _owner(path: Path) -> tuple[int, str] | None:
    """(pid, host) written in a lock file, or None when it cannot be read as one."""
    try:
        fields = dict(
            line.split("=", 1)
            for line in path.read_text(encoding="utf-8").splitlines()
            if "=" in line
        )
        # Lock files written before the host was recorded are local ones.
        return int(fields["pid"]), fields.get("host", socket.gethostname())
    except (OSError, KeyError, ValueError):
        return None


class FileLock:
    """Exclusive lock file using O_EXCL and deterministic retry policy."""

    def __init__(
        self,
        path: Path,
        *,
        attempts: int = 5,
        backoff_seconds: float = 0.1,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        if backoff_seconds < 0:
            raise ValueError("backoff_seconds must not be negative")
        self.path = path
        self.attempts = attempts
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._held = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        attempt = 0
        takeovers = 0
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if takeovers < self.attempts and self._take_over_abandoned():
                    takeovers += 1
                    continue  # the abandoned file is gone: try again without waiting
                attempt += 1
                if attempt >= self.attempts:
                    raise LockConflict(
                        f"lock busy after {self.attempts} attempts: {self.path} ({self._holder()})"
                    ) from None
                self._sleep(self.backoff_seconds * (2 ** (attempt - 1)))
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(f"pid={os.getpid()}\nhost={socket.gethostname()}\n")
                self._held = True
                return

    def _holder(self) -> str:
        owner = _owner(self.path)
        if owner is None:
            return "its owner is unknown; if no run is active, delete the file"
        return f"held by process {owner[0]} on {owner[1]}"

    def _is_abandoned(self, path: Path) -> bool:
        owner = _owner(path)
        if owner is None:
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                return False
            return age > UNREADABLE_LOCK_GRACE_SECONDS
        pid, host = owner
        return host == socket.gethostname() and not _process_is_running(pid)

    def _take_over_abandoned(self) -> bool:
        """Remove the lock file if its owner is gone. True when the next attempt may succeed."""
        if not self._is_abandoned(self.path):
            return False
        # Move it aside first: if another process replaced the lock between the check above
        # and this rename, the file moved is theirs, and it is put back.
        aside = self.path.with_name(f"{self.path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.stale")
        try:
            os.replace(self.path, aside)
        except FileNotFoundError:
            return True  # someone else already removed it
        except OSError:
            return False
        try:
            if self._is_abandoned(aside):
                return True
            with suppress(OSError):
                os.link(aside, self.path)  # fails if a newer lock exists; that one wins
            return False
        finally:
            with suppress(OSError):
                aside.unlink()

    def release(self) -> None:
        if self._held:
            with suppress(FileNotFoundError):
                self.path.unlink()
            self._held = False

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.release()


@contextmanager
def file_lock(
    path: Path,
    *,
    attempts: int = 5,
    backoff_seconds: float = 0.1,
    sleep: Callable[[float], None] = time.sleep,
) -> Generator[FileLock, None, None]:
    """Context-manager convenience wrapper around :class:`FileLock`."""
    lock = FileLock(
        path,
        attempts=attempts,
        backoff_seconds=backoff_seconds,
        sleep=sleep,
    )
    with lock:
        yield lock
