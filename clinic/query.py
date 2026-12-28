"""Research questions: what may be asked, and which patients match. Values never become part of the SQL text."""

from pathlib import Path
from typing import Annotated, Literal

import duckdb
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

RESEARCH_FILE = Path(__file__).parent.parent / "questions" / "metformin_hba1c.json"
SCHEMAS = ("main", "release", "unshifted")
LONGEST_VALUE = 100

Age = Annotated[int, Field(strict=True, ge=0, le=90)]         # strict: not true or "18". 90 is also every older age
LabValue = Annotated[FiniteFloat, Field(strict=True)]         # not true or "5.7", and not NaN
Code = Annotated[str, StringConstraints(max_length=LONGEST_VALUE)]
DrugName = Annotated[str, StringConstraints(max_length=LONGEST_VALUE, strip_whitespace=True, to_lower=True)]


class StrictModel(BaseModel):
    """A model that refuses fields it does not know, so a misspelled filter is never ignored."""

    model_config = ConfigDict(extra="forbid")


class AgeRange(StrictModel):
    """An age range that includes both ends."""

    min: Age | None = None
    max: Age | None = None

    @model_validator(mode="after")
    def check_order(self) -> "AgeRange":
        """Refuse a range that no age can be in. Otherwise the mistake would look like a small group."""
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min must not be above max.")
        return self


class LabFilter(StrictModel):
    """One lab test compared with a value, on any day or only on a later day than the first use of the drug."""

    code: Code
    op: Literal[">", ">=", "<", "<="]
    value: LabValue
    when: Literal["any", "after_first_drug"] = "any"


class Question(StrictModel):
    """A research question. A patient must pass every filter that is used."""

    diagnosis: Code | None = None
    drug: DrugName | None = None
    age_at_first_drug: AgeRange | None = None
    lab: LabFilter | None = None

    @model_validator(mode="after")
    def check_filters(self) -> "Question":
        """Require at least one filter, and a drug for every filter about its first use."""
        if all(value is None for _, value in self):
            raise ValueError("Use at least one filter.")
        lab_needs_drug = self.lab is not None and self.lab.when == "after_first_drug"
        if self.drug is None and (self.age_at_first_drug is not None or lab_needs_drug):
            raise ValueError("age_at_first_drug and after_first_drug need a drug.")
        return self


def load_question(path: Path) -> Question:
    """Read a question from a JSON file."""
    return Question.model_validate_json(path.read_text(encoding="utf-8"))


# HOW TO ADD A FILTER
# 1. Add an optional field to Question above.
# 2. Write a function here that returns the SQL for the patient_keys to keep, with ? for each value, and the values.
# 3. Add the field and the function to FILTERS below.
# 4. Add a case to test_each_filter_matters in tests/test_query.py.
# 5. The verify command says "not supported" until recompute in clinic/verify.py knows the filter too.

def diagnosis_filter(question: Question, schema: str) -> tuple[str, list]:
    """Keep patients with this diagnosis code."""
    return f"SELECT patient_key FROM {schema}.diagnoses WHERE snomed_code = ?", [question.diagnosis]


def drug_filter(question: Question, schema: str) -> tuple[str, list]:
    """Keep patients who were ever prescribed this ingredient."""
    return f"SELECT patient_key FROM {schema}.first_drug_use WHERE ingredient = ?", [question.drug]


def age_filter(question: Question, schema: str) -> tuple[str, list]:
    """Keep patients whose age at the first use of the drug is in the range. An unknown age never is."""
    ages = question.age_at_first_drug
    sql = f"SELECT patient_key FROM {schema}.first_drug_use WHERE ingredient = ? AND age_at_first BETWEEN ? AND ?"
    return sql, [question.drug, 0 if ages.min is None else ages.min, 90 if ages.max is None else ages.max]


def lab_filter(question: Question, schema: str) -> tuple[str, list]:
    """Keep patients with a matching result of a listed test. Other tests have no checked unit, so none match."""
    lab = question.lab
    where = f"WHERE test_listed AND loinc_code = ? AND value_num {lab.op} ?"           # op is one of four fixed texts
    if lab.when == "any":
        return f"SELECT patient_key FROM {schema}.labs {where}", [lab.code, lab.value]
    return f"""
        SELECT patient_key FROM {schema}.labs JOIN {schema}.first_drug_use USING (patient_key)
        {where} AND ingredient = ? AND test_date > first_date
    """, [lab.code, lab.value, question.drug]


FILTERS = {
    "diagnosis": diagnosis_filter,
    "drug": drug_filter,
    "age_at_first_drug": age_filter,
    "lab": lab_filter,
}


def matching_patients(con: duckdb.DuckDBPyConnection, question: Question, schema: str = "main") -> set[str]:
    """Return the patient_keys that pass every filter the question uses."""
    if schema not in SCHEMAS:
        raise ValueError("Unknown schema.")
    used = [FILTERS[field](question, schema) for field, value in question if value is not None]
    sql = " INTERSECT ".join(filter_sql for filter_sql, _ in used)
    values = [value for _, filter_values in used for value in filter_values]
    return {patient_key for (patient_key,) in con.execute(sql, values).fetchall()}
