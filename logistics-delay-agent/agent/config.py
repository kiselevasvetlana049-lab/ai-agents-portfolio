"""Конфигурация. Все секреты — в .env, в коде ключей нет."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


class Settings:
    app_name: str = "Агент контроля задержек доставки"
    secret_key: str = os.getenv("SECRET_KEY", "insecure-dev-key")

    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    db_path: Path = BASE_DIR / "data" / "agent.db"

    # Порог риска из ТЗ (руководитель поменяла 15 на 20 минут)
    delay_threshold_minutes: float = _float("DELAY_THRESHOLD_MINUTES", 20)

    # Демо-симуляция: тик и ускорение «дорожного» времени
    sim_tick_seconds: float = _float("SIM_TICK_SECONDS", 3)
    demo_speed: float = _float("DEMO_SPEED", 2)  # демо-минут за реальную секунду

    # GigaChat
    gigachat_api_key: str = os.getenv("GIGACHAT_API_KEY", "").strip()
    gigachat_scope: str = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
    gigachat_model: str = os.getenv("GIGACHAT_MODEL", "GigaChat")
    gigachat_auth_url: str = os.getenv("GIGACHAT_AUTH_URL", "https://ngw.devices.sberbank.ru:9443/api/v1/oauth")
    gigachat_api_url: str = os.getenv("GIGACHAT_API_URL", "https://gigachat.devices.sberbank.ru/api/v1")
    gigachat_verify_ssl: bool = _bool("GIGACHAT_VERIFY_SSL", "false")
    gigachat_max_tokens: int = int(os.getenv("GIGACHAT_MAX_TOKENS", "400"))
    gigachat_temperature: float = _float("GIGACHAT_TEMPERATURE", 0.3)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
