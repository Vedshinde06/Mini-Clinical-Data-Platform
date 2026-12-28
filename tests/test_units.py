"""Tests for the unit rules. All data is made up."""

import csv
from datetime import date
from pathlib import Path

import duckdb
import pytest

from clinic.ingest import load
from clinic.sample_data import lab, write_sample
from clinic.units import normalize_labs
from clinic.validate import validate

CONFIG = Path(__file__).parent.parent / "config"

CASES = [
    ("4548-4",  "7.0",  "%",        (7.0,  "%", None)),
    ("4548-4",  "53",   "mmol/mol", (7.0,  "%", "unit_converted")),
    ("4548-4",  "48",   "%",        (None, None, "value_out_of_range")),
    ("4548-4",  "7.0",  "",         (None, None, "unit_unknown")),
    ("4548-4",  "7.0",  "stones",   (None, None, "unit_unknown")),
    ("4548-4",  "NaN",  "%",        (None, None, "value_not_numeric")),
    ("4548-4",  "inf",  "%",        (None, None, "value_not_numeric")),
    ("4548-4",  ">14",  "%",        (None, None, "value_not_numeric")),
    ("4548-4",  "",     "%",        (None, None, "blank_required")),
    ("10834-0", "2.7",  "g/L",      (2.7,  "g/dL", "unit_label_fixed")),
    ("10834-0", "27",   "g/L",      (2.7,  "g/dL", "unit_converted")),
    ("2885-2",  "68.6", "g/dL",     (6.86, "g/dL", "unit_value_rescaled")),
    ("2885-2",  "7.1",  "g/dL",     (7.1,  "g/dL", None)),
    ("1742-6",  "120",  "[iU]/L",   (120.0, "U/L", "unit_spelling")),
    ("33914-3", "71",   "mL/min",   (71.0, "mL/min/{1.73_m2}", "unit_label_fixed")),
    ("0000-0",  "5",    "mg",       (5.0,  "mg", "test_not_listed")),
    # Added to the plan's cases
    ("1742-6",  "9999", "[iU]/L",   (None, None, "value_out_of_range")),       # the spelling repair is not logged
    ("0000-0",  "high", "mg",       (None, None, "value_not_numeric")),
    ("38265-5", "-3.8", "{T-score}", (-3.8, "{T-score}", None)),
    ("89579-7", "52",   "pg/mL",    (52.0, "pg/mL", None)),
    ("74006-8", "-2.5", "kg",       (-2.5, "kg", None)),                       # weight gained during dialysis
    ("1742-6",  "1500", "U/L",      (1500.0, "U/L", None)),                    # very high, but possible in a sick patient
    ("2339-0",  "750",  "mg/dL",    (750.0, "mg/dL", None)),
    ("2276-4",  "1500", "ug/L",     (1500.0, "ug/L", None)),
    ("33762-6", "12000", "pg/mL",   (12000.0, "pg/mL", None)),
    ("10834-0", "81",   "g/L",      (None, None, "value_out_of_range")),       # still strict
    ("2885-2",  "151",  "g/dL",     (None, None, "value_out_of_range")),
]


def normalize(con, folder):
    """Run every step up to the unit rules."""
    load(con, folder)
    validate(con, date(2026, 12, 27))
    normalize_labs(con, CONFIG)


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """Load all cases once, one lab each, and return {case number: (value_num, unit, rules logged)}."""
    labs = [lab(1, ENCOUNTER=f"case-{i}", CODE=code, VALUE=value, UNITS=unit)
            for i, (code, value, unit, _) in enumerate(CASES)]
    folder = tmp_path_factory.mktemp("units")
    write_sample(folder, {"observations": labs})
    with duckdb.connect() as con:
        normalize(con, folder)
        rows = con.execute("""
            SELECT raw.ENCOUNTER, any_value(value_num), any_value(unit), string_agg(rule, ' + ')
            FROM raw_observations AS raw LEFT JOIN norm_labs USING (row_no) LEFT JOIN row_log USING (row_no)
            GROUP BY raw.ENCOUNTER
        """).fetchall()
    return {encounter: result for encounter, *result in rows}


@pytest.mark.parametrize("number", range(len(CASES)), ids=[f"{c[0]} {c[1]} {c[2]}" for c in CASES])
def test_unit_rule(results, number):
    assert tuple(results[f"case-{number}"]) == CASES[number][3]


def test_long_text_is_withheld(con, make_sample):
    ecg = lab(1, CODE="29303009", TYPE="text", UNITS="", VALUE="0.038 " * 100)
    short = lab(2, CODE="72166-2", TYPE="text", UNITS="", VALUE="Never smoker")
    normalize(con, make_sample({"observations": [ecg, short]}))
    texts = con.execute("SELECT value_text, value_num FROM norm_labs WHERE value_text IS NOT NULL ORDER BY row_no")
    assert texts.fetchall() == [("[withheld]", None), ("Never smoker", None)]
    assert con.execute("SELECT rule, action FROM row_log").fetchall() == [("value_withheld", "repaired")]


def test_listed_tests_have_one_name(con, make_sample):
    old_name = lab(1, DESCRIPTION="A1c, old name")
    other = lab(1, CODE="0000-0", DESCRIPTION="Some new test")
    normalize(con, make_sample({"observations": [old_name, other]}))
    names = con.execute("SELECT DISTINCT test_name, test_listed FROM norm_labs WHERE loinc IN ('4548-4', '0000-0')")
    assert sorted(names.fetchall()) == [("Hemoglobin A1c/Hemoglobin.total in Blood", True), ("Some new test", False)]


def test_listed_units_are_already_correct():
    with (CONFIG / "units.csv").open(encoding="utf-8", newline="") as handle:
        units = list(csv.DictReader(handle))
    with (CONFIG / "unit_conversions.csv").open(encoding="utf-8", newline="") as handle:
        to_replace = {row["from_unit"] for row in csv.DictReader(handle)}
    assert len(units) == len({row["loinc"] for row in units})
    assert not to_replace & {row["unit"] for row in units}
    assert all(float(row["min"]) < float(row["max"]) for row in units)
