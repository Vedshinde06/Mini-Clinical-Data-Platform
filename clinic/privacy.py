"""Replaces real IDs with fake ones, shifts every date and builds the release tables from approved columns only."""

import hmac
import re
import secrets
from pathlib import Path

import duckdb

from clinic.errors import InputError

MIN_GROUP = 10            # a smaller group of patients is never shown
OLDEST_AGE = 90           # this age and above are stored as this age

PREFIXES = {
    "patient": "PT", "visit": "EN", "payer": "PY",
    "name": "NM", "address": "AD", "ssn": "SS", "licence": "DL", "passport": "PP",
}

# Only these columns are released. A column that is not listed here cannot slip through.
RELEASE_COLUMNS: dict[str, list[str]] = {
    "patients": [
        "patient_key", "name_key", "address_key", "ssn_key", "drivers_key", "passport_key", "sex", "race_group",
        "ethnicity", "birth_date", "death_date",
    ],
    "diagnoses": [
        "patient_key", "encounter_key", "snomed_code", "name", "start_date", "stop_date", "age_at_start", "after_death",
    ],
    "medications": [
        "medication_id", "patient_key", "encounter_key", "payer_key", "rxnorm_code", "drug_name", "start_date",
        "stop_date", "age_at_start", "reason_code", "reason_name", "after_death",
    ],
    "drug_ingredients": ["medication_id", "ingredient"],
    "first_drug_use": ["patient_key", "ingredient", "first_date", "age_at_first"],
    "labs": [
        "patient_key", "encounter_key", "loinc_code", "test_name", "test_date", "age_at_test", "value_num",
        "value_text", "unit", "test_listed", "after_death",
    ],
    "rejects": ["file", "row_no", "rule", "field", "action", "detail"],
    "rule_counts": ["file", "rule", "action", "rows"],
}

# Whole years on the calendar. Someone born on 29 February turns a year older on 1 March in most years.
CREATE_AGE_ON = """
    CREATE OR REPLACE TEMP MACRO age_on(birth, event) AS
    year(event) - year(birth)
    - CASE WHEN (month(event), day(event)) < (month(birth), day(birth)) THEN 1 ELSE 0 END
"""
# The age that is stored. It stays blank if the birth date is blank, which least() would turn into 90.
CREATE_CAPPED_AGE = f"""
    CREATE OR REPLACE TEMP MACRO capped_age(birth, event) AS
    CASE WHEN age_on(birth, event) >= {OLDEST_AGE} THEN {OLDEST_AGE} ELSE age_on(birth, event) END
"""


def load_key(path: Path) -> bytes:
    """Return the secret key, creating 32 random bytes on first use. A damaged key file is never replaced."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="ascii")
    text = path.read_text(encoding="ascii", errors="replace")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", text):
        raise InputError(
            f"The key file {path} is damaged. Restore it from a copy. "
            "If you delete it, a new key is made and every fake ID changes."
        )
    return bytes.fromhex(text)


def digest(key: bytes, text: str) -> str:
    """Return the HMAC-SHA256 of a text as hexadecimal. It cannot be repeated without the key."""
    return hmac.new(key, text.encode("utf-8"), "sha256").hexdigest()


def fake_id(key: bytes, kind: str, value: str) -> str:
    """Return the fake ID of a value, such as PT-0123456789abcdef for a patient."""
    return f"{PREFIXES[kind]}-{digest(key, f'{kind}:{value}')[:16]}"


def shift_days(key: bytes, patient_id: str) -> int:
    """Return how many days all dates of a patient move: 1 to 365, forwards or backwards, never 0."""
    n = int(digest(key, f"shift:{patient_id}"), 16) % 730
    return n - 365 if n < 365 else n - 364


def save_fake_ids(con: duckdb.DuckDBPyConnection, key: bytes, shift: bool) -> None:
    """Create visit_ids, payer_ids and patient_ids, which link each real ID to its fake one, once per ID."""
    con.create_function("fake_id", lambda kind, value: fake_id(key, kind, value), ["VARCHAR", "VARCHAR"], "VARCHAR")
    con.create_function("shift_days", lambda patient: shift_days(key, patient), ["VARCHAR"], "INTEGER")
    con.execute("""
        CREATE OR REPLACE TEMP TABLE visit_ids AS
        SELECT encounter_id, fake_id('visit', encounter_id) AS encounter_key
        FROM (SELECT ENCOUNTER AS encounter_id FROM valid_conditions
              UNION SELECT ENCOUNTER FROM norm_medications
              UNION SELECT encounter_id FROM norm_labs)               -- UNION keeps each visit once
        WHERE encounter_id IS NOT NULL
    """)
    con.execute("""
        CREATE OR REPLACE TEMP TABLE payer_ids AS
        SELECT payer_id, fake_id('payer', payer_id) AS payer_key
        FROM (SELECT DISTINCT PAYER AS payer_id FROM norm_medications WHERE PAYER IS NOT NULL)
    """)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE patient_ids AS
        SELECT Id AS patient_id, BIRTHDATE AS birth, {"shift_days(Id)" if shift else "0"} AS shift,
               fake_id('patient', Id) AS patient_key,
               CASE WHEN "FIRST" IS NOT NULL OR "LAST" IS NOT NULL THEN fake_id('name', Id) END AS name_key,
               CASE WHEN ADDRESS IS NOT NULL THEN fake_id('address', Id) END AS address_key,
               CASE WHEN SSN IS NOT NULL THEN fake_id('ssn', Id) END AS ssn_key,
               CASE WHEN DRIVERS IS NOT NULL THEN fake_id('licence', Id) END AS drivers_key,
               CASE WHEN PASSPORT IS NOT NULL THEN fake_id('passport', Id) END AS passport_key
        FROM valid_patients
    """)
    con.remove_function("fake_id")
    con.remove_function("shift_days")


def save_table(con: duckdb.DuckDBPyConnection, schema: str, table: str, rows_sql: str, order: str) -> None:
    """Create one release table with only its approved columns, in an order that does not follow the input file."""
    columns = ", ".join(RELEASE_COLUMNS[table])
    con.execute(f"CREATE OR REPLACE TABLE {schema}.{table} AS SELECT {columns} FROM ({rows_sql}) ORDER BY {order}")


def big_groups_only(column: str) -> str:
    """Return SQL that blanks a column where fewer than 10 patients share its value."""
    return f"CASE WHEN count(*) OVER (PARTITION BY {column}) >= {MIN_GROUP} THEN {column} END"


def save_patients(con: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Create the patients table: small groups hidden, and no birth date for anyone who reached 90."""
    save_table(con, schema, "patients", f"""
        WITH events AS (
            SELECT PATIENT AS patient_id, START AS event_date, STOP AS stop_date FROM valid_conditions
            UNION ALL SELECT PATIENT, START, STOP FROM norm_medications
            UNION ALL SELECT patient_id, test_date, NULL FROM norm_labs
        ),
        latest_events AS (
            SELECT patient_id, max(greatest(event_date, stop_date)) AS latest_event FROM events GROUP BY patient_id
        ),
        people AS (
            SELECT valid_patients.*, patient_ids.*,
                   -- the last date we know the patient's age on (greatest skips blanks)
                   greatest(latest_event, coalesce(DEATHDATE, (SELECT max(event_date) FROM events))) AS last_date,
                   CASE WHEN {big_groups_only("RACE")} IS NOT NULL THEN RACE
                        WHEN RACE IS NOT NULL THEN 'other' END AS merged_race
            FROM valid_patients JOIN patient_ids ON patient_id = Id LEFT JOIN latest_events USING (patient_id)
        )
        -- no SELECT * here: a raw column with the same name would be released instead of the protected one
        SELECT patient_key, name_key, address_key, ssn_key, drivers_key, passport_key,
               {big_groups_only("GENDER")} AS sex,
               {big_groups_only("merged_race")} AS race_group,
               {big_groups_only("people.ETHNICITY")} AS ethnicity,
               CASE WHEN age_on(birth, last_date) < {OLDEST_AGE} THEN birth + shift END AS birth_date,
               DEATHDATE + shift AS death_date
        FROM people
    """, order="patient_key")


def save_diagnoses(con: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Create the diagnoses table."""
    save_table(con, schema, "diagnoses", """
        SELECT patient_key, encounter_key, CODE AS snomed_code, DESCRIPTION AS name,
               START + shift AS start_date, STOP + shift AS stop_date,
               capped_age(birth, START) AS age_at_start, after_death
        FROM valid_conditions JOIN patient_ids ON patient_id = PATIENT LEFT JOIN visit_ids ON encounter_id = ENCOUNTER
    """, order="patient_key, start_date, snomed_code, encounter_key, stop_date")


def save_medications(con: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Create medications, drug_ingredients and first_drug_use. medication_id is given after sorting."""
    order = "patient_key, start_date, rxnorm_code, encounter_key, payer_key, stop_date, drug_name, reason_code"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE numbered_medications AS
        WITH renamed AS (
            SELECT row_no, patient_key, encounter_key, payer_key, CODE AS rxnorm_code, drug_name,
                   START + shift AS start_date, STOP + shift AS stop_date, capped_age(birth, START) AS age_at_start,
                   REASONCODE AS reason_code, REASONDESCRIPTION AS reason_name, after_death
            FROM norm_medications JOIN patient_ids ON patient_id = PATIENT
            LEFT JOIN visit_ids ON encounter_id = ENCOUNTER
            LEFT JOIN payer_ids ON payer_id = PAYER
        )
        SELECT row_number() OVER (ORDER BY {order}) AS medication_id, * FROM renamed
    """)
    save_table(con, schema, "medications", "FROM numbered_medications", order="medication_id")
    save_table(con, schema, "drug_ingredients", "FROM numbered_medications JOIN med_ingredients USING (row_no)",
               order="medication_id, ingredient")
    save_table(con, schema, "first_drug_use", """
        SELECT patient_key, ingredient, min(START) + shift AS first_date,
               capped_age(birth, min(START)) AS age_at_first
        FROM norm_medications JOIN med_ingredients USING (row_no) JOIN patient_ids ON patient_id = PATIENT
        GROUP BY patient_key, birth, shift, ingredient
    """, order="patient_key, first_date, ingredient")
    con.execute("DROP TABLE numbered_medications")


def save_labs(con: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Create the labs table."""
    save_table(con, schema, "labs", """
        SELECT patient_key, encounter_key, loinc AS loinc_code, test_name, norm_labs.test_date + shift AS test_date,
               capped_age(birth, norm_labs.test_date) AS age_at_test, value_num, value_text, unit, test_listed, after_death
        FROM norm_labs JOIN patient_ids USING (patient_id) LEFT JOIN visit_ids USING (encounter_id)
    """, order="patient_key, test_date, loinc_code, encounter_key, value_num, value_text, unit")


def save_logs(con: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Create rejects, the rows that were left out, and rule_counts, the number of rows for every rule."""
    save_table(con, schema, "rejects", "FROM row_log WHERE action IN ('rejected', 'removed')",
               order="file, row_no, rule")
    save_table(con, schema, "rule_counts", """
        SELECT file, rule, action, count(*) AS rows FROM row_log GROUP BY file, rule, action
        UNION ALL SELECT file, rule, action, rows FROM bulk_counts
    """, order="file, rule, action")


def build_release(con: duckdb.DuckDBPyConnection, key: bytes, schema: str = "release", shift: bool = True) -> None:
    """Create all release tables in a schema. shift=False keeps the real dates, only to compare the two."""
    con.execute(CREATE_AGE_ON)
    con.execute(CREATE_CAPPED_AGE)
    con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    save_fake_ids(con, key, shift)
    save_patients(con, schema)
    save_diagnoses(con, schema)
    save_medications(con, schema)
    save_labs(con, schema)
    save_logs(con, schema)
    con.execute("DROP TABLE visit_ids; DROP TABLE payer_ids; DROP TABLE patient_ids")


def export_release(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Copy the release tables, and nothing else, into a new database file."""
    if path.exists():
        raise InputError(f"{path} already exists. The release needs a new file.")
    escaped = str(path).replace("'", "''")
    con.execute(f"ATTACH '{escaped}' AS exported")
    for table, columns in RELEASE_COLUMNS.items():
        con.execute(f"CREATE TABLE exported.main.{table} AS SELECT {', '.join(columns)} FROM release.{table}")
    con.execute("DETACH exported")
