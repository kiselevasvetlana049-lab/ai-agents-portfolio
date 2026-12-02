"""Логирование: файл logs/app.log + консоль (п. 12 ТЗ — логирование)."""
import logging
from logging.handlers import RotatingFileHandler

from app.config import settings

_FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"


def setup_logging() -> None:
    settings.ensure_dirs()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if root.handlers:  # уже настроено (например, при reload)
        return
    formatter = logging.Formatter(_FORMAT)

    file_handler = RotatingFileHandler(
        settings.logs_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


log = logging.getLogger("app")
