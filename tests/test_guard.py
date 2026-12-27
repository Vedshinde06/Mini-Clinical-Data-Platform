"""Tests for the Gate. All data is made up."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import duckdb
import pytest

from clinic.guard import REFUSAL, Gate
from clinic.privacy import export_release
from clinic.query import Question
from clinic.sample_data import condition, lab

HYPERTENSION = Question(diagnosis="59621000")                 # 15 patients


@pytest.fixture
def open_gate(tmp_path):
    """A function that exports a release and opens a fresh Gate on it. The log is queries.sqlite in tmp_path."""
    opened = []

    def make(released):
        export_release(released, tmp_path / "research.duckdb")
        con = duckdb.connect(str(tmp_path / "research.duckdb"), read_only=True)
        gate = Gate(con, tmp_path / "queries.sqlite")
        opened.extend([gate, con])
        return gate

    yield make
    for each in opened:
        each.close()


@pytest.fixture
def gate(open_gate, released):
    """A fresh Gate on the plain sample."""
    return open_gate(released)


@pytest.fixture
def gate_with(open_gate, make_released):
    """A fresh Gate on the sample plus code X9 on 9 patients, X10 on 10, and an unlisted lab test on 15."""
    return open_gate(make_released({
        "conditions": [condition(n, CODE=f"X{size}") for size in (9, 10) for n in range(1, size + 1)],
        "observations": [lab(n, CODE="0000-0") for n in range(1, 16)],
    }))


@pytest.fixture
def read_log(tmp_path):
    """A function that runs one query on the operator's log."""

    def read(sql):
        log = sqlite3.connect(tmp_path / "queries.sqlite")
        rows = log.execute(sql).fetchall()
        log.close()
        return rows

    return read


def is_refusal(answer):
    """Whether the answer is the one reply that every refused question gets."""
    return (answer.status, answer.count, answer.message) == ("refused", None, REFUSAL)


def test_gate(gate):
    answer = gate.ask(HYPERTENSION)
    assert (answer.status, answer.count, answer.message) == ("ok", 15, None)
    for code in ("999999", "no-such-code", "' OR 1=1 --"):
        assert is_refusal(gate.ask(Question(diagnosis=code)))


def test_refusal_text():
    assert REFUSAL == "Refused: this answer could reveal a small group."


def test_limit_is_exactly_10(gate_with):
    assert is_refusal(gate_with.ask(Question(diagnosis="X9")))
    assert gate_with.ask(Question(diagnosis="X10")).count == 10


@pytest.mark.parametrize("code", ["0000-0", "no-such-test"])                    # unlisted, unknown
def test_lab_test_we_do_not_know_is_refused(gate_with, code):
    assert is_refusal(gate_with.ask(Question(lab={"code": code, "op": ">", "value": 0})))


def test_log_keeps_the_reason_and_the_patients(gate, read_log):
    gate.ask(HYPERTENSION)
    gate.ask(Question(diagnosis="999999"))
    assert read_log("SELECT id, outcome, rule FROM queries") == [(1, "answered", None), (2, "refused", "under_10")]
    assert read_log("SELECT query_id, count(DISTINCT patient_key) FROM answered_patients GROUP BY 1") == [(1, 15)]
    [(question, asked_at)] = read_log("SELECT question, asked_at FROM queries WHERE id = 1")
    assert Question.model_validate_json(question) == HYPERTENSION and asked_at.startswith("20")


def test_log_survives_a_restart(gate, tmp_path, read_log):
    gate.ask(HYPERTENSION)
    gate.close()
    reopened = Gate(gate.con, tmp_path / "queries.sqlite")
    reopened.ask(HYPERTENSION)
    reopened.close()
    assert read_log("SELECT id, outcome FROM queries") == [(1, "answered"), (2, "answered")]


def test_questions_can_come_from_several_threads(gate, read_log):
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(gate.ask, [HYPERTENSION] * 16))
    assert [answer.count for answer in answers] == [15] * 16
    assert read_log("SELECT count(*) FROM queries") == [(16,)]
    assert read_log("SELECT count(*) FROM answered_patients") == [(16 * 15,)]
