"""`augur index` errors carry no data values (DuckDB quotes the bad CSV line)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arsenal_core.errors import FatalError
from arsenal_core.security import Overrides
from augur.catalog import describe


def test_describe_error_masks_values_from_a_bad_csv_line(tmp_path: Path) -> None:
    # The sniffer sees 30,000 two-column rows; the last line has three, so the row count
    # fails and DuckDB's error quotes that line in full ("Original Line: ...").
    bad = "kim@example.com,010-1234-5678,extra"
    lines = ["id,n", *(f"{i},{i}" for i in range(30_000)), bad]
    path = tmp_path / "bad.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(FatalError) as excinfo:
        describe("bad", str(path), overrides=Overrides.empty())

    message = str(excinfo.value)
    assert message.startswith(f"describe failed for bad ({path}):")
    assert "kim@example.com" not in message and "010-1234-5678" not in message
    assert "\n" not in message
    assert excinfo.value.__cause__ is None and excinfo.value.__suppress_context__
