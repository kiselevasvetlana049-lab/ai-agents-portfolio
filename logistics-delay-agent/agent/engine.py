"""Движок агента: прогноз прибытия, порог риска, предупреждения, выбор клиента.

Расчёты — чистый Python без нейросети (требование ТЗ). GigaChat подключается
только для текста предупреждения и подтверждения.
"""
import json
import logging
from datetime import timedelta

from agent import db as DB
from agent.config import settings
from agent.gigachat import GigaChatError, gigachat

log = logging.getLogger("engine")

TRAFFIC_REASONS = [
    "плотный поток и ремонтные работы на трассе",
    "авария, движение в одну полосу",
    "неблагоприятные погодные условия на маршруте",
    "ограничение движения большегрузов в городе",
    "перегруз на сортировочном центре идёт дольше планового",
]


def eta_minutes(trip, now) -> float:
    """Прогноз прибытия в минутах: остаток пути + накопленная задержка."""
    travel = float(trip["remaining_km"]) / max(float(trip["speed_kmh"]), 1) * 60
    return travel + float(trip["delay_min"] or 0)


def eta_dt(trip, now):
    return now + timedelta(minutes=eta_minutes(trip, now))


def check_and_warn(trip, now) -> bool:
    """Если прогноз вылезает за обещанное окно больше порога — предупреждение.

    Одно предупреждение на рейс (без спама) — требование ТЗ.
    """
    if trip["warned_at"] or trip["status"] not in ("active",):
        return False
    window_end = DB.parse(trip["window_end"])
    over = (eta_dt(trip, now) - window_end).total_seconds() / 60
    if over <= settings.delay_threshold_minutes:
        return False

    delay_from = int(round(over / 5.0) * 5)
    delay_to = delay_from + 25
    make_warning(dict(trip), delay_from, delay_to, now)
    return True


def _options(trip, now, delay_from, delay_to) -> list[dict]:
    eta = eta_dt(trip, now)
    new_start = eta + timedelta(minutes=10)
    # округляем до 5 минут
    discard = timedelta(minutes=new_start.minute % 5, seconds=new_start.second)
    new_start -= discard
    new_end = new_start + timedelta(minutes=90)
    tomorrow = (now + timedelta(days=1)).replace(hour=9, minute=0)
    return [
        {
            "id": 1,
            "title": f"Новое окно доставки сегодня: {new_start:%H:%M}–{new_end:%H:%M}",
            "window_start": DB.iso(new_start),
            "window_end": DB.iso(new_end),
        },
        {"id": 2, "title": f"Оставить доставку сегодня, но с опозданием примерно на {delay_from}–{delay_to} минут"},
        {"id": 3, "title": f"Перенести на другой рейс: завтра, {tomorrow:%H:%M}–13:00"},
    ]


def _template_warning(trip, options, delay_from, delay_to) -> str:
    route = f"{trip['from_city']} — {trip['to_city']}"
    opts = "; ".join(f"{o['id']}) {o['title'].lower()}" for o in options)
    return (
        f"Здравствуйте! По вашему заказу №{trip['number']} ({route}) есть риск сдвижения "
        f"времени доставки. Обещанное окно: {DB.parse(trip['window_start']):%H:%M}–"
        f"{DB.parse(trip['window_end']):%H:%M}. Причина: {trip['reason'] or 'задержка на маршруте'}. "
        f"Ожидаемое опоздание ориентировочно {delay_from}–{delay_to} минут. "
        f"Пожалуйста, выберите, как поступим: {opts}. "
        "Точное время прибытия не гарантируем, но будем держать вас в курсе."
    )


def make_warning(trip: dict, delay_from: int, delay_to: int, now) -> None:
    """Создаёт предупреждение: текст (GigaChat/шаблон), карточку CRM, уведомления."""
    with DB.db() as conn:
        client = conn.execute(
            "SELECT * FROM clients WHERE id = ?", (trip["client_id"],)
        ).fetchone()
        options = _options(trip, now, delay_from, delay_to)

        text = None
        if gigachat.is_configured:
            user_prompt = (
                f"ЗАКАЗ: №{trip['number']}, маршрут {trip['from_city']} — {trip['to_city']}. "
                f"ОБЕЩАННОЕ ОКНО (из 1С:ТМС): {DB.parse(trip['window_start']):%H:%M}–{DB.parse(trip['window_end']):%H:%M}. "
                f"ПРИЧИНА: {trip['reason'] or 'задержка на маршруте'}. "
                f"ОЖИДАЕМАЯ ЗАДЕРЖКА: примерно {delay_from}–{delay_to} минут. "
                "ВАРИАНТЫ РЕШЕНИЯ: " + "; ".join(o["title"] for o in options) + ". "
                "Напиши предупреждение клиенту."
            )
            try:
                text = gigachat.warning_text(user_prompt)
            except GigaChatError as exc:
                log.warning("GigaChat недоступен, предупреждение по шаблону: %s", exc)
        if not text:
            text = _template_warning(trip, options, delay_from, delay_to)

        ts = DB.iso(now)
        cur = conn.execute(
            "INSERT INTO warnings (trip_id, text, reason, delay_from_min, delay_to_min, "
            "options_json, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'sent', ?)",
            (trip["id"], text, trip["reason"], delay_from, delay_to,
             json.dumps(options, ensure_ascii=False), ts),
        )
        warning_id = cur.lastrowid

        conn.execute(
            "UPDATE trips SET status = 'at_risk', warned_at = ?, updated_at = ? WHERE id = ?",
            (ts, ts, trip["id"]),
        )
        DB.add_event(conn, trip["id"], "ETA_SHIFTED",
                     f"прогноз за окном более {settings.delay_threshold_minutes:.0f} мин "
                     f"(задержка ~{delay_from}–{delay_to} мин)")
        conn.execute(
            "INSERT INTO crm_cards (trip_id, warning_id, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (trip["id"], warning_id,
             f"Отправлено предупреждение по заказу №{trip['number']}: задержка ~{delay_from}–{delay_to} мин "
             f"({trip['reason'] or 'задержка на маршруте'}). Ожидается ответ клиента.",
             ts, ts),
        )
        conn.execute(
            "INSERT INTO notifications (trip_id, client_id, channel, text, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (trip["id"], trip["client_id"], client["channel"] if client else "lk", text, ts),
        )
    log.info("Предупреждение по рейсу %s: задержка ~%d-%d мин", trip["number"], delay_from, delay_to)


def _confirm_text(trip, option_title) -> str:
    if gigachat.is_configured:
        try:
            return gigachat.confirm_text(
                f"Заказ №{trip['number']}. Клиент выбрал вариант: {option_title}. "
                "Подтверди, что выбор принят и передан в 1С:ТМС."
            )
        except GigaChatError:
            pass
    return (
        f"Принято! По заказу №{trip['number']} зафиксировано решение: {option_title.lower()}. "
        "Выбор передан в 1С:ТМС и назначенному менеджеру."
    )


def apply_choice(warning_id: int, option_id: int) -> dict:
    """Клиент выбрал вариант: фиксируем решение и пишем обратно в «1С:ТМС»."""
    with DB.db() as conn:
        warning = conn.execute(
            "SELECT * FROM warnings WHERE id = ?", (warning_id,)
        ).fetchone()
        if warning is None:
            raise ValueError("Предупреждение не найдено")
        if warning["status"] == "answered":
            raise ValueError("Ответ по этому предупреждению уже принят")
        options = json.loads(warning["options_json"])
        option = next((o for o in options if o["id"] == option_id), None)
        if option is None:
            raise ValueError("Такого варианта нет")

        trip = dict(conn.execute(
            "SELECT * FROM trips WHERE id = ?", (warning["trip_id"],)
        ).fetchone())
        client = conn.execute(
            "SELECT * FROM clients WHERE id = ?", (trip["client_id"],)
        ).fetchone()
        now = DB.demo_now(conn)
        ts = DB.iso(now)

        # «Запись обратно в 1С:ТМС» в демо = изменение рейса в нашей базе
        if option_id == 1:   # новое окно сегодня (времена зафиксированы в самом варианте)
            new_start, new_end = option["window_start"], option["window_end"]
            conn.execute(
                "UPDATE trips SET status='resolved', window_start=?, window_end=?, "
                "chosen_option=?, resolved_at=?, updated_at=? WHERE id=?",
                (new_start, new_end, option_id, ts, ts, trip["id"]),
            )
            DB.add_event(conn, trip["id"], "CLIENT_RESPONSE", f"выбрано: {option['title']}")
            DB.add_event(conn, trip["id"], "WINDOW_CHANGED",
                         f"окно перенесено на {DB.parse(new_start):%H:%M}–{DB.parse(new_end):%H:%M} (записано в 1С:ТМС)")
        elif option_id == 2:  # остаёмся с опозданием
            conn.execute(
                "UPDATE trips SET status='accepted_late', chosen_option=?, resolved_at=?, updated_at=? "
                "WHERE id=?",
                (option_id, ts, ts, trip["id"]),
            )
            DB.add_event(conn, trip["id"], "CLIENT_RESPONSE", f"выбрано: {option['title']}")
        else:  # другой рейс завтра
            conn.execute(
                "UPDATE trips SET status='rescheduled', chosen_option=?, resolved_at=?, updated_at=? "
                "WHERE id=?",
                (option_id, ts, ts, trip["id"]),
            )
            DB.add_event(conn, trip["id"], "CLIENT_RESPONSE", f"выбрано: {option['title']}")
            tomorrow = (now + timedelta(days=1)).replace(hour=9, minute=0)
            from agent.simulator import create_trip
            create_trip(conn, trip["client_id"], start_at=tomorrow)
            DB.add_event(conn, trip["id"], "RESCHEDULED",
                         "создан новый рейс на завтра 09:00–13:00 (записано в 1С:ТМС)")

        conn.execute(
            "UPDATE warnings SET status='answered', answered_at=? WHERE id=?",
            (ts, warning_id),
        )
        conn.execute(
            "UPDATE crm_cards SET note = note || ' Клиент выбрал: ' || ?, updated_at=? "
            "WHERE warning_id=?",
            (option["title"], ts, warning_id),
        )
        confirm = _confirm_text(trip, option["title"])
        conn.execute(
            "INSERT INTO notifications (trip_id, client_id, channel, text, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (trip["id"], trip["client_id"], client["channel"] if client else "lk", confirm, ts),
        )
    log.info("Рейс %s: клиент выбрал вариант %d", trip["number"], option_id)
    return {"ok": True, "confirm": confirm}
