"""Создание Flask-приложения и запуск фонового симулятора."""
import logging
from pathlib import Path

from flask import Flask, send_from_directory

from agent.config import settings
from agent.db import init_db
from agent.simulator import simulator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
)
log = logging.getLogger("delay-agent")


def create_app() -> Flask:
    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(__name__, static_folder=str(base_dir / "static"), static_url_path="/static")
    app.secret_key = settings.secret_key

    init_db()
    simulator.start()

    from agent.api import bp

    app.register_blueprint(bp)

    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/manager")
    def manager():
        return send_from_directory(app.static_folder, "manager.html")

    @app.route("/api/health")
    def health():
        return {
            "status": "ok",
            "app": "Агент контроля задержек доставки «ТрансЛогик»",
            "gigachat_configured": bool(settings.gigachat_api_key),
            "mode": "демо (телематика, пробки и 1С:ТМС эмулируются)",
            "threshold_minutes": settings.delay_threshold_minutes,
        }

    log.info("Приложение запущено: http://127.0.0.1:5001")
    return app
