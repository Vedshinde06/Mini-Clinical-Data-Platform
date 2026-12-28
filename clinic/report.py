"""Writes the report of a release. It shows no patient totals on the way to the answer, which could be subtracted."""

import duckdb

from clinic.check import RELEASED_AS, CheckResult
from clinic.guard import Answer

EXPLANATIONS = {
    "wrong_column_count": "The row has too few or too many columns. Left out.",
    "unreadable_row": "The row has unreadable characters or a stray quotation mark. Left out.",
    "exact_repeat": "Every column is the same as in an earlier row. One copy kept.",
    "blank_required": "A required value is blank. Left out.",
    "conflicting_patient": "The patient ID was used before with other details. The first row is kept.",
    "bad_birth_date": "Not a real date, before 1900 or in the future. Birth date blanked, patient kept.",
    "bad_death_date": "Not a real date or in the future. Death date blanked, patient kept.",
    "death_before_birth": "The death is before the birth. Both dates blanked, patient kept.",
    "bad_date": "Not a real date in one of the two allowed formats. Left out.",
    "future_date": "The date is in the future. Left out.",
    "unknown_patient": "The patient is not in patients.csv. Left out.",
    "before_birth": "The event is before the patient's birth. Left out.",
    "bad_stop_date": "Not a real date. Stop date blanked, row kept.",
    "stop_before_start": "It stops before it starts. Stop date blanked, row kept.",
    "after_death": "The event is after the death. Kept and flagged.",
    "timestamp_to_date": "The time of day was removed.",
    "value_not_numeric": "The result should be a number and is not. Left out.",
    "value_out_of_range": "The number is not possible in this unit. Left out.",
    "unit_unknown": "The unit does not belong to this test. Left out.",
    "unit_spelling": "Another spelling of the right unit. Spelling fixed.",
    "unit_label_fixed": "The number fits the right unit but had the wrong label. Label fixed.",
    "unit_converted": "The result was in another known unit. Converted.",
    "unit_value_rescaled": "The label was right but the number was in another unit. Number converted.",
    "value_withheld": "A long text, such as a heart trace. The text is withheld, the row kept.",
    "test_not_listed": "This test has no checked unit. Kept, but no question can use it.",
    "drug_name_cleaned": "The name was reduced to its ingredients.",
    "drug_not_recognised": "The name, or a part of it, was not recognised. Kept and flagged.",
}


def answer_text(answer: Answer) -> str:
    """Return the answer or the refusal as one sentence."""
    return answer.message or f"{answer.count:,} patients"


def table(header: list[str], rows: list[tuple]) -> str:
    """Return a Markdown table."""
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join("| " + " | ".join(f"{cell:,}" if isinstance(cell, int) else cell for cell in line) + " |"
                     for line in lines)


def rows_section(con: duckdb.DuckDBPyConnection) -> str:
    """Return the table with the rows of each file: read, kept, rejected and removed."""
    rows = []
    for file, release_table in RELEASED_AS.items():
        rows += con.execute(f"""
            SELECT file, rows_in, (SELECT count(*) FROM release.{release_table}),
                   (SELECT count(*) FROM release.rejects WHERE file = '{file}' AND action = 'rejected'),
                   (SELECT count(*) FROM release.rejects WHERE file = '{file}' AND action = 'removed')
            FROM file_counts WHERE file = '{file}'
        """).fetchall()
    return "## Rows\n\n" + table(["File", "Rows in", "Kept", "Rejected", "Removed"], rows)


def rules_section(con: duckdb.DuckDBPyConnection) -> str:
    """Return the table with the rows of each rule and what the rule does."""
    counts = con.execute("SELECT rule, file, rows FROM release.rule_counts ORDER BY file, rule").fetchall()
    rows = [(rule, file, rows, EXPLANATIONS[rule]) for rule, file, rows in counts]
    return "## Rules\n\n" + table(["Rule", "File", "Rows", "What it means"], rows)


def drugs_section(con: duckdb.DuckDBPyConnection) -> str:
    """Return the list of drug names that were not recognised."""
    names = con.execute("""
        SELECT DISTINCT coalesce(drug_name, '(no name)')
        FROM norm_medications JOIN row_log USING (row_no)
        WHERE file = 'medications' AND rule = 'drug_not_recognised' ORDER BY 1
    """).fetchall()
    listed = "\n".join(f"- {name}" for (name,) in names) or "Every drug name was recognised."
    return f"## Drug names not recognised\n\n{listed}"


def render(con: duckdb.DuckDBPyConnection, answer: Answer) -> str:
    """Return the report without its checks, because the leak scan reads this text first."""
    title = f"# Release report\n\nAnswer to the research question: **{answer_text(answer)}**"
    return "\n\n".join([title, rows_section(con), rules_section(con), drugs_section(con)]) + "\n"


def checks_section(checks: list[CheckResult]) -> str:
    """Return the table of checks: only fixed names and pass or fail."""
    rows = [(check.name, "pass" if check.passed else "FAIL") for check in checks]
    return "\n## Checks\n\n" + table(["Check", "Result"], rows) + "\n"
