"""arsenal_core.version — the shared `--version` helper behind every CLI."""

import pytest

from arsenal_core import __version__
from arsenal_core.version import installed_versions, version_callback, version_line


def test_version_line_uses_installed_metadata() -> None:
    assert version_line("arsenal-core", "0.0.0") == f"arsenal-core {__version__}"


def test_version_line_falls_back_when_distribution_is_missing() -> None:
    assert version_line("de-no-such-dist", "9.9.9") == "de-no-such-dist 9.9.9"


def test_installed_versions_skips_missing_distributions() -> None:
    lines = installed_versions(["de-no-such-dist", "arsenal-core"])
    assert lines == [f"arsenal-core {__version__}"]


def test_callback_is_a_no_op_when_flag_is_absent(capsys: pytest.CaptureFixture[str]) -> None:
    version_callback("arsenal-core", "0.0.0")(False)
    assert capsys.readouterr().out == ""


def test_callback_prints_first_line_then_extra_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    callback = version_callback("de-no-such-dist", "1.2.3", extra=lambda: ["  sibling 4.5.6"])
    with pytest.raises(SystemExit) as exc:
        callback(True)
    assert exc.value.code == 0
    assert capsys.readouterr().out == "de-no-such-dist 1.2.3\n  sibling 4.5.6\n"
