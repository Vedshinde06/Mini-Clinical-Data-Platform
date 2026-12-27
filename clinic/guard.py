"""The Gate: the only way to get an answer. It gives counts, refuses small groups and keeps a private log."""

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

CREATE_LOG = """
    CREATE TABLE IF NOT EXISTS queries (
        id INTEGER PRIMARY KEY, asked_at TEXT, question TEXT, outcome TEXT, rule TEXT
    );
    CREATE TABLE IF NOT EXISTS answered_patients (query_id INTEGER, patient_key TEXT);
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

    def ask(self, question: Question) -> Answer:
        """Return the number of matching patients, or a refusal. Either way, log it before answering."""
        with self.lock:
            patients = matching_patients(self.con, question)
            rule = self.broken_rule(patients)
            self.record(question, patients, rule)
        if rule:
            return Answer(status="refused", message=REFUSAL)
        return Answer(status="ok", count=len(patients))

    def broken_rule(self, patients: set[str]) -> str | None:
        """Return the name of the rule that forbids an answer, or None if it is safe."""
        return "under_10" if len(patients) < MIN_GROUP else None

    def record(self, question: Question, patients: set[str], rule: str | None) -> None:
        """Log a question. The patients behind an answer are kept too, but never those behind a refusal."""
        with self.log:                                                        # both inserts are saved, or neither
            query_id = self.log.execute(
                "INSERT INTO queries (asked_at, question, outcome, rule) VALUES (?, ?, ?, ?)",
                [datetime.now(timezone.utc).isoformat(), question.model_dump_json(),
                 "refused" if rule else "answered", rule],
            ).lastrowid
            if rule is None:
                self.log.executemany("INSERT INTO answered_patients VALUES (?, ?)",
                                     [(query_id, patient_key) for patient_key in patients])

    def close(self) -> None:
        """Close the log. The database connection belongs to the caller."""
        self.log.close()
