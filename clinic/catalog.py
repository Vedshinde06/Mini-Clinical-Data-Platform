"""Lists what can be asked about: codes and names of at least 10 patients, never with a count."""

import re

import duckdb
from pydantic import BaseModel

from clinic.privacy import MIN_GROUP


class Entry(BaseModel):
    """A code that can be used in a question, with its name."""

    code: str
    name: str


class LabTest(Entry):
    """A lab test, with the one unit of its results."""

    unit: str


def words(text: str) -> list[str]:
    """Return the words of a text in small letters."""
    return re.findall(r"[a-z0-9]+", text.lower())


def find(entries: list[Entry], text: str) -> list[Entry]:
    """Return the entry with this code, or else every entry whose name has all the words. A word may be cut short."""
    exact = [entry for entry in entries if entry.code.lower() == text.strip().lower()]
    wanted = [word.removesuffix("s") if len(word) > 4 else word for word in words(text)]
    return exact or [entry for entry in entries
                     if all(any(word.startswith(start) for word in words(entry.name)) for start in wanted)]


class Catalog(BaseModel):
    """Everything that can be asked about."""

    diagnoses: list[Entry]
    drugs: list[str]
    tests: list[LabTest]

    def entries(self, kind: str) -> list[Entry]:
        """Return the entries for one filter of a question. The code of a drug is its name."""
        return {"diagnosis": self.diagnoses, "lab": self.tests,
                "drug": [Entry(code=drug, name=drug) for drug in self.drugs]}[kind]

    def search(self, text: str) -> "Catalog":
        """Return only what matches a text."""
        return Catalog(diagnoses=find(self.diagnoses, text), tests=find(self.tests, text),
                       drugs=[entry.code for entry in find(self.entries("drug"), text)])


def common_codes(con: duckdb.DuckDBPyConnection, codes_sql: str) -> list[Entry]:
    """Return each code of at least 10 patients once, with its most common name. codes_sql gives code and name."""
    rows = con.execute(f"""
        WITH events AS ({codes_sql}),
        common AS (SELECT code FROM events GROUP BY code HAVING count(DISTINCT patient_key) >= {MIN_GROUP}),
        names AS (SELECT code, name, count(*) AS uses FROM events JOIN common USING (code) GROUP BY code, name)
        -- any_value skips a blank name. A code without any name is its own name.
        SELECT code, coalesce(any_value(name ORDER BY uses DESC, name), code) AS chosen_name
        FROM names GROUP BY code ORDER BY chosen_name, code
    """).fetchall()
    return [Entry(code=code, name=name) for code, name in rows]


def build_catalog(con: duckdb.DuckDBPyConnection) -> Catalog:
    """Return the diagnoses, drugs and listed tests of at least 10 patients, without any counts."""
    drugs = con.execute(f"""
        SELECT ingredient FROM first_drug_use
        GROUP BY ingredient HAVING count(DISTINCT patient_key) >= {MIN_GROUP} ORDER BY ingredient
    """).fetchall()
    units = dict(con.execute("SELECT loinc_code, any_value(unit) FROM labs WHERE test_listed GROUP BY 1").fetchall())
    tests = common_codes(con, "SELECT patient_key, loinc_code AS code, test_name AS name FROM labs WHERE test_listed")
    return Catalog(
        diagnoses=common_codes(con, "SELECT patient_key, snomed_code AS code, name FROM diagnoses"),
        drugs=[drug for (drug,) in drugs],
        tests=[LabTest(code=test.code, name=test.name, unit=units[test.code]) for test in tests],
    )
