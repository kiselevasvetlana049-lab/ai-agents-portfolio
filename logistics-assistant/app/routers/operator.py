"""Рабочее место оператора контакт-центра (эскалация диалогов, п. 6 ТЗ).

Доступ по ключу X-Operator-Key из .env. Оператор получает переданный диалог
со всей историей и отвечает клиенту в том же чате.
"""
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.db import dialogs_db, main_db, now_iso
from app.logging_setup import log

router = APIRouter(prefix="/api/operator", tags=["operator"])


class AcceptRequest(BaseModel):
    name: str = "Оператор"


class ReplyRequest(BaseModel):
    text: str


def _check_key(x_operator_key: str | None) -> None:
    if not x_operator_key or x_operator_key != settings.operator_key:
        raise HTTPException(status_code=401, detail="Неверный ключ оператора")


def _messages(conn, dialog_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT role, content, created_at FROM messages WHERE dialog_id = ? ORDER BY id",
        (dialog_id,),
    ).fetchall()
    return [dict(r) for r in rows]


@router.get("/queue")
def queue(x_operator_key: str | None = Header(default=None)):
    """Очередь диалогов, переданных операторам."""
    _check_key(x_operator_key)
    with dialogs_db() as conn:
        rows = conn.execute(
            "SELECT * FROM dialogs WHERE status IN ('escalated', 'in_progress') ORDER BY escalated_at"
        ).fetchall()
        items = []
        for d in rows:
            item = dict(d)
            item["messages"] = _messages(conn, d["id"])
            items.append(item)
    # контактные данные клиентов для обратной связи
    client_ids = {i["client_id"] for i in items}
    contacts = {}
    if client_ids:
        with main_db() as conn:
            placeholders = ",".join("?" * len(client_ids))
            for row in conn.execute(
                f"SELECT id, phone, email, company, contract_number FROM clients WHERE id IN ({placeholders})",
                tuple(client_ids),
            ):
                contacts[row["id"]] = dict(row)
    return {"items": items, "contacts": contacts}


@router.post("/dialogs/{dialog_id}/accept")
def accept(dialog_id: int, body: "AcceptRequest", x_operator_key: str | None = Header(default=None)):
    _check_key(x_operator_key)
    with dialogs_db() as conn:
        dialog = conn.execute("SELECT * FROM dialogs WHERE id = ?", (dialog_id,)).fetchone()
        if dialog is None:
            raise HTTPException(status_code=404, detail="Диалог не найден")
        conn.execute(
            "UPDATE dialogs SET status = 'in_progress', operator_name = ? WHERE id = ?",
            (body.name or "Оператор", dialog_id),
        )
        conn.execute(
            "INSERT INTO messages (dialog_id, role, content, created_at) VALUES (?, 'operator', ?, ?)",
            (dialog_id, f"Добрый день! Меня зовут {body.name or 'оператор'}. Я подключился к чату и вижу вашу переписку с ассистентом. Чем могу помочь?", now_iso()),
        )
    log.info("Диалог %d принят оператором %s", dialog_id, body.name)
    return {"ok": True}


@router.post("/dialogs/{dialog_id}/reply")
def reply(dialog_id: int, body: "ReplyRequest", x_operator_key: str | None = Header(default=None)):
    _check_key(x_operator_key)
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Пустое сообщение")
    with dialogs_db() as conn:
        dialog = conn.execute(
            "SELECT * FROM dialogs WHERE id = ? AND status = 'in_progress'", (dialog_id,)
        ).fetchone()
        if dialog is None:
            raise HTTPException(status_code=404, detail="Диалог не принят оператором")
        conn.execute(
            "INSERT INTO messages (dialog_id, role, content, created_at) VALUES (?, 'operator', ?, ?)",
            (dialog_id, text, now_iso()),
        )
    return {"ok": True}


@router.post("/dialogs/{dialog_id}/close")
def close(dialog_id: int, x_operator_key: str | None = Header(default=None)):
    _check_key(x_operator_key)
    with dialogs_db() as conn:
        conn.execute(
            "UPDATE dialogs SET status = 'closed', closed_at = ? WHERE id = ?",
            (now_iso(), dialog_id),
        )
        conn.execute(
            "INSERT INTO messages (dialog_id, role, content, created_at) VALUES (?, 'system', ?, ?)",
            (dialog_id, "Обращение закрыто оператором. Если появятся вопросы — напишите ассистенту снова.", now_iso()),
        )
    return {"ok": True}
