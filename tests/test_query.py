"""Tests for the question model and its filters. All data is made up."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from clinic.query import Question, load_question, matching_patients
from clinic.sample_data import condition, lab, medication, patient

QUESTION_FILE = Path(__file__).parent.parent / "questions" / "metformin_hba1c.json"
RESEARCH = {"diagnosis": "44054006", "drug": "metformin", "age_at_first_drug": {"min": 18},
            "lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}}


@pytest.fixture(scope="module")
def two_more(make_released):
    """The sample plus two diabetes patients on metformin: 98 with a high HbA1c before it, 99 of unknown age."""
    return make_released({
        "patients": [patient(98), patient(99, BIRTHDATE="2090-01-01")],
        "conditions": [condition(98), condition(99)],
        "medications": [medication(98, START="2010-03-01T09:00:00Z", DESCRIPTION="Amlodipine 5 MG Oral Tablet"),
                        medication(98, START="2013-01-01T09:00:00Z"), medication(99)],
        "observations": [lab(98), lab(99, DATE="2013-01-01T10:00:00Z")],        # 98: after amlodipine only
    })


def count(con, **change):
    """Return how many patients match the research question after a change."""
    return len(matching_patients(con, Question(**{**RESEARCH, **change}), "release"))


@pytest.mark.parametrize("change, expected", [
    ({}, 21),
    ({"diagnosis": None}, 22),
    ({"age_at_first_drug": None}, 22),
    ({"age_at_first_drug": {"max": 17}}, 1),
    ({"age_at_first_drug": {"min": 10, "max": 18}}, 2),
    ({"lab": None}, 26),
    ({"lab": {**RESEARCH["lab"], "op": ">="}}, 24),
    ({"lab": {**RESEARCH["lab"], "op": "<="}}, 3),
    ({"lab": {**RESEARCH["lab"], "op": "<"}}, 0),
    ({"lab": {**RESEARCH["lab"], "when": "any"}}, 23),
])
def test_each_filter_matters(released, change, expected):
    assert count(released, **change) == expected


def test_date_shift_keeps_the_same_patients(released):
    question = Question(**RESEARCH)
    assert matching_patients(released, question, "release") == matching_patients(released, question, "unshifted")


def test_drug_name_ignores_capitals_and_outer_spaces(released):
    assert count(released, drug="  MetFORMIN ") == 21


def test_lab_must_follow_the_drug_in_the_question(two_more):
    assert count(two_more) == 21                                                # not patient 98
    assert count(two_more, lab={**RESEARCH["lab"], "when": "any"}) == 24        # patients 27, 28 and 98 as well


def test_unknown_age_never_counts_in_age_questions(two_more):
    assert count(two_more, age_at_first_drug={"max": 90}) == 22                 # patient 22 as well, but not 99
    assert count(two_more, age_at_first_drug=None) == 23


def test_question_file_is_the_research_question():
    assert load_question(QUESTION_FILE) == Question(**RESEARCH)


@pytest.mark.parametrize("bad", [
    {}, {"age_at_first_drug": {"min": 18}}, {"diagnosis": "1", "sql": "DROP TABLE labs"},
    {"lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}},   # no drug
    {"lab": {"code": "4548-4", "op": ">", "value": float("nan")}},
    {"lab": {"code": "4548-4", "op": "> 0 OR 1 =", "value": 5.7}},
    {"drug": "metformin", "age_at_first_drug": {"min": 91}},
    {"diagnosis": "x" * 101}, {"drug": "x" * 101}, {"lab": {"code": "x" * 101, "op": ">", "value": 5.7}},
])
def test_invalid_questions(bad):
    with pytest.raises(ValidationError):
        Question(**bad)


@pytest.mark.parametrize("age", [True, "18", 18.5])
@pytest.mark.parametrize("end", ["min", "max"])
def test_an_age_is_a_whole_number(end, age):
    with pytest.raises(ValidationError, match="valid integer"):
        Question(drug="metformin", age_at_first_drug={end: age})


@pytest.mark.parametrize("value", [True, "5.7"])
def test_a_lab_value_is_a_number(value):
    with pytest.raises(ValidationError, match="valid number"):
        Question(lab={"code": "4548-4", "op": ">", "value": value})


@pytest.mark.parametrize("value", [6, 5.7])
def test_a_lab_value_may_be_whole_or_not(value):
    assert Question(lab={"code": "4548-4", "op": ">", "value": value}).lab.value == value


def test_age_range_must_not_be_reversed():
    with pytest.raises(ValidationError, match="min must not be above max."):
        Question(drug="metformin", age_at_first_drug={"min": 41, "max": 40})


def test_age_range_of_one_year(released):
    assert count(released, age_at_first_drug={"min": 18, "max": 18}) == 1       # patient 21


def test_longest_values():
    longest = "x" * 100
    question = Question(diagnosis=longest, drug=longest, lab={"code": longest, "op": ">", "value": 5.7})
    assert question.diagnosis == question.drug == question.lab.code == longest


def test_only_known_schemas(released):
    with pytest.raises(ValueError):
        matching_patients(released, Question(**RESEARCH), "main.patients; --")
