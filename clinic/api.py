"""The query API. It answers questions with a count or a refusal, and every question goes through the Gate."""

import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import duckdb
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from clinic.guard import Answer, Gate
from clinic.pipeline import find_release
from clinic.privacy import MIN_GROUP
from clinic.query import AgeRange, LabFilter, Question

EXAMPLE_FILE = Path(__file__).parent.parent / "questions" / "metformin_hba1c.json"
FIELDS = {*Question.model_fields, *AgeRange.model_fields, *LabFilter.model_fields}
NO_ANSWER = "The question could not be answered."
DESCRIPTION = """
Ask how many patients match a question. The answer is only ever a count.
A question about a small group is refused, and every refusal looks the same.
"""
OPEN_FORMS = {"docExpansion": "full", "tryItOutEnabled": True}                 # so the example needs one click


class Entry(BaseModel):
    """A code that can be used in a question, with its name."""

    code: str
    name: str


class Catalog(BaseModel):
    """Everything that can be asked about."""

    diagnoses: list[Entry]
    drugs: list[str]
    tests: list[Entry]


class Mistake(BaseModel):
    """One mistake in a question."""

    field: str
    message: str


class Mistakes(BaseModel):
    """The reply to a question that cannot be read."""

    detail: list[Mistake]


def common_codes(con: duckdb.DuckDBPyConnection, codes_sql: str) -> list[Entry]:
    """Return each code of at least 10 patients once, with its most common name. codes_sql gives code and name."""
    rows = con.execute(f"""
        WITH events AS ({codes_sql}),
        common AS (SELECT code FROM events GROUP BY code HAVING count(DISTINCT patient_key) >= {MIN_GROUP}),
        names AS (SELECT code, name, count(*) AS uses FROM events JOIN common USING (code) GROUP BY code, name)
        -- any_value skips a blank name. A code without any name is its own name.
        SELECT code, coalesce(any_value(name ORDER BY uses DESC, name), code) AS chosen_name
        FROM names GROUP BY code ORDER BY chosen_name, code
    """).fetchall()
    return [Entry(code=code, name=name) for code, name in rows]


def build_catalog(con: duckdb.DuckDBPyConnection) -> Catalog:
    """Return the diagnoses, drugs and listed tests of at least 10 patients, without any counts."""
    drugs = con.execute(f"""
        SELECT ingredient FROM first_drug_use
        GROUP BY ingredient HAVING count(DISTINCT patient_key) >= {MIN_GROUP} ORDER BY ingredient
    """).fetchall()
    return Catalog(
        diagnoses=common_codes(con, "SELECT patient_key, snomed_code AS code, name FROM diagnoses"),
        drugs=[drug for (drug,) in drugs],
        tests=common_codes(con, """
            SELECT patient_key, loinc_code AS code, test_name AS name FROM labs WHERE test_listed
        """),
    )


def explain_mistakes(request: Request, error: RequestValidationError) -> JSONResponse:
    """Say which field is wrong and why. Only our own field names are used, so nothing that was sent is repeated."""
    mistakes = []
    for each in error.errors():
        field = ".".join(part for part in each["loc"] if part in FIELDS)
        mistakes.append(Mistake(field=field or "question", message=each["msg"]))
    return JSONResponse(Mistakes(detail=mistakes).model_dump(), status_code=422)


def create_app(out_dir: Path) -> FastAPI:
    """Return the API on the published release. It keeps the files open until the app stops."""
    release = find_release(out_dir)
    con = duckdb.connect(str(release / "research.duckdb"), read_only=True)
    gate = Gate(con, release / "queries.sqlite")
    catalog = build_catalog(con)                                               # a release never changes

    @asynccontextmanager
    async def close_at_the_end(app: FastAPI) -> AsyncIterator[None]:
        """Close the log and the database when the app stops."""
        yield
        gate.close()
        con.close()

    app = FastAPI(title="Mini Clinical Data Platform", description=DESCRIPTION, lifespan=close_at_the_end,
                  swagger_ui_parameters=OPEN_FORMS)
    app.add_exception_handler(RequestValidationError, explain_mistakes)
    example = json.loads(EXAMPLE_FILE.read_text(encoding="utf-8"))

    @app.post("/count", responses={422: {"model": Mistakes, "description": "The question has a mistake."}})
    def count(question: Annotated[Question, Body(examples=[example])]) -> Answer:
        """Return how many patients match every filter in the question, or a refusal if the group is small."""
        try:
            return gate.ask(question)
        except Exception as error:                                             # its text may quote patient data
            print(f"A question was not answered: error of type {type(error).__name__}.", file=sys.stderr, flush=True)
            raise HTTPException(500, NO_ANSWER) from None

    @app.get("/catalog")
    def show_catalog() -> Catalog:
        """List the diagnoses, drugs and tests that can be used in a question."""
        return catalog

    @app.get("/health")
    def health() -> dict[str, str]:
        """Tell whether the service is running."""
        return {"status": "ok"}

    return app
