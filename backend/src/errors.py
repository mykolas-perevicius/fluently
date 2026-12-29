"""
Error replies and log lines that never repeat what the user submitted.

Exceptions from the model, and from validation, can quote the text they were
given. Clients get a fixed sentence and logs get the type of the error.
"""

import logging
import traceback

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from openai import APIConnectionError, APIError, APIStatusError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from utils.llm import IncompleteAnswerError

logger = logging.getLogger("fluently")


def log_model_error(exc: Exception) -> None:
    code = f" {exc.status_code}" if isinstance(exc, APIStatusError) else ""
    logger.error("Model call failed: %s%s", type(exc).__name__, code)


def explain_model_error(exc: Exception) -> tuple[int, str]:
    """The status code and sentence for a client whose model call failed."""
    if isinstance(exc, APIConnectionError):  # Includes timeouts
        return status.HTTP_503_SERVICE_UNAVAILABLE, (
            "The translation model isn't responding. "
            "Check that Ollama is running, then try again."
        )
    if isinstance(exc, APIStatusError) and exc.status_code == 404:
        return status.HTTP_502_BAD_GATEWAY, (
            "The translation model isn't installed. "
            "Download it with `ollama pull`, then try again."
        )
    if isinstance(exc, IncompleteAnswerError):
        return status.HTTP_502_BAD_GATEWAY, (
            "The model stopped before the end, so part of the translation is "
            "missing. Try a shorter text."
        )
    return (
        status.HTTP_502_BAD_GATEWAY,
        "The translation model reported an error. Try again.",
    )


async def _model_failed(_: Request, exc: Exception) -> JSONResponse:
    """Any endpoint that needs the model ends up here when a call to it fails."""
    log_model_error(exc)
    code, detail = explain_model_error(exc)
    return JSONResponse(status_code=code, content={"detail": detail})


async def _invalid_request(_: Request, exc: Exception) -> JSONResponse:
    """FastAPI's own 422 sends the rejected input back; this one leaves it out."""
    assert isinstance(exc, RequestValidationError)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": [
                {"type": e["type"], "loc": e["loc"], "msg": e["msg"]}
                for e in exc.errors()
            ]
        },
    )


class _UnexpectedErrors:
    """Answers and logs what nothing else handled.

    An exception that reaches the server is logged with its message. This logs
    only its type and where it happened.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def tracked_send(message: Message) -> None:
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception as exc:
            logger.error(
                "%s on %s %s\n%s",
                type(exc).__name__,
                scope["method"],
                scope["path"],
                "".join(traceback.format_tb(exc.__traceback__)),
            )
            # Once a reply has begun, the server can only cut it off
            if not started:
                reply = JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content={"detail": "Something went wrong on the server."},
                )
                await reply(scope, receive, send)


def install(app: FastAPI) -> None:
    app.add_exception_handler(APIError, _model_failed)
    app.add_exception_handler(IncompleteAnswerError, _model_failed)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_middleware(_UnexpectedErrors)
