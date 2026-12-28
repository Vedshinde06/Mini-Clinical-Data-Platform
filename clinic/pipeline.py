"""Runs every step from the four files to a published release, or publishes nothing."""

import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
from pydantic import ValidationError

from clinic import report
from clinic.check import CheckResult, run_checks
from clinic.drugs import normalize_drugs
from clinic.errors import InputError
from clinic.guard import Answer, Gate
from clinic.ingest import load
from clinic.privacy import build_release, export_release, load_key
from clinic.query import Question, load_question, matching_patients
from clinic.units import normalize_labs
from clinic.validate import validate

CONFIG_DIR = Path(__file__).parent.parent / "config"
STEPS = 7
CTRL_C_TEXTS = ("Query interrupted", "KeyboardInterrupt")          # how DuckDB reports Ctrl+C during a query
PATIENCE = 2.0            # seconds to wait for a file that another program, such as a virus scanner, holds


@dataclass(frozen=True)
class RunResult:
    """What a run did. `exact` is only for the terminal of the person who already holds the raw data."""

    answer: Answer
    exact: int
    checks: list[CheckResult]
    published: bool
    seconds: float


@contextmanager
def step(number: int, title: str) -> Iterator[None]:
    """Print a step and its time. Of an unexpected error only the type is shown, because its text may quote data."""
    print(f"{number}/{STEPS} {title} ... ", end="", flush=True)
    start = time.perf_counter()
    try:
        yield
    except Exception as error:
        print("stopped", flush=True)
        if isinstance(error, InputError):
            raise
        if any(text in str(error) for text in CTRL_C_TEXTS):
            raise KeyboardInterrupt from None
        raise InputError(f"{title}: stopped by an unexpected error of type {type(error).__name__}.") from None
    print(f"{time.perf_counter() - start:.1f} s")


def read_question(path: Path) -> Question:
    """Read the question file. An error names the file and the field, but does not repeat the value."""
    try:
        return load_question(path)
    except FileNotFoundError:
        raise InputError(f"The question file was not found: {path}") from None
    except UnicodeDecodeError:
        raise InputError(f"The question file is not saved as UTF-8: {path}") from None
    except ValidationError as error:
        mistakes = [f"  {'.'.join(map(str, each['loc'])) or 'whole file'}: {each['msg']}" for each in error.errors()]
        raise InputError("\n".join([f"The question file has a mistake: {path}", *mistakes])) from None


def keep_trying(action: Callable[[], object]) -> None:
    """Do something with files, and try again for up to 2 seconds while Windows does not allow it."""
    give_up = time.monotonic() + PATIENCE
    while True:
        try:
            action()
            return
        except PermissionError:
            if time.monotonic() > give_up:
                raise
            time.sleep(0.1)


def delete_working_folder(folder: Path) -> None:
    """Delete a working folder. It holds real identities, so say so if that fails."""
    try:
        keep_trying(lambda: shutil.rmtree(folder))
    except PermissionError:
        raise InputError(f"Delete this folder yourself, because it holds real identities: {folder}") from None


def delete_left_overs(out_dir: Path) -> None:
    """Delete working folders that a crash left behind, but not the folder of another run."""
    for folder in list(out_dir.glob(".tmp-*")):
        renamed = folder.with_name(f"{folder.name}-old")
        try:
            keep_trying(lambda: folder.rename(renamed))           # Windows refuses this while a file in it is open
        except PermissionError:
            raise InputError(f"Another run may be in progress. It uses the folder {folder}") from None
        delete_working_folder(renamed)


def find_release(out_dir: Path) -> Path:
    """Return the folder of the published release, or explain that there is none yet."""
    release = out_dir / "release"
    if not (release / "research.duckdb").is_file():
        raise InputError("Nothing is published yet. Use the run command first.")
    return release


def log_file(out_dir: Path) -> Path:
    """Return the path of the private log. It stands outside the release, because it lists the patients of each answer."""
    folder = out_dir / "private"
    folder.mkdir(exist_ok=True)
    return folder / "queries.sqlite"


def ask(out_dir: Path, question: Question) -> Answer:
    """Ask a question through a new Gate on the release in this folder."""
    with duckdb.connect(str(find_release(out_dir) / "research.duckdb"), read_only=True) as con:
        with closing(Gate(con, log_file(out_dir))) as gate:
            return gate.ask(question)


def publish(new: Path, release: Path, aside: Path) -> None:
    """Swap the old release for the new one. If anything stops the swap, the old one goes back."""
    try:
        if release.exists():
            keep_trying(lambda: release.rename(aside))
        keep_trying(lambda: new.rename(release))
    except PermissionError:
        raise InputError("Stop the API, then run again.") from None
    finally:
        if aside.exists() and not release.exists():
            keep_trying(lambda: aside.rename(release))


def build(
    con: duckdb.DuckDBPyConnection, data_dir: Path, work: Path, key: bytes, question: Question, today: date
) -> tuple[Answer, int, list[CheckResult]]:
    """Do steps 1 to 6: make the release and its private log in the folder `work`, and check the release."""
    with step(1, "Reading the files"):
        load(con, data_dir)
    with step(2, "Checking rows"):
        validate(con, today)
    with step(3, "Cleaning units and drug names"):
        normalize_labs(con, CONFIG_DIR)
        normalize_drugs(con, CONFIG_DIR)
    with step(4, "Replacing identities and shifting dates"):
        build_release(con, key)
        build_release(con, key, "unshifted", shift=False)
    with step(5, "Answering the question"):
        export_release(con, work / "release" / "research.duckdb")
        answer = ask(work, question)
        exact = len(matching_patients(con, question, "release"))
    with step(6, "Running the checks"):
        text = report.render(con, answer)
        checks = run_checks(con, question, {"report.md": text})
        (work / "release" / "report.md").write_text(text + report.checks_section(checks), encoding="utf-8")
    return answer, exact, checks


def run(data_dir: Path, out_dir: Path, key_file: Path, question_file: Path, today: date | None = None) -> RunResult:
    """Run every step and publish the release if all checks pass. The working folder is always deleted."""
    start = time.perf_counter()
    question, key = read_question(question_file), load_key(key_file)
    out_dir.mkdir(parents=True, exist_ok=True)
    delete_left_overs(out_dir)
    work = Path(tempfile.mkdtemp(prefix=".tmp-", dir=out_dir))
    try:
        (work / "release").mkdir()
        with duckdb.connect(str(work / "work.duckdb")) as con:
            answer, exact, checks = build(con, data_dir, work, key, question, today or date.today())
        published = all(check.passed for check in checks)
        if published:
            with step(7, "Publishing"):
                publish(work / "release", out_dir / "release", work / "old release")
                publish(work / "private", out_dir / "private", work / "old private")          # the history starts again
    finally:
        delete_working_folder(work)
    return RunResult(answer, exact, checks, published, time.perf_counter() - start)
