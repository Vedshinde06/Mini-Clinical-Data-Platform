"""Tests for the run command, publishing and the report. All data is made up."""

import os
import re
import sqlite3
from contextlib import closing

import duckdb
import pytest

from clinic import cli, pipeline
from clinic.check import CheckResult
from clinic.errors import InputError
from clinic.guard import REFUSAL
from clinic.pipeline import publish, run
from clinic.report import EXPLANATIONS
from clinic.sample_data import medication
from conftest import QUESTION_FILE, TEST_KEY, TODAY

RELEASE_FILES = ["report.md", "research.duckdb"]
PUBLISHED = ["private", "release"]
windows_only = pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to rename a folder in use")


@pytest.fixture
def out(tmp_path):
    """The output folder of this test."""
    return tmp_path / "out"


@pytest.fixture
def key_file(tmp_path):
    """A key file for the tests."""
    path = tmp_path / "key.txt"
    path.write_text(TEST_KEY.hex(), encoding="ascii")
    return path


@pytest.fixture
def run_sample(make_sample, out, key_file):
    """A function that runs the pipeline on the sample, with the arguments of make_sample."""
    return lambda *extra, **counted: run(make_sample(*extra, **counted), out, key_file, QUESTION_FILE, TODAY)


@pytest.fixture
def cli_run(make_sample, out, key_file, monkeypatch):
    """A function that uses the run command on the sample and returns the exit code."""
    monkeypatch.setattr(cli, "KEY_FILE", key_file)
    return lambda *arguments, **counted: cli.main(
        ["run", "--data", str(make_sample(**counted)), "--out", str(out), *arguments])


def names(folder):
    """Return the names of everything in a folder."""
    return sorted(path.name for path in folder.iterdir())


def read_report(out):
    """Return the text of the published report."""
    return (out / "release" / "report.md").read_text(encoding="utf-8")


# A successful run

def test_run_publishes(published):
    assert (published.result.published, published.result.answer.count) == (True, 21)
    assert len(published.result.checks) == 7 and all(check.passed for check in published.result.checks)
    assert names(published.out / "release") == RELEASE_FILES
    assert names(published.out) == PUBLISHED                                # no temporary files left
    assert names(published.out / "private") == ["queries.sqlite"]


def test_run_stores_everyone_before_its_answer(published):
    with closing(sqlite3.connect(published.out / "private" / "queries.sqlite")) as log:
        groups = log.execute("SELECT query_id, count(*) FROM answered_patients GROUP BY 1").fetchall()
        assert groups == [(0, 44), (1, 21)]
        assert log.execute("SELECT id, outcome FROM queries").fetchall() == [(1, "answered")]


def test_screen(cli_run, capsys):
    assert cli_run() == 0
    printed, errors = capsys.readouterr()
    steps = re.findall(r"^(\d)/7 [A-Z][a-z ]+ \.\.\. \d+\.\d s$", printed, re.MULTILINE)
    assert steps == list("1234567")
    assert len(re.findall(r"^  [a-z_]+ +pass$", printed, re.MULTILINE)) == 7
    assert "Answer: 21 patients" in printed and errors == ""
    assert not re.search("sample-|Testname|Testfirst|Sample Street|PT-|Exact", printed)


def test_same_key_gives_the_same_fake_ids(published, run_sample, out):
    run_sample()
    keys = []
    for folder in (published.out, out):
        with duckdb.connect(str(folder / "release" / "research.duckdb"), read_only=True) as con:
            keys.append(con.execute("SELECT patient_key FROM patients ORDER BY 1").fetchall())
    assert keys[0] == keys[1] and len(keys[0]) == 44


def test_small_answer_is_withheld(run_sample, out):
    result = run_sample(counted=5)
    assert (result.answer.status, result.exact) == ("refused", 6)
    assert REFUSAL in read_report(out)


def test_show_exact_prints_only_to_terminal(cli_run, out, capsys):
    assert cli_run("--show-exact", counted=5) == 0                          # a refused answer is still a success
    printed = capsys.readouterr().out
    assert REFUSAL in printed and "Exact count (terminal only): 6" in printed
    assert "Exact count" not in read_report(out)


def test_exact_count_needs_the_option(cli_run, capsys):
    assert cli_run(counted=5) == 0
    assert "Exact" not in capsys.readouterr().out


# Failed checks and errors

def test_failed_check_keeps_old_release(run_sample, cli_run, out, monkeypatch, capsys):
    run_sample()
    before = (out / "release" / "report.md").read_bytes()
    monkeypatch.setattr(pipeline, "run_checks", lambda *a: [CheckResult("leak_scan", False, "labs.value_text")])
    assert run_sample().published is False
    assert (out / "release" / "report.md").read_bytes() == before
    capsys.readouterr()
    assert cli_run() == 1
    printed = capsys.readouterr().out
    assert re.search("leak_scan +FAIL +labs.value_text", printed) and "21" not in printed
    assert names(out) == PUBLISHED


def test_leak_in_the_report_is_found(run_sample, out, monkeypatch):
    monkeypatch.setattr(pipeline.report, "render", lambda *a: "Seen by Testname3.")
    result = run_sample()
    assert [check.name for check in result.checks if not check.passed] == ["leak_scan"]
    assert result.published is False and names(out) == []


@pytest.mark.parametrize("error, shown", [(duckdb.Error("row: SECRET"), "Error"), (KeyError("SECRET"), "KeyError")])
def test_unexpected_errors_are_hidden(cli_run, out, monkeypatch, capsys, error, shown):
    def boom(*arguments):
        raise error

    monkeypatch.setattr(pipeline, "validate", boom)
    assert cli_run() == 1
    printed = "".join(capsys.readouterr())
    assert "Checking rows" in printed and shown in printed
    assert "SECRET" not in printed and "Traceback" not in printed
    assert names(out) == []                                                 # no temporary folder left


@pytest.mark.parametrize("error", [
    KeyboardInterrupt(),
    RuntimeError("Query interrupted"),                                      # DuckDB's words for Ctrl+C in a query
    duckdb.InvalidInputException("Python exception occurred while executing the UDF: KeyboardInterrupt: "),
])
def test_ctrl_c_leaves_no_temporary_folder(cli_run, out, monkeypatch, capsys, error):
    def stop(*arguments):
        raise error

    monkeypatch.setattr(pipeline, "build_release", stop)
    assert cli_run() == 1
    printed = "".join(capsys.readouterr())
    assert "Stopped." in printed and "unexpected" not in printed and names(out) == []


def test_outer_folder(published, out, capsys):
    assert cli.main(["run", "--data", str(published.data.parent), "--out", str(out)]) == 1
    printed = "".join(capsys.readouterr())
    assert str(published.data) in printed and "Traceback" not in printed


@pytest.mark.parametrize("text, field", [
    ('{"diagnosiss": "SECRET"}', "diagnosiss"),
    ('{"drug": "metformin", "age_at_first_drug": {"min": "SECRET"}}', "age_at_first_drug.min"),
    ('{"drug": "metformin", "age_at_first_drug": {"max": true}}', "age_at_first_drug.max"),
    ('{"drug": "metformin", "age_at_first_drug": {"min": 41, "max": 40}}', "min must not be above max."),
    ('{"lab": {"code": "4548-4", "op": "SECRET", "value": 1}}', "lab.op"),
    ('{"lab": {"code": "4548-4", "op": ">", "value": true}}', "lab.value"),
    ('{"lab": {"code": "4548-4", "op": ">", "value": "5.7"}}', "lab.value"),
    ("{}", "filter"),
    ('{"drug": SECRET}', "JSON"),
    ("", "JSON"),
    (b"\xff\xfeSECRET", "UTF-8"),
    (None, "not found"),
])
def test_bad_question_file(cli_run, tmp_path, out, capsys, text, field):
    path = tmp_path / "question.json"
    if text is not None:
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
    assert cli_run("--question", str(path)) == 1
    printed = "".join(capsys.readouterr())
    assert str(path) in printed and field in printed
    assert "SECRET" not in printed and "Traceback" not in printed


# Temporary folders and publishing

def test_left_over_folder_is_deleted(run_sample, out):
    (out / ".tmp-crashed").mkdir(parents=True)
    (out / ".tmp-crashed" / "work.duckdb").write_text("left by a crash")
    run_sample()
    assert names(out) == PUBLISHED


@windows_only
def test_folder_of_another_run_is_kept(run_sample, out, monkeypatch):
    monkeypatch.setattr(pipeline, "PATIENCE", 0.2)
    other = out / ".tmp-other"
    other.mkdir(parents=True)
    (other / "a.txt").write_text("in use")
    with (other / "work.duckdb").open("w"):
        with pytest.raises(InputError, match="Another run may be in progress"):
            run_sample()
        assert names(other) == ["a.txt", "work.duckdb"]                     # nothing in it was deleted
    assert names(out) == [".tmp-other"]


@windows_only
def test_release_in_use(run_sample, out):
    run_sample()
    with duckdb.connect(str(out / "release" / "research.duckdb"), read_only=True) as busy:
        with pytest.raises(InputError, match="Stop the API, then run again."):
            run_sample()
        assert busy.execute("SELECT count(*) FROM patients").fetchall() == [(44,)]
    assert names(out) == PUBLISHED and names(out / "release") == RELEASE_FILES


@windows_only
def test_old_release_goes_back(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "PATIENCE", 0.2)
    new, release, aside = tmp_path / "new", tmp_path / "release", tmp_path / "aside"
    for folder in (new, release):
        folder.mkdir()
        (folder / "report.md").write_text(folder.name)
    with (new / "report.md").open(), pytest.raises(InputError):             # the second rename fails
        publish(new, release, aside)
    assert (release / "report.md").read_text() == "release" and not aside.exists()


@windows_only
def test_short_lock_does_not_stop_publishing(tmp_path, monkeypatch):
    new, release = tmp_path / "new", tmp_path / "release"
    new.mkdir()
    handle = (new / "report.md").open("w")
    monkeypatch.setattr(pipeline.time, "sleep", lambda seconds: handle.close())             # a virus scanner lets go
    publish(new, release, tmp_path / "aside")
    assert names(release) == ["report.md"]


# The report

def test_report_shows_rows_and_checks(published):
    text = read_report(published.out)
    assert "21 patients" in text
    assert "| File | Rows in | Kept | Rejected | Removed |" in text
    assert "| patients | 44 | 44 | 0 | 0 |" in text and "| medications | 43 | 43 | 0 | 0 |" in text
    assert "| drug_name_cleaned | medications | 43 |" in text
    assert len(re.findall(r"^\| [a-z_]+ \| pass \|$", text, re.MULTILINE)) == 7
    assert "Every drug name was recognised." in text


def test_report_counts_rows_left_out(published_dirty):
    [numbers] = re.findall(r"^\| observations \| (\d+) \| (\d+) \| (\d+) \| (\d+) \|$",
                           read_report(published_dirty.out), re.MULTILINE)
    rows_in, kept, rejected, removed = map(int, numbers)
    assert rows_in == kept + rejected + removed and removed == 1 and rejected == 16


def test_report_names_unknown_drugs(published_dirty):
    assert "- sampledrug\n" in read_report(published_dirty.out)


def test_every_rule_is_explained(published_dirty):
    found = {rule for rule in EXPLANATIONS if f"| {rule} |" in read_report(published_dirty.out)}
    assert found == set(EXPLANATIONS)


def test_unknown_drug_name_is_part_of_the_leak_scan(run_sample):
    result = run_sample({"medications": [medication(1, DESCRIPTION="Testname7 5 MG Oral Tablet")]})
    [leak_scan] = [check for check in result.checks if not check.passed]
    assert leak_scan.name == "leak_scan" and "report.md" in leak_scan.detail
