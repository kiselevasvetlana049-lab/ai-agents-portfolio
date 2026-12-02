"""Создание Flask-приложения агента оптимизации склада."""
import logging
from pathlib import Path

from flask import Flask, send_from_directory

from warehouse.config import settings
from warehouse.db import init_db, seed_demo_data
from warehouse.optimizer import build_initial_recommendations

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s [%(name)s] %(message)s")
log = logging.getLogger("warehouse-agent")


def create_app() -> Flask:
    base_dir = Path(__file__).resolve().parent.parent
    app = Flask(__name__, static_folder=str(base_dir / "static"), static_url_path="/static")

    init_db()
    seed_demo_data()
    build_initial_recommendations()

    from warehouse.api import bp

    app.register_blueprint(bp)

    @app.route("/")
    def chief_page():
        """Кабинет начальника склада: рекомендации + утверждение + голос."""
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/picker")
    def picker_page():
        """Терминал сборщика: утверждённые маршруты."""
        return send_from_directory(app.static_folder, "picker.html")

    @app.route("/api/health")
    def health():
        return {
            "status": "ok",
            "app": "Агент оптимизации складской логистики «ТрансЛогик»",
            "gigachat_configured": bool(settings.gigachat_api_key),
            "mode": "демо (WMS-данные сгенерированы)",
            "rule": "система предлагает — начальник склада утверждает",
        }

    log.info("Приложение запущено: http://127.0.0.1:5002 (терминал сборщика: /picker)")
    return app
