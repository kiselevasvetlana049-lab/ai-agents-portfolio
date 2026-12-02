"""REST API агента склада."""
import json

from flask import Blueprint, jsonify, request

from warehouse import db as DB
from warehouse.optimizer import apply_decision, regenerate

bp = Blueprint("api", __name__)


@bp.route("/api/overview")
def overview():
    with DB.db() as conn:
        recs = []
        for r in conn.execute(
            "SELECT * FROM recommendations ORDER BY CASE status WHEN 'proposed' THEN 0 ELSE 1 END, id"
        ).fetchall():
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            recs.append(d)
        metrics = [dict(m) for m in conn.execute("SELECT * FROM metrics ORDER BY id")]
        events = [dict(e) for e in conn.execute(
            "SELECT * FROM events ORDER BY id DESC LIMIT 30")]
        routes_cnt = conn.execute("SELECT COUNT(*) c FROM routes").fetchone()["c"]
        skus_cnt = conn.execute("SELECT COUNT(*) c FROM skus").fetchone()["c"]
        orders_cnt = conn.execute("SELECT COUNT(*) c FROM shift_orders").fetchone()["c"]
        hot_far = conn.execute(
            """SELECT COUNT(*) c FROM skus s JOIN cells c ON c.id=s.cell_id
               JOIN zones z ON z.id=c.zone_id WHERE z.code IN ('В','Г') AND s.orders_90d > 300"""
        ).fetchone()["c"]
    counters = {
        "proposed": sum(1 for r in recs if r["status"] == "proposed"),
        "approved": sum(1 for r in recs if r["status"] == "approved"),
        "rejected": sum(1 for r in recs if r["status"] == "rejected"),
        "routes_sent": routes_cnt,
    }
    return {
        "counters": counters,
        "summary": {"skus": skus_cnt, "orders": orders_cnt, "hot_in_far_zones": hot_far},
        "recommendations": recs,
        "metrics": metrics,
        "events": events,
        "voice_hint": "Нажмите 🔊, чтобы прослушать рекомендацию; кнопка 🎤 включает голосовое управление.",
    }


@bp.route("/api/recommendations/<int:rec_id>/decide", methods=["POST"])
def decide(rec_id: int):
    body = request.get_json(force=True)
    action = body.get("action")
    if action not in ("approve", "reject"):
        return jsonify({"detail": "action должен быть approve или reject"}), 400
    try:
        result = apply_decision(rec_id, action)
    except ValueError as exc:
        return jsonify({"detail": str(exc)}), 400
    return result


@bp.route("/api/recommendations/regenerate", methods=["POST"])
def regen():
    regenerate()
    return {"ok": True}


@bp.route("/api/picker/routes")
def picker_routes():
    with DB.db() as conn:
        routes = []
        for r in conn.execute("SELECT * FROM routes ORDER BY wave_no").fetchall():
            d = dict(r)
            d["orders"] = json.loads(d["orders"])
            d["cells_seq"] = json.loads(d["cells_seq"])
            routes.append(d)
    return {"routes": routes}
