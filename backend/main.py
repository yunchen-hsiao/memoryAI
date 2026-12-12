"""MemoryAI API entry point.

Run locally:  uvicorn main:app --reload --port 8000
Routes live in routers/; shared setup in app_core.py; business logic in services/.
"""

from __future__ import annotations

import logging
import os
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

import app_core  # noqa: F401 - loads .env, validates config, configures logging
from observability import new_request_id, request_id_context
from routers import chat, dashboard, graph, imports, memories, people, reports, system

logger = logging.getLogger("memoryai")

app = FastAPI(title="MemoryAI API")

# Browsers forbid allow_origins=["*"] with credentials, so origins are whitelisted.
# Production origins: ALLOWED_ORIGINS=https://your-app.vercel.app,https://your-domain.com
_default_origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
_extra_origins = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(_default_origins + _extra_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_observability_middleware(request: Request, call_next):
    request_id = new_request_id(request.headers.get("X-Request-ID"))
    token = request_id_context.set(request_id)
    started = time.perf_counter()
    response = None
    try:
        response = await call_next(request)
        return response
    except Exception:
        logger.exception("http_request_failed", extra={"method": request.method, "path": request.url.path})
        raise
    finally:
        logger.info("http_request", extra={
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code if response else 500,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        })
        if response is not None:
            response.headers["X-Request-ID"] = request_id
        request_id_context.reset(token)


# Order matters: dashboard registers /api/memories/monthly_summary, which must come
# before memories' /api/memories/{memory_id}.
for module in (system, dashboard, memories, imports, chat, graph, people, reports):
    app.include_router(module.router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
