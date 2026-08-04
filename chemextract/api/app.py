"""FastAPI application factory and production dependency composition."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint

from chemextract.api.contracts import ApiServices
from chemextract.api.routes import router
from chemextract.conversation import DeepSeekConversationInterpreter
from chemextract.core import ProjectPaths, Settings
from chemextract.core.errors import (
    PersistenceConflictError,
    PersistenceError,
    RuntimeStateError,
)
from chemextract.database import (
    SqlAlchemyRepository,
    build_mysql_url,
    create_database_engine,
    create_session_factory,
)
from chemextract.runtime import create_redis_runtime


def create_app(
    *,
    settings: Settings | None = None,
    services: ApiServices | None = None,
) -> FastAPI:
    """Create an import-safe app; external connections open during lifespan."""

    resolved_settings = settings or (services.settings if services is not None else Settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved_services = services or _build_services(resolved_settings)
        resolved_services.paths.ensure_runtime_dirs()
        app.state.services = resolved_services
        try:
            yield
        finally:
            if services is None:
                await resolved_services.close()

    application = FastAPI(
        title="ChemExtract Agent API",
        version="1.0.0",
        description="Asynchronous multimodal chemistry Agentic RAG service",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Idempotency-Key"],
        expose_headers=["X-Request-ID"],
    )
    application.include_router(router)

    @application.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        request.state.request_id = uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @application.exception_handler(PersistenceConflictError)
    async def persistence_conflict_handler(
        _request: Request,
        error: PersistenceConflictError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=_error_content(_request, "persistence_conflict", str(error)),
        )

    @application.exception_handler(PersistenceError)
    async def persistence_error_handler(
        request: Request,
        error: PersistenceError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_error_content(request, "persistence_unavailable", str(error)),
        )

    @application.exception_handler(RuntimeStateError)
    async def runtime_error_handler(
        _request: Request,
        error: RuntimeStateError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_error_content(_request, "runtime_unavailable", str(error)),
        )

    @application.exception_handler(HTTPException)
    async def http_error_handler(request: Request, error: HTTPException) -> JSONResponse:
        code_by_status = {
            status.HTTP_404_NOT_FOUND: "not_found",
            status.HTTP_409_CONFLICT: "conflict",
            status.HTTP_413_CONTENT_TOO_LARGE: "upload_too_large",
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: "unsupported_media_type",
        }
        return JSONResponse(
            status_code=error.status_code,
            content=_error_content(
                request,
                code_by_status.get(error.status_code, "request_error"),
                str(error.detail),
            ),
            headers=error.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request,
        error: RequestValidationError,
    ) -> JSONResponse:
        content = _error_content(request, "validation_error", "Request validation failed")
        content["detail"]["errors"] = jsonable_encoder(error.errors())
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=content,
        )

    return application


def _build_services(settings: Settings) -> ApiServices:
    project_root = Path(__file__).resolve().parents[2]
    paths = ProjectPaths.from_root(project_root, settings.data_dir)
    engine = create_database_engine(build_mysql_url(settings))
    repository = SqlAlchemyRepository(create_session_factory(engine))
    runtime = create_redis_runtime(settings)
    interpreter = (
        DeepSeekConversationInterpreter.from_settings(settings)
        if settings.deepseek_api_key is not None
        else None
    )

    async def close() -> None:
        await runtime.close()
        await engine.dispose()
        if interpreter is not None:
            await asyncio.to_thread(interpreter.close)

    return ApiServices(
        repository=repository,
        runtime=runtime,
        paths=paths,
        settings=settings,
        conversation_interpreter=interpreter,
        close_callback=close,
    )


def _error_content(request: Request, code: str, message: str) -> dict[str, dict[str, object]]:
    return {
        "detail": {
            "code": code,
            "message": message,
            "request_id": getattr(request.state, "request_id", "unavailable"),
        }
    }


app = create_app()
