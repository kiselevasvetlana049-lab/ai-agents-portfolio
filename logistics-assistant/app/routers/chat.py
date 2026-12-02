"""Чат «Умного ассистента» и история обращений (п. 6, 12 ТЗ)."""
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import assistant
from app.config import settings
from app.db import dialogs_db, main_db, now_iso
from app.logging_setup import log
from app.routers.auth import get_current_client

router = APIRouter(prefix="/api/chat", tags=["chat"])

HANDOFF_NOTICE = (
    "Диалог передан оператору контакт-центра. Оператор увидит всю историю "
    "переписки и ответит в этом же чате."
)


def _dialog_messages(conn, dialog_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, role, content, meta, created_at FROM messages "
        "WHERE dialog_id = ? ORDER BY id",
        (dialog_id,),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        try:
            item["meta"] = json.loads(item["meta"]) if item["meta"] else None
        except json.JSONDecodeError:
            item["meta"] = None
        result.append(item)
    return result


def _load_order(order_id: int, client_id: int) -> dict | None:
    with main_db() as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND client_id = ?", (order_id, client_id)
        ).fetchone()
    return dict(row) if row else None


class DialogRequest(BaseModel):
    order_id: int | None = None


@router.post("/dialog")
def open_dialog(body: DialogRequest, client: dict = Depends(get_current_client)):
    """Открывает активный диалог (создаёт при необходимости) и возвращает историю."""
    order = _load_order(body.order_id, client["id"]) if body.order_id else None
    with dialogs_db() as conn:
        dialog = conn.execute(
            "SELECT * FROM dialogs WHERE client_id = ? AND status != 'closed' ORDER BY id DESC",
            (client["id"],),
        ).fetchone()
        if dialog is None:
            order_ref = order["number"] if order else None
            cur = conn.execute(
                "INSERT INTO dialogs (client_id, client_name, order_id, order_number, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (client["id"], client["name"],
                 order["id"] if order else None, order_ref, now_iso()),
            )
            dialog = conn.execute(
                "SELECT * FROM dialogs WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        messages = _dialog_messages(conn, dialog["id"])
        return {"dialog": dict(dialog), "messages": messages}


@router.get("/messages")
def get_messages(dialog_id: int, client: dict = Depends(get_current_client)):
    with dialogs_db() as conn:
        dialog = conn.execute(
            "SELECT * FROM dialogs WHERE id = ? AND client_id = ?",
            (dialog_id, client["id"]),
        ).fetchone()
        if dialog is None:
            raise HTTPException(status_code=404, detail="Диалог не найден")
        return {"dialog": dict(dialog), "messages": _dialog_messages(conn, dialog_id)}


class MessageRequest(BaseModel):
    dialog_id: int
    text: str


@router.post("/message")
def send_message(body: MessageRequest, client: dict = Depends(get_current_client)):
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Пустое сообщение")

    with dialogs_db() as conn:
        dialog = conn.execute(
            "SELECT * FROM dialogs WHERE id = ? AND client_id = ? AND status != 'closed'",
            (body.dialog_id, client["id"]),
        ).fetchone()
        if dialog is None:
            raise HTTPException(status_code=404, detail="Активный диалог не найден")
        dialog = dict(dialog)
        conn.execute(
            "INSERT INTO messages (dialog_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
            (dialog["id"], text, now_iso()),
        )

        # Пока диалог у оператора, ассистент не вмешивается
        if dialog["status"] in ("escalated", "in_progress"):
            return {
                "answer": None,
                "handoff": True,
                "dialog_status": dialog["status"],
                "confidence": None,
            }

    order = _load_order(dialog["order_id"], client["id"]) if dialog["order_id"] else None
    reply = assistant.build_reply(client, text, order)
    must_escalate = reply.escalated or reply.confidence < settings.confidence_threshold

    with dialogs_db() as conn:
        conn.execute(
            "INSERT INTO messages (dialog_id, role, content, meta, created_at) "
            "VALUES (?, 'assistant', ?, ?, ?)",
            (dialog["id"], reply.content,
             json.dumps({
                 "confidence": reply.confidence,
                 "matched_scripts": [m["title"] for m in reply.matched],
                 "source": reply.source,
             }, ensure_ascii=False), now_iso()),
        )
        new_status = dialog["status"]
        if must_escalate and dialog["status"] == "active":
            new_status = "escalated"
            conn.execute(
                "UPDATE dialogs SET status = 'escalated', escalated_at = ? WHERE id = ?",
                (now_iso(), dialog["id"]),
            )
            conn.execute(
                "INSERT INTO messages (dialog_id, role, content, created_at) "
                "VALUES (?, 'system', ?, ?)",
                (dialog["id"], HANDOFF_NOTICE, now_iso()),
            )
            log.info("Диалог %d передан оператору (уверенность %.2f, источник %s)",
                     dialog["id"], reply.confidence, reply.source)

    return {
        "answer": reply.content,
        "confidence": reply.confidence,
        "matched_scripts": [m["title"] for m in reply.matched],
        "source": reply.source,
        "escalated": must_escalate,
        "dialog_status": new_status,
    }


class EscalateRequest(BaseModel):
    dialog_id: int
    reason: str | None = None


@router.post("/escalate")
def escalate(body: EscalateRequest, client: dict = Depends(get_current_client)):
    """Явная передача диалога оператору по запросу клиента."""
    with dialogs_db() as conn:
        dialog = conn.execute(
            "SELECT * FROM dialogs WHERE id = ? AND client_id = ? AND status NOT IN ('closed')",
            (body.dialog_id, client["id"]),
        ).fetchone()
        if dialog is None:
            raise HTTPException(status_code=404, detail="Диалог не найден")
        if dialog["status"] == "active":
            conn.execute(
                "UPDATE dialogs SET status = 'escalated', escalated_at = ? WHERE id = ?",
                (now_iso(), body.dialog_id),
            )
        elif dialog["status"] != "escalated":
            raise HTTPException(status_code=400, detail="Диалог уже у оператора")
        conn.execute(
            "INSERT INTO messages (dialog_id, role, content, created_at) VALUES (?, 'system', ?, ?)",
            (body.dialog_id, HANDOFF_NOTICE, now_iso()),
        )
        dialog = conn.execute("SELECT * FROM dialogs WHERE id = ?", (body.dialog_id,)).fetchone()
    log.info("Диалог %d передан оператору по запросу клиента", body.dialog_id)
    return {"dialog": dict(dialog)}


class CloseRequest(BaseModel):
    dialog_id: int


@router.post("/close")
def close_dialog(body: CloseRequest, client: dict = Depends(get_current_client)):
    with dialogs_db() as conn:
        conn.execute(
            "UPDATE dialogs SET status = 'closed', closed_at = ? "
            "WHERE id = ? AND client_id = ?",
            (now_iso(), body.dialog_id, client["id"]),
        )
    return {"ok": True}


@router.get("/history")
def history(client: dict = Depends(get_current_client)):
    """Все обращения клиента (хранятся в отдельной базе диалогов)."""
    with dialogs_db() as conn:
        dialogs = conn.execute(
            "SELECT * FROM dialogs WHERE client_id = ? ORDER BY id DESC",
            (client["id"],),
        ).fetchall()
        result = []
        for d in dialogs:
            result.append({
                "dialog": dict(d),
                "messages": _dialog_messages(conn, d["id"]),
            })
    return {"items": result}
