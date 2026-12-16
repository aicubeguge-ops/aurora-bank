from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from backend.config import now_utc, settings
from backend.database import Base, SessionLocal, engine
from backend.routes import (
    accounts,
    admin,
    analytics,
    auth,
    cards,
    corporate,
    credit_loans_wealth,
    portal,
    transfers,
    utilities,
)

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="AURORA BANK · 极光银行 API",
    version="1.0.0",
    description="极光银行全栈模拟网银沙盒 OpenAPI 3.1 文档（模拟环境 · 无真实资金效力）。",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_sandbox_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Aurora-Sandbox"] = "simulated-no-real-funds"
    return response


# Register all business routers
app.include_router(auth.router)
app.include_router(portal.router)
app.include_router(accounts.router)
app.include_router(cards.router)
app.include_router(transfers.router)
app.include_router(utilities.router)
app.include_router(credit_loans_wealth.router)
app.include_router(analytics.router)
app.include_router(corporate.router)
app.include_router(admin.router)


@app.get("/api/health", tags=["Health"])
def health_check():
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "service": "aurora-bank",
            "env": settings.env,
            "business_time": now_utc().isoformat(),
            "sandbox_notice": "模拟环境 · 无真实资金效力",
        }
    finally:
        db.close()


# Serve static frontend assets if present
if FRONTEND_DIR.exists():
    for sub in ("css", "js", "vendor"):
        sub_path = FRONTEND_DIR / sub
        if sub_path.exists():
            app.mount(f"/{sub}", StaticFiles(directory=str(sub_path)), name=sub)


@app.get("/", include_in_schema=False)
@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str = ""):
    if full_path.startswith("api/") or full_path in ("docs", "redoc", "openapi.json"):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    index_file = FRONTEND_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return JSONResponse({"service": "AURORA BANK API", "docs": "/docs", "health": "/api/health"})
