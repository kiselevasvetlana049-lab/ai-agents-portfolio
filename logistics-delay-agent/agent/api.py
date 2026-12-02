"""REST API: личный кабинет клиента и сводка менеджера."""
import hashlib
import hmac
import json

from flask import Blueprint, jsonify, request

from agent import db as DB
from agent.config import settings
from agent.engine import apply_choice, eta_dt
from agent.simulator import simulator

bp = Blueprint("api", __name__)

SESSION_COOKIE = "lk_session"


# ---------- подписанная сессия клиента (демо-вход) ----------

def _sign(client_id: int) -> str:
    return hmac.new(settings.secret_key.encode(), f"client:{client_id}".encode(), hashlib.sha256).hexdigest()


def _current_client():
    raw = request.cookies.get(SESSION_COOKIE, "")
    client_id_str, _, signature = raw.partition(".")
    if not client_id_str or not signature or not hmac.compare_digest(_sign(int(client_id_str)), signature):
        return None
    with DB.db() as conn:
        row = conn.execute("SELECT * FROM clients WHERE id = ?", (int(client_id_str),)).fetchone()
    return dict(row) if row else None


# ---------- страницы ----------

@bp.route("/api/clients")
def clients():
    with DB.db() as conn:
        rows = conn.execute("SELECT id, name, company FROM clients ORDER BY name").fetchall()
    return {"clients": [dict(r) for r in rows]}


@bp.route("/api/auth/login", methods=["POST"])
def login():
    body = request.get_json(force=True)
    with DB.db() as conn:
        row = conn.execute("SELECT id FROM clients WHERE id = ?", (body.get("client_id"),)).fetchone()
    if row is None:
        return jsonify({"detail": "Клиент не найден"}), 404
    resp = jsonify({"ok": True})
    resp.set_cookie(SESSION_COOKIE, f"{row['id']}.{_sign(row['id'])}",
                    httponly=True, samesite="Lax", max_age=7 * 24 * 3600)
    return resp


@bp.route("/api/auth/logout", methods=["POST"])
def logout():
    resp = jsonify({"ok": True})
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ---------- личный кабинет клиента ----------

@bp.route("/api/me/state")
def me_state():
    client = _current_client()
    if client is None:
        return jsonify({"detail": "Требуется вход"}), 401
    with DB.db() as conn:
        now = DB.demo_now(conn)
        trips = conn.execute(
            "SELECT * FROM trips WHERE client_id = ? ORDER BY updated_at DESC", (client["id"],)
        ).fetchall()
        items = []
        for t in trips:
            t = dict(t)
            t["eta"] = DB.iso(eta_dt(t, now)) if t["status"] not in ("delivered", "rescheduled") else None
            wlist = []
            for w in conn.execute(
                "SELECT * FROM warnings WHERE trip_id = ? ORDER BY id DESC", (t["id"],)
            ).fetchall():
                w = dict(w)
                w["options"] = json.loads(w["options_json"])
                del w["options_json"]
                wlist.append(w)
            t["warnings"] = [w for w in wlist if w["status"] == "sent"]
            t["answered"] = [w for w in wlist if w["status"] == "answered"]
            items.append(t)
        notifications = conn.execute(
            "SELECT * FROM notifications WHERE client_id = ? ORDER BY id DESC LIMIT 12",
            (client["id"],),
        ).fetchall()
    channel_name = {"lk": "личный кабинет", "sms": "SMS на телефон", "email": "email"}[client["channel"]]
    return {
        "client": client,
        "channel_name": channel_name,
        "demo_now": DB.iso(now),
        "trips": items,
        "notifications": [dict(n) for n in notifications],
    }


@bp.route("/api/warnings/<int:warning_id>/choose", methods=["POST"])
def choose(warning_id: int):
    if _current_client() is None:
        return jsonify({"detail": "Требуется вход"}), 401
    body = request.get_json(force=True)
    try:
        result = apply_choice(warning_id, int(body.get("option_id")))
    except ValueError as exc:
        return jsonify({"detail": str(exc)}), 400
    return result


# ---------- сводка менеджера / диспетчера ----------

@bp.route("/api/manager/overview")
def overview():
    with DB.db() as conn:
        now = DB.demo_now(conn)
        trips = []
        for t in conn.execute(
            """SELECT t.*, c.name AS client_name, c.company AS client_company, c.channel
               FROM trips t JOIN clients c ON c.id = t.client_id
               ORDER BY CASE t.status WHEN 'at_risk' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, t.updated_at DESC"""
        ).fetchall():
            t = dict(t)
            t["eta"] = DB.iso(eta_dt(t, now)) if t["status"] in ("active", "at_risk") else None
            trips.append(t)
        warnings = []
        for w in conn.execute(
            """SELECT w.*, t.number AS trip_number, t.from_city, t.to_city, c.name AS client_name
               FROM warnings w JOIN trips t ON t.id = w.trip_id JOIN clients c ON c.id = t.client_id
               ORDER BY w.id DESC LIMIT 30"""
        ).fetchall():
            w = dict(w)
            w["options"] = json.loads(w["options_json"])
            del w["options_json"]
            warnings.append(w)
        events = [dict(e) for e in conn.execute(
            "SELECT e.*, t.number AS trip_number FROM events e LEFT JOIN trips t ON t.id = e.trip_id "
            "ORDER BY e.id DESC LIMIT 40"
        ).fetchall()]
        crm = [dict(c) for c in conn.execute(
            "SELECT cc.*, t.number AS trip_number FROM crm_cards cc LEFT JOIN trips t ON t.id = cc.trip_id "
            "ORDER BY cc.id DESC LIMIT 20"
        ).fetchall()]
        notifications = [dict(n) for n in conn.execute(
            "SELECT n.*, t.number AS trip_number FROM notifications n "
            "LEFT JOIN trips t ON t.id = n.trip_id ORDER BY n.id DESC LIMIT 25"
        ).fetchall()]
        counters = {
            "at_risk": sum(1 for t in trips if t["status"] == "at_risk"),
            "warned_total": conn.execute("SELECT COUNT(*) c FROM warnings").fetchone()["c"],
            "answered": conn.execute("SELECT COUNT(*) c FROM warnings WHERE status='answered'").fetchone()["c"],
            "delivered": sum(1 for t in trips if t["status"] == "delivered"),
        }
    return {
        "demo_now": DB.iso(now),
        "threshold_minutes": settings.delay_threshold_minutes,
        "trips": trips,
        "warnings": warnings,
        "events": events,
        "crm_cards": crm,
        "notifications": notifications,
        "counters": counters,
    }


@bp.route("/api/manager/traffic", methods=["POST"])
def traffic():
    """Демо-кнопка: вручную создать дорожное событие по рейсу."""
    body = request.get_json(force=True)
    trip_id = body.get("trip_id")
    if trip_id is None:
        return jsonify({"detail": "Не указан рейс"}), 400
    try:
        simulator.force_traffic(int(trip_id))
    except ValueError as exc:
        return jsonify({"detail": str(exc)}), 400
    return {"ok": True}
