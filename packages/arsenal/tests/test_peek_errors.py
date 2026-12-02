"""`arsenal peek` error text: DuckDB's first line, quoted values and secrets masked."""

from __future__ import annotations

import duckdb
from arsenal.peek import _safe_error  # pyright: ignore[reportPrivateUsage]


def test_safe_error_masks_quoted_values_and_keys() -> None:
    error = duckdb.ConversionException(
        "Conversion Error: Could not convert string 'Kim Minsu' to INT32 "
        "(key AKIAIOSFODNN7EXAMPLE)\nLINE 1: SELECT 'Kim Minsu'"
    )
    message = _safe_error(error, "data/*.parquet")
    assert "Kim Minsu" not in message
    assert "AKIAIOSFODNN7EXAMPLE" not in message
    assert "LINE 1" not in message
    assert message.startswith("Conversion Error: Could not convert string")


def test_safe_error_keeps_the_source_path() -> None:
    error = duckdb.IOException("IO Error: No files found that match the pattern 'data/*.parquet'")
    assert "'data/*.parquet'" in _safe_error(error, "data/*.parquet")
