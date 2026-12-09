"""Global error handlers. Responses carry a stable code, a customer-safe message and the request id;
internal detail and stack traces are logged server-side only."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import correlation_id
from app.core.errors import BankGuardError

log = logging.getLogger("bankguard.api")


def _body(code: str, message: str, details: object | None = None) -> dict:
    body: dict = {"error": {"code": code, "message": message, "request_id": correlation_id()}}
    if details is not None:
        body["error"]["details"] = details
    return body


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(BankGuardError)
    async def _domain(_: Request, exc: BankGuardError) -> JSONResponse:
        level = logging.ERROR if exc.http_status >= 500 else logging.INFO
        log.log(level, "domain error", extra={"data": {"code": exc.code, "detail": exc.detail}})
        return JSONResponse(_body(exc.code, exc.public_message), status_code=exc.http_status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations and messages only -- never echo submitted values back.
        details = [{"loc": [str(p) for p in e.get("loc", [])], "msg": e.get("msg")} for e in exc.errors()]
        return JSONResponse(_body("INVALID_INPUT", "The request was not valid.", details), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(_body(code, str(exc.detail)), status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", exc_info=exc)
        return JSONResponse(_body("INTERNAL_ERROR", BankGuardError.public_message), status_code=500)
