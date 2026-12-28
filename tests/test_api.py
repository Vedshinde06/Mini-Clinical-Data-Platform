"""Tests for the query API and the serve command. Every test has its own copy of a release. All data is made up."""

import json
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import duckdb
import httpx
import pytest
from fastapi.testclient import TestClient

from clinic import cli, guard
from clinic.api import create_app
from clinic.catalog import build_catalog
from clinic.errors import InputError
from clinic.guard import REFUSAL
from clinic.sample_data import condition, lab
from conftest import QUESTION_FILE

RESEARCH = json.loads(QUESTION_FILE.read_text(encoding="utf-8"))
REFUSED = {"status": "refused", "count": None, "message": REFUSAL}
NO_ANSWER = {"detail": "The question could not be answered."}


@pytest.fixture
def out(published, tmp_path):
    """An output folder with a copy of the shared release, because the API writes in its log."""
    return Path(shutil.copytree(published.out, tmp_path / "out"))


@pytest.fixture
def client(out):
    """A client of a running app, which stops at the end of the test."""
    with TestClient(create_app(out)) as running:
        yield running


def read_log(out, sql):
    """Return the rows that a query finds in the operator's log."""
    with closing(sqlite3.connect(out / "private" / "queries.sqlite")) as log:
        return log.execute(sql).fetchall()


def count_logged(out):
    """Return how many questions the operator's log holds."""
    return read_log(out, "SELECT count(*) FROM queries")[0][0]


def post(client, body):
    """Send a body exactly as written."""
    return client.post("/count", content=body, headers={"content-type": "application/json"})


# Answers

def test_count(client):
    reply = client.post("/count", json={"diagnosis": "59621000"})
    assert reply.json() == {"status": "ok", "count": 15, "message": None}


def test_same_answer_as_run(client, published):
    assert client.post("/count", json=RESEARCH).json()["count"] == published.result.answer.count == 21


def test_first_question_close_to_the_research_question_is_refused(client, out):
    close = {**RESEARCH, "lab": {**RESEARCH["lab"], "op": ">="}}                   # 3 patients more than run answered
    assert client.post("/count", json=close).json() == REFUSED
    assert read_log(out, "SELECT outcome, rule FROM queries") == [("answered", None), ("refused", "too_close")]


def test_refusals_look_identical(client, out):
    replies = [client.post("/count", json=question) for question in (
        {"diagnosis": "no-such-code"},
        {"diagnosis": "999999"},                                                   # one patient
        {"lab": {"code": "4548-4", "op": ">", "value": 1000}},                     # impossible
        {"diagnosis": "a\0b"},
        {**RESEARCH, "age_at_first_drug": None},                                   # one patient more than run answered
    )]
    assert [(reply.status_code, reply.json()) for reply in replies] == [(200, REFUSED)] * 5
    assert len({(reply.content, str(reply.headers)) for reply in replies}) == 1
    assert read_log(out, "SELECT rule FROM queries WHERE id > 1") == [("under_10",)] * 4 + [("too_close",)]


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_twenty_questions_at_the_same_time(client, out):
    kinds = [(RESEARCH, 21), ({"diagnosis": "59621000"}, 15), ({"drug": "amlodipine"}, 15),
             ({"diagnosis": "999999"}, None)]
    before = count_logged(out)
    with ThreadPoolExecutor(20) as pool:
        counts = list(pool.map(lambda kind: client.post("/count", json=kind[0]).json()["count"], kinds * 5))
    assert counts == [expected for _, expected in kinds] * 5
    assert count_logged(out) == before + 20


# Bad questions

@pytest.mark.parametrize("body, sent, field", [
    ('{"lab": {"code": "4548-4", "op": ">", "value": NaN}}', "NaN", "lab.value"),
    ('{"lab": {"code": "4548-4", "op": ">", "value": 1e999}}', "1e999", "lab.value"),
    ('{"lab": {"code": "4548-4", "op": ">", "value": true}}', "true", "lab.value"),
    ('{"lab": {"code": "4548-4", "op": ">", "value": "5.7"}}', "5.7", "lab.value"),
    ('{"lab": {"code": "4548-4", "op": "SECRET", "value": 1}}', "SECRET", "lab.op"),
    ('{"drug": "metformin", "age_at_first_drug": {"min": 98765432109876543210}}', "98765", "age_at_first_drug.min"),
    ('{"drug": "metformin", "age_at_first_drug": {"min": NaN}}', "NaN", "age_at_first_drug.min"),
    ('{"drug": "metformin", "age_at_first_drug": {"min": true}}', "true", "age_at_first_drug.min"),
    ('{"drug": "metformin", "age_at_first_drug": {"max": "18"}}', "18", "age_at_first_drug.max"),
    ('{"drug": "metformin", "age_at_first_drug": {"min": 41, "max": 40}}', "41", "age_at_first_drug"),
    ('{"diagnosis": NaN}', "NaN", "diagnosis"),
    ('{"diagnosis": "\\ud800"}', "ud800", "diagnosis"),                            # half of a character
    ('{"drug": "\\ud800"}', "ud800", "drug"),
    ('{"lab": {"code": "\\ud800", "op": ">", "value": 1}}', "ud800", "lab.code"),
    ('{"\\ud800": 1}', "ud800", "question"),
    ('{"diagnosis": "59621000", "SECRET": "x"}', "SECRET", "question"),            # an unknown field
    ('{"diagnosis": "' + "7" * 101 + '"}', "777", "diagnosis"),
    ('{"diagnosis": SECRET}', "SECRET", "question"),                               # not JSON
    ('["SECRET"]', "SECRET", "question"),
    ('"SECRET"', "SECRET", "question"),
    ("{}", "{}", "question"),
    ("", None, "question"),
    ("null", "null", "question"),
])
def test_bad_question_is_explained_but_not_repeated(client, out, body, sent, field):
    before = count_logged(out)
    reply = post(client, body)
    assert reply.status_code == 422
    assert [set(mistake) for mistake in reply.json()["detail"]] == [{"field", "message"}]
    assert reply.json()["detail"][0]["field"] == field
    assert sent is None or sent not in reply.text
    assert count_logged(out) == before


def test_reversed_age_range_has_a_clear_message(client):
    reply = client.post("/count", json={**RESEARCH, "age_at_first_drug": {"min": 41, "max": 40}})
    [mistake] = reply.json()["detail"]
    assert reply.status_code == 422 and mistake["message"].endswith("min must not be above max.")


@pytest.mark.parametrize("body", [b"\xff\xfeSECRET", b'{"diagnosis": "SECRET"}' * 2, b"[" * 100_000],
                         ids=["not text", "two questions", "very deep"])
def test_unreadable_body(client, body):
    reply = post(client, body)
    assert reply.status_code in (400, 422) and "SECRET" not in reply.text


def test_body_that_is_not_sent_as_json(client):
    reply = client.post("/count", content='{"diagnosis": "SECRET"}', headers={"content-type": "text/plain"})
    assert reply.status_code == 422 and "SECRET" not in reply.text


def test_failing_database(client, monkeypatch, capsys):
    def boom(*arguments):
        raise duckdb.Error("row: SECRET")

    with monkeypatch.context() as patch:
        patch.setattr(guard, "matching_patients", boom)
        reply = client.post("/count", json=RESEARCH)
    assert (reply.status_code, reply.json()) == (500, NO_ANSWER)
    printed = "".join(capsys.readouterr())
    assert "Error" in printed and "SECRET" not in printed and "Traceback" not in printed
    assert client.post("/count", json=RESEARCH).json()["count"] == 21              # it still works afterwards


def test_failing_log(client, out, capsys):
    with closing(sqlite3.connect(out / "private" / "queries.sqlite")) as log:
        log.execute("DROP TABLE queries")
    reply = client.post("/count", json=RESEARCH)
    assert (reply.status_code, reply.json()) == (500, NO_ANSWER)                   # no answer without a log
    printed = "".join(capsys.readouterr())
    assert "OperationalError" in printed and "queries" not in printed


# The catalog

def test_catalog(client):
    catalog = client.get("/catalog").json()
    assert set(catalog) == {"diagnoses", "drugs", "tests"}
    assert catalog["diagnoses"] == [{"code": "44054006", "name": "Diabetes"},
                                    {"code": "59621000", "name": "Hypertension"}]
    assert catalog["drugs"] == ["amlodipine", "metformin"]
    assert {entry["code"] for entry in catalog["tests"]} == {"4548-4", "8480-6", "8462-4"}
    assert "999999" not in str(catalog) and "PT-" not in str(catalog)


def test_catalog_gives_every_code_one_name_and_no_counts(make_released):
    released = make_released({
        "conditions": [
            *(condition(n, CODE="X9", DESCRIPTION="Nine patients") for n in range(1, 10)),
            condition(9, CODE="X9", DESCRIPTION="Nine patients", START="2013-01-01"),             # 10 rows
            *(condition(n, CODE="X10", DESCRIPTION="Rare name") for n in range(1, 5)),            # 4 and 6 patients
            *(condition(n, CODE="X10", DESCRIPTION="Usual name") for n in range(5, 11)),
            *(condition(n, CODE="X12", DESCRIPTION="Name B" if n % 2 else "Name A") for n in range(1, 13)),
            *(condition(n, CODE="X13", DESCRIPTION="") for n in range(1, 14)),
        ],
        "observations": [lab(n, CODE="0000-0") for n in range(1, 16)],                            # not a listed test
    })
    with released.cursor() as cursor:
        cursor.execute("USE release")
        catalog = build_catalog(cursor).model_dump()
    names = {entry["code"]: entry["name"] for entry in catalog["diagnoses"]}
    assert "X9" not in names and "0000-0" not in str(catalog)
    assert (names["X10"], names["X12"], names["X13"]) == ("Usual name", "Name A", "X13")
    for entries in (catalog["diagnoses"], catalog["tests"]):
        assert len({entry["code"] for entry in entries}) == len(entries)
        assert {type(value) for entry in entries for value in entry.values()} == {str}
    assert {type(drug) for drug in catalog["drugs"]} == {str}


# Starting and stopping

def test_no_release(tmp_path):
    with pytest.raises(InputError, match="Use the run command first."):
        create_app(tmp_path)


def test_files_are_closed_and_the_log_is_kept(out):
    before = count_logged(out)
    for _ in range(2):
        with TestClient(create_app(out)) as client:
            client.post("/count", json=RESEARCH)
        (out / "release").rename(out / "moved")                    # Windows refuses this while a file in it is open
        (out / "moved").rename(out / "release")
    assert count_logged(out) == before + 2


def test_docs_offer_the_research_question(client):
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    body = schema["paths"]["/count"]["post"]["requestBody"]["content"]["application/json"]
    assert body["schema"]["examples"] == [RESEARCH]
    assert "small group" in schema["info"]["description"]
    assert all(each["description"] for path in schema["paths"].values() for each in path.values())


def free_port():
    """Return a port that no program uses."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        return listener.getsockname()[1]


def test_serve(out):
    port = free_port()
    command = [sys.executable, "-m", "clinic", "serve", "--out", str(out), "--port", str(port)]
    project = Path(cli.__file__).parent.parent
    with subprocess.Popen(command, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as server:
        try:
            address = re.search(r"http://\S+", server.stdout.readline())[0]
            assert address == f"http://127.0.0.1:{port}/docs"
            reply = httpx.post(f"http://127.0.0.1:{port}/count?SECRET", json=RESEARCH)
        finally:
            server.terminate()
        assert reply.json()["count"] == 21
        assert "SECRET" not in server.stdout.read()                # requests are not printed


def test_serve_uses_the_port_of_the_host(monkeypatch):
    monkeypatch.delenv("PORT", raising=False)
    assert (cli.read_arguments(["serve"]).host, cli.read_arguments(["serve"]).port) == ("127.0.0.1", 8000)
    monkeypatch.setenv("PORT", "8080")                             # Cloud Run sets this
    assert cli.read_arguments(["serve"]).port == 8080
    assert cli.read_arguments(["serve", "--port", "9000"]).port == 9000


def test_serve_on_a_port_in_use(out, capsys):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        assert cli.main(["serve", "--out", str(out), "--port", str(port)]) == 1
    printed = "".join(capsys.readouterr())
    assert str(port) in printed and "--port" in printed and "Error" not in printed


def test_serve_before_the_first_run(tmp_path, capsys):
    assert cli.main(["serve", "--out", str(tmp_path), "--port", str(free_port())]) == 1
    assert "Use the run command first." in capsys.readouterr().err
