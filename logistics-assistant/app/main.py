"""Приложение «Личный кабинет + Умный ассистент» (FastAPI)."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import init_databases
from app.logging_setup import log, setup_logging
from app.routers import auth, cabinet, chat, operator, sync_api
from app.sync.scheduler import scheduler


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging()
    init_databases()
    scheduler.start()
    log.info("Приложение запущено: %s", settings.app_name)
    yield
    scheduler.stop()
    log.info("Приложение остановлено")


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(auth.router)
app.include_router(cabinet.router)
app.include_router(chat.router)
app.include_router(operator.router)
app.include_router(sync_api.router)

app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "app": settings.app_name,
        "gigachat_configured": bool(settings.gigachat_api_key),
        "tms_mode": "http" if settings.tms_base_url else "demo",
    }


@app.get("/")
def index():
    return FileResponse(settings.static_dir / "index.html")


@app.get("/operator")
def operator_page():
    return FileResponse(settings.static_dir / "operator.html")
