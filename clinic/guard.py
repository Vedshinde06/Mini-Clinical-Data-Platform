"""The Gate: the only way to get an answer. It gives counts, refuses small groups and keeps a private log.

The query guard is part of it. Two counts can be subtracted, so a question is also refused if its patients
are almost the same as those behind an earlier answer.
"""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import duckdb
from pydantic import BaseModel

from clinic.privacy import MIN_GROUP
from clinic.query import Question, matching_patients

REFUSAL = "Refused: this answer could reveal a small group."
EVERYONE = 0                                                   # the query_id of all patients. Questions start at 1.

CREATE_LOG = """
    CREATE TABLE IF NOT EXISTS queries (
        id INTEGER PRIMARY KEY, asked_at TEXT, question TEXT, outcome TEXT, rule TEXT
    );
    CREATE TABLE IF NOT EXISTS answered_patients (
        query_id INTEGER, patient_key TEXT, PRIMARY KEY (query_id, patient_key)
    );
"""

# For every stored group: how many patients are in that group or in the new one, but not in both.
# This is the size of the old group + the size of the new group - 2 * the patients in both.
DIFFERENCES = """
    SELECT count(*) + :new_size - 2 * count(*) FILTER (
        WHERE patient_key IN (SELECT value FROM json_each(:new_patients))
    )
    FROM answered_patients
    GROUP BY query_id
"""


class Answer(BaseModel):
    """What the person asking gets to see. Every refusal looks the same."""

    status: Literal["ok", "refused"]
    count: int | None = None
    message: str | None = None


class Gate:
    """Answers questions on one release. The reason for a refusal goes only to the log."""

    def __init__(self, con: duckdb.DuckDBPyConnection, log_path: Path):
        """Use an open release database, and open the operator's log, which is created on first use."""
        self.con = con
        self.log = sqlite3.connect(log_path, check_same_thread=False)         # safe: the lock lets in one at a time
        self.log.executescript(CREATE_LOG)
        self.lock = threading.Lock()
        self.store_everyone()

    def ask(self, question: Question) -> Answer:
        """Return the number of matching patients, or a refusal. Either way, log it before answering."""
        with self.lock:
            patients = matching_patients(self.con, question)
            with self.log:                                                    # saves everything at the end, or nothing
                self.log.execute("BEGIN IMMEDIATE")                           # other Gates on this log wait here
                differences = self.differences(patients)
                rule = self.broken_rule(patients, differences)
                query_id = self.record(question, rule)
                if rule is None and 0 not in differences:                     # 0: this group is already stored
                    self.store_group(query_id, patients)
        if rule:
            return Answer(status="refused", message=REFUSAL)
        return Answer(status="ok", count=len(patients))

    def differences(self, patients: set[str]) -> list[int]:
        """Return for every group in the history how many patients are in only one of the two groups."""
        values = {"new_size": len(patients), "new_patients": json.dumps(list(patients))}
        return [difference for (difference,) in self.log.execute(DIFFERENCES, values)]

    def broken_rule(self, patients: set[str], differences: list[int]) -> str | None:
        """Return the name of the rule that forbids an answer, or None if it is safe."""
        if len(patients) < MIN_GROUP:
            return "under_10"
        if any(0 < difference < MIN_GROUP for difference in differences):
            return "too_close"
        return None

    def record(self, question: Question, rule: str | None) -> int:
        """Log a question and what became of it. Return its number."""
        return self.log.execute(
            "INSERT INTO queries (asked_at, question, outcome, rule) VALUES (?, ?, ?, ?)",
            [datetime.now(timezone.utc).isoformat(), question.model_dump_json(),
             "refused" if rule else "answered", rule],
        ).lastrowid

    def store_group(self, query_id: int, patients: set[str]) -> None:
        """Add the patients behind an answer to the history. Those behind a refusal are never stored."""
        self.log.executemany("INSERT INTO answered_patients VALUES (?, ?)",
                             [(query_id, patient_key) for patient_key in patients])

    def store_everyone(self) -> None:
        """Start the history with all patients, so a question about everyone except a few is refused too."""
        everyone = {patient_key for (patient_key,) in self.con.execute("SELECT patient_key FROM patients").fetchall()}
        with self.log:
            self.log.execute("BEGIN IMMEDIATE")
            stored = self.log.execute("SELECT 1 FROM answered_patients WHERE query_id = ? LIMIT 1", [EVERYONE])
            if not stored.fetchall():
                self.store_group(EVERYONE, everyone)

    def close(self) -> None:
        """Close the log. The database connection belongs to the caller."""
        self.log.close()
