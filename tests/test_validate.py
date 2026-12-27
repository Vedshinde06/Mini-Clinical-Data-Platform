"""Tests for the validation rules. All data is made up."""

from datetime import date

import pytest

from clinic.ingest import load
from clinic.sample_data import condition, lab, medication, patient, patient_id
from clinic.validate import validate


@pytest.fixture
def outcome(con, make_sample):
    """A function that validates the sample plus extra rows and returns the logged (rule, action) pairs."""

    def run(extra):
        load(con, make_sample(extra))
        validate(con, date(2026, 12, 27))
        return con.sql("SELECT rule, action FROM row_log").fetchall()

    return run


@pytest.mark.parametrize("file, row, expected", [
    ("observations", lab(1, DATE="2021-02-30T10:00:00Z"), ("bad_date", "rejected")),
    ("observations", lab(1, DATE="07-04-2015"),           ("bad_date", "rejected")),
    ("observations", lab(1, DATE="2090-01-01T10:00:00Z"), ("future_date", "rejected")),
    ("observations", lab(1, DATE="1901-01-01T10:00:00Z"), ("before_birth", "rejected")),
    ("medications",  medication(1, PATIENT="nobody"),     ("unknown_patient", "rejected")),
    ("medications",  medication(1, START=""),             ("blank_required", "rejected")),
    ("medications",  medication(1, START="2010-05-02T09:00:00Z", STOP="2010-05-01T09:00:00Z"),
                                                          ("stop_before_start", "repaired")),
    ("conditions",   condition(1, STOP="someday"),        ("bad_stop_date", "repaired")),
    ("patients",     patient(1, LAST="Other9"),           ("conflicting_patient", "rejected")),
    ("patients",     patient(99, Id=""),                  ("blank_required", "rejected")),
    ("patients",     patient(99, BIRTHDATE="2090-01-01"), ("bad_birth_date", "repaired")),
    ("patients",     patient(99, BIRTHDATE="1899-12-31"), ("bad_birth_date", "repaired")),
    ("patients",     patient(99, DEATHDATE="2015-02-30"), ("bad_death_date", "repaired")),
    ("patients",     patient(99, DEATHDATE="1901-01-01"), ("death_before_birth", "repaired")),
])
def test_rule(outcome, file, row, expected):
    assert outcome({file: [row]}) == [expected]


def test_clean_sample_logs_nothing(outcome):
    assert outcome(None) == []


def test_only_the_first_broken_rule_is_logged(outcome):
    row = medication(1, PATIENT="nobody", START="2090-01-01T09:00:00Z")
    assert outcome({"medications": [row]}) == [("future_date", "rejected")]


def test_repeat_keeps_one(con, outcome):
    row = lab(1, DATE="2012-03-04T10:00:00Z", VALUE="6.1")
    assert outcome({"observations": [row, row]}) == [("exact_repeat", "removed")]
    assert con.sql("SELECT count(*) FROM valid_observations WHERE VALUE = '6.1'").fetchall()[0][0] == 1


def test_same_time_different_value_keeps_both(outcome):
    a = lab(1, DATE="2012-03-04T10:00:00Z", VALUE="6.1")
    assert outcome({"observations": [a, {**a, "VALUE": "6.2"}]}) == []


def test_event_after_death_is_kept(con, outcome):
    extra = {"patients": [patient(99, DEATHDATE="2015-01-01")],
             "observations": [lab(99, DATE="2015-01-08T10:00:00Z")]}
    assert outcome(extra) == [("after_death", "flagged")]
    assert con.sql("SELECT count(*) FROM valid_observations WHERE after_death").fetchall()[0][0] == 1


def test_rejected_rows_are_left_out(con, outcome):
    outcome({"observations": [lab(1, DATE="2021-02-30T10:00:00Z", VALUE="6.1")]})
    assert con.sql("SELECT count(*) FROM valid_observations WHERE VALUE = '6.1'").fetchall() == [(0,)]


def test_conflicting_patient_keeps_the_first(con, outcome):
    outcome({"patients": [patient(1, LAST="Other9")]})
    assert con.sql(f"SELECT LAST FROM valid_patients WHERE Id = '{patient_id(1)}'").fetchall() == [("Testname1",)]


def test_repairs_blank_only_the_wrong_date(con, outcome):
    outcome({"patients": [patient(98, BIRTHDATE="2090-01-01", DEATHDATE="2015-01-01"),
                          patient(99, DEATHDATE="1901-01-01")],
             "medications": [medication(1, START="2010-05-02T09:00:00Z", STOP="2010-05-01T09:00:00Z")]})
    people = con.sql("SELECT BIRTHDATE, DEATHDATE FROM valid_patients WHERE Id > 'sample-patient-0097' ORDER BY Id")
    assert people.fetchall() == [(None, date(2015, 1, 1)), (None, None)]
    drugs = con.sql("SELECT START, STOP FROM valid_medications WHERE START = DATE '2010-05-02'")
    assert drugs.fetchall() == [(date(2010, 5, 2), None)]


def test_dates_are_kept_as_written_and_counted(con, outcome):
    outcome({"observations": [lab(1, DATE="2012-03-04T23:30:00Z", VALUE="6.1")]})
    assert con.sql("SELECT DATE FROM valid_observations WHERE VALUE = '6.1'").fetchall() == [(date(2012, 3, 4),)]
    counts = con.sql("SELECT file, rule, action, rows FROM bulk_counts ORDER BY file").fetchall()
    assert counts == [("medications", "timestamp_to_date", "repaired", 43),
                      ("observations", "timestamp_to_date", "repaired", 59)]


def test_same_day_breaks_no_rule(outcome):
    extra = {"patients": [patient(99, BIRTHDATE="1960-01-01", DEATHDATE="2015-01-01")],
             "observations": [lab(99, DATE="1960-01-01T00:00:00Z"), lab(99, DATE="2015-01-01T23:59:59Z")],
             "medications": [medication(99, START="2012-06-01T09:00:00Z", STOP="2012-06-01T08:00:00Z")]}
    assert outcome(extra) == []
