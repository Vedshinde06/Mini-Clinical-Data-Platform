"""Fixtures shared by all tests. Every test uses only made-up data."""

from collections.abc import Callable
from datetime import date
from pathlib import Path

import duckdb
import pytest

from clinic.drugs import normalize_drugs
from clinic.ingest import load
from clinic.privacy import build_release
from clinic.sample_data import write_sample
from clinic.units import normalize_labs
from clinic.validate import validate

CONFIG = Path(__file__).parent.parent / "config"
TODAY = date(2026, 12, 27)
TEST_KEY = b"a made-up key for the tests only"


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


@pytest.fixture(scope="session")
def make_released(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., duckdb.DuckDBPyConnection]:
    """A function that runs every step on the sample plus extra rows, with and without shifted dates."""
    connections = []

    def make(extra: dict[str, list[dict]] | None = None) -> duckdb.DuckDBPyConnection:
        folder = tmp_path_factory.mktemp("released")
        write_sample(folder, extra)
        connection = duckdb.connect()
        connections.append(connection)
        load(connection, folder)
        validate(connection, TODAY)
        normalize_labs(connection, CONFIG)
        normalize_drugs(connection, CONFIG)
        build_release(connection, TEST_KEY)
        build_release(connection, TEST_KEY, "unshifted", shift=False)
        return connection

    yield make
    for connection in connections:
        connection.close()


@pytest.fixture(scope="session")
def released(make_released: Callable[..., duckdb.DuckDBPyConnection]) -> duckdb.DuckDBPyConnection:
    """The plain sample with the schemas `release` and `unshifted`. Tests may only read from it."""
    return make_released()
