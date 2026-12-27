"""Tests for the checks that a release must pass. All data is made up."""

from pathlib import Path

import pytest

from clinic.check import run_checks
from clinic.privacy import fake_id
from clinic.query import Question, load_question, matching_patients
from clinic.sample_data import condition, lab, medication, patient, patient_id
from conftest import TEST_KEY

RESEARCH = load_question(Path(__file__).parent.parent / "questions" / "metformin_hba1c.json")
SAMPLE_SSN = "000-00-0003"                                         # patient 3
CHECKS = ["row_accounting", "known_patients", "one_unit_per_test", "unique_fake_ids", "drug_match",
          "date_shift_same_answer", "leak_scan"]
EXTRA = {
    "patients": [patient(50, Id="2"),
                 patient(51, FIRST="Rowena", LAST="Marlowe", MAIDEN="Li5", ADDRESS="Old Mill House, Sample Lane"),
                 patient(52, LAST="Van Dune")],
    "conditions": [condition(50, PATIENT="2", CODE="X2", DESCRIPTION="type 2 diabetes")],
    "observations": [lab(1, PATIENT="unknown-patient-77"),         # rejected
                     lab(2), lab(2),                               # one is removed
                     lab(3, CODE="0000-0", UNITS="mg"), lab(4, CODE="0000-0", UNITS="g")],      # not a listed test
}


@pytest.fixture(scope="module")
def shared(make_released):
    """The sample plus a patient with a very short ID, a patient without digits in the name, and rows left out."""
    return make_released(EXTRA)


@pytest.fixture
def checks(shared):
    """A function that runs some SQL, then all checks, and undoes the SQL afterwards."""

    def run(sql=None, texts=None, question=RESEARCH):
        shared.execute("BEGIN")
        try:
            if sql:
                shared.execute(sql)
            return run_checks(shared, question, texts or {})
        finally:
            shared.execute("ROLLBACK")

    return run


def failed(results):
    """Return {name: detail} of the checks that did not pass."""
    return {check.name: check.detail for check in results if not check.passed}


def write_in_labs(text):
    """Return SQL that puts a text into one lab result."""
    return f"UPDATE release.labs SET value_text = '{text}' WHERE rowid = 0"


def test_clean_sample_passes(checks):
    assert [(check.name, check.passed) for check in checks()] == [(name, True) for name in CHECKS]


FIRST_KEY = "(SELECT patient_key FROM release.patients LIMIT 1)"


@pytest.mark.parametrize("damage, failing, place", [
    (write_in_labs("seen by Testname3"), "leak_scan", "labs.value_text"),
    ("UPDATE release.patients SET name_key = 'Testname3' WHERE rowid = 0", "leak_scan", "patients.name_key"),
    ("DELETE FROM release.labs WHERE rowid = 0", "row_accounting", "labs"),
    ("INSERT INTO release.labs FROM release.labs LIMIT 1", "row_accounting", "labs"),
    ("DELETE FROM release.rejects WHERE rule = 'exact_repeat'", "row_accounting", "labs"),
    ("UPDATE file_counts SET rows_in = rows_in + 1 WHERE file = 'conditions'", "row_accounting", "diagnoses"),
    ("UPDATE release.labs SET unit = 'g/L' WHERE rowid = 0", "one_unit_per_test", "labs.unit"),
    ("UPDATE release.labs SET unit = NULL WHERE rowid = 0", "one_unit_per_test", "labs.unit"),
    ("UPDATE release.labs SET patient_key = 'PT-0000000000000000' WHERE rowid = 0", "known_patients",
     "labs.patient_key"),
    ("UPDATE release.first_drug_use SET patient_key = NULL WHERE rowid = 0", "known_patients",
     "first_drug_use.patient_key"),
    (f"UPDATE release.patients SET patient_key = {FIRST_KEY} WHERE rowid < 2", "unique_fake_ids",
     "patients.patient_key"),
    ("UPDATE release.labs SET encounter_key = 'EN-0000000000000000'; "
     "UPDATE release.diagnoses SET encounter_key = 'EN-0000000000000000'; "
     "UPDATE release.medications SET encounter_key = 'EN-0000000000000000'", "unique_fake_ids",
     "encounter_key"),
    ("UPDATE release.medications SET payer_key = NULL", "unique_fake_ids", "medications.payer_key"),
    ("DELETE FROM med_ingredients WHERE row_no = 2", "drug_match", "medications.DESCRIPTION"),
    ("UPDATE release.first_drug_use SET first_date = '2099-01-01' WHERE ingredient = 'metformin'",
     "date_shift_same_answer", ""),
])
def test_damage_is_caught(checks, damage, failing, place):
    found = failed(checks(damage))
    assert failing in found and place in found[failing]
    assert "Testname3" not in str(found) and "0000000000000000" not in str(found)        # never repeat a value


@pytest.mark.parametrize("text", [
    "see unknown-patient-77",                       # only in a rejected row
    "lives at 3 Sample Street, second floor",       # a whole address in a longer sentence
    "LIVES AT 3 SAMPLE STREET",                     # capitals do not hide it
    "visit(sample-visit-0003)",
    "paid by sample-payer-1.",
    "licence: TESTLICENCE0003",
    "passport=TESTPASSPORT0003",
    f"ssn {SAMPLE_SSN}",
    "called Rowena  Marlowe",                       # a full name without digits, with two spaces
    "born Li5",                                     # a short name, but it contains a digit
    "lives at Old Mill House, Sample Lane, today",  # an address without a digit
])
def test_identity_in_a_text_column_fails(checks, text):
    found = failed(checks(write_in_labs(text)))
    assert found == {"leak_scan": "labs.value_text"}


@pytest.mark.parametrize("text", [
    "type 2 diabetes",                              # 2 is a patient ID, but it is too short to mean anything
    "lives at 113 Sample Street",                   # a piece of a number is not a match
    "lives at 3 Sample Streets",
    "Testname3b",
    "Marlowe, Rowena",
])
def test_other_text_passes(checks, text):
    assert failed(checks(write_in_labs(text))) == {}


def test_name_without_digits_is_only_a_warning(checks):
    [leak_scan] = [check for check in checks(write_in_labs("a Marlowe sign")) if check.name == "leak_scan"]
    assert leak_scan.passed and "labs.value_text" in leak_scan.detail and "Marlowe" not in leak_scan.detail


def test_name_of_two_words_is_only_a_warning(checks):
    [leak_scan] = [check for check in checks(write_in_labs("the Van Dune sign")) if check.name == "leak_scan"]
    assert leak_scan.passed and "labs.value_text" in leak_scan.detail


def test_leak_in_report_text(checks):
    assert failed(checks(texts={"report.md": f"x {SAMPLE_SSN} y"})) == {"leak_scan": "report.md"}
    assert failed(checks(texts={"report.md": "x 000-00-9999 y"})) == {}


def test_question_without_a_drug(checks):
    assert failed(checks(question=Question(diagnosis="44054006"))) == {}


@pytest.fixture(scope="module")
def look_alikes(make_released):
    """A race that is also a placeholder for a passport, and a drug whose name is part of another drug."""
    return make_released({
        "patients": [patient(n, PASSPORT="unknown", RACE="unknown") for n in range(60, 70)],     # 10 patients, a group
        "medications": [
            *(medication(n, DESCRIPTION="Ethinyl Estradiol 0.02 MG Oral Tablet") for n in (1, 2, 3)),
            *(medication(n, DESCRIPTION="Estradiol 1 MG Oral Tablet") for n in (4, 5)),
        ],
    })


def test_placeholder_is_only_a_warning(look_alikes):
    results = run_checks(look_alikes, RESEARCH, {})
    assert failed(results) == {}
    assert "patients.race_group" in results[-1].detail and "unknown" not in results[-1].detail


def test_drug_whose_name_is_part_of_another_drug(look_alikes):
    question = Question(drug="estradiol")
    assert failed(run_checks(look_alikes, question, {})) == {}
    assert matching_patients(look_alikes, question, "release") == {
        fake_id(TEST_KEY, "patient", patient_id(n)) for n in (4, 5)}
