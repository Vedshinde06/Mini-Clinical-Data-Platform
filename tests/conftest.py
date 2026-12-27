"""Fixtures shared by all tests. Every test uses only made-up data."""

from collections.abc import Callable
from pathlib import Path

import duckdb
import pytest

from clinic.sample_data import write_sample


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    """An empty in-memory database."""
    connection = duckdb.connect()
    yield connection
    connection.close()


@pytest.fixture
def make_sample(tmp_path: Path) -> Callable[..., Path]:
    """A function that writes the sample dataset and returns its folder."""

    def make(extra: dict[str, list[dict]] | None = None, counted: int = 20) -> Path:
        folder = tmp_path / "data"
        write_sample(folder, extra, counted)
        return folder

    return make
