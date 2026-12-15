"""Database layer for AgroSmartAI (SQLite).

All tables are created here, plus small helpers (q = query, ex = execute)
and a demo-data seeder so the project looks alive on the first run.
"""
import math
import os
import random
import secrets
import sqlite3
from datetime import date, datetime, timedelta

from flask import g
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("AGRO_DB", os.path.join(BASE_DIR, "agrosmart.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'farmer',
  api_key TEXT UNIQUE,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS crops(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  variety TEXT DEFAULT '',
  plot TEXT DEFAULT 'Plot A',
  area_acres REAL DEFAULT 1,
  planted_on TEXT NOT NULL,
  harvest_days INTEGER NOT NULL DEFAULT 120,
  status TEXT NOT NULL DEFAULT 'growing'
);
CREATE TABLE IF NOT EXISTS growth_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  crop_id INTEGER NOT NULL REFERENCES crops(id) ON DELETE CASCADE,
  logged_on TEXT NOT NULL,
  height_cm REAL,
  health INTEGER DEFAULT 4,
  note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS weeds(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  crop_id INTEGER REFERENCES crops(id) ON DELETE SET NULL,
  plot TEXT NOT NULL,
  weed_type TEXT DEFAULT 'Unknown grass',
  coverage_pct REAL NOT NULL,
  detected_on TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  removed_on TEXT,
  method TEXT DEFAULT '',
  note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS watering_schedules(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  crop_id INTEGER REFERENCES crops(id) ON DELETE SET NULL,
  time TEXT NOT NULL,
  days TEXT NOT NULL,
  duration_min INTEGER NOT NULL DEFAULT 30,
  liters REAL NOT NULL DEFAULT 100,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS watering_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  schedule_id INTEGER REFERENCES watering_schedules(id) ON DELETE SET NULL,
  done_on TEXT NOT NULL,
  done_at TEXT NOT NULL,
  liters REAL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'done'
);
CREATE TABLE IF NOT EXISTS bottles(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  product TEXT NOT NULL,
  capacity_ml REAL NOT NULL,
  remaining_ml REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS fertilizer_plans(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  crop_id INTEGER REFERENCES crops(id) ON DELETE SET NULL,
  product TEXT NOT NULL,
  npk TEXT DEFAULT '',
  dose_ml REAL NOT NULL DEFAULT 100,
  bottle_id INTEGER REFERENCES bottles(id) ON DELETE SET NULL,
  every_days INTEGER NOT NULL DEFAULT 15,
  time TEXT NOT NULL DEFAULT '06:00',
  start_date TEXT NOT NULL,
  last_done TEXT,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS fertilizer_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plan_id INTEGER REFERENCES fertilizer_plans(id) ON DELETE SET NULL,
  done_at TEXT NOT NULL,
  dose_ml REAL
);
CREATE TABLE IF NOT EXISTS reminders(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  note TEXT DEFAULT '',
  due_at TEXT NOT NULL,
  repeat TEXT NOT NULL DEFAULT 'none',
  done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sensor_readings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  ts TEXT NOT NULL,
  soil_moisture REAL,
  temperature REAL,
  humidity REAL,
  source TEXT DEFAULT 'manual'
);
CREATE TABLE IF NOT EXISTS activity_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER,
  ts TEXT NOT NULL,
  action TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sensor_user_ts ON sensor_readings(user_id, ts);
"""

DEFAULT_SETTINGS = {
    "farm_name": "My Smart Farm",
    "location_name": "Ahmedabad, Gujarat",
    "latitude": "23.0225",
    "longitude": "72.5714",
    "moisture_low": "30",
    "moisture_high": "70",
    "allow_register": "1",
    "assistant_name": "Jarvis",
}


# --------------------------------------------------------------------------
# connection helpers
# --------------------------------------------------------------------------
def _connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def get_db():
    if "db" not in g:
        g.db = _connect()
    return g.db


def close_db(exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def q(sql, args=(), one=False):
    """Run a SELECT. one=True returns a single row (or None)."""
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    if one:
        return rows[0] if rows else None
    return rows


def ex(sql, args=()):
    """Run INSERT/UPDATE/DELETE and commit. Returns last inserted id."""
    con = get_db()
    cur = con.execute(sql, args)
    con.commit()
    return cur.lastrowid


def get_settings():
    if "settings" not in g:
        s = dict(DEFAULT_SETTINGS)
        s.update({r["key"]: r["value"] for r in q("SELECT key, value FROM settings")})
        g.settings = s
    return g.settings


def set_setting(key, value):
    ex(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    g.pop("settings", None)


# --------------------------------------------------------------------------
# first-run setup
# --------------------------------------------------------------------------
def add_user(con, username, password, full_name, role="farmer"):
    cur = con.execute(
        "INSERT INTO users(username, password_hash, full_name, role, api_key, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (
            username.lower(),
            generate_password_hash(password),
            full_name,
            role,
            secrets.token_urlsafe(16),
            datetime.now().strftime("%Y-%m-%d %H:%M"),
        ),
    )
    con.commit()
    return cur.lastrowid


def init_db():
    con = _connect()
    con.executescript(SCHEMA)
    try:
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    for k, v in DEFAULT_SETTINGS.items():
        con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v))
    if con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        add_user(con, "admin", os.environ.get("ADMIN_PASSWORD", "admin123"), "Administrator", "admin")
        farmer = add_user(con, "farmer", "farmer123", "Demo Farmer", "farmer")
        seed_demo(con, farmer)
    con.commit()
    con.close()


# --------------------------------------------------------------------------
# demo data
# --------------------------------------------------------------------------
def seed_demo(con, uid):
    """Fill an account with realistic sample data (crops, weeds, schedules...)."""
    today = date.today()
    now = datetime.now()

    def d(offset):
        return (today + timedelta(days=offset)).isoformat()

    # ---- crops -----------------------------------------------------------
    crops = [
        ("Cotton", "Bt hybrid", "Plot A", 2.0, -95, 170, 120),
        ("Groundnut", "GG-20", "Plot B", 1.5, -60, 110, 45),
        ("Tomato", "Hybrid", "Plot C", 0.5, -35, 110, 150),
        ("Wheat", "GW-496", "Plot D", 1.0, -12, 120, 90),
    ]
    crop_ids = {}
    for name, var, plot, area, off, days, hmax in crops:
        cur = con.execute(
            "INSERT INTO crops(user_id,name,variety,plot,area_acres,planted_on,harvest_days) "
            "VALUES(?,?,?,?,?,?,?)",
            (uid, name, var, plot, area, d(off), days),
        )
        cid = cur.lastrowid
        crop_ids[name] = cid
        elapsed = -off
        points = 6
        for i in range(points):
            day = max(3, int(3 + (elapsed - 3) * i / (points - 1)))
            h = hmax / (1 + math.exp(-(day - days * 0.35) / (days * 0.12)))
            con.execute(
                "INSERT INTO growth_logs(crop_id,logged_on,height_cm,health,note) VALUES(?,?,?,?,?)",
                (cid, d(-(elapsed - day)), round(h, 1), random.choice([4, 4, 5, 3]), ""),
            )

    # ---- weeds -----------------------------------------------------------
    weeds = [
        ("Plot A", "Cotton", "Congress grass (Parthenium)", 18, -4, "active", None, "", "Patches between rows"),
        ("Plot B", "Groundnut", "Nutsedge (motha)", 8, -2, "active", None, "", ""),
        ("Plot C", "Tomato", "Crabgrass", 27, -3, "active", None, "", "Heavy near drip line"),
        ("Plot A", "Cotton", "Barnyard grass", 12, -20, "removed", d(-10), "Manual weeding", ""),
    ]
    for plot, crop, wtype, cov, off, status, rem, method, note in weeds:
        con.execute(
            "INSERT INTO weeds(user_id,crop_id,plot,weed_type,coverage_pct,detected_on,status,removed_on,method,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, crop_ids[crop], plot, wtype, cov, d(off), status, rem, method, note),
        )

    # ---- watering schedules ----------------------------------------------
    sched = [
        ("Cotton", "06:30", "0,2,4", 45, 800),
        ("Groundnut", "17:30", "1,3,5", 40, 500),
        ("Tomato", "06:00", "0,1,2,3,4,5,6", 20, 150),
        ("Wheat", "07:00", "0,3", 30, 400),
    ]
    for crop, t, days, dur, lit in sched:
        con.execute(
            "INSERT INTO watering_schedules(user_id,crop_id,time,days,duration_min,liters) VALUES(?,?,?,?,?,?)",
            (uid, crop_ids[crop], t, days, dur, lit),
        )
    # a few past watering logs so the weekly chart has data
    for back in range(1, 7):
        day = today - timedelta(days=back)
        con.execute(
            "INSERT INTO watering_logs(user_id,schedule_id,done_on,done_at,liters,status) VALUES(?,?,?,?,?,?)",
            (uid, 3, day.isoformat(), f"{day.isoformat()} 06:05", 150, "done"),
        )
        if day.weekday() in (0, 2, 4):
            con.execute(
                "INSERT INTO watering_logs(user_id,schedule_id,done_on,done_at,liters,status) VALUES(?,?,?,?,?,?)",
                (uid, 1, day.isoformat(), f"{day.isoformat()} 06:40", 800, "done"),
            )

    # ---- bottles + fertilizer plans ----------------------------------------
    bottles = [
        ("Bottle 1", "Urea solution (liquid N)", 1000, 640),
        ("Bottle 2", "NPK 19:19:19 solution", 1000, 180),
        ("Bottle 3", "Micronutrient mix", 500, 410),
        ("Bottle 4", "Calcium nitrate solution", 1000, 900),
    ]
    bids = []
    for label, product, cap, rem in bottles:
        cur = con.execute(
            "INSERT INTO bottles(user_id,label,product,capacity_ml,remaining_ml) VALUES(?,?,?,?,?)",
            (uid, label, product, cap, rem),
        )
        bids.append(cur.lastrowid)
    plans = [
        ("Cotton", "NPK 19:19:19", "19-19-19", 250, bids[1], 15, "06:00", -60, -14),
        ("Tomato", "Micronutrient mix", "Zn, B, Fe", 80, bids[2], 10, "06:30", -30, -11),
        ("Groundnut", "Calcium nitrate", "15.5-0-0 + Ca", 150, bids[3], 20, "17:00", -50, -5),
        ("Wheat", "Urea top-dressing", "46-0-0", 300, bids[0], 21, "07:00", 9, None),
    ]
    for crop, prod, npk, dose, bid, every, t, start, last in plans:
        con.execute(
            "INSERT INTO fertilizer_plans(user_id,crop_id,product,npk,dose_ml,bottle_id,every_days,time,start_date,last_done) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, crop_ids[crop], prod, npk, dose, bid, every, t, d(start), d(last) if last is not None else None),
        )

    # ---- reminders ---------------------------------------------------------
    def at(day_offset, hh, mm):
        return datetime.combine(today + timedelta(days=day_offset), datetime.min.time()).replace(hour=hh, minute=mm).strftime("%Y-%m-%d %H:%M")

    reminders = [
        ("Clean drip-line filters", "Check pressure gauge too", at(0, 18, 0), "weekly"),
        ("Buy NPK 19:19:19 refill", "Bottle 2 is running low", at(1, 10, 0), "none"),
        ("Send soil sample to KVK lab", "Plot D, 6 inch depth", at(3, 9, 30), "none"),
    ]
    for title, note, due, rep in reminders:
        con.execute(
            "INSERT INTO reminders(user_id,title,note,due_at,repeat) VALUES(?,?,?,?,?)",
            (uid, title, note, due, rep),
        )

    # ---- 48h of sensor history ---------------------------------------------
    moist = 52.0
    for hours_back in range(48, -1, -1):
        t = now - timedelta(hours=hours_back)
        moist -= random.uniform(0.8, 1.7)
        if t.hour in (6, 18):
            moist += 22
        moist = max(18, min(85, moist))
        temp = 26 + 7 * math.sin(2 * math.pi * (t.hour - 9) / 24) + random.uniform(-0.7, 0.7)
        hum = max(25, min(95, 78 - (temp - 20) * 2.2 + random.uniform(-4, 4)))
        con.execute(
            "INSERT INTO sensor_readings(user_id,ts,soil_moisture,temperature,humidity,source) VALUES(?,?,?,?,?,?)",
            (uid, t.strftime("%Y-%m-%d %H:%M"), round(moist, 1), round(temp, 1), round(hum, 1), "simulated"),
        )
    con.commit()
