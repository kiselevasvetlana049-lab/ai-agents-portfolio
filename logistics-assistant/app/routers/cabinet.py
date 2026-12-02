"""Заказы, профиль и настройки клиента личного кабинета."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.db import main_db, now_iso
from app.routers.auth import get_current_client

router = APIRouter(prefix="/api", tags=["cabinet"])


@router.get("/orders")
def list_orders(client: dict = Depends(get_current_client)):
    with main_db() as conn:
        rows = conn.execute(
            """SELECT id, number, status, status_comment, from_city, to_city, cargo,
                      weight_kg, price, planned_date, status_changed_at, updated_at
               FROM orders WHERE client_id = ? ORDER BY updated_at DESC""",
            (client["id"],),
        ).fetchall()
    return {"orders": [dict(r) for r in rows]}


@router.get("/orders/{order_id}")
def order_details(order_id: int, client: dict = Depends(get_current_client)):
    with main_db() as conn:
        order = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND client_id = ?",
            (order_id, client["id"]),
        ).fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail="Заказ не найден")
        history = conn.execute(
            "SELECT old_status, new_status, changed_at, source FROM order_status_history "
            "WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
    return {"order": dict(order), "history": [dict(r) for r in history]}


@router.get("/profile")
def get_profile(client: dict = Depends(get_current_client)):
    return {
        "profile": {
            "name": client["name"],
            "company": client["company"],
            "phone": client["phone"],
            "email": client["email"],
            "contract_number": client["contract_number"],
            "notify_email": bool(client["notify_email"]),
            "notify_sms": bool(client["notify_sms"]),
        }
    }


class ProfileUpdate(BaseModel):
    phone: str | None = None
    email: str | None = None
    notify_email: bool | None = None
    notify_sms: bool | None = None


@router.put("/profile")
def update_profile(body: ProfileUpdate, client: dict = Depends(get_current_client)):
    with main_db() as conn:
        conn.execute(
            """UPDATE clients SET
                   phone = COALESCE(?, phone),
                   email = COALESCE(?, email),
                   notify_email = COALESCE(?, notify_email),
                   notify_sms = COALESCE(?, notify_sms),
                   updated_at = ?
               WHERE id = ?""",
            (body.phone, body.email,
             None if body.notify_email is None else int(body.notify_email),
             None if body.notify_sms is None else int(body.notify_sms),
             now_iso(), client["id"]),
        )
    return {"ok": True}
