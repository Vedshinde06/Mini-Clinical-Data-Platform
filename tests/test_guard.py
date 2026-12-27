"""Tests for the Gate. All data is made up."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import duckdb
import pytest

from clinic.guard import REFUSAL, Gate
from clinic.privacy import export_release
from clinic.query import Question
from clinic.sample_data import condition, lab

HYPERTENSION = Question(diagnosis="59621000")                 # 15 patients
GROUPS = {                                                    # code: the first and last of its patients
    "X9": (1, 9), "X10": (1, 10), "X20": (1, 20), "X24": (1, 24), "X29": (1, 29), "X30": (1, 30), "X34": (1, 34),
    "X35": (1, 35), "X40": (1, 40),
    "SAME AS X20": (1, 20), "MOVED BY 2": (3, 22), "MOVED BY 4": (5, 24), "MOVED BY 5": (6, 25),
}


def q(code):
    """Return a question about one diagnosis."""
    return Question(diagnosis=code)


@pytest.fixture
def open_gate(tmp_path):
    """A function that opens a Gate on a release, exported on first use. Every Gate uses the log in tmp_path."""
    opened = []

    def make(released):
        if not (tmp_path / "research.duckdb").exists():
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


@pytest.fixture(scope="module")
def released_groups(make_released):
    """The sample plus the codes in GROUPS, and an unlisted lab test on 15 patients."""
    return make_released({
        "conditions": [condition(n, CODE=code) for code, (first, last) in GROUPS.items()
                       for n in range(first, last + 1)],
        "observations": [lab(n, CODE="0000-0") for n in range(1, 16)],
    })


@pytest.fixture
def reopen(open_gate, released_groups):
    """A function that opens one more Gate on the codes in GROUPS, with the same log."""
    return lambda: open_gate(released_groups)


@pytest.fixture
def gate_with(reopen):
    """A fresh Gate on the codes in GROUPS."""
    return reopen()


@pytest.fixture
def read_log(tmp_path):
    """A function that runs one query on the operator's log."""

    def read(sql):
        with closing(sqlite3.connect(tmp_path / "queries.sqlite")) as log:
            return log.execute(sql).fetchall()

    return read


@pytest.fixture
def read_groups(read_log):
    """A function that returns the size of every stored group, by the number of its question. 0 is everyone."""
    return lambda: dict(read_log("SELECT query_id, count(DISTINCT patient_key) FROM answered_patients GROUP BY 1"))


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


def test_log_keeps_the_reason_and_the_patients(gate, read_log, read_groups):
    gate.ask(HYPERTENSION)
    gate.ask(Question(diagnosis="999999"))
    assert read_log("SELECT id, outcome, rule FROM queries") == [(1, "answered", None), (2, "refused", "under_10")]
    assert read_groups() == {0: 44, 1: 15}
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
    assert read_log("SELECT count(*) FROM answered_patients") == [(44 + 15,)]        # everyone, and one group once


# The query guard

def test_close_groups_are_refused(gate_with, read_log):
    assert gate_with.ask(q("X20")).count == 20
    assert is_refusal(gate_with.ask(q("X24")))                                  # 4 apart
    assert gate_with.ask(q("X10")).count == 10                                  # exactly 10 apart is allowed
    assert gate_with.ask(q("X20")).count == 20                                  # the same question again
    assert read_log("SELECT rule FROM queries") == [(None,), ("too_close",), (None,), (None,)]


@pytest.mark.parametrize("first, second, answered", [
    ("X20", "X29", False), ("X29", "X20", False),                               # 9 apart
    ("X20", "X30", True), ("X30", "X20", True),                                 # 10 apart
    ("X20", "MOVED BY 2", False), ("X20", "MOVED BY 4", False),                 # the same size, 4 and 8 apart
    ("X20", "MOVED BY 5", True),                                                # the same size, 10 apart
])
def test_limit_is_exactly_10_patients_apart(gate_with, first, second, answered):
    assert gate_with.ask(q(first)).status == "ok"
    assert gate_with.ask(q(second)).status == ("ok" if answered else "refused")


@pytest.mark.parametrize("code, answered", [("X40", False), ("X35", False), ("X34", True)])
def test_everyone_counts_as_answered(gate_with, code, answered):                # all but 4, 9 and 10 of 44
    assert gate_with.ask(q(code)).status == ("ok" if answered else "refused")


def test_everyone_is_stored_once_before_the_first_question(gate_with, reopen, read_log):
    reopen()
    assert read_log("SELECT query_id, count(*) FROM answered_patients GROUP BY 1") == [(0, 44)]
    assert read_log("SELECT count(*) FROM queries") == [(0,)]                   # nobody asked for everyone


def test_log_without_everyone_gets_it(gate_with, reopen, tmp_path):
    with closing(sqlite3.connect(tmp_path / "queries.sqlite")) as log, log:
        log.execute("DELETE FROM answered_patients")
    assert is_refusal(reopen().ask(q("X40")))


def test_every_earlier_answer_counts(gate_with):
    assert [gate_with.ask(q(code)).status for code in ("X10", "X20", "X34")] == ["ok"] * 3
    assert is_refusal(gate_with.ask(q("X24")))                                  # far from the last answer, not from X20


def test_refused_questions_are_not_remembered(gate_with, read_groups):
    gate_with.ask(q("X20"))
    assert is_refusal(gate_with.ask(q("X24")))
    assert gate_with.ask(q("X30")).count == 30                                  # 6 from X24, which was never answered
    assert read_groups() == {0: 44, 1: 20, 3: 30}


def test_another_question_with_the_same_patients_is_answered(gate_with, read_log, read_groups):
    assert [gate_with.ask(q(code)).count for code in ("X20", "SAME AS X20")] == [20, 20]
    assert read_log("SELECT id, outcome FROM queries") == [(1, "answered"), (2, "answered")]
    assert read_groups() == {0: 44, 1: 20}                                      # stored once


def test_history_survives_a_restart(reopen):
    first = reopen()
    first.ask(q("X20"))
    first.close()
    assert is_refusal(reopen().ask(q("X24")))


def test_two_gates_share_their_answers(reopen):
    first, second = reopen(), reopen()                                          # both open before the first question
    assert first.ask(q("X20")).count == 20
    assert is_refusal(second.ask(q("X24")))


def test_second_gate_waits_until_the_first_answer_is_saved(reopen, monkeypatch):
    first, second = reopen(), reopen()
    broken_rule = first.broken_rule
    with ThreadPoolExecutor(1) as pool:
        waiting = []

        def ask_the_other_gate_now(*arguments):
            waiting.append(pool.submit(second.ask, q("X24")))
            time.sleep(0.3)                                                     # enough for an answer without waiting
            return broken_rule(*arguments)

        monkeypatch.setattr(first, "broken_rule", ask_the_other_gate_now)       # after comparing, before saving
        assert first.ask(q("X20")).count == 20
        assert is_refusal(waiting[0].result())


def test_two_gates_never_answer_both_halves_of_a_pair(reopen, read_groups):
    gates = [reopen(), reopen()]
    questions = [(gates[n % 2], q("X20" if n % 4 < 2 else "X24")) for n in range(32)]          # both, on both Gates
    with ThreadPoolExecutor(16) as pool:
        counts = set(pool.map(lambda pair: pair[0].ask(pair[1]).count, questions))
    assert counts in ({20, None}, {24, None})
    assert len(read_groups()) == 2                                              # everyone and one of the two


def test_no_answer_if_the_patients_cannot_be_stored(gate_with, read_log, read_groups):
    gate_with.log.execute("CREATE TEMP TRIGGER broken BEFORE INSERT ON answered_patients "
                          "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(sqlite3.Error):
        gate_with.ask(q("X20"))
    assert read_log("SELECT count(*) FROM queries") == [(0,)] and read_groups() == {0: 44}
    gate_with.log.execute("DROP TRIGGER broken")
    assert gate_with.ask(q("X24")).count == 24                                  # X20 was never answered


def test_no_answer_if_the_log_cannot_be_saved(gate_with, tmp_path, read_groups):
    gate_with.log.execute("PRAGMA busy_timeout = 0")                            # do not wait for the reader below
    with closing(sqlite3.connect(tmp_path / "queries.sqlite")) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM answered_patients").fetchall()            # now only the commit can fail
        with pytest.raises(sqlite3.OperationalError):
            gate_with.ask(q("X20"))
    assert read_groups() == {0: 44}
    assert gate_with.ask(q("X24")).count == 24
