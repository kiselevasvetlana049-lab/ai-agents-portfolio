"""Статус и ручной запуск синхронизации с 1С:ТМС (пп. 7–11 ТЗ)."""
from fastapi import APIRouter, Depends

from app.db import get_sync_state, main_db
from app.routers.auth import get_current_client
from app.sync.scheduler import scheduler

router = APIRouter(prefix="/api/sync", tags=["sync"])


@router.get("/status")
def sync_status(client: dict = Depends(get_current_client)):
    with main_db() as conn:
        last_run = conn.execute(
            "SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return {
            "last_sync_at": get_sync_state(conn, "last_sync_at"),
            "next_sync_at": get_sync_state(conn, "next_sync_at"),
            "interval_minutes": scheduler.interval // 60,
            "last_run": dict(last_run) if last_run else None,
        }


@router.post("/run")
def run_now(client: dict = Depends(get_current_client)):
    stats = scheduler.run_now()
    return {"ok": stats is not None, "stats": stats}
