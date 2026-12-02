"""Демо-симулятор источников данных (вместо реальных интеграций).

Эмулирует: телематику (позиции машин), Яндекс Карты (пробки/события на дороге)
и 1С:ТМС (обещанные окна и создание новых рейсов). «Дорожное» время ускорено:
DEMO_SPEED демо-минут проходит за одну реальную секунду.
"""
import logging
import random
import threading
from datetime import datetime, timedelta

from agent import db as DB
from agent import engine
from agent.config import settings

log = logging.getLogger("simulator")

CITIES = [
    "Москва", "Санкт-Петербург", "Казань", "Екатеринбург", "Новосибирск",
    "Краснодар", "Нижний Новгород", "Самара", "Уфа", "Ростов-на-Дону", "Рязань",
]

CLIENTS = [
    ("Смирнова Ольга Ивановна", "ООО «Вектор-Трейд»", "+7 903 205-33-14", "smirnova@vectortrade.ru", "email"),
    ("Ковалёв Андрей Сергеевич", "ИП Ковалёв А.С.", "+7 917 100-22-01", "kovalev@mail.ru", "lk"),
    ("Гареев Рустем Наилевич", "ООО «Поволжье-Строй»", "+7 987 310-40-55", "gareev@pvolga-stroy.ru", "sms"),
    ("Литвинова Мария Павловна", "ООО «Дом и Сад»", "+7 926 447-19-08", "litvinova@domisad.ru", "email"),
]

# (клиент_индекс, откуда, куда, путь, осталось, скорость, задержка_мин, окно_конец_через_мин)
# Два рейса (8105, 8109) уже с накопленной задержкой — предупреждения сработают
# почти сразу после старта, чтобы демо было наглядным.
INITIAL_TRIPS = [
    (0, "Казань", "Самара", 90, 40, 80, 0, 55),
    (1, "Москва", "Рязань", 200, 30, 80, 50, 40),
    (2, "Уфа", "Екатеринбург", 380, 55, 85, 15, 70),
    (3, "Краснодар", "Ростов-на-Дону", 270, 150, 85, 0, 115),
    (0, "Новосибирск", "Омск", 650, 600, 90, 0, 450),
    (1, "Нижний Новгород", "Казань", 380, 20, 80, 65, 30),
    (2, "Санкт-Петербург", "Великий Новгород", 180, 100, 80, 5, 85),
    (3, "Тула", "Калуга", 170, 100, 80, 0, 85),
]

_rng = random.Random(7)


def create_trip(conn, client_id: int, start_at=None, **over) -> int:
    """Создаёт рейс с обещанным окном («из 1С:ТМС»). Возвращает id."""
    now = DB.demo_now(conn) if start_at is None else start_at
    number_seq = int(DB.get_state(conn, "next_trip_number", "8120"))
    DB.set_state(conn, "next_trip_number", str(number_seq + 1))

    from_city, to_city = _rng.sample(CITIES, 2)
    distance = round(_rng.uniform(150, 600))
    speed = _rng.uniform(78, 90)
    remaining = distance
    # окно с запасом, чтобы новый рейс стартовал без риска
    eta = now + timedelta(minutes=remaining / speed * 60)
    window_end = eta + timedelta(minutes=_rng.uniform(25, 70))
    window_start = window_end - timedelta(minutes=240)

    row = {
        "number": f"TL-{number_seq}", "client_id": client_id,
        "from_city": from_city, "to_city": to_city,
        "distance_km": distance, "remaining_km": remaining, "speed_kmh": round(speed, 1),
        "delay_min": 0, "reason": None,
        "window_start": DB.iso(window_start), "window_end": DB.iso(window_end),
    }
    row.update(over)
    cur = conn.execute(
        """INSERT INTO trips (number, client_id, from_city, to_city, distance_km,
               remaining_km, speed_kmh, delay_min, reason, window_start, window_end,
               status, created_at, updated_at)
           VALUES (:number, :client_id, :from_city, :to_city, :distance_km,
                   :remaining_km, :speed_kmh, :delay_min, :reason, :window_start, :window_end,
                   'active', :ts, :ts)""",
        {**row, "ts": DB.iso(now)},
    )
    DB.add_event(conn, cur.lastrowid, "ORDER_CREATED",
                 f"новый рейс {row['number']}: {from_city} — {to_city}, окно {window_start:%H:%M}–{window_end:%H:%M}")
    return cur.lastrowid


class Simulator(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="demo-simulator")
        self._stop = threading.Event()

    def start(self) -> None:
        if not self.is_alive():
            super().start()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        if self._stop.wait(3):
            return
        self._ensure_demo_data()
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Ошибка тика симулятора")
            self._stop.wait(settings.sim_tick_seconds)

    def _ensure_demo_data(self) -> None:
        with DB.db() as conn:
            if DB.get_state(conn, "initialized"):
                return
            DB.set_state(conn, "demo_now", datetime.now().replace(microsecond=0).isoformat(timespec="minutes"))
            for name, company, phone, email, channel in CLIENTS:
                conn.execute(
                    "INSERT INTO clients (name, company, phone, email, channel) VALUES (?,?,?,?,?)",
                    (name, company, phone, email, channel),
                )
            base = DB.demo_now(conn)
            for i, (ci, fc, tc, dist, rem, speed, delay, wend) in enumerate(INITIAL_TRIPS):
                window_end = base + timedelta(minutes=wend)
                window_start = window_end - timedelta(minutes=180)
                conn.execute(
                    """INSERT INTO trips (number, client_id, from_city, to_city, distance_km,
                           remaining_km, speed_kmh, delay_min, reason, window_start, window_end,
                           status, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?, 'active', ?, ?)""",
                    (f"TL-{8101 + i}", ci + 1, fc, tc, dist, rem, speed, delay,
                     engine.TRAFFIC_REASONS[0] if delay >= 40 else None,
                     DB.iso(window_start), DB.iso(window_end), DB.iso(base), DB.iso(base)),
                )
            DB.set_state(conn, "next_trip_number", "8120")
            DB.set_state(conn, "initialized", "1")
            log.info("Демо-данные созданы: %d клиентов, %d рейсов", len(CLIENTS), len(INITIAL_TRIPS))

    def tick(self) -> None:
        step = settings.demo_speed * settings.sim_tick_seconds  # демо-минут за тик
        with DB.db() as conn:
            now = DB.shift_demo(conn, step)
            trips = conn.execute(
                "SELECT * FROM trips WHERE status IN ('active','at_risk','resolved','accepted_late')"
            ).fetchall()
            for trip in trips:
                t = dict(trip)
                # движение: в пробке машина ползёт, задержка постепенно вырабатывается
                eff = float(t["speed_kmh"]) * (0.3 if float(t["delay_min"] or 0) > 0 else 1.0)
                remaining = float(t["remaining_km"]) - eff * step / 60
                delay = max(0.0, float(t["delay_min"] or 0) - step * 0.5)
                ts = DB.iso(now)

                if remaining <= 0:
                    conn.execute(
                        "UPDATE trips SET remaining_km=0, delay_min=0, status='delivered', "
                        "resolved_at=COALESCE(resolved_at, ?), updated_at=? WHERE id=?",
                        (ts, ts, t["id"]),
                    )
                    DB.add_event(conn, t["id"], "DELIVERED", "груз доставлен")
                    create_trip(conn, t["client_id"])  # на смену приезжает новый рейс
                    continue

                # случайное дорожное событие (Яндекс Карты: пробка/ремонт/погода)
                if t["status"] == "active" and not t["warned_at"] and _rng.random() < 0.03:
                    add = _rng.randint(25, 80)
                    reason = _rng.choice(engine.TRAFFIC_REASONS)
                    delay += add
                    conn.execute(
                        "UPDATE trips SET reason=?, delay_min=delay_min+? WHERE id=?",
                        (reason, add, t["id"]),
                    )
                    DB.add_event(conn, t["id"], "TRAFFIC_ALERT", f"{reason}: +{add} мин")
                    log.info("Рейс %s: дорожное событие +%d мин (%s)", t["number"], add, reason)

                conn.execute(
                    "UPDATE trips SET remaining_km=?, delay_min=?, updated_at=? WHERE id=?",
                    (round(remaining, 1), round(delay, 1), ts, t["id"]),
                )

        # проверка порога — отдельным соединением ПОСЛЕ фиксации движения,
        # иначе вложенная запись в make_warning блокирует базу
        with DB.db() as conn2:
            now2 = DB.demo_now(conn2)
            for row in conn2.execute(
                "SELECT * FROM trips WHERE status='active' AND warned_at IS NULL"
            ).fetchall():
                engine.check_and_warn(row, now2)

    def force_traffic(self, trip_id: int) -> None:
        """Кнопка «создать пробку» на странице менеджера — для наглядной демонстрации."""
        with DB.db() as conn:
            trip = conn.execute("SELECT * FROM trips WHERE id=?", (trip_id,)).fetchone()
            if trip is None or trip["status"] not in ("active", "at_risk"):
                raise ValueError("Рейс не найден или уже завершён")
            add = _rng.randint(35, 75)
            reason = _rng.choice(engine.TRAFFIC_REASONS)
            conn.execute(
                "UPDATE trips SET reason=?, delay_min=delay_min+?, updated_at=? WHERE id=?",
                (reason, add, DB.demo_now_str(conn), trip_id),
            )
            DB.add_event(conn, trip_id, "TRAFFIC_ALERT", f"{reason}: +{add} мин (создано вручную)")
        with DB.db() as conn:
            refreshed = conn.execute("SELECT * FROM trips WHERE id=?", (trip_id,)).fetchone()
            engine.check_and_warn(refreshed, DB.demo_now(conn))


simulator = Simulator()
