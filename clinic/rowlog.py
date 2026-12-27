"""Records every row that was rejected, removed, repaired or flagged, without its contents."""

import duckdb


def create(con: duckdb.DuckDBPyConnection) -> None:
    """Create the three empty log tables, replacing any from an earlier run."""
    con.execute("""
        CREATE OR REPLACE TABLE row_log (
            file VARCHAR, row_no BIGINT, rule VARCHAR, field VARCHAR, action VARCHAR, detail VARCHAR
        );
        CREATE OR REPLACE TABLE bulk_counts (file VARCHAR, rule VARCHAR, action VARCHAR, rows BIGINT);
        CREATE OR REPLACE TABLE file_counts (file VARCHAR, rows_in BIGINT);
    """)


def record(
    con: duckdb.DuckDBPyConnection, file: str, rule: str, field: str, action: str, rows_sql: str, detail: str = ""
) -> int:
    """Log each row_no that rows_sql selects under one rule, and return how many there were."""
    return con.execute(
        f"INSERT INTO row_log SELECT ?, row_no, ?, ?, ?, ? FROM ({rows_sql})",
        [file, rule, field, action, detail],
    ).fetchall()[0][0]
