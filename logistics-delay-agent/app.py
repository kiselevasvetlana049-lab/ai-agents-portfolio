"""Точка входа. Запуск: python app.py -> http://127.0.0.1:5001"""
from agent import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=False)
