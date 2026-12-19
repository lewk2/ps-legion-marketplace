from typing import Literal, NoReturn, TypedDict

import click
from pydantic import BaseModel, JsonValue

ErrorCode = Literal["failed", "refused", "usage"]


class AnswerError(TypedDict):
    code: ErrorCode
    message: str


class Answer(BaseModel):
    ok: bool
    data: JsonValue = None
    warnings: list[str] = []
    error: AnswerError | None = None


def failure(code: ErrorCode, message: str, warnings: list[str] | None = None) -> Answer:
    return Answer(ok=False, warnings=warnings or [], error={"code": code, "message": message})


def emit_answer(context: click.Context, answer: Answer) -> NoReturn:
    # Prints the answer and exits: 0 for success, 2 for usage and 1 for any other failure.
    click.echo(answer.model_dump_json())
    if answer.error is None:
        context.exit(0)
    context.exit(2 if answer.error["code"] == "usage" else 1)


def print_answer(data: JsonValue = None, *, warnings: list[str] | None = None) -> None:
    click.echo(Answer(ok=True, data=data, warnings=warnings or []).model_dump_json())


def exit_with_error(context: click.Context, message: str, *, warnings: list[str] | None = None, code: ErrorCode = "failed") -> NoReturn:
    emit_answer(context, failure(code, message, warnings))
