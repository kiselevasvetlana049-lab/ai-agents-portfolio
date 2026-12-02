"""Конфигурация приложения. Все секреты читаются из .env, в коде ключей нет."""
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
    # Общие
    app_name: str = "Личный кабинет «ТрансЛогик»"
    secret_key: str = os.getenv("SECRET_KEY", "insecure-dev-key")
    operator_key: str = os.getenv("OPERATOR_KEY", "demo-operator-key")

    # Пути
    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    logs_dir: Path = BASE_DIR / "logs"
    main_db_path: Path = BASE_DIR / "data" / "app.db"
    dialogs_db_path: Path = BASE_DIR / "data" / "dialogs.db"
    static_dir: Path = BASE_DIR / "static"

    # Синхронизация с 1С:ТМС
    sync_interval_minutes: int = max(1, int(os.getenv("SYNC_INTERVAL_MINUTES", "10")))
    tms_base_url: str = os.getenv("TMS_BASE_URL", "").strip().rstrip("/")
    tms_api_key: str = os.getenv("TMS_API_KEY", "").strip()

    # GigaChat
    gigachat_api_key: str = os.getenv("GIGACHAT_API_KEY", "").strip()
    gigachat_scope: str = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
    gigachat_model: str = os.getenv("GIGACHAT_MODEL", "GigaChat")
    gigachat_auth_url: str = os.getenv("GIGACHAT_AUTH_URL", "https://ngw.devices.sberbank.ru:9443/api/v1/oauth")
    gigachat_api_url: str = os.getenv("GIGACHAT_API_URL", "https://gigachat.devices.sberbank.ru/api/v1")
    gigachat_verify_ssl: bool = _bool("GIGACHAT_VERIFY_SSL", "false")
    gigachat_max_tokens: int = int(os.getenv("GIGACHAT_MAX_TOKENS", "600"))
    gigachat_temperature: float = _float("GIGACHAT_TEMPERATURE", 0.3)

    # Ассистент
    confidence_threshold: float = _float("ASSISTANT_CONFIDENCE_THRESHOLD", 0.35)
    top_k: int = int(os.getenv("ASSISTANT_TOP_K", "3"))

    # Сервер
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = int(os.getenv("PORT", "8000"))

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
