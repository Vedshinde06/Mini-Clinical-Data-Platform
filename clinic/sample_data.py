"""Writes the made-up dataset used by the tests and the demo. It contains no real data."""

import csv
from pathlib import Path

DIABETES = {"CODE": "44054006", "DESCRIPTION": "Diabetes"}
HYPERTENSION = {"CODE": "59621000", "DESCRIPTION": "Hypertension"}
RARE_CONDITION = {"CODE": "999999", "DESCRIPTION": "Sample rare condition"}
AMLODIPINE_SPELLINGS = [
    {"CODE": "308136", "DESCRIPTION": "amLODIPine 2.5 MG Oral Tablet"},
    {"CODE": "197361", "DESCRIPTION": "Amlodipine 5 MG Oral Tablet"},
]
SYSTOLIC = {"CODE": "8480-6", "DESCRIPTION": "Systolic Blood Pressure", "VALUE": "120", "UNITS": "mm[Hg]"}
DIASTOLIC = {"CODE": "8462-4", "DESCRIPTION": "Diastolic Blood Pressure", "VALUE": "80", "UNITS": "mm[Hg]"}

DIAGNOSED = "2010-01-05"
BEFORE_DRUG = "2010-01-10T10:00:00Z"
DRUG_START = "2010-03-01T09:00:00Z"
SAME_DAY = "2010-03-01T15:00:00Z"
FIVE_MONTHS_LATER = "2010-08-01T10:00:00Z"
DRUG_STOP = "2011-03-01T09:00:00Z"

SPECIAL_PATIENTS = {
    21: {"BIRTHDATE": "1992-03-01"},  # turns 18 on DRUG_START
    22: {"BIRTHDATE": "2000-01-15"},  # aged 10 on DRUG_START
    29: {"BIRTHDATE": "1915-05-15"},  # over 90
    30: {"RACE": "native"},
    31: {"RACE": "native"},
    32: {"RACE": "other"},
    33: {"RACE": "other"},
}


def patient_id(n: int) -> str:
    """Return the made-up ID of patient n."""
    return f"sample-patient-{n:04d}"


def patient(n: int, **cols: str) -> dict[str, str]:
    """Return patient n exactly as write_sample writes it, with cols replaced."""
    row = {
        "Id": patient_id(n),
        "BIRTHDATE": f"{1950 + n % 30}-{n % 12 + 1:02d}-15",
        "DEATHDATE": "",
        "SSN": f"000-00-{n:04d}",
        "DRIVERS": f"TESTLICENCE{n:04d}",
        "PASSPORT": f"TESTPASSPORT{n:04d}",
        "PREFIX": "Mx.",
        "FIRST": f"Testfirst{n}",
        "LAST": f"Testname{n}",
        "SUFFIX": "",
        "MAIDEN": "",
        "MARITAL": "S",
        "RACE": "white",
        "ETHNICITY": "nonhispanic",
        "GENDER": "F" if n % 2 else "M",
        "BIRTHPLACE": "Sampleton",
        "ADDRESS": f"{n} Sample Street",
        "CITY": "Sampleton",
        "STATE": "Samplestate",
        "COUNTY": "Sample County",
        "ZIP": "00000",
        "LAT": "0.0",
        "LON": "0.0",
        "HEALTHCARE_EXPENSES": "100.00",
        "HEALTHCARE_COVERAGE": "50.00",
    }
    return row | SPECIAL_PATIENTS.get(n, {}) | cols


def condition(n: int, **cols: str) -> dict[str, str]:
    """Return a diabetes diagnosis on a date that write_sample never uses, with cols replaced."""
    row = {
        "START": "2012-06-01",
        "STOP": "",
        "PATIENT": patient_id(n),
        "ENCOUNTER": f"sample-visit-{n:04d}",
        **DIABETES,
    }
    return row | cols


def medication(n: int, **cols: str) -> dict[str, str]:
    """Return a metformin prescription on a date that write_sample never uses, with cols replaced."""
    row = {
        "START": "2012-06-01T09:00:00Z",
        "STOP": "",
        "PATIENT": patient_id(n),
        "PAYER": "sample-payer-1",
        "ENCOUNTER": f"sample-visit-{n:04d}",
        "CODE": "860975",
        "DESCRIPTION": "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet",
        "BASE_COST": "10.00",
        "PAYER_COVERAGE": "5.00",
        "DISPENSES": "1",
        "TOTALCOST": "10.00",
        "REASONCODE": "44054006",
        "REASONDESCRIPTION": "Diabetes",
    }
    return row | cols


def lab(n: int, **cols: str) -> dict[str, str]:
    """Return an HbA1c result of 7.0 on a date that write_sample never uses, with cols replaced."""
    row = {
        "DATE": "2012-06-01T10:00:00Z",
        "PATIENT": patient_id(n),
        "ENCOUNTER": f"sample-visit-{n:04d}",
        "CODE": "4548-4",
        "DESCRIPTION": "Hemoglobin A1c/Hemoglobin.total in Blood",
        "VALUE": "7.0",
        "UNITS": "%",
        "TYPE": "numeric",
    }
    return row | cols


def _conditions() -> list[dict[str, str]]:
    """Diabetes for patients 1-22 and 24-28, hypertension for 29-43, a rare code for 44."""
    diabetics = [n for n in range(1, 29) if n != 23]
    return (
        [condition(n, START=DIAGNOSED) for n in diabetics]
        + [condition(n, START=DIAGNOSED, **HYPERTENSION) for n in range(29, 44)]
        + [condition(44, START=DIAGNOSED, **RARE_CONDITION)]
    )


def _medications(counted: int) -> list[dict[str, str]]:
    """Metformin for the counted patients and 21-28, amlodipine in two spellings for 29-43."""
    on_metformin = [*range(1, counted + 1), *range(21, 29)]
    not_diabetes = {"REASONCODE": "", "REASONDESCRIPTION": ""}
    return [medication(n, START=DRUG_START) for n in on_metformin] + [
        medication(n, START=DRUG_START, STOP=DRUG_STOP, **AMLODIPINE_SPELLINGS[n % 2], **not_diabetes)
        for n in range(29, 44)
    ]


def _observations(counted: int) -> list[dict[str, str]]:
    """HbA1c results for the metformin patients and blood pressure for 29-43."""
    later_and_high = [*range(1, counted + 1), 21, 22, 23]
    return (
        [lab(n, DATE=FIVE_MONTHS_LATER) for n in later_and_high]
        + [lab(n, DATE=FIVE_MONTHS_LATER, VALUE="5.7") for n in (24, 25, 26)]
        + [lab(27, DATE=SAME_DAY, VALUE="8.0"), lab(28, DATE=BEFORE_DRUG, VALUE="8.0")]
        + [lab(n, DATE=FIVE_MONTHS_LATER, **pressure) for n in range(29, 44) for pressure in (SYSTOLIC, DIASTOLIC)]
    )


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    """Write the rows to one CSV file, with the column names as its header."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_sample(folder: Path, extra: dict[str, list[dict]] | None = None, counted: int = 20) -> None:
    """Write the four sample files, with any extra rows at the end of their file.

    Patients 1 to `counted` and patient 21 match the research question.
    """
    rows = {
        "patients": [patient(n) for n in range(1, 45)],
        "conditions": _conditions(),
        "medications": _medications(counted),
        "observations": _observations(counted),
    }
    for file, more in (extra or {}).items():
        rows[file] += more
    folder.mkdir(parents=True, exist_ok=True)
    for file, file_rows in rows.items():
        _write_csv(folder / f"{file}.csv", file_rows)
