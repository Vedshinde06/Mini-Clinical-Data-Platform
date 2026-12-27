"""Tests for the bad input demo. All data is made up."""

import re
import shutil
import tempfile

import pytest

from clinic import cli, guard, pipeline
from clinic.break_demo import run_demo
from clinic.check import CheckResult
from clinic.guard import REFUSAL
from conftest import CONFIG

NUMBERS = list(range(1, 11))


@pytest.fixture(scope="module")
def temp_folder(tmp_path_factory):
    """The folder in which the demo makes its temporary folder."""
    return tmp_path_factory.mktemp("demo")


@pytest.fixture(scope="module")
def rows(temp_folder):
    """The result of one demo."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tempfile, "tempdir", str(temp_folder))
        return run_demo()


def failed(rows):
    """Return {number: response} of the cases that did not pass."""
    return {row.number: row.response for row in rows if not row.passed}


def test_demo(rows):
    assert [row.number for row in rows] == NUMBERS
    assert failed(rows) == {}


@pytest.mark.parametrize("number, texts", [
    (1, ["7.0 %", "unit_converted"]),
    (2, ["rejected", "value_out_of_range"]),
    (3, ["rejected", "bad_date"]),
    (4, ["blank", "not counted", "21 patients"]),
    (5, ["rejected", "unknown_patient"]),
    (6, ["1 kept", "removed", "exact_repeat"]),
    (7, [REFUSAL]),
    (8, ["First: 21 patients", f"Second: {REFUSAL}", "too_close"]),
    (9, ["Not found in <folder>: medications.csv", "observations.csv has no column named UNITS", "Nothing published"]),
    (10, ["conditions.csv", "unclosed quotation mark", "Nothing published"]),
])
def test_response_shows_what_happened(rows, number, texts):
    [response] = [row.response for row in rows if row.number == number]
    assert [text for text in texts if text not in response] == []


def test_command(rows, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_demo", lambda: rows)
    assert cli.main(["break"]) == 0
    printed = capsys.readouterr().out
    assert max(len(line) for line in printed.splitlines()) <= 110
    assert printed.endswith("\n10 of 10 handled as expected\n") and "FAIL" not in printed
    assert re.findall(r"^(\d+)  ", printed, re.MULTILINE) == [str(number) for number in NUMBERS]
    assert not re.search("sample-|Testname|Testfirst|PT-", printed)


def test_broken_rule_shows_fail(tmp_path, monkeypatch, capsys):
    config = shutil.copytree(CONFIG, tmp_path / "config")
    text = (config / "units.csv").read_text(encoding="utf-8")
    broken = re.sub(r"^(4548-4,.*,%,2,)20,", r"\g<1>100,", text, flags=re.MULTILINE)               # allows 48 %
    assert broken != text
    (config / "units.csv").write_text(broken, encoding="utf-8")
    monkeypatch.setattr(pipeline, "CONFIG_DIR", config)
    assert cli.main(["break"]) == 1
    printed = capsys.readouterr().out
    assert re.findall(r"^(\d+)  .*FAIL$", printed, re.MULTILINE) == ["2"]
    assert "9 of 10 handled as expected" in printed and "Reading the files" not in printed


def test_run_that_publishes_nothing_fails_every_case_that_needs_it(monkeypatch):
    monkeypatch.setattr(pipeline, "run_checks", lambda *arguments: [CheckResult("leak_scan", False, "")])
    assert list(failed(run_demo())) == [1, 2, 3, 4, 5, 6, 7, 8]


def test_demo_without_the_query_guard_fails_case_8(monkeypatch):
    monkeypatch.setattr(guard.Gate, "differences", lambda *arguments: [])
    assert list(failed(run_demo())) == [8]


def test_nothing_is_left_behind(rows, temp_folder):
    assert rows and list(temp_folder.iterdir()) == []
