"""Tests for fake IDs, date shifting and the release tables. All data is made up."""

import re

import duckdb
import pytest

from clinic.errors import InputError
from clinic.privacy import RELEASE_COLUMNS, export_release, fake_id, load_key, shift_days
from clinic.sample_data import condition, lab, medication, patient, patient_id
from conftest import TEST_KEY as K1

K2 = b"another made-up key, also a test"

ASIAN, BLACK = {"RACE": "asian"}, {"RACE": "black"}           # with the sample: 10 patients in groups under 10
UNUSUAL_PATIENTS = [
    patient(90, BIRTHDATE="1930-06-01", DEATHDATE="2020-05-30", **ASIAN),     # has a lab after turning 90
    patient(91, BIRTHDATE="1930-06-05", **ASIAN),                             # turns 90 on the newest date in the data
    patient(92, BIRTHDATE="1930-06-06", **ASIAN),                             # turns 90 a day later
    patient(93, BIRTHDATE="1930-06-05", DEATHDATE="2020-06-04", **BLACK),     # died a day before turning 90
    patient(94, SSN="000-11-0000", **BLACK),
    patient(95, SSN="000-11-0000", **BLACK),
    patient(96, PASSPORT=""),
    patient(97, BIRTHDATE="2090-01-01"),
    patient(98, GENDER="X"),
]
UNUSUAL = {
    "patients": [row | {"ETHNICITY": "hispanic"} for row in UNUSUAL_PATIENTS]                  # a group of 9
                + [patient(99, BIRTHDATE="1930-06-05", DEATHDATE="2020-06-04")],               # died a day before 90
    "conditions": [condition(99, START="2020-05-01", STOP="2020-06-30")],                      # but stops after it
    "medications": [medication(97)],
    "observations": [
        lab(90, DATE="2020-06-05T10:00:00Z"),                 # the newest date in the data
        lab(97),
        lab(1, DATE="2015-02-30T10:00:00Z"),                  # rejected
        lab(2), lab(2),                                       # one is removed
        lab(3, VALUE="53", UNITS="mmol/mol"),                 # repaired
        lab(4, CODE="0000-0"),                                # flagged
    ],
}


@pytest.fixture(scope="module")
def unusual(make_released):
    """The sample plus the unusual patients and rows above."""
    return make_released(UNUSUAL)


@pytest.fixture(scope="module")
def exported(released, tmp_path_factory):
    """The path of a file made by export_release, in a folder with an apostrophe in its name."""
    path = tmp_path_factory.mktemp("export") / "it's here" / "research.duckdb"
    path.parent.mkdir()
    export_release(released, path)
    return path


def values(con, table, column, n):
    """Return the distinct values of one column for patient n."""
    rows = con.execute(f"SELECT DISTINCT {column} FROM release.{table} WHERE patient_key = ?",
                       [fake_id(K1, "patient", patient_id(n))]).fetchall()
    return [value for (value,) in rows]


# Fake IDs and the key

def test_fake_ids_are_stable_and_need_the_key():
    assert fake_id(K1, "patient", "a") == fake_id(K1, "patient", "a")
    assert fake_id(K1, "patient", "a") != fake_id(K2, "patient", "a")
    assert re.fullmatch(r"PT-[0-9a-f]{16}", fake_id(K1, "patient", "a"))


def test_same_visit_has_one_fake_id_in_every_file(released):
    expected = [fake_id(K1, "visit", "sample-visit-0001")]
    for table in ("diagnoses", "medications", "labs"):
        assert values(released, table, "encounter_key", 1) == expected


def test_shared_ssn_does_not_link_two_patients(unusual):
    first, second = values(unusual, "patients", "ssn_key", 94), values(unusual, "patients", "ssn_key", 95)
    assert first != second and None not in first + second


def test_blank_passport_stays_blank(unusual):
    assert values(unusual, "patients", "passport_key", 96) == [None]
    assert values(unusual, "patients", "drivers_key", 96) != [None]


def test_key_file_is_created_once(tmp_path):
    path = tmp_path / "s" / "k"
    assert load_key(path) == load_key(path)
    assert re.fullmatch(r"[0-9a-f]{64}", path.read_text())


@pytest.mark.parametrize("damaged", [b"", b"abc123", b"g" * 64, b"a" * 63, b"a" * 65, b"\xff" * 64])
def test_damaged_key_file_is_never_replaced(tmp_path, damaged):
    path = tmp_path / "key"
    path.write_bytes(damaged)
    with pytest.raises(InputError) as error:
        load_key(path)
    assert path.read_bytes() == damaged
    assert not damaged or damaged.decode(errors="replace") not in str(error.value)


# Dates and ages

def test_shift_is_1_to_365_days_either_way():
    shifts = [shift_days(K1, str(i)) for i in range(2000)]
    assert all(1 <= abs(s) <= 365 for s in shifts) and min(shifts) < 0 < max(shifts)


def test_one_shift_per_patient_across_tables(released):
    first_lab = "(SELECT patient_key, min(test_date) AS d FROM {}.labs GROUP BY 1)"
    rows = released.execute(f"""
        SELECT patient_key, count(DISTINCT days), min(abs(days)), max(abs(days)) FROM (
            SELECT patient_key, r.birth_date - u.birth_date AS days
              FROM release.patients r JOIN unshifted.patients u USING (patient_key)
            UNION ALL SELECT patient_key, r.start_date - u.start_date
              FROM release.diagnoses r JOIN unshifted.diagnoses u USING (patient_key, snomed_code)
            UNION ALL SELECT patient_key, unnest([r.start_date - u.start_date, r.stop_date - u.stop_date])
              FROM release.medications r JOIN unshifted.medications u USING (patient_key, medication_id)
            UNION ALL SELECT patient_key, r.first_date - u.first_date
              FROM release.first_drug_use r JOIN unshifted.first_drug_use u USING (patient_key, ingredient)
            UNION ALL SELECT patient_key, r.d - u.d
              FROM {first_lab.format("release")} r JOIN {first_lab.format("unshifted")} u USING (patient_key)
        ) WHERE days IS NOT NULL GROUP BY patient_key""").fetchall()
    assert len(rows) == 44 and all(n == 1 and 1 <= low and high <= 365 for _, n, low, high in rows)


def test_gaps_between_dates_are_kept(unusual):
    [died], [tested] = values(unusual, "patients", "death_date", 90), values(unusual, "labs", "test_date", 90)
    assert (tested - died).days == 6
    assert values(unusual, "diagnoses", "stop_date - start_date", 99) == [60]


@pytest.mark.parametrize("birth, event, age", [
    ("2000-02-29", "2018-02-28", 17),
    ("2000-02-29", "2018-03-01", 18),
    ("2000-02-29", "2020-02-29", 20),
    ("1992-03-01", "2010-02-28", 17),
    ("1992-03-01", "2010-03-01", 18),
    ("1992-03-15", "2010-04-01", 18),
])
def test_age_on(released, birth, event, age):
    assert released.execute("SELECT age_on(?::DATE, ?::DATE)", [birth, event]).fetchall() == [(age,)]


def test_age_uses_real_dates(released):
    assert values(released, "first_drug_use", "age_at_first", 21) == [18]


def test_every_stored_age_uses_real_dates(released):
    for table, age in [("diagnoses", "age_at_start"), ("medications", "age_at_start"),
                       ("labs", "age_at_test"), ("first_drug_use", "age_at_first")]:
        shifted, real = [released.execute(f"SELECT patient_key, {age} FROM {schema}.{table} ORDER BY ALL").fetchall()
                         for schema in ("release", "unshifted")]
        assert shifted == real


def test_age_90_and_over_is_hidden(released):
    assert values(released, "patients", "birth_date", 29) == [None]
    assert released.execute("SELECT max(age_at_test) FROM release.labs").fetchall() == [(90,)]


def test_birth_date_is_blank_if_the_patient_ever_reaches_90(unusual):
    blank = {n: values(unusual, "patients", "birth_date", n) == [None] for n in (90, 91, 92, 93, 99)}
    assert blank == {90: True, 91: True, 92: False, 93: False, 99: True}


def test_unknown_birth_date_gives_no_age(unusual):
    assert values(unusual, "labs", "age_at_test", 97) == [None]
    assert values(unusual, "first_drug_use", "age_at_first", 97) == [None]


# Release tables

def test_only_approved_columns(released):
    for table, columns in RELEASE_COLUMNS.items():
        assert [c[0] for c in released.execute(f"DESCRIBE release.{table}").fetchall()] == columns


def test_no_race_group_under_10(released):
    assert released.execute("SELECT count(*) FROM release.patients WHERE race_group IS NOT NULL "
                            "GROUP BY race_group HAVING count(*) < 10").fetchall() == []
    assert values(released, "patients", "race_group", 30) == [None]                    # "other" has only 4


def test_small_race_groups_are_merged(unusual):
    groups = unusual.execute("SELECT race_group, count(*) FROM release.patients GROUP BY race_group").fetchall()
    assert sorted(groups) == [("other", 10), ("white", 44)]


def test_small_sex_and_ethnicity_groups_are_blank(unusual):
    assert values(unusual, "patients", "sex", 98) == [None]
    assert values(unusual, "patients", "ethnicity", 98) == [None]                      # a group of 9
    assert values(unusual, "patients", "sex", 1) == ["F"]
    assert values(unusual, "patients", "ethnicity", 1) == ["nonhispanic"]


def test_order_does_not_follow_the_file(released):
    for table, date_column in [("diagnoses", "start_date"), ("medications", "start_date"), ("labs", "test_date")]:
        rows = released.execute(f"SELECT patient_key, {date_column} FROM release.{table}").fetchall()
        assert rows == sorted(rows)
    assert released.execute("SELECT medication_id FROM release.medications").fetchall() == [(n,) for n in range(1, 44)]


def test_drug_ingredients_follow_the_medication(released):
    rows = released.execute("""
        SELECT DISTINCT drug_name, ingredient
        FROM release.medications JOIN release.drug_ingredients USING (medication_id)
    """).fetchall()
    assert sorted(rows) == [("amlodipine", "amlodipine"), ("metformin", "metformin")]


def test_rejects_and_rule_counts(unusual):
    rejects = unusual.execute("SELECT file, rule, action FROM release.rejects").fetchall()
    assert rejects == [("observations", "bad_date", "rejected"), ("observations", "exact_repeat", "removed")]
    counts = set(unusual.execute("SELECT rule, action, rows FROM release.rule_counts").fetchall())
    assert counts >= {("bad_date", "rejected", 1), ("exact_repeat", "removed", 1), ("unit_converted", "repaired", 1),
                      ("test_not_listed", "flagged", 1), ("drug_name_cleaned", "repaired", 44)}


# The exported file

def test_export_holds_only_the_approved_tables(exported):
    with duckdb.connect(str(exported), read_only=True) as con:
        found = con.execute("""
            SELECT schema_name, table_name, list(column_name ORDER BY column_index) FROM duckdb_columns()
            WHERE database_name = current_database() AND NOT internal GROUP BY ALL
        """).fetchall()
    assert sorted(found) == sorted(("main", table, columns) for table, columns in RELEASE_COLUMNS.items())


def test_export_keeps_every_row_in_order(released, exported):
    with duckdb.connect(str(exported), read_only=True) as con:
        for table in RELEASE_COLUMNS:
            assert con.execute(f"FROM {table}").fetchall() == released.execute(f"FROM release.{table}").fetchall()


def test_export_needs_a_new_file(released, exported):
    before = exported.read_bytes()
    with pytest.raises(InputError):
        export_release(released, exported)
    assert exported.read_bytes() == before
