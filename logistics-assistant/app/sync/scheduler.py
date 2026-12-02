"""Планировщик синхронизации с 1С:ТМС (пп. 7–11 ТЗ).

При старте: единовременная выгрузка всех клиентов, заказов и скриптов.
Далее по расписанию (по умолчанию каждые 10 минут) — обновление статусов.
Каждый прогон пишется в журнал sync_runs, ход работ логируется.
"""
import threading
from datetime import datetime, timedelta

from app.sync import tms_source
from app.db import get_sync_state, main_db, now_iso, set_sync_state
from app.logging_setup import log


def apply_snapshot(mode: str, data: dict) -> dict:
    """Загружает снапшот в основную базу, фиксирует изменения статусов в истории."""
    ts = now_iso()
    client_updates = order_updates = script_updates = status_updates = 0

    with main_db() as conn:
        # Клиенты
        for c in data.get("clients", []):
            conn.execute(
                """INSERT INTO clients (tms_id, name, company, phone, email,
                                        contract_number, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tms_id) DO UPDATE SET
                       name=excluded.name, company=excluded.company, phone=excluded.phone,
                       email=excluded.email, contract_number=excluded.contract_number,
                       updated_at=excluded.updated_at""",
                (c["tms_id"], c["name"], c.get("company"), c.get("phone"), c.get("email"),
                 c.get("contract_number"), ts, ts),
            )
            client_updates += 1

        client_ids = {
            row["tms_id"]: row["id"]
            for row in conn.execute("SELECT id, tms_id FROM clients")
        }

        # Скрипты контакт-центра
        for s in data.get("scripts", []):
            conn.execute(
                """INSERT INTO scripts (tms_id, code, title, topic, body, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tms_id) DO UPDATE SET
                       code=excluded.code, title=excluded.title, topic=excluded.topic,
                       body=excluded.body, updated_at=excluded.updated_at""",
                (s["tms_id"], s["code"], s["title"], s.get("topic", ""), s["body"], ts),
            )
            script_updates += 1

        # Заказы + история изменений статусов
        existing = {
            row["tms_id"]: (row["id"], row["status"])
            for row in conn.execute("SELECT id, tms_id, status FROM orders")
        }
        for o in data.get("orders", []):
            client_id = client_ids.get(o.get("client_tms_id"))
            if client_id is None:
                log.warning("Заказ %s пропущен: не найден клиент %s", o.get("number"), o.get("client_tms_id"))
                continue
            prev = existing.get(o["tms_id"])
            if prev is None:
                cur = conn.execute(
                    """INSERT INTO orders (tms_id, number, client_id, status, status_comment,
                                           from_city, to_city, cargo, weight_kg, price,
                                           planned_date, status_changed_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (o["tms_id"], o["number"], client_id, o["status"], o.get("status_comment"),
                     o.get("from_city"), o.get("to_city"), o.get("cargo"), o.get("weight_kg"),
                     o.get("price"), o.get("planned_date"), ts, ts, ts),
                )
                conn.execute(
                    "INSERT INTO order_status_history (order_id, old_status, new_status, changed_at, source) "
                    "VALUES (?, NULL, ?, ?, '1С:ТМС (создан)')",
                    (cur.lastrowid, o["status"], ts),
                )
                order_updates += 1
            else:
                order_id, old_status = prev
                changed = old_status != o["status"]
                conn.execute(
                    """UPDATE orders SET number=?, client_id=?, status=?, status_comment=?,
                           from_city=?, to_city=?, cargo=?, weight_kg=?, price=?,
                           planned_date=?, updated_at=?, status_changed_at=?
                       WHERE id=?""",
                    (o["number"], client_id, o["status"], o.get("status_comment"),
                     o.get("from_city"), o.get("to_city"), o.get("cargo"), o.get("weight_kg"),
                     o.get("price"), o.get("planned_date"), ts,
                     ts if changed else _keep(conn, order_id), order_id),
                )
                if changed:
                    conn.execute(
                        "INSERT INTO order_status_history (order_id, old_status, new_status, changed_at) "
                        "VALUES (?, ?, ?, ?)",
                        (order_id, old_status, o["status"], ts),
                    )
                    status_updates += 1
                    log.info("Заказ %s: статус «%s» -> «%s»", o["number"], old_status, o["status"])
                order_updates += 1

    return {
        "clients": client_updates,
        "orders": order_updates,
        "scripts": script_updates,
        "status_updates": status_updates,
    }


def _keep(conn, order_id: int) -> str:
    row = conn.execute("SELECT status_changed_at FROM orders WHERE id = ?", (order_id,)).fetchone()
    return row["status_changed_at"] if row else now_iso()


class SyncScheduler(threading.Thread):
    """Фоновый поток: первичная выгрузка, затем обновления по интервалу."""

    def __init__(self):
        super().__init__(daemon=True, name="tms-sync")
        self.interval = settings_interval()
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

    def run(self) -> None:
        if self._stop_event.wait(3):
            return
        while not self._stop_event.is_set():
            self.tick()
            self._stop_event.wait(self.interval)

    def tick(self) -> dict | None:
        """Один прогон синхронизации. Возвращает статистику или None, если уже идёт."""
        if not self._lock.acquire(blocking=False):
            log.info("Синхронизация уже выполняется — прогон пропущен")
            return None
        try:
            with main_db() as conn:
                initialized = get_sync_state(conn, "initialized")
            mode = "update" if initialized else "initial"
            started = now_iso()
            log.info("Запуск синхронизации с 1С:ТМС (режим: %s)", mode)
            data = tms_source.pull(mode)
            stats = apply_snapshot(mode, data)
            finished = now_iso()
            with main_db() as conn:
                conn.execute(
                    "INSERT INTO sync_runs (started_at, finished_at, mode, status, clients_cnt, "
                    "orders_cnt, scripts_cnt, status_updates) VALUES (?, ?, ?, 'ok', ?, ?, ?, ?)",
                    (started, finished, mode, stats["clients"], stats["orders"],
                     stats["scripts"], stats["status_updates"]),
                )
                next_at = (datetime.now() + timedelta(seconds=self.interval)).isoformat(timespec="seconds")
                set_sync_state(conn, "initialized", "1")
                set_sync_state(conn, "last_sync_at", finished)
                set_sync_state(conn, "next_sync_at", next_at)
            log.info("Синхронизация завершена: %s", stats)
            return stats
        except Exception as exc:  # noqa: BLE001 — пишем любой сбой в журнал
            log.exception("Ошибка синхронизации с 1С:ТМС")
            try:
                with main_db() as conn:
                    conn.execute(
                        "INSERT INTO sync_runs (started_at, finished_at, mode, status, error) "
                        "VALUES (?, ?, ?, 'error', ?)",
                        (now_iso(), now_iso(), "update", str(exc)),
                    )
            except Exception:
                log.exception("Не удалось записать сбой синхронизации в журнал")
            return None
        finally:
            self._lock.release()

    def run_now(self) -> dict | None:
        return self.tick()

    def stop(self) -> None:
        self._stop_event.set()


def settings_interval() -> int:
    from app.config import settings
    return max(60, settings.sync_interval_minutes * 60)


scheduler = SyncScheduler()
