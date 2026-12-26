import logging
import time
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.config import get_settings

settings = get_settings()
logger = logging.getLogger("marketos.requests")
app = FastAPI(title=settings.app_name)

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
DOC_PATHS = ("/docs", "/redoc")  # Swagger loads its assets from a CDN.


@app.middleware("http")
async def add_security_headers_and_log(request: Request, call_next):
    request_id = uuid4().hex[:12]
    began = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    if not request.url.path.startswith(DOC_PATHS):
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    if settings.environment == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    # The path only: query strings can hold search text.
    logger.info("%s %s %s %.1fms id=%s", request.method, request.url.path, response.status_code,
                (time.perf_counter() - began) * 1000, request_id)
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router, prefix=settings.api_v1_prefix)


def serve_web_app(application: FastAPI, directory: str) -> None:
    """Serve the built web app from the API's own origin, so one service is enough to deploy."""
    root = Path(directory).resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"MARKETOS_WEB_DIST has no index.html: {root}")
    application.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @application.get("/{path:path}", include_in_schema=False)
    def web_app(path: str) -> FileResponse:
        if path.startswith(settings.api_v1_prefix.strip("/") + "/"):
            raise HTTPException(status_code=404, detail="Not found")
        target = (root / path).resolve()
        if path and target.is_file() and target.is_relative_to(root):
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


if settings.web_dist_dir:
    serve_web_app(app, settings.web_dist_dir)
