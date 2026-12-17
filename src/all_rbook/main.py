import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from all_rbook.api.router import router
from all_rbook.core.config import Settings, get_settings
from all_rbook.core.errors import ServiceError
from all_rbook.domain.schemas import ResponseMeta
from all_rbook.mcp.server import build_mcp
from all_rbook.services.runtime import Runtime

logger = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    runtime = Runtime(settings)
    mcp_server = build_mcp(runtime)
    mcp_asgi = mcp_server.streamable_http_app()
    mcp_lifespan = getattr(mcp_asgi.router, "lifespan_context", None)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if mcp_lifespan:
            async with mcp_lifespan(mcp_asgi):
                yield
        else:
            yield
        await runtime.shutdown()

    app = FastAPI(title="all-rbook", version="0.1.0", lifespan=lifespan)
    app.state.runtime = runtime
    app.state.settings = settings
    app.state.mcp = mcp_server
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request.state.request_id = uuid4()
        token = settings.api_token
        if token and (
            request.url.path.startswith("/api/v1/") or request.url.path.startswith("/mcp")
        ):
            authorization = request.headers.get("authorization", "")
            provided = authorization.removeprefix("Bearer ")
            if not authorization.startswith("Bearer ") or not secrets.compare_digest(
                provided, token
            ):
                return JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "data": None,
                        "error": {
                            "code": "UNAUTHORIZED",
                            "message": "A valid bearer token is required.",
                            "retryable": False,
                        },
                        "meta": ResponseMeta(request_id=request.state.request_id).model_dump(
                            mode="json", exclude_none=True
                        ),
                    },
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)

    @app.exception_handler(ServiceError)
    async def service_error_handler(request: Request, exc: ServiceError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "data": None,
                "error": {"code": exc.code, "message": exc.message, "retryable": exc.retryable},
                "meta": ResponseMeta(
                    request_id=getattr(request.state, "request_id", uuid4())
                ).model_dump(mode="json", exclude_none=True),
            },
        )

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "data": None,
                "error": {"code": "REQUEST_ERROR", "message": str(exc.detail), "retryable": False},
                "meta": ResponseMeta(
                    request_id=getattr(request.state, "request_id", uuid4())
                ).model_dump(mode="json", exclude_none=True),
            },
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "data": None,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request fields are invalid.",
                    "retryable": False,
                },
                "meta": ResponseMeta(
                    request_id=getattr(request.state, "request_id", uuid4())
                ).model_dump(mode="json", exclude_none=True),
            },
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception):
        logger.error(
            "Unhandled all-rbook request error request_id=%s error_type=%s",
            getattr(request.state, "request_id", "unknown"),
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "data": None,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "The request could not be completed.",
                    "retryable": False,
                },
                "meta": ResponseMeta(
                    request_id=getattr(request.state, "request_id", uuid4())
                ).model_dump(mode="json", exclude_none=True),
            },
        )

    app.include_router(router)
    # FastMCP exposes Starlette route objects at `/mcp`; add those routes directly so
    # clients use the canonical endpoint without a nested mount path or slash redirect.
    app.router.routes.extend(mcp_asgi.router.routes)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def web_console():
        return FileResponse(WEB_DIR / "index.html")

    return app


app = create_app()

__all__ = ["app", "create_app"]
