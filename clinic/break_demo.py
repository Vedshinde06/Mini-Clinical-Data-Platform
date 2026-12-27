"""The bad input demo: puts bad rows in a made-up dataset, runs the pipeline and reads what happened to them.

Nothing here is typed in as a result. Every response comes from the release, its logs, the Gate or an error.
"""

import io
import sqlite3
import tempfile
import textwrap
from collections.abc import Callable
from contextlib import closing, redirect_stdout
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

import duckdb

from clinic.errors import InputError
from clinic.pipeline import ask, find_release, run
from clinic.privacy import fake_id, load_key
from clinic.query import RESEARCH_FILE, Question, load_question, matching_patients
from clinic.report import answer_text
from clinic.sample_data import RARE_CONDITION, condition, lab, medication, patient, patient_id, write_sample

# Patients 30 to 33 of the sample have high blood pressure and no other HbA1c result.
BAD_ROWS = {
    "patients": [patient(99, BIRTHDATE="2090-01-01")],
    "conditions": [condition(99)],
    "medications": [medication(99), medication(500)],                          # patient 500 is not in patients.csv
    "observations": [
        lab(30, VALUE="53", UNITS="mmol/mol"),
        lab(31, VALUE="48"),
        lab(32, DATE="2012-02-30T10:00:00Z"),
        lab(33), lab(33),
        lab(99, DATE="2013-01-01T10:00:00Z"),
    ],
}
COLUMN_WIDTHS = (2, 27, 28, 41, 4)                                             # 110 characters with the spaces


@dataclass(frozen=True)
class DemoRow:
    """One bad input, what should happen and what did happen."""

    number: int
    bad_input: str
    expected: str
    response: str
    passed: bool


def run_on(folder: Path) -> str:
    """Run the pipeline on folder/data with a key of its own. Return the error message, or an empty text."""
    try:
        run(folder / "data", folder / "out", folder / "key.txt", RESEARCH_FILE)
    except InputError as error:
        return str(error).replace(str(folder / "data"), "<folder>")            # the temporary path is long
    return ""


def read_release(folder: Path, sql: str, values: list) -> list[tuple]:
    """Return the rows that a query finds in the published database."""
    with duckdb.connect(str(find_release(folder / "out") / "research.duckdb"), read_only=True) as con:
        return con.execute(sql, values).fetchall()


def fake_patient(folder: Path, n: int) -> str:
    """Return the fake ID of sample patient n in this release."""
    return fake_id(load_key(folder / "key.txt"), "patient", patient_id(n))


def read_hba1c(folder: Path, n: int) -> list[tuple]:
    """Return the value and unit of every released HbA1c result of sample patient n."""
    return read_release(folder, "SELECT value_num, unit FROM labs WHERE patient_key = ? AND loinc_code = ?",
                        [fake_patient(folder, n), lab(n)["CODE"]])


def read_log(folder: Path, file: str, n: int) -> tuple[str, list[tuple]]:
    """Return what the reject log says about the last line of patient n, as a text and as rows."""
    lines = (folder / "data" / f"{file}.csv").read_text(encoding="utf-8").splitlines()
    line = max(number for number, text in enumerate(lines, start=1) if patient_id(n) in text)
    found = read_release(folder, "SELECT action, rule FROM rejects WHERE file = ? AND row_no = ?", [file, line])
    entry = ", ".join(f"{action} ({rule})" for action, rule in found) or "not in the reject log"
    return f"{file}.csv line {line}: {entry}", found


def known_other_unit(folder: Path) -> tuple[str, bool]:
    """Case 1: the result is in mmol/mol, which has a known conversion to %."""
    results = read_hba1c(folder, 30)
    logged = read_release(folder, "SELECT rule, rows FROM rule_counts WHERE rule = ?", ["unit_converted"])
    stored = ", ".join(f"{value} {unit}" for value, unit in results) or "nothing"
    entry = ", ".join(rule for rule, _ in logged) or "nothing"
    return f"Stored: {stored}. Logged: {entry}", results == [(7.0, "%")] and logged == [("unit_converted", 1)]


def wrong_unit(folder: Path) -> tuple[str, bool]:
    """Case 2: 48 is probably mmol/mol, but the label says %."""
    response, found = read_log(folder, "observations", 31)
    return response, found == [("rejected", "value_out_of_range")]


def impossible_date(folder: Path) -> tuple[str, bool]:
    """Case 3: a lab result of 30 February."""
    response, found = read_log(folder, "observations", 32)
    return response, found == [("rejected", "bad_date")]


def future_birth_date(folder: Path) -> tuple[str, bool]:
    """Case 4: patient 99 has everything the research question asks for, except a possible birth date."""
    question = load_question(RESEARCH_FILE)
    any_age = question.model_copy(update={"age_at_first_drug": None})
    release, key = find_release(folder / "out"), fake_patient(folder, 99)
    [(birth_date,)] = read_release(folder, "SELECT birth_date FROM patients WHERE patient_key = ?", [key])
    with duckdb.connect(str(release / "research.duckdb"), read_only=True) as con:
        counted = key in matching_patients(con, question)
        counted_at_any_age = key in matching_patients(con, any_age)
    response = (f"Birth date: {birth_date or 'blank'}. Patient {'counted' if counted else 'not counted'} "
                f"in the answer of {ask(release, question).count} patients")
    return response, birth_date is None and counted_at_any_age and not counted


def unknown_patient(folder: Path) -> tuple[str, bool]:
    """Case 5: a prescription for a patient who is not in patients.csv."""
    response, found = read_log(folder, "medications", 500)
    return response, found == [("rejected", "unknown_patient")]


def repeated_row(folder: Path) -> tuple[str, bool]:
    """Case 6: two identical lab results."""
    response, found = read_log(folder, "observations", 33)
    kept = len(read_hba1c(folder, 33))
    return f"{kept} kept. {response}", kept == 1 and found == [("removed", "exact_repeat")]


def question_about_one_patient(folder: Path) -> tuple[str, bool]:
    """Case 7: only one patient has this diagnosis."""
    answer = ask(find_release(folder / "out"), Question(diagnosis=RARE_CONDITION["CODE"]))
    return answer.message or f"Answered: {answer.count}", answer.status == "refused" and answer.count is None


def two_close_questions(folder: Path) -> tuple[str, bool]:
    """Case 8: the second question adds only the results of exactly 5.7. Subtracting would show how many there are."""
    release, question = find_release(folder / "out"), load_question(RESEARCH_FILE)
    with_the_limit = question.lab.model_copy(update={"op": ">="})
    first = ask(release, question)
    second = ask(release, question.model_copy(update={"lab": with_the_limit}))
    with closing(sqlite3.connect(release / "queries.sqlite")) as log:
        [(reason,)] = log.execute("SELECT rule FROM queries ORDER BY id DESC LIMIT 1").fetchall()
    response = f"First: {answer_text(first)}. Second: {answer_text(second)} Private log: {reason}"
    return response, (first.status, second.status, reason) == ("ok", "refused", "too_close")


def run_damaged(folder: Path, file: str, damage: Callable[[Path], object]) -> tuple[str, bool]:
    """Damage one file of a new sample and run on it. Return the message, and whether anything was published."""
    write_sample(folder / "data")
    damage(folder / "data" / f"{file}.csv")
    message = run_on(folder) or "No message"
    return message, (folder / "out" / "release").exists()


def replace_first(path: Path, old: str, new: str) -> None:
    """Replace the first place where a text stands in a file."""
    path.write_text(path.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")


def missing_file_or_column(folder: Path) -> tuple[str, bool]:
    """Case 9: one run without a file, and one with a renamed column."""
    no_file, published_1 = run_damaged(folder / "no file", "medications", Path.unlink)
    no_column, published_2 = run_damaged(folder / "no column", "observations",
                                         lambda path: replace_first(path, "UNITS", "UNIT"))
    published = published_1 or published_2
    response = f"{no_file}. {no_column}. {'Published' if published else 'Nothing published'}"
    return response, not published and "medications.csv" in no_file and "UNITS" in no_column


def unclosed_quotation_mark(folder: Path) -> tuple[str, bool]:
    """Case 10: without our own count of the lines, the rows after the mark would vanish unseen."""
    message, published = run_damaged(folder / "quotation mark", "conditions",
                                     lambda path: replace_first(path, "Diabetes", '"Diabetes'))
    response = f"{message} {'Published' if published else 'Nothing published'}"
    return response, not published and "quotation mark" in message


REJECTED, STOPPED = "Rejected", "Clear message, nothing published"
CASES = [
    (1, "HbA1c of 53 mmol/mol", "Converted to 7.0% and logged", known_other_unit),
    (2, "HbA1c of 48 labelled %", "Rejected. We do not guess the unit.", wrong_unit),
    (3, "Lab dated 30 February", REJECTED, impossible_date),
    (4, "Birth date in 2090", "Blanked. Patient left out of age questions.", future_birth_date),
    (5, "Medication for an unknown patient", REJECTED, unknown_patient),
    (6, "The same row twice", "One kept, one logged as removed", repeated_row),
    (7, "Query aimed at one patient", "Refused", question_about_one_patient),
    (8, "Two queries that differ by a few patients", "First answered, second refused", two_close_questions),
    (9, "A required file or column is missing", STOPPED, missing_file_or_column),
    (10, "A quotation mark that is never closed", STOPPED, unclosed_quotation_mark),
]


def judge(case: Callable[[Path], tuple[str, bool]], folder: Path) -> tuple[str, bool]:
    """Return what happened and whether it is right. A case that stops with an error is not."""
    try:
        return case(folder)
    except InputError as error:
        return str(error), False
    except Exception as error:
        return f"Stopped by an error of type {type(error).__name__}", False


def run_demo() -> list[DemoRow]:
    """Do every case in a temporary folder, without the steps that run prints. Cases 1 to 8 share one run."""
    # A virus scanner may still hold a file at the end. That must not stop the demo, and the data is made up.
    temporary = tempfile.TemporaryDirectory(prefix="clinic-demo-", ignore_cleanup_errors=True)
    with temporary as name, redirect_stdout(io.StringIO()):
        folder = Path(name)
        write_sample(folder / "data", BAD_ROWS)
        run_on(folder)                                                         # if this fails, cases 1 to 8 fail
        return [DemoRow(number, bad_input, expected, *judge(case, folder))
                for number, bad_input, expected, case in CASES]


def table(rows: list[DemoRow]) -> str:
    """Return the rows as a table for the screen. A long text continues on the next line."""
    lines = [("#", "Bad input", "Expected", "What happened", ""), tuple("-" * width for width in COLUMN_WIDTHS)]
    for row in rows:
        cells = (str(row.number), row.bad_input, row.expected, row.response, "pass" if row.passed else "FAIL")
        lines += zip_longest(*map(textwrap.wrap, cells, COLUMN_WIDTHS), fillvalue="")
    return "\n".join("  ".join(map(str.ljust, line, COLUMN_WIDTHS)).rstrip() for line in lines)
