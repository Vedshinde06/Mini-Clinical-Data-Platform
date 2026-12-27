"""Loads the four CSV files into raw tables, as text, with the line number of every row."""

import csv
from pathlib import Path

import duckdb

from clinic import rowlog
from clinic.errors import InputError

COLUMNS: dict[str, list[str]] = {
    "patients": [
        "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST", "LAST", "SUFFIX", "MAIDEN",
        "MARITAL", "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE", "ADDRESS", "CITY", "STATE", "COUNTY", "ZIP", "LAT",
        "LON", "HEALTHCARE_EXPENSES", "HEALTHCARE_COVERAGE",
    ],
    "conditions": ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"],
    "medications": [
        "START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "BASE_COST", "PAYER_COVERAGE",
        "DISPENSES", "TOTALCOST", "REASONCODE", "REASONDESCRIPTION",
    ],
    "observations": ["DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"],
}


def find_files(data_dir: Path) -> dict[str, Path]:
    """Return the path of each input file, or explain what is missing."""
    paths = {file: data_dir / f"{file}.csv" for file in COLUMNS}
    missing = [path.name for path in paths.values() if not path.is_file()]
    nested = [path.parent for path in data_dir.glob("*/patients.csv")]
    if len(missing) == len(paths) and nested:
        raise InputError(f"The files are in a subfolder. Use this one instead: {nested[0]}")
    if missing:
        raise InputError(f"Not found in {data_dir}: {', '.join(missing)}")
    return paths


def read_header(path: Path) -> list[str]:
    """Return the column names on the first line, ignoring a byte-order mark."""
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        return [name.strip() for name in next(csv.reader(handle), [])]


def check_header(file: str, header: list[str]) -> None:
    """Raise InputError if an expected column is missing."""
    missing = [name for name in COLUMNS[file] if name not in header]
    if missing:
        raise InputError(f"{file}.csv has no column named {', '.join(missing)}")


def scan_lines(path: Path) -> tuple[int, list[int]]:
    """Return the last line number and the numbers of the blank lines, counted without DuckDB."""
    last_line, line, windows_endings, blank_lines = 0, b"", 0, []
    with path.open("rb", buffering=2**20) as handle:
        for last_line, line in enumerate(handle, start=1):
            if line.endswith(b"\r\n"):
                windows_endings += 1
            if line in (b"\n", b"\r\n"):
                blank_lines.append(last_line)
    all_endings = last_line if line.endswith(b"\n") else last_line - 1       # the last line may have no ending
    if 0 < windows_endings < all_endings:
        raise InputError(f"{path.name} mixes two kinds of line ending. Save it again with one kind of line ending.")
    return last_line, blank_lines


def read_good_rows(con: duckdb.DuckDBPyConnection, file: str, path: Path, header: list[str]) -> int:
    """Load the well-formed rows into good_rows, numbered 1, 2, 3 in file order. DuckDB sets broken rows aside."""
    csv_columns = {f"c{i}": "VARCHAR" for i in range(len(header))}
    wanted = ", ".join(f"""NULLIF(trim(c{header.index(name)}), '') AS "{name}" """ for name in COLUMNS[file])
    return con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE good_rows AS
        SELECT row_number() OVER () AS good_no, {wanted}
        FROM read_csv(?, columns={csv_columns}, delim=',', quote='"', header=true,
                      auto_detect=false, store_rejects=true)
        """,
        [str(path)],
    ).fetchall()[0][0]


def log_broken_rows(con: duckdb.DuckDBPyConnection, file: str) -> int:
    """Log the line number of each broken row, then drop DuckDB's own tables because they quote raw data."""
    con.execute("""
        CREATE OR REPLACE TEMP TABLE bad_lines AS
        SELECT line AS row_no, bool_and(error_type IN ('MISSING COLUMNS', 'TOO MANY COLUMNS')) AS only_columns
        FROM reject_errors GROUP BY line
    """)
    con.execute("DROP TABLE reject_errors; DROP TABLE reject_scans")
    wrong_columns = rowlog.record(
        con, file, "wrong_column_count", "", "rejected", "SELECT row_no FROM bad_lines WHERE only_columns")
    unreadable = rowlog.record(
        con, file, "unreadable_row", "", "rejected", "SELECT row_no FROM bad_lines WHERE NOT only_columns")
    return wrong_columns + unreadable


def check_no_row_is_lost(file: str, rows_in: int, separated: int) -> None:
    """Raise InputError if DuckDB did not find as many rows as we counted ourselves."""
    if separated != rows_in:
        raise InputError(
            f"{file}.csv: {abs(rows_in - separated)} rows could not be separated. "
            "Look for an unclosed quotation mark or a line break inside a field."
        )


def save_raw_table(con: duckdb.DuckDBPyConnection, file: str, last_line: int, blank_lines: list[int]) -> None:
    """Create the raw table: list every line, cross out blank and broken ones, give the rest to the good rows."""
    con.execute(
        f"""
        CREATE OR REPLACE TABLE raw_{file} AS
        WITH good_lines AS (
            SELECT line, row_number() OVER (ORDER BY line) AS good_no
            FROM range(2, {last_line} + 1) AS lines(line)          -- line 1 is the header
            WHERE line NOT IN (SELECT row_no FROM bad_lines)
              AND line NOT IN (SELECT unnest(?::BIGINT[]))
        )
        SELECT good_lines.line AS row_no, good_rows.* EXCLUDE (good_no)
        FROM good_rows JOIN good_lines USING (good_no)
        """,
        [blank_lines],
    )
    con.execute("DROP TABLE good_rows; DROP TABLE bad_lines")


def load(con: duckdb.DuckDBPyConnection, data_dir: Path) -> dict[str, int]:
    """Load the four files into raw_* tables and return the number of rows loaded from each."""
    paths = find_files(data_dir)
    headers = {file: read_header(path) for file, path in paths.items()}
    for file, header in headers.items():
        check_header(file, header)
    rowlog.create(con)
    loaded = {}
    for file, path in paths.items():
        last_line, blank_lines = scan_lines(path)
        rows_in = last_line - 1 - len(blank_lines)          # line 1 is the header
        loaded[file] = read_good_rows(con, file, path, headers[file])
        broken = log_broken_rows(con, file)
        check_no_row_is_lost(file, rows_in, loaded[file] + broken)
        save_raw_table(con, file, last_line, blank_lines)
        con.execute("INSERT INTO file_counts VALUES (?, ?)", [file, rows_in])
    return loaded
