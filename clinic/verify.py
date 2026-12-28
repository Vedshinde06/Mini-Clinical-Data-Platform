"""Recalculates the research answer from the CSV files alone, to check the pipeline.

It shares no code with the rest of the project on purpose: a mistake in one program then shows up as a mismatch.
"""

import csv
import operator
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path

HBA1C = "4548-4"
DATE = re.compile(r"(\d{4}-\d{2}-\d{2})(T\d{2}:\d{2}:\d{2}Z)?", re.ASCII)
SUPPORTED = {"diagnosis", "drug", "age_at_first_drug", "min", "max", "lab", "code", "op", "value", "when"}
COMPARE = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


class NotSupported(Exception):
    """The question is not about HbA1c, or has a filter that this program does not know."""


def readable_lines(path: Path) -> Iterator[str]:
    """Yield every line of a file, without the lines that hold unreadable characters."""
    with path.open("rb") as handle:
        yield handle.readline().decode("utf-8-sig")               # the header, without a byte-order mark
        for line in handle:
            try:
                yield line.decode("utf-8")
            except UnicodeDecodeError:
                pass


def read_rows(path: Path, *columns: str) -> Iterator[list[str]]:
    """Yield these columns of every usable row. Blank lines and rows with too few or too many columns are skipped."""
    csv.field_size_limit(2**31 - 1)
    reader = csv.reader(readable_lines(path), strict=True, skipinitialspace=True)
    header = [name.strip() for name in next(reader)]
    places = [header.index(column) for column in columns]
    while True:
        try:
            row = next(reader)
        except StopIteration:
            return
        except csv.Error:                                         # a stray quotation mark
            continue
        while len(row) > len(header) and row[-1] == "":           # blank extra columns do no harm
            row.pop()
        if len(row) == len(header):
            yield [row[place].strip(" \u00a0") for place in places]


def real_date(text: str, today: date) -> date | None:
    """Return the calendar date as written, or None if it is not a real date or lies in the future."""
    found = DATE.fullmatch(text)
    try:
        day = date.fromisoformat(found[1]) if found else None
    except ValueError:                                            # such as 30 February
        return None
    return day if day and day <= today else None


def read_births(path: Path, today: date) -> dict[str, date | None]:
    """Return the birth date of every patient, or None if it is impossible. The first row of a patient wins."""
    births = {}
    for patient, birth_text, death_text in read_rows(path, "Id", "BIRTHDATE", "DEATHDATE"):
        if not patient or patient in births:
            continue
        birth, death = real_date(birth_text, today), real_date(death_text, today)
        impossible = birth is None or birth.year < 1900 or (death is not None and death < birth)
        births[patient] = None if impossible else birth
    return births


def event_date(text: str, patient: str, births: dict[str, date | None], today: date) -> date | None:
    """Return the date of an event, or None if the date is wrong, the patient unknown or not born yet."""
    day = real_date(text, today)
    if day is None or patient not in births:
        return None
    birth = births[patient]
    return None if birth and day < birth else day


def diagnosed_patients(path: Path, code: str, births: dict[str, date | None], today: date) -> set[str]:
    """Return the patients with this diagnosis."""
    return {patient for start, patient, row_code in read_rows(path, "START", "PATIENT", "CODE")
            if row_code == code and event_date(start, patient, births, today)}


def first_drug_dates(path: Path, drug: str, births: dict[str, date | None], today: date) -> dict[str, date]:
    """Return the first date on which each patient got a drug, found by its name in the prescription."""
    first = {}
    for start, patient, code, name in read_rows(path, "START", "PATIENT", "CODE", "DESCRIPTION"):
        if drug in name.lower() and code:
            day = event_date(start, patient, births, today)
            if day:
                first[patient] = min(day, first.get(patient, day))
    return first


def age_on(birth: date, day: date) -> int:
    """Return the age in whole years, by comparing month and day."""
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


def age_fits(birth: date | None, day: date, ages: dict) -> bool:
    """Whether the age is in the range. An unknown age never is, and 90 stands for every older age."""
    if birth is None:
        return False
    lowest, highest = ages.get("min"), ages.get("max")
    age = min(age_on(birth, day), 90)
    return (lowest is None or age >= lowest) and (highest is None or age <= highest)


def hba1c_percent(value: str, unit: str) -> float | None:
    """Return an HbA1c result in %, or None if the number or the unit cannot be used."""
    try:
        number = float(value)
    except ValueError:
        return None
    if unit == "mmol/mol":
        number = round(0.09148 * number + 2.152, 1)
    elif unit != "%":
        return None
    return number if 2 <= number <= 20 else None                  # NaN is never in a range


def tested_patients(
    path: Path, lab: dict, first_drug: dict[str, date], births: dict[str, date | None], today: date
) -> set[str]:
    """Return the patients with a matching HbA1c result, if asked only on a later day than the first drug."""
    found = set()
    for day_text, patient, code, value, unit in read_rows(path, "DATE", "PATIENT", "CODE", "VALUE", "UNITS"):
        if code != HBA1C:
            continue
        day, percent = event_date(day_text, patient, births, today), hba1c_percent(value, unit)
        if day is None or percent is None or not COMPARE[lab["op"]](percent, lab["value"]):
            continue
        if lab.get("when") == "after_first_drug" and not (patient in first_drug and day > first_drug[patient]):
            continue
        found.add(patient)
    return found


def recompute(data_dir: Path, question: dict, today: date) -> int:
    """Return the number of patients who match an HbA1c question, read directly from the CSV files."""
    lab, drug, ages = question.get("lab") or {}, question.get("drug"), question.get("age_at_first_drug")
    used = {name for part in (question, lab, ages or {}) for name, value in part.items() if value is not None}
    if used - SUPPORTED:
        raise NotSupported(f"Not supported by verify: {', '.join(sorted(used - SUPPORTED))}.")
    if lab.get("code") != HBA1C:
        raise NotSupported("verify supports only questions with an HbA1c result (test 4548-4).")
    births = read_births(data_dir / "patients.csv", today)
    first_drug = first_drug_dates(data_dir / "medications.csv", drug, births, today) if drug else {}
    matching = tested_patients(data_dir / "observations.csv", lab, first_drug, births, today)
    if question.get("diagnosis") is not None:
        matching &= diagnosed_patients(data_dir / "conditions.csv", question["diagnosis"], births, today)
    if drug:
        matching &= set(first_drug)
    if ages:
        matching = {patient for patient in matching if age_fits(births[patient], first_drug[patient], ages)}
    return len(matching)
