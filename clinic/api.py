"""The query API. It answers questions with a count or a refusal, and every question goes through the Gate."""

import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import duckdb
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from clinic.ask import AskReply, ModelError, RateLimit, make_filters, read_terms
from clinic.catalog import Catalog, build_catalog
from clinic.guard import Answer, Gate
from clinic.pipeline import CONFIG_DIR, find_release, log_file
from clinic.query import RESEARCH_FILE, AgeRange, LabFilter, Question

FIELDS = {*Question.model_fields, *AgeRange.model_fields, *LabFilter.model_fields}
NO_ANSWER = "The question could not be answered."
LONGEST_QUESTION = 300    # characters, for /ask
ASKS_PER_MINUTE = 5       # for all visitors together. Groq's free plan allows 10 calls, and a question may take two.
ASK_IS_OFF = "/ask is disabled, because GROQ_API_KEY is not set. Everything else works. Use /codes and /count."
ASK_IS_BUSY = "Too many questions in the last minute. Wait a moment, or use /codes and /count."
ASK_FAILED = "The question could not be read. Try other words, with numbers as digits, or use /codes and /count."
DESCRIPTION = """
Ask how many patients match a question. The answer is only ever a count.
A question about a small group is refused, and every refusal looks the same.
"""
OPEN_FORMS = {"docExpansion": "full", "tryItOutEnabled": True}                 # so the example needs one click


class Mistake(BaseModel):
    """One mistake in a question."""

    field: str
    message: str


class Mistakes(BaseModel):
    """The reply to a question that cannot be read."""

    detail: list[Mistake]


class AskBody(BaseModel):
    """A question in words."""

    question: Annotated[str, Field(min_length=1, max_length=LONGEST_QUESTION)]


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
    gate = Gate(con, log_file(out_dir))
    catalog = build_catalog(con)                                               # a release never changes
    terms, limit = read_terms(CONFIG_DIR / "terms.csv"), RateLimit(ASKS_PER_MINUTE)

    @asynccontextmanager
    async def close_at_the_end(app: FastAPI) -> AsyncIterator[None]:
        """Close the log and the database when the app stops."""
        yield
        gate.close()
        con.close()

    app = FastAPI(title="Mini Clinical Data Platform", description=DESCRIPTION, lifespan=close_at_the_end,
                  swagger_ui_parameters=OPEN_FORMS)
    app.add_exception_handler(RequestValidationError, explain_mistakes)
    example = json.loads(RESEARCH_FILE.read_text(encoding="utf-8"))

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

    @app.get("/codes")
    def codes(q: Annotated[str, Query(max_length=100)] = "") -> Catalog:
        """Search the codes and names of diagnoses, drugs and tests of at least 10 patients. There are no counts."""
        return catalog.search(q)

    @app.post("/ask", response_model_exclude_none=True)
    def ask(body: AskBody) -> AskReply:
        """Turn a question in words into filters. Nothing is counted: check the readback, then send them to /count.

        The question goes to a language model at Groq, so do not type anything about a real person.
        """
        key = os.environ.get("GROQ_API_KEY", "").strip()
        if not key:
            raise HTTPException(503, ASK_IS_OFF)
        if not limit.allow():
            raise HTTPException(429, ASK_IS_BUSY)
        try:
            return make_filters(body.question, key, catalog, terms)
        except ModelError:
            raise HTTPException(502, ASK_FAILED) from None

    @app.get("/health")
    def health() -> dict[str, str]:
        """Tell whether the service is running."""
        return {"status": "ok"}

    return app
