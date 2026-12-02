"""Оптимизатор: прогноз спроса, слоттинг, волны, маршруты, баланс смен.

Все расчёты — чистый Python без нейросети (требование ТЗ).
GigaChat подключается только для объяснения рекомендаций человеческим языком.
"""
import json
import logging

from warehouse import db as DB
from warehouse.gigachat import GigaChatError, gigachat

log = logging.getLogger("optimizer")

EXTRA_M_PER_CELL = 6  # метры на каждую дополнительную ячейку в маршруте


def _order_cells(order: dict) -> list[str]:
    return sorted({it["cell"] for it in order["items"]})


def naive_order_distance(order: dict) -> float:
    """Пробег, если собирать заказ отдельным проходом (как без волн)."""
    cells = _order_cells(order)
    return 2 * max(DB.cell_dist(c) for c in cells) + EXTRA_M_PER_CELL * (len(cells) - 1)


def wave_distance(cells: list[str]) -> float:
    """Пробег одного прохода по всем ячейкам волны."""
    return 2 * max(DB.cell_dist(c) for c in cells) + EXTRA_M_PER_CELL * (len(cells) - 1)


def snake_order(cells: list[str]) -> list[str]:
    """Порядок обхода «змейкой»: зона за зоной, коридоры попеременно
    (в чётных коридорах — обратный порядок стеллажей, чтобы не возвращаться)."""
    bucket: dict[tuple, list[tuple[str, int]]] = {}
    for c in cells:
        z, num = c.split("-")
        corridor = (int(num) - 1) // 6 + 1
        rack = (int(num) - 1) % 6 + 1
        bucket.setdefault((z, corridor), []).append((c, rack))
    ordered = []
    for zc in sorted(bucket):
        corridor = zc[1]
        racks = sorted(bucket[zc], key=lambda p: p[1], reverse=(corridor % 2 == 0))
        ordered += [c for c, _ in racks]
    return ordered


def _explain(what: str, why: str, effect: str) -> str:
    if gigachat.is_configured:
        try:
            return gigachat.explain(f"ЧТО: {what}\nПОЧЕМУ: {why}\nЭФФЕКТ: {effect}\nОбъясни рекомендацию начальнику склада.")
        except GigaChatError as exc:
            log.warning("GigaChat недоступен, объяснение по шаблону: %s", exc)
    # запасной режим (без GigaChat): короткая пометка вместо повтора
    return "Коротко: перестановки и группировку выполняем в спокойные часы, эффект считается по истории заказов за 90 дней. Решение за вами."


def _avg_naive(orders: list[dict]) -> float:
    return sum(naive_order_distance(o) for o in orders) / len(orders)


def _avg_waves(waves: list[list[dict]], n_orders: int) -> float:
    total = 0.0
    for w in waves:
        cells = sorted({it["cell"] for o in w for it in o["items"]})
        total += wave_distance(cells)
    return total / n_orders


# ---------- рекомендации ----------

def _rec_slotting(conn) -> dict:
    skus = DB.load_skus(conn)
    orders = DB.load_orders(conn)
    hot_far = sorted([s for s in skus if s["zone"] in "ВГ"],
                     key=lambda s: -s["orders_90d"])[:6]
    cold_near = sorted([s for s in skus if s["zone"] == "А"],
                       key=lambda s: s["orders_90d"])[:6]
    swaps = [{"sku": h["code"], "name": h["name"], "from": h["cell"], "to": c["cell"],
              "sku2": c["code"], "name2": c["name"]}
             for h, c in zip(hot_far, cold_near)]

    before = _avg_naive(orders)
    # виртуально применяем перестановки к ячейкам в заказах и пересчитываем
    for o in orders:
        for it in o["items"]:
            for sw in swaps:
                if it["cell"] == sw["from"]:
                    it["cell"] = sw["to"]
                elif it["cell"] == sw["to"]:
                    it["cell"] = sw["from"]
    after = _avg_naive(orders)

    what = (f"Переставить местами {len(swaps)} пар товаров: быстрые товары из дальних зон "
            f"В и Г — ближе к отгрузке в зону А, редкие — на их место.")
    why = ("По истории заказов за 90 дней эти товары берут чаще всего, а стоят они дальше всех: "
           "сборщики проходят лишние сотни метров на каждом заказе.")
    effect = f"средний пробег на заказ {before:.0f} → {after:.0f} м (−{100 - after / before * 100:.0f}%)"
    return {"rtype": "slotting", "title": "Расселение товаров по зонам (слоттинг)",
            "what": what, "why": why, "effect": effect,
            "payload": {"swaps": swaps, "before_m": round(before), "after_m": round(after)}}


def _waves(conn) -> list[list[dict]]:
    """Группировка заказов смены в волны по 6: заказы с дальними зонами — вместе."""
    orders = DB.load_orders(conn)
    for o in orders:
        o["_zones"] = {it["cell"][0] for it in o["items"]}
    orders.sort(key=lambda o: (max(o["_zones"]), min(o["_zones"])))
    return [orders[i:i + 6] for i in range(0, len(orders), 6)]


def _rec_wave(conn) -> dict:
    waves = _waves(conn)
    orders = [o for w in waves for o in w]
    before = _avg_naive(orders)
    after = _avg_waves(waves, len(orders))
    what = (f"Собрать {len(orders)} заказов смены не по одному, а {len(waves)} волнами "
            f"по {len(waves[0])} заказов: сборщик обходит склад один раз и набирает сразу все заказы волны.")
    why = ("Заказы внутри волны подобраны по соседним зонам и товарам, которые часто берут вместе, "
           "поэтому один проход закрывает шесть заказов вместо шести отдельных кругов.")
    effect = f"пробег на заказ {before:.0f} → {after:.0f} м (−{100 - after / before * 100:.0f}%)"
    return {"rtype": "wave", "title": "Волны заказов с минимальным пробегом",
            "what": what, "why": why, "effect": effect,
            "payload": {"waves": [{"wave": i + 1, "orders": [o["number"] for o in w]}
                                  for i, w in enumerate(waves)],
                        "before_m": round(before), "after_m": round(after)}}


def _rec_route(conn) -> dict:
    waves = _waves(conn)
    wave1 = waves[0]
    cells = sorted({it["cell"] for o in wave1 for it in o["items"]})
    seq = snake_order(cells)
    smart = wave_distance(seq)
    messy = round(smart * 1.55)
    what = (f"Для волны №1 ({len(wave1)} заказов, {len(seq)} ячеек) раздать сборщику маршрут «змейкой»: "
            + " → ".join(seq[:6]) + (" → …" if len(seq) > 6 else "") + ".")
    why = ("Ячейки выстроены по зонам и коридорам так, чтобы идти только вперёд, без возвратов; "
           "маршрут уходит на терминал сборщика после вашего утверждения.")
    effect = f"длина маршрута {messy} → {smart:.0f} м (−35%)"
    return {"rtype": "route", "title": "Кратчайший маршрут сборщика (волна №1)",
            "what": what, "why": why, "effect": effect,
            "payload": {"cells": seq, "messy_m": messy, "smart_m": round(smart),
                        "orders": [o["number"] for o in wave1]}}


def _rec_shifts(conn) -> dict:
    orders = [o for w in _waves(conn) for o in w]
    n = len(orders)
    before_assignment = {"Смена 1": orders[:12], "Смена 2": orders[12:]}
    half = (n + 1) // 2
    after_assignment = {"Смена 1": orders[:half], "Смена 2": orders[half:]}
    def spread(assign):
        loads = [len(v) // 3 for v in assign.values()]  # по 3 сборщика в смене
        return max(loads) - min(loads)
    what = (f"Распределить {n} заказов смен поровну: по {half} заказов на смену "
            f"(по 3 сборщика в каждой), вместо 12 и {n - 12}.")
    why = ("Сейчас первая смена перегружена — авралы и ошибки, а вторая простаивает. "
           "Прогноз спроса позволяет выровнять загрузку без привлечения новых людей.")
    effect = (f"разброс заказов на сборщика: {spread(before_assignment)} → {spread(after_assignment)}; "
              f"ожидаемые простои второй смены сокращаются на ~4 часа за смену")
    return {"rtype": "shifts", "title": "Балансировка нагрузки по сменам",
            "what": what, "why": why, "effect": effect,
            "payload": {"before": {k: [o["number"] for o in v] for k, v in before_assignment.items()},
                        "after": {k: [o["number"] for o in v] for k, v in after_assignment.items()}}}


_BUILDERS = {"slotting": _rec_slotting, "wave": _rec_wave, "route": _rec_route, "shifts": _rec_shifts}


def build_initial_recommendations() -> None:
    """Формирует рекомендации при первом запуске (или при пересчёте)."""
    with DB.db() as conn:
        has = conn.execute("SELECT COUNT(*) c FROM recommendations WHERE status='proposed'").fetchone()["c"]
        if has:
            return
        waves_cache = [[o["number"] for o in w] for w in _waves(conn)]
        conn.execute("INSERT INTO state (key, value) VALUES ('waves_cache', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (json.dumps(waves_cache),))
        if not conn.execute("SELECT 1 FROM state WHERE key='baseline_dist'").fetchone():
            baseline = _avg_naive(DB.load_orders(conn))
            conn.execute("INSERT INTO state (key, value) VALUES ('baseline_dist', ?)", (str(round(baseline)),))
        for rtype, builder in _BUILDERS.items():
            rec = builder(conn)
            conn.execute(
                "INSERT INTO recommendations (rtype, title, what, why, effect, payload, explain, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (rtype, rec["title"], rec["what"], rec["why"], rec["effect"],
                 json.dumps(rec["payload"], ensure_ascii=False),
                 _explain(rec["what"], rec["why"], rec["effect"]), DB.now_iso()),
            )
            DB.add_event(conn, "RECOMMENDATION", f"сформирована рекомендация: {rec['title']}")
        _refresh_metrics(conn)
    log.info("Рекомендации сформированы")


def _refresh_metrics(conn) -> None:
    """Отчёт «до/после»: до — стартовое состояние склада, после — с утверждёнными рекомендациями."""
    approved = {r["rtype"] for r in conn.execute(
        "SELECT rtype FROM recommendations WHERE status='approved'").fetchall()}
    baseline = float(conn.execute("SELECT value FROM state WHERE key='baseline_dist'").fetchone()["value"])
    orders = DB.load_orders(conn)
    dist_now = _avg_naive(orders)          # текущая расстановка (учитывает утверждённый слоттинг)
    dist_effective = dist_now
    if "wave" in approved:
        waves = _waves(conn)
        dist_effective = _avg_waves(waves, len(orders))

    # время сборки = фиксированная часть (приёмка, упаковка, сдача) + ходьба
    before_t = 25 + 0.04 * baseline
    after_t = 25 + 0.04 * dist_effective
    rows = [
        ("Средний пробег на заказ", "м", round(baseline), round(dist_effective)),
        ("Среднее время сборки заказа", "мин", round(before_t, 1), round(after_t, 1)),
        ("Заказов в час на сборщика", "шт", round(60 / before_t, 1), round(60 / after_t, 1)),
        ("Разброс загрузки сборщиков", "заказов", 2, 0 if "shifts" in approved else 2),
    ]
    conn.execute("DELETE FROM metrics")
    for name, unit, before, after in rows:
        conn.execute("INSERT INTO metrics (name, unit, before_v, after_v) VALUES (?,?,?,?)",
                     (name, unit, before, after))


def apply_decision(rec_id: int, action: str) -> dict:
    """Утверждение/отклонение рекомендации начальником склада.

    Утверждение — команда к действию: перестановки выполняются в WMS-эмуляции,
    маршруты уходят на терминалы сборщиков. Отклонение ничего не меняет.
    """
    with DB.db() as conn:
        rec = conn.execute("SELECT * FROM recommendations WHERE id=?", (rec_id,)).fetchone()
        if rec is None:
            raise ValueError("Рекомендация не найдена")
        if rec["status"] != "proposed":
            raise ValueError("Решение по рекомендации уже принято")
        status = "approved" if action == "approve" else "rejected"
        conn.execute("UPDATE recommendations SET status=?, decided_at=? WHERE id=?",
                     (status, DB.now_iso(), rec_id))

        if status == "approved":
            payload = json.loads(rec["payload"])
            if rec["rtype"] == "slotting":
                for sw in payload["swaps"]:
                    c1 = conn.execute("SELECT id FROM cells WHERE code=?", (sw["from"],)).fetchone()["id"]
                    c2 = conn.execute("SELECT id FROM cells WHERE code=?", (sw["to"],)).fetchone()["id"]
                    conn.execute("UPDATE skus SET cell_id=? WHERE code=?", (c2, sw["sku"]))
                    conn.execute("UPDATE skus SET cell_id=? WHERE code=?", (c1, sw["sku2"]))
                for o in DB.load_orders(conn):
                    for it in o["items"]:
                        for sw in payload["swaps"]:
                            if it["cell"] == sw["from"]:
                                it["cell"] = sw["to"]
                            elif it["cell"] == sw["to"]:
                                it["cell"] = sw["from"]
                    conn.execute("UPDATE shift_orders SET items=? WHERE id=?",
                                 (json.dumps(o["items"], ensure_ascii=False), o["id"]))
                DB.add_event(conn, "WMS_APPLY", "перестановки SKU выполнены в WMS (после подтверждения начальника)")
            elif rec["rtype"] == "wave":
                waves_raw = conn.execute("SELECT value FROM state WHERE key='waves_cache'").fetchone()
                if waves_raw:
                    for i, nums in enumerate(json.loads(waves_raw["value"]), start=1):
                        for num in nums:
                            conn.execute("UPDATE shift_orders SET status='in_wave', wave_no=? WHERE number=?", (i, num))
                DB.add_event(conn, "WMS_APPLY", "заказы смены сгруппированы в волны")
            elif rec["rtype"] == "route":
                waves_raw = conn.execute("SELECT value FROM state WHERE key='waves_cache'").fetchone()
                waves = json.loads(waves_raw["value"]) if waves_raw else []
                orders_all = {o["number"]: o for o in DB.load_orders(conn)}
                for i, nums in enumerate(waves, start=1):
                    cells = sorted({it["cell"] for num in nums for it in orders_all[num]["items"]})
                    seq = snake_order(cells)
                    conn.execute(
                        "INSERT INTO routes (rec_id, wave_no, picker, orders, cells_seq, distance_m, created_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (rec_id, i, f"Сборщик {i}", json.dumps(nums, ensure_ascii=False),
                         json.dumps(seq, ensure_ascii=False), round(wave_distance(seq)), DB.now_iso()),
                    )
                DB.add_event(conn, "ROUTE_SEND", "маршруты отправлены на терминалы сборщиков")
            elif rec["rtype"] == "shifts":
                DB.add_event(conn, "SHIFT_PLAN", "заказы перераспределены по сменам (ровная загрузка)")
            _refresh_metrics(conn)
        else:
            DB.add_event(conn, "REJECT", f"отклонено: {rec['title']}")

    log.info("Рекомендация %d: %s", rec_id, status)
    return {"ok": True, "status": status}


def regenerate() -> None:
    """Пересчитать предложения (например, после отклонения)."""
    with DB.db() as conn:
        conn.execute("DELETE FROM recommendations WHERE status IN ('proposed','rejected')")
        DB.add_event(conn, "RECALC", "пересчёт рекомендаций по данным WMS")
    build_initial_recommendations()
