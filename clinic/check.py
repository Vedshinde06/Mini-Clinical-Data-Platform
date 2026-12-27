"""Checks a release before it is published. A failed check names the table and column, never the value."""

from dataclasses import dataclass

import duckdb

from clinic.privacy import PREFIXES, RELEASE_COLUMNS
from clinic.query import Question, matching_patients

SHORTEST_IDENTITY = 6     # a shorter ID such as "2" would match ordinary text such as "type 2 diabetes"
FAKE_ID = f"({'|'.join(PREFIXES.values())})-[0-9a-f]{{16}}"

RELEASED_AS = {"patients": "patients", "conditions": "diagnoses", "medications": "medications", "observations": "labs"}

# For each kind of ID: where it is released, all original IDs and all fake IDs.
ID_KINDS = {
    "patients.patient_key": ("SELECT Id FROM valid_patients", "SELECT patient_key FROM release.patients"),
    "encounter_key in diagnoses, medications or labs": (
        """SELECT ENCOUNTER FROM valid_conditions UNION ALL SELECT ENCOUNTER FROM norm_medications
           UNION ALL SELECT encounter_id FROM norm_labs""",
        """SELECT encounter_key FROM release.diagnoses UNION ALL SELECT encounter_key FROM release.medications
           UNION ALL SELECT encounter_key FROM release.labs"""),
    "medications.payer_key": ("SELECT PAYER FROM norm_medications", "SELECT payer_key FROM release.medications"),
}

# Every raw value that could identify someone, including those of rejected rows. UNION keeps each value once.
IDENTITY_VALUES = """
    SELECT unnest([Id, SSN, DRIVERS, PASSPORT, ADDRESS, "FIRST" || ' ' || "LAST"]) AS value, false AS single_name
    FROM raw_patients
    UNION SELECT unnest(["FIRST", "LAST", MAIDEN]), true FROM raw_patients
    UNION SELECT unnest([PATIENT, ENCOUNTER]), false FROM raw_conditions
    UNION SELECT unnest([PATIENT, ENCOUNTER, PAYER]), false FROM raw_medications
    UNION SELECT unnest([PATIENT, ENCOUNTER]), false FROM raw_observations
"""
# Keeps only the words of a text, in small letters with one space between them.
CREATE_WORDS = r"""
    CREATE OR REPLACE TEMP MACRO words(text) AS lower(trim(regexp_replace(text, '[^\p{L}\p{N}_-]+', ' ', 'g')))
"""


@dataclass(frozen=True)
class CheckResult:
    """The result of one check. `detail` holds only names of tables, columns and files, so it is safe to print."""

    name: str
    passed: bool
    detail: str


def row_accounting(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Return the tables where rows in the file differ from rows released plus rows left out."""
    wrong = []
    for file, table in RELEASED_AS.items():
        [(rows_in, released, left_out)] = con.execute(f"""
            SELECT (SELECT sum(rows_in) FROM file_counts WHERE file = '{file}'),
                   (SELECT count(*) FROM release.{table}),
                   (SELECT count(*) FROM release.rejects WHERE file = '{file}')
        """).fetchall()
        if rows_in != released + left_out:
            wrong.append(table)
    return wrong


def known_patients(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Return the columns that hold a patient_key which is not in the patients table."""
    tables = [table for table, columns in RELEASE_COLUMNS.items() if "patient_key" in columns and table != "patients"]
    return [f"{table}.patient_key" for table in tables if con.execute(f"""
        SELECT 1 FROM release.{table} AS events LEFT JOIN release.patients USING (patient_key)
        WHERE patients.patient_key IS NULL LIMIT 1
    """).fetchall()]


def one_unit_per_test(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Return the unit column if a listed test has two units, or a result without one."""
    mixed = con.execute("""
        SELECT loinc_code FROM release.labs WHERE test_listed
        GROUP BY loinc_code HAVING count(DISTINCT unit) <> 1 OR count(unit) < count(*)
    """).fetchall()
    return ["labs.unit"] if mixed else []


def unique_fake_ids(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Return the fake ID columns with fewer or more different IDs than the original data."""
    wrong = []
    for place, (originals, fakes) in ID_KINDS.items():
        [(expected,)] = con.execute(f"SELECT count(DISTINCT id) FROM ({originals}) AS originals(id)").fetchall()
        [(found,)] = con.execute(f"SELECT count(DISTINCT id) FROM ({fakes}) AS fakes(id)").fetchall()
        if found != expected:
            wrong.append(place)
    return wrong


def drug_match(con: duckdb.DuckDBPyConnection, question: Question) -> list[str]:
    """Return the drug name column if a prescription names the question's drug but none of its ingredients does."""
    if question.drug is None:
        return []
    # "ethinyl estradiol" also contains "estradiol", but it is a different ingredient and was not missed
    missed = con.execute("""
        SELECT row_no FROM norm_medications WHERE contains(lower(DESCRIPTION), $drug)
        EXCEPT SELECT row_no FROM med_ingredients WHERE contains(ingredient, $drug)
    """, {"drug": question.drug}).fetchall()
    return ["medications.DESCRIPTION"] if missed else []


def date_shift_same_answer(con: duckdb.DuckDBPyConnection, question: Question) -> list[str]:
    """Return a problem if the shifted and the real dates give different patients."""
    same = matching_patients(con, question, "release") == matching_patients(con, question, "unshifted")
    return [] if same else ["shifted dates give other patients"]


def bad_key_columns(con: duckdb.DuckDBPyConnection) -> list[str]:
    """Return the *_key columns with a value that does not look like a fake ID."""
    columns = [(table, column) for table, names in RELEASE_COLUMNS.items() for column in names if column.endswith("_key")]
    return [f"{table}.{column}" for table, column in columns if con.execute(
        f"SELECT 1 FROM release.{table} WHERE NOT regexp_full_match({column}, '{FAKE_ID}') LIMIT 1").fetchall()]


def save_identities(con: duckdb.DuckDBPyConnection) -> None:
    """Create identities: each phrase to look for. One that may be ordinary words, such as "unknown", is not certain."""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE identities AS
        WITH phrases AS (
            SELECT DISTINCT words(value) AS phrase, regexp_matches(phrase, '[0-9]') AS has_digit,
                   has_digit OR (contains(phrase, ' ') AND NOT single_name) AS certain,
                   single_name AND has_digit AS name_with_digit
            FROM ({IDENTITY_VALUES})
        )
        SELECT phrase, split_part(phrase, ' ', 1) AS first_word, certain FROM phrases
        WHERE length(phrase) >= {SHORTEST_IDENTITY} OR name_with_digit
    """)


def save_texts(con: duckdb.DuckDBPyConnection, output_texts: dict[str, str]) -> None:
    """Create texts: every different text in the release and in the output files, with the place where it stands."""
    con.execute("CREATE OR REPLACE TEMP TABLE texts (place VARCHAR, phrase VARCHAR)")
    columns = con.execute("""
        SELECT table_name, column_name FROM duckdb_columns()
        WHERE schema_name = 'release' AND data_type = 'VARCHAR' AND NOT ends_with(column_name, '_key')
    """).fetchall()
    for table, column in columns:
        con.execute(f"INSERT INTO texts SELECT DISTINCT '{table}.{column}', words({column}) FROM release.{table}")
    for name, text in output_texts.items():
        con.execute("INSERT INTO texts VALUES (?, words(?))", [name, text])


def find_identities(con: duckdb.DuckDBPyConnection, certain: bool) -> list[str]:
    """Return the places where a text holds an identity as whole words. The first word finds the candidates fast."""
    return [place for (place,) in con.execute("""
        WITH text_words AS (SELECT DISTINCT place, phrase, unnest(string_split(phrase, ' ')) AS word FROM texts)
        SELECT DISTINCT place
        FROM text_words JOIN identities ON word = first_word
        WHERE certain = ? AND contains(' ' || text_words.phrase || ' ', ' ' || identities.phrase || ' ')
        ORDER BY place
    """, [certain]).fetchall()]


def leak_scan(con: duckdb.DuckDBPyConnection, output_texts: dict[str, str]) -> CheckResult:
    """Fail if a real identity is found anywhere. A value that may be an ordinary word is only a warning."""
    con.execute(CREATE_WORDS)
    save_identities(con)
    save_texts(con, output_texts)
    leaks = bad_key_columns(con) + find_identities(con, certain=True)
    possible = find_identities(con, certain=False)
    con.execute("DROP TABLE identities; DROP TABLE texts")
    detail = f"may hold a name or an ID: {', '.join(possible)}" if possible and not leaks else ", ".join(leaks)
    return CheckResult("leak_scan", not leaks, detail)


def run_checks(
    con: duckdb.DuckDBPyConnection, question: Question, output_texts: dict[str, str]
) -> list[CheckResult]:
    """Run every check on the work database and on the texts that will be published with it."""
    problems = {
        "row_accounting": row_accounting(con),
        "known_patients": known_patients(con),
        "one_unit_per_test": one_unit_per_test(con),
        "unique_fake_ids": unique_fake_ids(con),
        "drug_match": drug_match(con, question),
        "date_shift_same_answer": date_shift_same_answer(con, question),
    }
    results = [CheckResult(name, not found, ", ".join(found)) for name, found in problems.items()]
    return results + [leak_scan(con, output_texts)]
