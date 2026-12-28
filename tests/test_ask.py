"""Tests for /codes and /ask. The language model is always mocked, and all data is made up."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from clinic import ask
from clinic.api import ASK_IS_OFF, ASKS_PER_MINUTE, LONGEST_QUESTION, create_app
from clinic.ask import Draft, RateLimit, lost_words, read_terms
from clinic.catalog import build_catalog
from clinic.sample_data import condition
from conftest import CONFIG, QUESTION_FILE

RESEARCH = json.loads(QUESTION_FILE.read_text(encoding="utf-8"))
RESEARCH_TEXT = ("How many patients aged 18 or over when they started metformin, with type 2 diabetes, had at least one "
                 "HbA1c above 5.7% after their first metformin date?")
EMPTY = {"diagnosis": None, "drug": None, "age_at_first_drug": None, "lab": None, "unsupported": []}
HBA1C = {"test": "HbA1c", "op": ">", "value": 7, "unit": None, "when": "any"}
RESEARCH_DRAFT = {**EMPTY, "diagnosis": "type 2 diabetes", "drug": "metformin",
                  "age_at_first_drug": {"min": 18, "max": None},
                  "lab": {"test": "HbA1c", "op": ">", "value": 5.7, "unit": "%", "when": "after_first_drug"}}


@pytest.fixture
def client(published, tmp_path, monkeypatch):
    """A client of a running app with a key."""
    monkeypatch.setenv("GROQ_API_KEY", "test-key\r\n")                         # a pasted key may end with a new line
    out = Path(shutil.copytree(published.out, tmp_path / "out"))
    with TestClient(create_app(out)) as running:
        yield running


@pytest.fixture
def model(monkeypatch):
    """A stand-in for Groq. It gives the replies in turn, and repeats the last one. It keeps what was sent."""

    class Model:
        replies, sent = [], []

        def says(self, *replies):
            """Set the replies: a draft, a text, a status code or an error."""
            self.replies, self.sent = list(replies), []

        def post(self, url, **request):
            """Take the place of httpx.post."""
            self.sent.append(request)
            reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
            if isinstance(reply, Exception):
                raise reply
            status = reply if isinstance(reply, int) else 200
            content = reply if isinstance(reply, str) else json.dumps(reply)
            return httpx.Response(status, request=httpx.Request("POST", url),
                                  json={"choices": [{"message": {"content": content}}]})

    model = Model()
    monkeypatch.setattr(ask.httpx, "post", model.post)
    return model


def send(client, text):
    """Ask a question in words."""
    return client.post("/ask", json={"question": text})


# /codes

def test_codes(client):
    found = client.get("/codes", params={"q": "diab"}).json()
    assert found == {"diagnoses": [{"code": "44054006", "name": "Diabetes"}], "drugs": [], "tests": []}
    [test] = client.get("/codes?q=4548-4").json()["tests"]
    assert test == {"code": "4548-4", "name": "Hemoglobin A1c/Hemoglobin.total in Blood", "unit": "%"}
    assert client.get("/codes?q=METFOR").json()["drugs"] == ["metformin"]
    assert client.get("/codes").json() == client.get("/catalog").json()


def test_codes_of_small_groups_look_unknown(client):
    nothing = {"diagnoses": [], "drugs": [], "tests": []}
    assert [client.get("/codes", params={"q": q}).json() for q in ("rare", "999999", "no-such-code")] == [nothing] * 3
    assert client.get("/codes", params={"q": "x" * 101}).status_code == 422


# /ask: from words to filters

def test_research_question(client, model):
    model.says(RESEARCH_DRAFT)
    reply = send(client, RESEARCH_TEXT).json()
    assert reply["status"] == "ready" and reply["filters"] == RESEARCH
    assert reply["readback"] == (
        "Count the patients who were ever diagnosed with Diabetes (SNOMED 44054006), and were ever prescribed metformin, "
        "and were aged 18 or over when they were first prescribed metformin, and had at least one result above 5.7 % for "
        "Hemoglobin A1c/Hemoglobin.total in Blood (LOINC 4548-4) on a later day than their first metformin.")
    assert client.post("/count", json=reply["filters"]).json()["count"] == 21       # the person confirms by sending them


def test_nothing_is_counted_or_logged(client, model, tmp_path):
    model.says(RESEARCH_DRAFT)
    assert "21" not in send(client, RESEARCH_TEXT).text
    with closing(sqlite3.connect(tmp_path / "out" / "private" / "queries.sqlite")) as log:
        assert log.execute("SELECT count(*) FROM queries").fetchall() == [(1,)]        # the one of run


def test_only_the_question_is_sent(client, model):
    model.says(RESEARCH_DRAFT)
    send(client, RESEARCH_TEXT)
    [request] = model.sent
    assert [message["content"] for message in request["json"]["messages"]] == [ask.PROMPT, RESEARCH_TEXT]
    assert request["json"]["temperature"] == 0 and request["timeout"] == ask.TIMEOUT
    assert request["headers"] == {"Authorization": "Bearer test-key"}
    assert "PT-" not in str(request) and "44054006" not in str(request)


def test_schema_follows_the_rules_of_strict_mode():
    schema = Draft.model_json_schema()
    for part in (schema, *schema["$defs"].values()):
        assert part["additionalProperties"] is False and set(part["required"]) == set(part["properties"])


@pytest.mark.parametrize("text, draft, expected", [
    ("How many patients took metformin?", {"drug": "metformin"}, {"drug": "metformin"}),
    ("patients aged over 65 when they started metformin",
     {"drug": "metformin", "age_at_first_drug": {"min": 66, "max": None}},
     {"drug": "metformin", "age_at_first_drug": {"min": 66}}),
    ("HbA1c of 7 or more", {"lab": {**HBA1C, "op": ">="}},
     {"lab": {"code": "4548-4", "op": ">=", "value": 7.0, "when": "any"}}),
    ("systolic blood pressure above 140 mmHg",
     {"lab": {**HBA1C, "test": "systolic blood pressure", "value": 140, "unit": "mmHg"}},
     {"lab": {"code": "8480-6", "op": ">", "value": 140.0, "when": "any"}}),
    ("How many have 59621000?", {"diagnosis": "59621000"}, {"diagnosis": "59621000"}),
])
def test_other_questions(client, model, text, draft, expected):
    model.says({**EMPTY, **draft})
    assert send(client, text).json()["filters"] == expected


# /ask: a condition is never dropped

@pytest.mark.parametrize("text, draft, named", [
    ("How many women with diabetes?", {"diagnosis": "diabetes"}, ["women"]),
    ("diabetes without hypertension", {"diagnosis": "diabetes"}, ["without", "hypertension"]),
    ("diabetes or hypertension", {"diagnosis": "diabetes"}, ["or", "hypertension"]),
    ("severe diabetes for 5 years", {"diagnosis": "diabetes"}, ["severe", "5", "years"]),
    ("more than one HbA1c above 7", {"lab": HBA1C}, ["more", "than", "one"]),
    ("at least 2 HbA1c above 7", {"lab": HBA1C}, ["2"]),
    ("HbA1c between 7 and 9", {"lab": {**HBA1C, "op": ">="}}, ["9"]),
    ("HbA1c equal to 7", {"lab": {**HBA1C, "op": ">="}}, ["equal"]),
    ("HbA1c above 7 before metformin", {"drug": "metformin", "lab": HBA1C}, ["before"]),
    ("HbA1c above 7 after metformin", {"drug": "metformin", "lab": HBA1C}, ["after"]),          # the model said "any"
    ("first HbA1c above 7 on metformin", {"drug": "metformin", "lab": HBA1C}, ["first"]),
    ("metformin with HbA1c above 7 at start", {"drug": "metformin", "lab": HBA1C}, ["at"]),
    ("average HbA1c above 7", {"lab": HBA1C}, ["average"]),
    ("high HbA1c above 7%", {"lab": HBA1C}, ["high", "%"]),
    ("names of patients with diabetes", {"diagnosis": "diabetes"}, ["names"]),
    ("diabetes in Boston", {"diagnosis": "diabetes", "unsupported": ["in Boston"]}, ["in Boston"]),   # the model says so
    ("diabetes; DROP TABLE patients", {"diagnosis": "diabetes"}, ["drop", "table"]),
])
def test_lost_condition_is_named(client, model, text, draft, named):
    model.says({**EMPTY, **draft})
    reply = send(client, text).json()
    assert reply["status"] == "refused" and "filters" not in reply and reply["unsupported"] == named


def test_unit_of_another_kind_is_refused(client, model):
    model.says({**EMPTY, "lab": {**HBA1C, "value": 53, "unit": "mmol/mol"}})
    reply = send(client, "HbA1c above 53 mmol/mol").json()
    assert reply["status"] == "refused" and reply["unsupported"] == ["mmol/mol"] and "in %" in reply["message"]


@pytest.mark.parametrize("text, draft, message", [
    ("How many patients are there?", {}, "Use at least one filter."),
    ("diabetes, aged over 65", {"diagnosis": "diabetes", "age_at_first_drug": {"min": 66, "max": None}}, "need a drug"),
    ("aged over 95 on metformin", {"drug": "metformin", "age_at_first_drug": {"min": 96, "max": None}}, "equal to 90"),
])
def test_filters_that_cannot_be_counted(client, model, text, draft, message):
    model.says({**EMPTY, **draft})
    reply = send(client, text).json()
    assert reply["status"] == "refused" and message in reply["message"]


# /ask: terms and codes

def test_several_codes_give_a_choice(client, model):
    model.says({**EMPTY, "lab": {**HBA1C, "test": "blood pressure", "value": 90}})
    reply = send(client, "blood pressure above 90").json()
    assert reply["status"] == "choose" and "filters" not in reply
    [choice] = reply["choices"]
    assert (choice["filter"], choice["term"]) == ("lab", "blood pressure")
    assert {option["code"] for option in choice["options"]} == {"8462-4", "8480-6"}


@pytest.mark.parametrize("term, options", [("metfromin", ["metformin"]), ("aspirin", []), ("rare", [])])
def test_no_code_gives_similar_names(client, model, term, options):
    model.says({**EMPTY, "drug": term})
    [choice] = send(client, f"patients on {term}").json()["choices"]
    assert [option["code"] for option in choice["options"]] == options


def test_rare_diagnosis_looks_unknown(client, model):
    replies = []
    for term in ("999999", "888888"):                                               # one patient, nobody
        model.says({**EMPTY, "diagnosis": term})
        replies.append(send(client, f"patients with {term}").text.replace(term, "?"))
    assert replies[0] == replies[1]


def test_diabetes_is_not_every_diagnosis_with_that_word(make_released):
    released = make_released({"conditions": [condition(n, CODE="X", DESCRIPTION="Neuropathy due to type 2 diabetes")
                                             for n in range(1, 12)]})
    with released.cursor() as cursor:
        cursor.execute("USE release")
        catalog = build_catalog(cursor)
    terms = read_terms(CONFIG / "terms.csv")
    assert [entry.code for entry in ask.find_term(catalog, terms, "diagnosis", "Type 2 diabetes")] == ["44054006"]
    assert [entry.code for entry in ask.find_term(catalog, terms, "diagnosis", "neuropathy")] == ["X"]


# /ask: the model fails or invents something

@pytest.mark.parametrize("bad", [
    httpx.ReadTimeout("SECRET"), 500, 429, "not JSON SECRET", {**EMPTY, "sql": "SELECT 1"}, {"drug": "metformin"},
    {**EMPTY, "drug": "insulin"},                                                   # not in the question
    {**EMPTY, "drug": ""},
    {**EMPTY, "drug": "metformin", "age_at_first_drug": {"min": 40, "max": None}},  # a number that nobody wrote
], ids=str)
def test_one_retry(client, model, bad, capsys):
    model.says(bad, {**EMPTY, "drug": "metformin"})
    assert send(client, "patients on metformin").json()["filters"] == {"drug": "metformin"}
    model.says(bad)
    reply = send(client, "patients on metformin")
    assert reply.status_code == 502 and len(model.sent) == 2
    assert "SECRET" not in reply.text + "".join(capsys.readouterr())


# /ask: limits

def test_without_a_key_everything_else_works(client, model, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", " ")
    reply = send(client, RESEARCH_TEXT)
    assert (reply.status_code, reply.json()) == (503, {"detail": ASK_IS_OFF}) and model.sent == []
    assert client.post("/count", json=RESEARCH).json()["count"] == 21
    assert client.get("/codes?q=metformin").json()["drugs"] == ["metformin"]


@pytest.mark.parametrize("text", ["How old is 000-00-0001?", "diagnoses of 1D604DA9-9A81-4BA9-80C2-DE3375D59B40",
                                  "show PT-0123456789abcdef"])
def test_identity_is_not_sent(client, model, text):
    model.says(EMPTY)
    assert send(client, text).json()["status"] == "refused" and model.sent == []


def test_long_question_is_not_sent(client, model):
    model.says(EMPTY)
    assert send(client, "x" * (LONGEST_QUESTION + 1)).status_code == 422
    assert send(client, "").status_code == 422 and model.sent == []


def test_too_many_questions(client, model):
    model.says({**EMPTY, "drug": "metformin"})
    codes = [send(client, "patients on metformin").status_code for _ in range(ASKS_PER_MINUTE + 1)]
    assert codes == [200] * ASKS_PER_MINUTE + [429] and len(model.sent) == ASKS_PER_MINUTE
    assert client.post("/count", json=RESEARCH).status_code == 200


def test_rate_limit_ends_after_a_minute(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(ask.time, "monotonic", lambda: now[0])
    limit = RateLimit(2)
    assert [limit.allow() for _ in range(3)] == [True, True, False]
    now[0] += 60
    assert limit.allow()


@pytest.mark.parametrize("text", [
    "18 years or older", "older than 17 years", "over the age of 17", "at least 18 years old", "from 18", "aged 18+",
])
def test_ways_to_write_an_age(text):
    draft = Draft(**{**EMPTY, "drug": "metformin", "age_at_first_drug": {"min": 18, "max": None}})
    assert lost_words(f"patients {text} when they first took metformin", draft) == []
