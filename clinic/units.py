"""Gives every numeric lab test one unit, using the two lists in config/. It never guesses."""

from pathlib import Path

import duckdb

from clinic import rowlog

LONGEST_TEXT = 200        # longer text is a heart trace: numbers or an image that the leak scan cannot read

# Every rule except the label repairs: the field it is about and what happens to the row.
OUTCOMES = {
    "blank_required": ("VALUE", "rejected"),
    "value_not_numeric": ("VALUE", "rejected"),
    "value_out_of_range": ("VALUE", "rejected"),
    "unit_unknown": ("UNITS", "rejected"),
    "unit_converted": ("VALUE, UNITS", "repaired"),
    "unit_value_rescaled": ("VALUE", "repaired"),
    "unit_label_fixed": ("UNITS", "repaired"),
    "value_withheld": ("VALUE", "repaired"),
    "test_not_listed": ("CODE", "flagged"),
}
REJECTIONS = tuple(rule for rule, (_, action) in OUTCOMES.items() if action == "rejected")


def read_config(con: duckdb.DuckDBPyConnection, config_dir: Path) -> None:
    """Load units.csv and unit_conversions.csv as the tables listed_tests and conversions."""
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE listed_tests AS
        SELECT * FROM read_csv(?, header=true, auto_detect=false, delim=',', quote='"', columns={
            loinc: 'VARCHAR', name: 'VARCHAR', correct_unit: 'VARCHAR', lowest: 'DOUBLE', highest: 'DOUBLE',
            repair: 'VARCHAR'})
        """,
        [str(config_dir / "units.csv")],
    )
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE conversions AS
        SELECT * FROM read_csv(?, header=true, auto_detect=false, delim=',', quote='"', columns={
            loinc: 'VARCHAR', from_unit: 'VARCHAR', to_unit: 'VARCHAR', factor: 'DOUBLE', shift: 'DOUBLE',
            decimals: 'INTEGER', kind: 'VARCHAR'})
        """,
        [str(config_dir / "unit_conversions.csv")],
    )


def fix_labels(con: duckdb.DuckDBPyConnection) -> None:
    """Create labelled_labs: each row with its listed test, its number, and its unit label after known label fixes."""
    con.execute("""
        CREATE OR REPLACE TEMP TABLE labelled_labs AS
        WITH labs AS (
            SELECT valid_observations.*, test.* EXCLUDE (loinc),
                   test.loinc IS NOT NULL AS test_listed,
                   test_listed OR coalesce(TYPE = 'numeric', false) AS is_numeric,
                   CASE WHEN is_numeric THEN TRY_CAST(VALUE AS DOUBLE) END AS parsed
            FROM valid_observations LEFT JOIN listed_tests AS test ON test.loinc = CODE
        )
        SELECT labs.* EXCLUDE (parsed),
               CASE WHEN isfinite(parsed) THEN parsed END AS number,       -- NaN and infinity are not numbers
               coalesce(fix.to_unit, UNITS) AS label,
               CASE fix.kind WHEN 'spelling' THEN 'unit_spelling' WHEN 'label' THEN 'unit_label_fixed' END AS label_rule
        FROM labs LEFT JOIN conversions AS fix
          ON is_numeric AND fix.kind IN ('spelling', 'label') AND fix.from_unit = UNITS AND fix.loinc IN ('*', CODE)
    """)


def judge_labs(con: duckdb.DuckDBPyConnection) -> None:
    """Create judged_labs: each row with its converted value, if it has one, and the rule that decides its outcome."""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE judged_labs AS
        WITH labs AS (
            SELECT labelled_labs.*,
                   round(number * factor + shift, decimals) AS converted,
                   number BETWEEN lowest AND highest AS number_fits,
                   converted BETWEEN lowest AND highest AS converted_fits,
                   label = correct_unit AS label_is_correct,
                   label = convert.from_unit AS label_can_convert
            FROM labelled_labs LEFT JOIN conversions AS convert
              ON convert.kind = 'convert' AND convert.loinc = CODE
             AND (convert.from_unit = label OR (repair = 'rescale' AND label = correct_unit))
        )
        SELECT *, CASE
            WHEN NOT is_numeric AND length(VALUE) > {LONGEST_TEXT}          THEN 'value_withheld'
            WHEN NOT is_numeric                                            THEN NULL
            WHEN VALUE IS NULL                                             THEN 'blank_required'
            WHEN number IS NULL                                            THEN 'value_not_numeric'
            WHEN NOT test_listed                                           THEN 'test_not_listed'
            WHEN label_is_correct AND number_fits                          THEN NULL
            WHEN label_is_correct AND converted_fits                       THEN 'unit_value_rescaled'
            WHEN label_can_convert AND converted_fits                      THEN 'unit_converted'
            WHEN label_can_convert AND repair = 'relabel' AND number_fits  THEN 'unit_label_fixed'
            WHEN label_is_correct OR label_can_convert                     THEN 'value_out_of_range'
            ELSE 'unit_unknown'
        END AS outcome
        FROM labs
    """)


def save_labs(con: duckdb.DuckDBPyConnection) -> None:
    """Create norm_labs from the rows that were not rejected."""
    con.execute(f"""
        CREATE OR REPLACE TABLE norm_labs AS
        SELECT row_no, PATIENT AS patient_id, ENCOUNTER AS encounter_id, CODE AS loinc,
               coalesce(name, DESCRIPTION) AS test_name, DATE AS test_date,
               CASE WHEN outcome IN ('unit_converted', 'unit_value_rescaled') THEN converted ELSE number END AS value_num,
               CASE WHEN outcome = 'value_withheld' THEN '[withheld]' WHEN NOT is_numeric THEN VALUE END AS value_text,
               coalesce(correct_unit, label) AS unit, test_listed, after_death
        FROM judged_labs WHERE outcome IS NULL OR outcome NOT IN {REJECTIONS}
    """)


def log_outcomes(con: duckdb.DuckDBPyConnection) -> None:
    """Log each rule. A rejected row is logged once, without the label repair made on the way."""
    for rule, (field, action) in OUTCOMES.items():
        rowlog.record(con, "observations", rule, field, action,
                      f"SELECT row_no FROM judged_labs WHERE outcome = '{rule}'")
    for rule in ("unit_spelling", "unit_label_fixed"):
        rowlog.record(con, "observations", rule, "UNITS", "repaired",
                      f"SELECT row_no FROM norm_labs JOIN labelled_labs USING (row_no) WHERE label_rule = '{rule}'")


def normalize_labs(con: duckdb.DuckDBPyConnection, config_dir: Path) -> None:
    """Create norm_labs, where every listed test has one name and one unit."""
    read_config(con, config_dir)
    fix_labels(con)
    judge_labs(con)
    save_labs(con)
    log_outcomes(con)
    con.execute("DROP TABLE labelled_labs; DROP TABLE judged_labs; DROP TABLE listed_tests; DROP TABLE conversions")
