"""FastAPI application entrypoint, lifespan seeding, middleware, and error handlers."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes import audit, auth, observability, requests
from app.core.config import get_settings
from app.core.logging import RequestIdMiddleware, configure_logging, get_request_id
from app.core.security import seed_initial_users
from app.db.session import AsyncSessionLocal, engine
from app.services.provisioner import DomainError

logger = logging.getLogger("netpulse.app")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize structured logging, seed initial users safely, and dispose DB engine."""
    settings = get_settings()
    configure_logging(settings.log_level)

    if not settings.jwt_secret_key:
        logger.warning("jwt_secret_key_missing")

    try:
        async with AsyncSessionLocal() as session:
            await seed_initial_users(session, settings)
    except SQLAlchemyError as exc:
        logger.warning(
            "initial_seed_skipped_db_unavailable",
            extra={"error": str(exc)},
        )

    yield
    await engine.dispose()


def _error_response(
    status_code: int,
    detail: str,
    code: str,
    request: Request,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    req_id = getattr(request.state, "request_id", None) or get_request_id() or str(uuid.uuid4())
    merged_headers = dict(headers or {})
    merged_headers["X-Request-ID"] = req_id
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail, "code": code, "request_id": req_id},
        headers=merged_headers,
    )


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    configure_logging(settings.log_level)

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )
    application.add_middleware(RequestIdMiddleware)

    @application.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        return _error_response(exc.status_code, str(exc), exc.code, request)

    @application.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        code = f"HTTP_{exc.status_code}"
        return _error_response(
            exc.status_code,
            str(exc.detail),
            code,
            request,
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            str(exc.errors()),
            "VALIDATION_ERROR",
            request,
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, _exc: Exception) -> JSONResponse:
        logger.exception("unhandled_application_error")
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Internal server error",
            "INTERNAL_SERVER_ERROR",
            request,
        )

    application.include_router(observability.router)
    application.include_router(auth.router)
    application.include_router(audit.router)
    application.include_router(requests.router)

    frontend_dir = _resolve_frontend_dir()
    if frontend_dir is not None:
        application.mount(
            "/static",
            StaticFiles(directory=frontend_dir),
            name="frontend-static",
        )

        @application.get("/", include_in_schema=False)
        async def serve_portal_index() -> FileResponse:
            return FileResponse(frontend_dir / "index.html")

    return application


def _resolve_frontend_dir() -> Path | None:
    container_dir = Path("/app/frontend")
    if (container_dir / "index.html").is_file():
        return container_dir
    local_dir = Path(__file__).resolve().parents[2] / "frontend"
    if (local_dir / "index.html").is_file():
        return local_dir
    return None


app = create_app()
