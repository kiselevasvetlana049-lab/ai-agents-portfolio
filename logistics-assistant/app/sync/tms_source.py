"""Источник данных 1С:ТМС.

Если задан TMS_BASE_URL — данные забираются по HTTP из реальной системы
(HTTP-сервисы 1С). Иначе используется встроенный демо-генератор.

Контракт JSON-эндпоинтов реальной системы (см. README):
  GET {TMS_BASE_URL}/clients -> [{"tms_id","name","company","phone","email","contract_number"}]
  GET {TMS_BASE_URL}/orders  -> [{"tms_id","number","client_tms_id","status","status_comment",
                                  "from_city","to_city","cargo","weight_kg","price",
                                  "planned_date","updated_at"}]
  GET {TMS_BASE_URL}/scripts -> [{"tms_id","code","title","topic","body"}]
"""
import httpx

from app.config import settings
from app.logging_setup import log
from app.sync import demo_tms


def pull(mode: str) -> dict:
    if not settings.tms_base_url:
        return demo_tms.pull(mode)
    return _pull_remote(mode)


def _pull_remote(mode: str) -> dict:
    headers = {}
    if settings.tms_api_key:
        headers["Authorization"] = f"Basic {settings.tms_api_key}"
    result = {}
    with httpx.Client(timeout=30, headers=headers) as client:
        for name in ("clients", "orders", "scripts"):
            resp = client.get(f"{settings.tms_base_url}/{name}")
            resp.raise_for_status()
            result[name] = resp.json()
    log.info("Забраны данные из 1С:ТМС %s: клиентов=%d, заказов=%d, скриптов=%d",
             mode, len(result.get("clients", [])), len(result.get("orders", [])), len(result.get("scripts", [])))
    return result
