"""The command line: run, verify, serve and break."""

import argparse
import os
import socket
import sys
from datetime import date
from pathlib import Path

import duckdb
import uvicorn

from clinic.api import create_app
from clinic.break_demo import run_demo, table
from clinic.errors import InputError
from clinic.ingest import find_files
from clinic.pipeline import find_release, read_question, run
from clinic.privacy import MIN_GROUP
from clinic.query import RESEARCH_FILE, matching_patients
from clinic.report import answer_text
from clinic.verify import NotSupported, recompute

PROJECT = Path(__file__).parent.parent
KEY_FILE = PROJECT / "secrets" / "key.txt"
HOST = "127.0.0.1"        # this computer only, because the API has no login. Cloud Run needs --host 0.0.0.0.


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
    database = find_release(args.out) / "research.duckdb"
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


def serve_command(args: argparse.Namespace) -> int:
    """Start the API and keep it running until Ctrl+C. Requests are not printed, because they may hold anything."""
    try:
        listener = socket.create_server((args.host, args.port))
    except (OSError, OverflowError):
        raise InputError(f"Port {args.port} is not free. Choose another one with --port.") from None
    with listener:
        app = create_app(args.out)
        print(f"The API is ready. Open http://{args.host}:{args.port}/docs and press Ctrl+C to stop.", flush=True)
        uvicorn.Server(uvicorn.Config(app, log_level="critical")).run(sockets=[listener])
    return 0


def break_command(args: argparse.Namespace) -> int:
    """Show what happens to bad inputs, on made-up data in a temporary folder."""
    rows = run_demo()
    passed = sum(row.passed for row in rows)
    print(f"{table(rows)}\n\n{passed} of {len(rows)} handled as expected")
    return 0 if passed == len(rows) else 1


def read_arguments(argv: list[str] | None) -> argparse.Namespace:
    """Return the command and its options."""
    release = argparse.ArgumentParser(add_help=False)
    release.add_argument("--out", type=Path, default=PROJECT / "out", help="the folder for the release")
    shared = argparse.ArgumentParser(add_help=False, parents=[release])
    shared.add_argument("--data", type=Path, required=True, help="the folder with the four CSV files")
    shared.add_argument("--question", type=Path, default=RESEARCH_FILE, help="the file with the research question")
    parser = argparse.ArgumentParser(prog="clinic", description="Mini Clinical Data Platform")
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", parents=[shared], help="clean the data, publish it and answer the question")
    run_parser.add_argument("--show-exact", action="store_true", help="print the exact count, also if it is under 10")
    run_parser.set_defaults(action=run_command)
    verify_parser = commands.add_parser("verify", parents=[shared], help="check the answer with a second program")
    verify_parser.set_defaults(action=verify_command)
    serve_parser = commands.add_parser("serve", parents=[release], help="start the query API on this computer")
    serve_parser.add_argument("--host", default=HOST, help="who can reach the API. 0.0.0.0 is everyone")
    serve_parser.add_argument("--port", type=int, default=os.environ.get("PORT", 8000), help="the port of the API")
    serve_parser.set_defaults(action=serve_command)
    break_parser = commands.add_parser("break", help="show what happens to bad inputs, on made-up data")
    break_parser.set_defaults(action=break_command)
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
