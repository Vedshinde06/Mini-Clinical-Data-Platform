"""The command line: run and verify."""

import argparse
import sys
from datetime import date
from pathlib import Path

import duckdb

from clinic.errors import InputError
from clinic.ingest import find_files
from clinic.pipeline import read_question, run
from clinic.privacy import MIN_GROUP
from clinic.query import matching_patients
from clinic.report import answer_text
from clinic.verify import NotSupported, recompute

PROJECT = Path(__file__).parent.parent
KEY_FILE = PROJECT / "secrets" / "key.txt"


def run_command(args: argparse.Namespace) -> int:
    """Run the pipeline, then print the checks and the answer."""
    result = run(args.data, args.out, KEY_FILE, args.question)
    print("\nChecks")
    for check in result.checks:
        print(f"  {check.name:<24}{'pass' if check.passed else 'FAIL'}  {check.detail}".rstrip())
    if not result.published:
        print("\nNothing was published, because a check failed.")
        return 1
    print(f"\nAnswer: {answer_text(result.answer)}")
    if args.show_exact:
        print(f"Exact count (terminal only): {result.exact}")
    print(f"Published in {args.out / 'release'} after {result.seconds:.0f} s")
    return 0


def verify_command(args: argparse.Namespace) -> int:
    """Compare the published release with an independent recalculation. Never print two counts that differ."""
    question = read_question(args.question)
    database = args.out / "release" / "research.duckdb"
    if not database.is_file():
        raise InputError("Nothing is published yet. Use the run command first.")
    find_files(args.data)                                          # explains a wrong folder
    with duckdb.connect(str(database), read_only=True) as con:
        published = len(matching_patients(con, question))
    if recompute(args.data, question.model_dump(), date.today()) != published:
        print("Mismatch\nThe release and the independent recalculation differ. Were they made from the same data?")
        return 1
    print("Match")
    if published < MIN_GROUP:
        print(f"The count is under {MIN_GROUP}, so it is not shown.")
    else:
        print(f"The release and the independent recalculation both count {published:,} patients.")
    return 0


def read_arguments(argv: list[str] | None) -> argparse.Namespace:
    """Return the command and its options."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--data", type=Path, required=True, help="the folder with the four CSV files")
    shared.add_argument("--out", type=Path, default=PROJECT / "out", help="the folder for the release")
    shared.add_argument("--question", type=Path, default=PROJECT / "questions" / "metformin_hba1c.json",
                        help="the file with the research question")
    parser = argparse.ArgumentParser(prog="clinic", description="Mini Clinical Data Platform")
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", parents=[shared], help="clean the data, publish it and answer the question")
    run_parser.add_argument("--show-exact", action="store_true", help="print the exact count, also if it is under 10")
    run_parser.set_defaults(action=run_command)
    verify_parser = commands.add_parser("verify", parents=[shared], help="check the answer with a second program")
    verify_parser.set_defaults(action=verify_command)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run one command. Return 0 for success, or 1 for a failed check, a mismatch or an error."""
    args = read_arguments(argv)
    try:
        return args.action(args)
    except (InputError, NotSupported) as error:
        message = str(error)
    except KeyboardInterrupt:
        message = "\nStopped."
    except Exception as error:                                     # its text may quote patient data
        message = f"The {args.command} command was stopped by an unexpected error of type {type(error).__name__}."
    print(message, file=sys.stderr)
    return 1
