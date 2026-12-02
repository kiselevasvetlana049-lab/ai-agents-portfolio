"""Точка входа. Запуск: python app.py -> http://127.0.0.1:5002"""
from warehouse import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5002, debug=False)
