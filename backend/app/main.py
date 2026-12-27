from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.routes import health_router, router
from app.config import Settings, get_settings
from app.database.session import Database
from app.errors import AppError
from app.logging import configure_logging, get_logger
from app.models.api import ErrorOut
from app.security import SecretBox

log = get_logger("api")


def error_response(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    body = {"code": code, "message": message, "details": details or {}, "request_id": request_id}
    return JSONResponse({"error": jsonable_encoder(body)}, status_code=status)


class RequestContextMiddleware:
    """Adds a request ID and rejects oversized bodies, whether or not they declare a length."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex[:16]
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = False
        received = 0
        too_large = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.max_bytes:
                too_large = True
                return {"type": "http.disconnect"}
            return message

        async def tagged_send(message: Message) -> None:
            nonlocal started
            if too_large:  # Whatever the application answered to the cut-off body is replaced below.
                return
            if message["type"] == "http.response.start":
                started = True
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", request_id.encode()),
                    (b"x-content-type-options", b"nosniff"),
                ]
            await send(message)

        length = dict(scope["headers"]).get(b"content-length", b"0")
        reply = error_response(
            413, "request_too_large", f"Requests can be at most {self.max_bytes // 1_000_000} MB."
        )
        if length.isdigit() and int(length) > self.max_bytes:
            await reply(scope, receive, tagged_send)
            return
        try:
            await self.app(scope, limited_receive, tagged_send)
        except Exception:
            if not too_large:
                raise
        if too_large and not started:
            await reply(scope, receive, send)


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    database = db or Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            if problem := database.pending_migration():
                log.error("schema_out_of_date", detail=problem)
        except OperationalError:
            log.error("database_unreachable")
        yield
        database.dispose()

    app = FastAPI(
        title="Infrastructure Intelligence API",
        version="0.1.0",
        description="Runs multi-agent infrastructure scans and serves evidence-based reports. "
        "There is no built-in authentication: keep it on a trusted network.",
        lifespan=lifespan,
        responses={"4XX": {"model": ErrorOut}},
    )
    app.state.settings = settings
    app.state.db = database
    app.state.box = SecretBox.from_settings(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["Content-Type"],
    )
    # Blocks DNS rebinding, which could otherwise let a web page reach this unauthenticated local API.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(RequestContextMiddleware, max_bytes=settings.max_request_bytes)

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Input values are left out because they can contain credentials.
        fields = [
            {
                "field": ".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]),
                "message": e["msg"].removeprefix("Value error, "),
            }
            for e in exc.errors()
        ]
        summary = "; ".join(f"{f['field']}: {f['message']}" for f in fields[:3])
        return error_response(
            422, "validation_failed", f"The request is not valid. {summary}", {"fields": fields}
        )

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(OperationalError)
    async def _database(_: Request, exc: OperationalError) -> JSONResponse:
        log.error("database_error", error=type(exc.orig).__name__)
        return error_response(
            503, "database_unavailable", "The database is not available. Try again shortly."
        )

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled_error", exc_info=exc)
        return error_response(
            500, "internal_error", "Something went wrong. The request ID identifies it in the API log."
        )

    app.include_router(health_router)
    app.include_router(router)
    return app
