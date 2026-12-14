"""plugins/de-arsenal must stay identical to the version submitted to the Claude plugin directory.

The directory's automated check refuses any text change in a plugin that has commands when
the new text has links, web addresses, install or shell commands, package manager names,
variables such as $TOKEN, settings file names and similar. Edits to the guides therefore
need a deliberate resubmission (and usually an appeal). Update scripts/directory-plugin.sha256
only together with that resubmission:

    find plugins/de-arsenal -type f | sort | xargs sha256sum > scripts/directory-plugin.sha256
"""

from __future__ import annotations

import hashlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCK = REPO / "scripts/directory-plugin.sha256"


def _locked() -> dict[str, str]:
    lines = LOCK.read_text(encoding="utf-8").splitlines()
    pairs = (line.split(maxsplit=1) for line in lines if line)
    return {path.strip(): digest for digest, path in pairs}


def _digest(path: Path) -> str:
    """sha256 of the file as committed: a Windows checkout turns LF into CRLF in text files."""
    data = path.read_bytes()
    if path.suffix != ".png":
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def test_plugin_files_match_the_directory_reviewed_version() -> None:
    locked = _locked()
    on_disk = {
        p.relative_to(REPO).as_posix(): _digest(p)
        for p in sorted((REPO / "plugins/de-arsenal").rglob("*"))
        if p.is_file()
    }
    both = locked.keys() & on_disk.keys()
    changed = sorted(path for path in both if locked[path] != on_disk[path])
    added = sorted(on_disk.keys() - locked.keys())
    removed = sorted(locked.keys() - on_disk.keys())
    assert not changed, f"changed since the directory review: {changed} (see the docstring)"
    assert not added, f"new files since the directory review: {added}"
    assert not removed, f"removed since the directory review: {removed}"
