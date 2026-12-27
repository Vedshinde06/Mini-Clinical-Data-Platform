"""Fixtures shared by all tests. Every test uses only made-up data."""

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import NamedTuple

import duckdb
import pytest

from clinic.drugs import normalize_drugs
from clinic.ingest import load
from clinic.pipeline import RunResult, run
from clinic.privacy import build_release
from clinic.sample_data import write_sample
from clinic.units import normalize_labs
from clinic.validate import validate
from dirty import DIRTY, add_broken_lines

CONFIG = Path(__file__).parent.parent / "config"
QUESTION_FILE = Path(__file__).parent.parent / "questions" / "metformin_hba1c.json"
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


class Published(NamedTuple):
    """A finished run: the input folder, the output folder and the result."""

    data: Path
    out: Path
    result: RunResult


def run_once(folder: Path, extra: dict[str, list[dict]] | None = None, broken_lines: bool = False) -> Published:
    """Write a sample in folder/data and publish it in folder/out."""
    write_sample(folder / "data", extra)
    if broken_lines:
        add_broken_lines(folder / "data")
    (folder / "key.txt").write_text(TEST_KEY.hex(), encoding="ascii")
    result = run(folder / "data", folder / "out", folder / "key.txt", QUESTION_FILE, TODAY)
    return Published(folder / "data", folder / "out", result)


@pytest.fixture(scope="session")
def published(tmp_path_factory: pytest.TempPathFactory) -> Published:
    """One run on the plain sample. Tests may only read from it."""
    return run_once(tmp_path_factory.mktemp("published"))


@pytest.fixture(scope="session")
def published_dirty(tmp_path_factory: pytest.TempPathFactory) -> Published:
    """One run on the sample plus a bad row for every rule. Tests may only read from it."""
    return run_once(tmp_path_factory.mktemp("dirty"), DIRTY, broken_lines=True)
