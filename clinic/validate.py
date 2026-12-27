"""Checks dates, blanks, repeats and unknown patients. Every row it changes or leaves out is logged."""

from datetime import date

import duckdb

from clinic import rowlog
from clinic.ingest import COLUMNS

EVENT_DATE = {"conditions": "START", "medications": "START", "observations": "DATE"}
FILES_WITH_STOP = ("conditions", "medications")

# Accepts 2015-04-07 or 2015-04-07T10:00:00Z and keeps the calendar date as written. Anything else becomes NULL.
CREATE_REAL_DATE = r"""
    CREATE OR REPLACE TEMP MACRO real_date(text) AS
    CASE WHEN regexp_full_match(text, '\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?')
         THEN TRY_CAST(left(text, 10) AS DATE) END
"""


def copy_number(file: str) -> str:
    """Return SQL that numbers identical rows 1, 2, 3 by row_no, so every number above 1 is a repeat."""
    every_column = ", ".join(f'"{name}"' for name in COLUMNS[file])
    return f"row_number() OVER (PARTITION BY {every_column} ORDER BY row_no)"


def log_rows(con: duckdb.DuckDBPyConnection, file: str, rule: str, field: str, action: str, condition: str) -> None:
    """Log the checked rows of a file that meet a condition."""
    rowlog.record(con, file, rule, field, action, f"SELECT row_no FROM checked_{file} WHERE {condition}")


def log_left_out(con: duckdb.DuckDBPyConnection, file: str, fields: dict[str, str]) -> None:
    """Log the rows that broke a rejection rule. `fields` maps each rule to the column it checks."""
    for rule, field in fields.items():
        action = "removed" if rule == "exact_repeat" else "rejected"
        log_rows(con, file, rule, field, action, f"broken_rule = '{rule}'")


def validate_patients(con: duckdb.DuckDBPyConnection, today: date) -> None:
    """Create valid_patients: one row per ID, with impossible birth and death dates blanked."""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE checked_patients AS
        SELECT *,
            CASE WHEN real_date(BIRTHDATE) BETWEEN DATE '1900-01-01' AND DATE '{today}'
                 THEN real_date(BIRTHDATE) END AS birth,
            CASE WHEN real_date(DEATHDATE) <= DATE '{today}' THEN real_date(DEATHDATE) END AS death,
            CASE WHEN {copy_number("patients")} > 1 THEN 'exact_repeat'
                 WHEN Id IS NULL THEN 'blank_required'
                 WHEN row_number() OVER (PARTITION BY Id ORDER BY row_no) > 1 THEN 'conflicting_patient'
            END AS broken_rule
        FROM raw_patients
    """)
    con.execute("""
        CREATE OR REPLACE TABLE valid_patients AS
        SELECT * EXCLUDE (birth, death, broken_rule)
                 REPLACE (CASE WHEN death < birth THEN NULL ELSE birth END AS BIRTHDATE,
                          CASE WHEN death < birth THEN NULL ELSE death END AS DEATHDATE)
        FROM checked_patients WHERE broken_rule IS NULL
    """)
    log_left_out(con, "patients", {"exact_repeat": "", "blank_required": "Id", "conflicting_patient": "Id"})
    kept = "broken_rule IS NULL AND"
    log_rows(con, "patients", "bad_birth_date", "BIRTHDATE", "repaired", f"{kept} BIRTHDATE IS NOT NULL AND birth IS NULL")
    log_rows(con, "patients", "bad_death_date", "DEATHDATE", "repaired", f"{kept} DEATHDATE IS NOT NULL AND death IS NULL")
    log_rows(con, "patients", "death_before_birth", "BIRTHDATE, DEATHDATE", "repaired", f"{kept} death < birth")


def validate_events(con: duckdb.DuckDBPyConnection, file: str, today: date) -> None:
    """Create the valid table of one event file: usable rows only, with impossible stop dates blanked."""
    event_date = EVENT_DATE[file]
    has_stop = file in FILES_WITH_STOP
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE checked_{file} AS
        WITH dated AS (
            SELECT *, {copy_number(file)} AS copy_no, real_date({event_date}) AS event_date,
                   {"real_date(STOP)" if has_stop else "NULL::DATE"} AS stop_date
            FROM raw_{file}
        )
        SELECT dated.*, coalesce(event_date > patients.DEATHDATE, false) AS after_death,
            CASE WHEN copy_no > 1 THEN 'exact_repeat'
                 WHEN PATIENT IS NULL OR CODE IS NULL OR {event_date} IS NULL THEN 'blank_required'
                 WHEN event_date IS NULL THEN 'bad_date'
                 WHEN event_date > DATE '{today}' THEN 'future_date'
                 WHEN patients.Id IS NULL THEN 'unknown_patient'
                 WHEN event_date < patients.BIRTHDATE THEN 'before_birth'
            END AS broken_rule
        FROM dated LEFT JOIN valid_patients AS patients ON patients.Id = dated.PATIENT
    """)
    new_stop = ", CASE WHEN stop_date >= event_date THEN stop_date END AS STOP" if has_stop else ""
    con.execute(f"""
        CREATE OR REPLACE TABLE valid_{file} AS
        SELECT * EXCLUDE (copy_no, event_date, stop_date, broken_rule)
                 REPLACE (event_date AS {event_date}{new_stop})
        FROM checked_{file} WHERE broken_rule IS NULL
    """)
    log_left_out(con, file, {
        "exact_repeat": "", "blank_required": f"PATIENT, CODE or {event_date}", "bad_date": event_date,
        "future_date": event_date, "unknown_patient": "PATIENT", "before_birth": event_date,
    })
    kept = "broken_rule IS NULL AND"
    if has_stop:
        log_rows(con, file, "bad_stop_date", "STOP", "repaired", f"{kept} STOP IS NOT NULL AND stop_date IS NULL")
        log_rows(con, file, "stop_before_start", "STOP", "repaired", f"{kept} stop_date < event_date")
    log_rows(con, file, "after_death", event_date, "flagged", f"{kept} after_death")
    count_timestamps(con, file)


def count_timestamps(con: duckdb.DuckDBPyConnection, file: str) -> None:
    """Count the kept rows whose event date had a time of day, which is now gone."""
    con.execute(f"""
        INSERT INTO bulk_counts
        SELECT '{file}', 'timestamp_to_date', 'repaired', count(*)
        FROM checked_{file} WHERE broken_rule IS NULL AND contains({EVENT_DATE[file]}, 'T')
        HAVING count(*) > 0
    """)


def validate(con: duckdb.DuckDBPyConnection, today: date) -> None:
    """Create a valid_* table for each raw table. Patients come first because events are checked against them."""
    con.execute(CREATE_REAL_DATE)
    validate_patients(con, today)
    for file in EVENT_DATE:
        validate_events(con, file, today)
    for file in COLUMNS:
        con.execute(f"DROP TABLE checked_{file}")
