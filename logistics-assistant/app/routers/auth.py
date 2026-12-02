"""Авторизация в личном кабинете (демо-режим: вход выбором клиента).

В боевой системе вход заменяется на реальную аутентификацию ЛК
(логин/пароль или СМС); механика подписанной cookie остаётся той же.
"""
import hashlib
import hmac

from fastapi import APIRouter, Cookie, HTTPException, Response
from pydantic import BaseModel

from app.config import settings
from app.db import main_db

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "lk_session"


def _sign(client_id: int) -> str:
    return hmac.new(
        settings.secret_key.encode(), f"client:{client_id}".encode(), hashlib.sha256
    ).hexdigest()


def set_session(response: Response, client_id: int) -> None:
    response.set_cookie(
        SESSION_COOKIE, f"{client_id}.{_sign(client_id)}",
        httponly=True, samesite="lax", max_age=7 * 24 * 3600,
    )


def get_current_client(lk_session: str | None = Cookie(default=None)) -> dict:
    if not lk_session or "." not in lk_session:
        raise HTTPException(status_code=401, detail="Требуется вход в личный кабинет")
    client_id_str, _, signature = lk_session.partition(".")
    if not hmac.compare_digest(_sign(int(client_id_str)), signature):
        raise HTTPException(status_code=401, detail="Неверная сессия")
    with main_db() as conn:
        row = conn.execute("SELECT * FROM clients WHERE id = ?", (int(client_id_str),)).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="Клиент не найден")
    return dict(row)


@router.get("/clients")
def list_clients():
    """Список демо-клиентов для экрана входа."""
    with main_db() as conn:
        rows = conn.execute(
            "SELECT id, name, company, contract_number FROM clients ORDER BY name"
        ).fetchall()
    return {"clients": [dict(r) for r in rows]}


class LoginRequest(BaseModel):
    client_id: int


@router.post("/login")
def login(body: LoginRequest, response: Response):
    with main_db() as conn:
        row = conn.execute("SELECT id FROM clients WHERE id = ?", (body.client_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    set_session(response, body.client_id)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}
