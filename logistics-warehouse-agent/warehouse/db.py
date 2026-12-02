"""Слой данных: SQLite (data/warehouse.db) + демо-данные склада.

Демо-склад (эмуляция выгрузки из WMS): 4 зоны, 72 ячейки, 60 SKU
с оборачиваемостью за 90 дней, 18 заказов на текущую смену.
"""
import json
import random
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from warehouse.config import settings

_rng = random.Random(11)


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def db():
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS zones (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, dist_m INTEGER
);

CREATE TABLE IF NOT EXISTS cells (
    id INTEGER PRIMARY KEY, zone_id INTEGER NOT NULL REFERENCES zones(id),
    code TEXT UNIQUE NOT NULL, corridor INTEGER NOT NULL, rack INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS skus (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
    category TEXT NOT NULL, orders_90d INTEGER NOT NULL, season_note TEXT,
    cell_id INTEGER NOT NULL REFERENCES cells(id)
);

CREATE TABLE IF NOT EXISTS shift_orders (
    id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
    items TEXT NOT NULL,           -- JSON: [{"sku":"SK-07","qty":2,"cell":"Б-04"}]
    status TEXT NOT NULL DEFAULT 'new',  -- new | in_wave
    wave_no INTEGER
);

CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY, rtype TEXT NOT NULL, title TEXT NOT NULL,
    what TEXT NOT NULL, why TEXT NOT NULL, effect TEXT NOT NULL,
    payload TEXT NOT NULL, explain TEXT, status TEXT NOT NULL DEFAULT 'proposed',
    created_at TEXT NOT NULL, decided_at TEXT
);

CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY, rec_id INTEGER NOT NULL, wave_no INTEGER NOT NULL,
    picker TEXT NOT NULL, orders TEXT NOT NULL, cells_seq TEXT NOT NULL,
    distance_m REAL NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL,
    before_v REAL NOT NULL, after_v REAL, rec_id INTEGER
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, type TEXT NOT NULL, payload TEXT, created_at TEXT NOT NULL
);
"""

_CATEGORIES = [
    ("Напитки", ["Вода 5л", "Сок яблочный 1л", "Кола 0.5л", "Энергетик 0.45л", "Чай листовой 100г", "Кофе молотый 250г",
                 "Морс клюквенный 1л", "Квас 1.5л", "Минералка 0.5л"]),
    ("Крупы и бакалея", ["Рис 900г", "Гречка 800г", "Овсянка 400г", "Мука 2кг", "Сахар 1кг", "Соль 1кг", "Макароны 450г",
                         "Пшено 900г", "Перловка 900г", "Лапша 350г", "Кукурузная крупа 700г", "Горох 800г"]),
    ("Консервы", ["Тушёнка 375г", "Сгущёнка 380г", "Горошек 400г", "Кукуруза 340г", "Шпроты 160г", "Сайра 250г",
                  "Фасоль 400г", "Оливки 300г", "Тунец 185г", "Паштет 250г"]),
    ("Снеки", ["Чипсы 140г", "Сухарики 40г", "Орехи 150г", "Печенье 300г", "Вафли 220г", "Шоколад 90г", "Мармелад 200г",
               "Хлебцы 100г", "Пряники 300г", "Кукурузные палочки 80г", "Семечки 150г"]),
    ("Бытовая химия", ["Порошок 3кг", "Мыло 90г", "Шампунь 380мл", "Гель для посуды 500мл", "Салфетки 100шт", "Мешки 30л",
                       "Гель универсальный 1л", "Отбеливатель 1л", "Кондиционер 900мл", "Чистящий крем 500мл"]),
    ("Уход и гигиена", ["Зубная паста 100мл", "Щётка", "Пена для бритья", "Дезодорант 150мл", "Ватные диски 100шт",
                        "Бумага 8шт", "Влажные салфетки 60шт", "Полотенце 70x140"]),
]

_SEASON = {
    "Кофе молотый 250г": "пик спроса осенью и зимой",
    "Чай листовой 100г": "пик спроса зимой",
    "Вода 5л": "пик спроса летом",
    "Средство от насекомых": None,
    "Шоколад 90г": "пик в праздничные периоды",
    "Порошок 3кг": "ровный спрос круглый год",
}


def _zone_dist(code: str) -> int:
    return {"А": 45, "Б": 95, "В": 155, "Г": 225}[code[0]]


def cell_dist(cell: str) -> int:
    """Физическое расстояние до ячейки зависит только от её зоны."""
    return _zone_dist(cell)


def init_db() -> None:
    settings.ensure_dirs()
    with db() as conn:
        conn.executescript(_SCHEMA)


def seed_demo_data() -> None:
    """Создаёт демо-склад при первом запуске (эмуляция выгрузки из WMS)."""
    settings.ensure_dirs()
    with db() as conn:
        if conn.execute("SELECT 1 FROM state WHERE key='seeded'").fetchone():
            return

        zones = [("А", "Зона отбора, у отгрузки", 45), ("Б", "Зона основного хранения", 95),
                 ("В", "Зона редкого спроса", 155), ("Г", "Дальний резерв", 225)]
        for code, name, dist in zones:
            conn.execute("INSERT INTO zones (code, name, dist_m) VALUES (?,?,?)", (code, name, dist))
        zone_ids = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM zones")}

        # ячейки: 3 коридора по 6 стеллажей в каждой зоне
        cell_ids = {}
        for zc in "АБВГ":
            for corridor in (1, 2, 3):
                for rack in range(1, 7):
                    code = f"{zc}-{(corridor - 1) * 6 + rack:02d}"
                    cur = conn.execute(
                        "INSERT INTO cells (zone_id, code, corridor, rack) VALUES (?,?,?,?)",
                        (zone_ids[zc], code, corridor, rack),
                    )
                    cell_ids[code] = cur.lastrowid

        # 60 SKU; оборачиваемость по убыванию (топ «горячие»)
        sku_list = []
        idx = 0
        for cat, names in _CATEGORIES:
            for nm in names:
                idx += 1
                # ципфоподобное распределение спроса
                orders_90d = int(920 / (1 + 0.16 * idx) + _rng.uniform(-12, 12))
                sku_list.append((f"SK-{idx:02d}", f"{nm}", cat, max(18, orders_90d)))
        all_cells = list(cell_ids)
        _rng.shuffle(all_cells)
        # специально портим расстановку: горячие — в дальние зоны, холодные — у отгрузки
        hot_cells_far = [c for c in all_cells if c[0] in "ВГ"]
        cold_cells_near = [c for c in all_cells if c[0] == "А"]
        placements = {}
        for i, sku in enumerate(sku_list):
            code, name, cat, freq = sku
            if i < 10 and hot_cells_far:            # топ-10 «не на месте»
                cell = hot_cells_far.pop()
            elif i >= 50 and cold_cells_near:       # холодные у отгрузки
                cell = cold_cells_near.pop()
            else:
                cell = all_cells[i]
            placements[code] = cell
            conn.execute(
                "INSERT INTO skus (code, name, category, orders_90d, season_note, cell_id) "
                "VALUES (?,?,?,?,?,?)",
                (code, name, cat, freq, _SEASON.get(name), cell_ids[cell]),
            )

        # 18 заказов на смену (3–6 позиций)
        sku_codes = [s[0] for s in sku_list]
        weights = [s[3] for s in sku_list]
        for n in range(1, 19):
            picks = _rng.choices(sku_codes, weights=weights, k=_rng.randint(3, 6))
            items = []
            for pc in picks:
                cell = conn.execute(
                    "SELECT c.code FROM skus s JOIN cells c ON c.id = s.cell_id WHERE s.code = ?",
                    (pc,),
                ).fetchone()["code"]
                items.append({"sku": pc, "qty": _rng.randint(1, 3), "cell": cell})
            conn.execute(
                "INSERT INTO shift_orders (number, items) VALUES (?, ?)",
                (f"ЗК-{3400 + n}", json.dumps(items, ensure_ascii=False)),
            )

        conn.execute("INSERT INTO state (key, value) VALUES ('seeded', ?)", (now_iso(),))
        conn.execute(
            "INSERT INTO events (type, payload, created_at) VALUES ('WMS_SYNC', ?, ?)",
            ("загружены данные WMS: 4 зоны, 72 ячейки, 60 SKU, 18 заказов смены", now_iso()),
        )


def add_event(conn: sqlite3.Connection, type_: str, payload: str) -> None:
    conn.execute("INSERT INTO events (type, payload, created_at) VALUES (?,?,?)",
                 (type_, payload, now_iso()))


def load_skus(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT s.id, s.code, s.name, s.category, s.orders_90d, s.season_note,
                  c.code AS cell, z.code AS zone, z.dist_m
           FROM skus s JOIN cells c ON c.id = s.cell_id JOIN zones z ON z.id = c.zone_id"""
    ).fetchall()
    return [dict(r) for r in rows]


def load_orders(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM shift_orders ORDER BY id").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["items"] = json.loads(d["items"])
        out.append(d)
    return out
