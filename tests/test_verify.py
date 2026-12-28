"""Tests for the independent recalculation. It must agree with the pipeline, also on messy data. All data is made up."""

import ast
import json
from pathlib import Path

import duckdb
import pytest

from clinic import cli, verify
from clinic.query import Question, matching_patients
from clinic.verify import NotSupported, recompute
from conftest import QUESTION_FILE, TODAY
from dirty import DIRTY_ANSWER

RESEARCH = json.loads(QUESTION_FILE.read_text(encoding="utf-8"))


def pipeline_count(published, question):
    """Return the count in the published release."""
    with duckdb.connect(str(published.out / "release" / "research.duckdb"), read_only=True) as con:
        return len(matching_patients(con, Question(**question)))


def test_agrees_on_the_plain_sample(published):
    assert recompute(published.data, RESEARCH, TODAY) == published.result.exact == 21


def test_agrees_on_dirty_data(published_dirty):
    assert recompute(published_dirty.data, RESEARCH, TODAY) == DIRTY_ANSWER
    assert published_dirty.result.exact == DIRTY_ANSWER


@pytest.mark.parametrize("change", [
    {"diagnosis": None},
    {"diagnosis": "59621000"},
    {"age_at_first_drug": None},
    {"age_at_first_drug": {"max": 17}},
    {"age_at_first_drug": {"min": 0, "max": 90}},
    {"drug": "amlodipine", "lab": {**RESEARCH["lab"], "when": "any"}},
    {"lab": {**RESEARCH["lab"], "op": ">="}},
    {"lab": {**RESEARCH["lab"], "op": "<="}},
    {"lab": {**RESEARCH["lab"], "op": "<", "value": 5.4}},
    {"lab": {**RESEARCH["lab"], "when": "any"}},
    {"diagnosis": None, "drug": None, "age_at_first_drug": None, "lab": {"code": "4548-4", "op": ">", "value": 5.7}},
])
def test_agrees_on_other_questions(published_dirty, change):
    question = {**RESEARCH, **change}
    assert recompute(published_dirty.data, question, TODAY) == pipeline_count(published_dirty, question)


@pytest.mark.parametrize("question", [{"diagnosis": "44054006"},
                                      {"lab": {"code": "8480-6", "op": ">", "value": 100, "when": "any"}}])
def test_other_tests_are_not_supported(published, question):
    with pytest.raises(NotSupported, match="HbA1c"):
        recompute(published.data, question, TODAY)


@pytest.mark.parametrize("change, name", [
    ({"sex": "F"}, "sex"), ({"lab": {**RESEARCH["lab"], "unit": "%"}}, "unit"), ({"age_at_first_drug": {"mean": 18}}, "mean"),
])
def test_unknown_filter_is_not_ignored(published, change, name):
    with pytest.raises(NotSupported, match=f"Not supported by verify: {name}."):
        recompute(published.data, {**RESEARCH, **change}, TODAY)


def test_unused_filter_does_no_harm(published):
    assert recompute(published.data, {**RESEARCH, "sex": None}, TODAY) == 21


def test_shares_no_code_with_the_pipeline():
    tree = ast.parse(Path(verify.__file__).read_text(encoding="utf-8"))
    modules = [node.module or "." for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    modules += [name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names]
    assert modules and not [module for module in modules if module.startswith((".", "clinic"))]


# The command

@pytest.fixture
def verify_command(published, capsys):
    """A function that runs the verify command on a data folder and returns its exit code and what it printed."""

    def run_verify(*arguments, data=published.data, out=published.out):
        code = cli.main(["verify", "--data", str(data), "--out", str(out), *arguments])
        return code, "".join(capsys.readouterr())

    return run_verify


def test_match(verify_command):
    code, printed = verify_command()
    assert code == 0 and printed.startswith("Match\n") and "21" in printed


def test_mismatch(verify_command, make_sample):
    code, printed = verify_command(data=make_sample(counted=12))
    assert code == 1 and printed.startswith("Mismatch\n")
    assert "21" not in printed and "13" not in printed                  # two totals this close show a small group


def test_small_count_is_not_printed(verify_command, tmp_path):
    question = tmp_path / "question.json"
    question.write_text(json.dumps({**RESEARCH, "age_at_first_drug": {"max": 17}}), encoding="utf-8")
    code, printed = verify_command("--question", str(question))
    assert code == 0 and printed.startswith("Match\n")
    assert "1" not in printed.replace("under 10", "")


def test_other_test_in_the_command(verify_command, tmp_path):
    question = tmp_path / "question.json"
    question.write_text('{"diagnosis": "44054006"}', encoding="utf-8")
    code, printed = verify_command("--question", str(question))
    assert code == 1 and "HbA1c" in printed and "Match" not in printed


def test_verify_before_the_first_run(verify_command, tmp_path):
    code, printed = verify_command(out=tmp_path)
    assert code == 1 and "run" in printed


def test_verify_on_the_outer_folder(verify_command, published):
    code, printed = verify_command(data=published.data.parent)
    assert code == 1 and str(published.data) in printed


def test_verify_hides_unexpected_errors(verify_command, monkeypatch):
    def boom(*arguments):
        raise ValueError("could not convert: SECRET")

    monkeypatch.setattr(cli, "recompute", boom)
    code, printed = verify_command()
    assert code == 1 and "ValueError" in printed and "SECRET" not in printed
