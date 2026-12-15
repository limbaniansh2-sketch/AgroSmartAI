"""AgroSmartAI - smart farming assistant.

Flask backend + SQLite database + Chart.js charts + browser voice (Jarvis style).
Run:  python app.py   then open http://127.0.0.1:5000
"""
import csv
import hmac
import io
import math
import os
import random
import re
import secrets
import time
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import db
import knowledge
import weather as wx
from db import ex, q

DT = "%Y-%m-%d %H:%M"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

NAV = [
    ("dashboard", "Dashboard", "◧"),
    ("weather", "Weather", "☁"),
    ("crops", "Crop growth", "❦"),
    ("weeds", "Weed monitor", "✺"),
    ("watering", "Watering", "◔"),
    ("fertilizer", "Fertilizer", "⚗"),
    ("reminders", "Reminders", "◷"),
    ("guide", "AI farming guide", "◉"),
]

app = Flask(__name__)


def _secret_key():
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = os.path.join(db.BASE_DIR, ".secret_key")
    if os.path.exists(path):
        with open(path) as f:
            return f.read().strip()
    key = secrets.token_hex(32)
    with open(path, "w") as f:
        f.write(key)
    return key


app.secret_key = _secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
app.teardown_appcontext(db.close_db)

with app.app_context():
    db.init_db()


# ==========================================================================
# helpers
# ==========================================================================
def today():
    return date.today()


def today_s():
    return date.today().isoformat()


def now():
    return datetime.now()


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token
CSRF_EXEMPT = {"api_iot_reading", "api_iot_command", "static"}


@app.before_request
def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        u = q("SELECT * FROM users WHERE id=? AND active=1", (uid,), one=True)
        if u:
            g.user = u
        else:
            session.clear()


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.endpoint not in CSRF_EXEMPT:
        sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
        token = session.get("csrf", "")
        if not sent or not token or not hmac.compare_digest(sent.encode(), token.encode()):
            abort(400, "Security token missing or expired. Reload the page and try again.")


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Referrer-Policy"] = "same-origin"
    return resp


@app.context_processor
def inject_globals():
    s = db.get_settings()
    return {"NAV": NAV, "farm_name": s["farm_name"], "assistant": s["assistant_name"],
            "location_name": s["location_name"], "DAYS": DAYS,
            "allow_register": s["allow_register"] == "1"}


def login_required(f):
    @wraps(f)
    def wrapper(*a, **k):
        if not g.user:
            if request.path.startswith("/api/"):
                return jsonify(error="Please sign in first."), 401
            return redirect(url_for("login", next=request.path))
        return f(*a, **k)
    return wrapper


def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*a, **k):
        if g.user["role"] != "admin":
            abort(403)
        return f(*a, **k)
    return wrapper


def safe_next(target, fallback):
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return fallback


def back(fallback):
    return redirect(safe_next(request.form.get("next"), url_for(fallback)))


def log_activity(action):
    ex("INSERT INTO activity_log(user_id, ts, action) VALUES(?,?,?)",
       (g.user["id"] if g.user else None, now().strftime(DT), action[:200]))


# ---- form parsing ---------------------------------------------------------
def fstr(name, default="", n=120):
    return (request.form.get(name, default) or default).strip()[:n]


def ffloat(name, default=0.0, lo=None, hi=None):
    try:
        v = float(request.form.get(name, default))
        if math.isnan(v) or math.isinf(v):
            v = default
    except (TypeError, ValueError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def fint(name, default=0, lo=None, hi=None):
    return int(ffloat(name, default, lo, hi))


def fdate(name, default=None):
    v = request.form.get(name, "").strip()
    try:
        datetime.strptime(v, "%Y-%m-%d")
        return v
    except ValueError:
        return default or today_s()


def ftime(name, default="06:00"):
    v = request.form.get(name, "").strip()
    return v if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else default


def fdatetime(name):
    v = request.form.get(name, "").strip().replace("T", " ")[:16]
    try:
        datetime.strptime(v, DT)
        return v
    except ValueError:
        return None


def owned(table, rid):
    """Fetch a row that belongs to the logged-in user, or 404."""
    row = q(f"SELECT * FROM {table} WHERE id=? AND user_id=?", (rid, g.user["id"]), one=True)
    if not row:
        abort(404)
    return row


def rows(sql, args=()):
    return [dict(r) for r in q(sql, args)]


# ==========================================================================
# domain logic
# ==========================================================================
def crop_progress(c):
    c = dict(c)
    planted = datetime.strptime(c["planted_on"], "%Y-%m-%d").date()
    days = (today() - planted).days
    total = max(int(c["harvest_days"]), 1)
    pct = max(0, min(100, round(days / total * 100)))
    if c["status"] == "harvested":
        stage, pct = "Harvested", 100
    elif days < 0:
        stage = "Not planted yet"
    elif pct < 10:
        stage = "Germination stage"
    elif pct < 35:
        stage = "Vegetative growth stage"
    elif pct < 60:
        stage = "Flowering stage"
    elif pct < 85:
        stage = "Fruit and grain filling stage"
    elif pct < 100:
        stage = "Maturity stage"
    else:
        stage = "Ready to harvest"
    c.update(days=days, pct=pct, stage=stage, days_left=max(total - days, 0),
             harvest_date=(planted + timedelta(days=total)).isoformat(),
             ready=(c["status"] != "harvested" and pct >= 100))
    return c


def active_crops(uid):
    return [crop_progress(c) for c in q(
        "SELECT * FROM crops WHERE user_id=? AND status='growing' ORDER BY planted_on", (uid,))]


def weed_calc(w, liters_per_day=0.0, dose_ml=0.0):
    """Heuristic estimate of the water / fertilizer stolen by weeds.
    Rule of thumb used for the project: water loss ~ 60% of coverage,
    fertilizer loss ~ 50% of coverage (capped). It is an estimate, not a measurement."""
    w = dict(w)
    cov = float(w["coverage_pct"])
    w["severity"] = "low" if cov < 10 else "medium" if cov < 25 else "high"
    w["water_loss_pct"] = round(min(cov * 0.6, 60), 1)
    w["fert_loss_pct"] = round(min(cov * 0.5, 50), 1)
    w["water_loss_l"] = round(liters_per_day * w["water_loss_pct"] / 100, 1)
    w["fert_loss_ml"] = round(dose_ml * w["fert_loss_pct"] / 100, 1)
    return w


def liters_per_day_by_crop(uid):
    out = {}
    for s in q("SELECT crop_id, liters, days FROM watering_schedules WHERE user_id=? AND active=1", (uid,)):
        out[s["crop_id"]] = out.get(s["crop_id"], 0) + s["liters"] * len(s["days"].split(",")) / 7
    return out


def dose_by_crop(uid):
    out = {}
    for p in q("SELECT crop_id, dose_ml FROM fertilizer_plans WHERE user_id=? AND active=1", (uid,)):
        out[p["crop_id"]] = out.get(p["crop_id"], 0) + p["dose_ml"]
    return out


def weeds_list(uid, status="active"):
    lpd, dose = liters_per_day_by_crop(uid), dose_by_crop(uid)
    res = []
    for w in q("""SELECT w.*, c.name AS crop_name FROM weeds w LEFT JOIN crops c ON c.id=w.crop_id
                  WHERE w.user_id=? AND w.status=? ORDER BY w.coverage_pct DESC""", (uid, status)):
        x = weed_calc(w, lpd.get(w["crop_id"], 0), dose.get(w["crop_id"], 0))
        x["crop_name"] = w["crop_name"]
        res.append(x)
    return res


def fert_next(p):
    if p["last_done"]:
        return date.fromisoformat(p["last_done"]) + timedelta(days=p["every_days"])
    return date.fromisoformat(p["start_date"])


def fert_plans(uid):
    out = []
    for p in q("""SELECT p.*, c.name AS crop_name, b.label AS bottle_label, b.remaining_ml AS bottle_left
                  FROM fertilizer_plans p LEFT JOIN crops c ON c.id=p.crop_id
                  LEFT JOIN bottles b ON b.id=p.bottle_id WHERE p.user_id=? ORDER BY p.time""", (uid,)):
        d = dict(p)
        nd = fert_next(p)
        delta = (nd - today()).days
        d.update(next_due=nd.isoformat(), days_to=delta,
                 status="overdue" if delta < 0 else "today" if delta == 0 else "upcoming")
        out.append(d)
    return out


def week_dates():
    return [today() + timedelta(days=i) for i in range(7)]


def fert_timetable(plans):
    grid = []
    for d in week_dates():
        items = []
        for p in plans:
            if not p["active"]:
                continue
            nd = date.fromisoformat(p["next_due"])
            overdue = nd < today()
            cur = today() if overdue else nd
            while cur <= d:
                if cur == d:
                    items.append({**p, "overdue": overdue and d == today()})
                cur += timedelta(days=max(p["every_days"], 1))
        items.sort(key=lambda x: x["time"])
        grid.append({"date": d.isoformat(), "label": d.strftime("%a %d"), "is_today": d == today(), "items": items})
    return grid


def water_timetable(uid):
    scheds = rows("""SELECT s.*, c.name AS crop_name FROM watering_schedules s
                     LEFT JOIN crops c ON c.id=s.crop_id WHERE s.user_id=? AND s.active=1 ORDER BY s.time""", (uid,))
    logs = {(r["schedule_id"], r["done_on"]): r["status"] for r in q(
        "SELECT schedule_id, done_on, status FROM watering_logs WHERE user_id=? AND done_on>=?",
        (uid, today_s()))}
    grid = []
    for d in week_dates():
        items = [{**s, "state": logs.get((s["id"], d.isoformat()), "pending")}
                 for s in scheds if str(d.weekday()) in s["days"].split(",")]
        grid.append({"date": d.isoformat(), "label": d.strftime("%a %d"), "is_today": d == today(), "items": items})
    return grid


def today_tasks(uid):
    d, wd = today(), today().weekday()
    tasks = []
    logs = {r["schedule_id"]: r["status"] for r in q(
        "SELECT schedule_id, status FROM watering_logs WHERE user_id=? AND done_on=?", (uid, d.isoformat()))}
    for s in q("""SELECT s.*, c.name AS crop_name FROM watering_schedules s LEFT JOIN crops c ON c.id=s.crop_id
                  WHERE s.user_id=? AND s.active=1 ORDER BY s.time""", (uid,)):
        if str(wd) in s["days"].split(","):
            tasks.append({"kind": "water", "id": s["id"], "time": s["time"],
                          "title": f"Water {s['crop_name'] or 'field'}",
                          "detail": f"{s['liters']:.0f} L for {s['duration_min']} min",
                          "state": logs.get(s["id"], "pending")})
    for p in fert_plans(uid):
        if p["active"] and p["days_to"] <= 0:
            tasks.append({"kind": "fert", "id": p["id"], "time": p["time"],
                          "title": f"{p['product']} for {p['crop_name'] or 'field'}",
                          "detail": f"{p['dose_ml']:.0f} ml from {p['bottle_label'] or 'bottle'}"
                                    + (f" (overdue by {-p['days_to']} d)" if p["days_to"] < 0 else ""),
                          "state": "overdue" if p["days_to"] < 0 else "pending"})
    for r in q("SELECT * FROM reminders WHERE user_id=? AND done=0 AND substr(due_at,1,10)<=? ORDER BY due_at",
               (uid, d.isoformat())):
        tasks.append({"kind": "reminder", "id": r["id"], "time": r["due_at"][11:16], "title": r["title"],
                      "detail": r["note"] or "Reminder", "state": "overdue" if r["due_at"][:10] < d.isoformat() else "pending"})
    tasks.sort(key=lambda t: t["time"])
    return tasks


def latest_sensor(uid):
    r = q("SELECT * FROM sensor_readings WHERE user_id=? ORDER BY ts DESC, id DESC LIMIT 1", (uid,), one=True)
    return dict(r) if r else None


def thresholds():
    s = db.get_settings()
    return float(s["moisture_low"]), float(s["moisture_high"])


def compute_alerts(uid):
    """Plain-language alerts shown on the dashboard (no internet needed)."""
    low, high = thresholds()
    out = []
    s = latest_sensor(uid)
    if s:
        m, t = s["soil_moisture"], s["temperature"]
        if m is not None and m < low:
            out.append(("danger", f"Soil moisture is low ({m:.0f}%). Irrigation is recommended."))
        elif m is not None and m > high:
            out.append(("warn", f"Soil is very wet ({m:.0f}%). Hold irrigation to avoid root rot."))
        if t is not None and t >= 38:
            out.append(("warn", f"Heat stress risk: {t:.0f}°C. Water early morning or evening."))
        age = (now() - datetime.strptime(s["ts"], DT)).total_seconds() / 3600
        if age > 6:
            out.append(("info", f"No sensor reading for {age:.0f} hours."))
    else:
        out.append(("info", "No sensor data yet. Add a reading or connect the IoT device."))
    for w in weeds_list(uid):
        if w["coverage_pct"] >= 25:
            out.append(("danger", f"Heavy weeds in {w['plot']} ({w['coverage_pct']:.0f}% coverage) are taking an estimated "
                                  f"{w['water_loss_pct']:.0f}% of the water. Remove them soon."))
    for p in fert_plans(uid):
        if p["active"] and p["days_to"] < 0:
            out.append(("warn", f"{p['product']} for {p['crop_name'] or 'field'} is overdue by {-p['days_to']} day(s)."))
    for b in q("SELECT * FROM bottles WHERE user_id=?", (uid,)):
        if b["capacity_ml"] and b["remaining_ml"] / b["capacity_ml"] <= 0.2:
            out.append(("warn", f"{b['label']} ({b['product']}) is low: {b['remaining_ml']:.0f} ml left."))
    for c in active_crops(uid):
        if c["ready"]:
            out.append(("ok", f"{c['name']} in {c['plot']} is ready to harvest."))
        elif 0 < c["days_left"] <= 7:
            out.append(("info", f"{c['name']} in {c['plot']} will be ready in {c['days_left']} day(s)."))
    od = q("SELECT COUNT(*) n FROM reminders WHERE user_id=? AND done=0 AND due_at<?", (uid, now().strftime(DT)), one=True)["n"]
    if od:
        out.append(("warn", f"{od} reminder(s) are overdue."))
    return [{"level": a, "text": b} for a, b in out]


def farm_weather():
    s = db.get_settings()
    w = wx.get_weather(s["latitude"], s["longitude"])
    return w, wx.advice(w)


def watering_advice(uid):
    """Smart decision: combines soil sensor + rain forecast."""
    low, high = thresholds()
    s = latest_sensor(uid)
    w, adv = farm_weather()
    m = s["soil_moisture"] if s else None
    flags = adv["flags"]
    note = " (forecast is offline demo data)" if w["simulated"] else ""
    if flags["rain_soon"]:
        d = w["daily"][0]
        return {"decision": "skip", "text": f"Skip watering today. Rain is likely ({d['rain_prob']:.0f}%){note}.", "moisture": m}
    if m is not None and m < low:
        extra = " It is hot, so water before 9 AM or after 5 PM." if flags["heat"] else ""
        return {"decision": "water", "text": f"Water now. Soil moisture is {m:.0f}%, below your {low:.0f}% limit.{extra}", "moisture": m}
    if m is not None and m > high:
        return {"decision": "skip", "text": f"Skip watering. Soil is already wet at {m:.0f}%.", "moisture": m}
    if m is None:
        return {"decision": "ok", "text": "No sensor data. Follow your normal watering schedule.", "moisture": m}
    return {"decision": "ok", "text": f"Soil moisture is healthy at {m:.0f}%. Follow your normal schedule.", "moisture": m}


def add_reading(uid, moist, temp, hum, source):
    ex("INSERT INTO sensor_readings(user_id, ts, soil_moisture, temperature, humidity, source) VALUES(?,?,?,?,?,?)",
       (uid, now().strftime(DT), moist, temp, hum, source))


# ==========================================================================
# auth
# ==========================================================================
_fails = {}


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        ip = request.remote_addr or "?"
        recent = [t for t in _fails.get(ip, []) if time.time() - t < 300]
        _fails[ip] = recent
        if len(recent) >= 5:
            flash("Too many failed attempts. Wait 5 minutes and try again.", "error")
            return render_template("login.html"), 429
        u = q("SELECT * FROM users WHERE username=? AND active=1", (fstr("username").lower(),), one=True)
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            session.clear()
            session["uid"] = u["id"]
            g.user = u
            log_activity("Signed in")
            return redirect(safe_next(request.args.get("next"), url_for("dashboard")))
        _fails[ip].append(time.time())
        flash("Wrong username or password.", "error")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if db.get_settings()["allow_register"] != "1":
        abort(404)
    if request.method == "POST":
        username, name, pw = fstr("username", n=30).lower(), fstr("full_name", n=60), request.form.get("password", "")
        if not re.fullmatch(r"[a-z0-9_]{3,30}", username):
            flash("Username must be 3 to 30 letters, numbers or underscores.", "error")
        elif len(pw) < 6:
            flash("Password must be at least 6 characters.", "error")
        elif not name:
            flash("Enter your name.", "error")
        elif q("SELECT 1 FROM users WHERE username=?", (username,), one=True):
            flash("That username is taken. Try another.", "error")
        else:
            con = db.get_db()
            db.add_user(con, username, pw, name, "farmer")
            flash("Account created. You can sign in now.", "ok")
            return redirect(url_for("login"))
    return render_template("register.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ==========================================================================
# 1. dashboard
# ==========================================================================
@app.route("/welcome")
def welcome():
    return render_template("welcome.html")


@app.route("/")
def dashboard():
    if not g.user:
        return redirect(url_for("welcome"))
    uid = g.user["id"]
    crops = active_crops(uid)
    weeds = weeds_list(uid)
    sev = {"low": 0, "medium": 0, "high": 0}
    for w in weeds:
        sev[w["severity"]] += 1
    upcoming = rows("SELECT * FROM reminders WHERE user_id=? AND done=0 ORDER BY due_at LIMIT 4", (uid,))
    low, high = thresholds()
    return render_template("dashboard.html", sensor=latest_sensor(uid), crops=crops, weeds=weeds, sev=sev,
                           tasks=today_tasks(uid), alerts=compute_alerts(uid), upcoming=upcoming,
                           low=low, high=high, today=today().strftime("%A, %d %B %Y"))


@app.route("/api/sensors")
@login_required
def api_sensors():
    limit = min(max(request.args.get("limit", 24, type=int), 1), 200)
    r = rows("SELECT ts, soil_moisture, temperature, humidity FROM sensor_readings WHERE user_id=? "
             "ORDER BY ts DESC, id DESC LIMIT ?", (g.user["id"], limit))[::-1]
    return jsonify(series=[{"t": x["ts"][5:16], "m": x["soil_moisture"], "temp": x["temperature"], "h": x["humidity"]} for x in r],
                   latest=latest_sensor(g.user["id"]), low=thresholds()[0], high=thresholds()[1])


@app.post("/api/sensor/simulate")
@login_required
def api_sensor_simulate():
    uid = g.user["id"]
    last = latest_sensor(uid)
    prev = last["soil_moisture"] if last and last["soil_moisture"] is not None else 50
    h = now().hour + now().minute / 60
    temp = 26 + 7 * math.sin(2 * math.pi * (h - 9) / 24) + random.uniform(-0.8, 0.8)
    hum = max(25, min(95, 78 - (temp - 20) * 2.2 + random.uniform(-4, 4)))
    moist = max(12, min(90, prev + random.uniform(-6, 3)))
    add_reading(uid, round(moist, 1), round(temp, 1), round(hum, 1), "simulated")
    return jsonify(ok=True)


@app.post("/sensor/manual")
@login_required
def sensor_manual():
    add_reading(g.user["id"], ffloat("soil_moisture", 50, 0, 100), ffloat("temperature", 25, -10, 60),
                ffloat("humidity", 50, 0, 100), "manual")
    flash("Sensor reading saved.", "ok")
    return back("dashboard")


# ==========================================================================
# 2. weather
# ==========================================================================
@app.route("/weather")
@login_required
def weather():
    return render_template("weather.html")


@app.route("/api/weather")
@login_required
def api_weather():
    w, adv = farm_weather()
    return jsonify(**w, advice=adv["items"], flags=adv["flags"], location=db.get_settings()["location_name"])


@app.route("/api/watering/advice")
@login_required
def api_watering_advice():
    return jsonify(watering_advice(g.user["id"]))


# ==========================================================================
# 3. crop growth
# ==========================================================================
@app.route("/crops")
@login_required
def crops():
    uid = g.user["id"]
    allc = [crop_progress(c) for c in q("SELECT * FROM crops WHERE user_id=? ORDER BY status, planted_on", (uid,))]
    defaults = {k: v["days"] for k, v in knowledge.CROPS.items()}
    return render_template("crops.html", crops=allc, defaults=defaults, today=today_s())


@app.post("/crops/add")
@login_required
def crop_add():
    name = fstr("name", n=40).title()
    if not name:
        flash("Enter the crop name.", "error")
        return redirect(url_for("crops"))
    ex("INSERT INTO crops(user_id,name,variety,plot,area_acres,planted_on,harvest_days) VALUES(?,?,?,?,?,?,?)",
       (g.user["id"], name, fstr("variety", n=40), fstr("plot", "Plot A", 30), ffloat("area_acres", 1, 0.01, 10000),
        fdate("planted_on"), fint("harvest_days", 120, 20, 800)))
    log_activity(f"Added crop {name}")
    flash(f"{name} added.", "ok")
    return redirect(url_for("crops"))


@app.route("/crops/<int:cid>")
@login_required
def crop_detail(cid):
    c = crop_progress(owned("crops", cid))
    logs = rows("SELECT * FROM growth_logs WHERE crop_id=? ORDER BY logged_on", (cid,))
    rate = None
    pts = [l for l in logs if l["height_cm"] is not None]
    if len(pts) >= 2:
        a, b = pts[-2], pts[-1]
        dd = (date.fromisoformat(b["logged_on"]) - date.fromisoformat(a["logged_on"])).days
        if dd > 0:
            rate = round((b["height_cm"] - a["height_cm"]) / dd * 7, 1)
    insight = "Add height readings to see the growth rate."
    if rate is not None:
        insight = f"Growing about {rate} cm per week."
    if logs and logs[-1]["health"] and logs[-1]["health"] <= 2:
        insight += " Latest health score is low. Check water, nutrients and pests."
    return render_template("crop_detail.html", c=c, logs=logs[::-1], chart=logs, insight=insight, today=today_s())


@app.post("/crops/<int:cid>/log")
@login_required
def crop_log(cid):
    owned("crops", cid)
    ex("INSERT INTO growth_logs(crop_id,logged_on,height_cm,health,note) VALUES(?,?,?,?,?)",
       (cid, fdate("logged_on"), ffloat("height_cm", 0, 0, 2000), fint("health", 4, 1, 5), fstr("note", n=200)))
    flash("Growth reading saved.", "ok")
    return redirect(url_for("crop_detail", cid=cid))


@app.post("/crops/<int:cid>/status")
@login_required
def crop_status(cid):
    c = owned("crops", cid)
    new = "growing" if c["status"] == "harvested" else "harvested"
    ex("UPDATE crops SET status=? WHERE id=?", (new, cid))
    flash(f"{c['name']} marked as {new}.", "ok")
    return redirect(url_for("crops"))


@app.post("/crops/<int:cid>/delete")
@login_required
def crop_delete(cid):
    c = owned("crops", cid)
    ex("DELETE FROM crops WHERE id=?", (cid,))
    log_activity(f"Deleted crop {c['name']}")
    flash(f"{c['name']} deleted.", "ok")
    return redirect(url_for("crops"))


# ==========================================================================
# 4. weed (extra grass) monitor
# ==========================================================================
@app.route("/weeds")
@login_required
def weeds():
    uid = g.user["id"]
    act, done = weeds_list(uid, "active"), weeds_list(uid, "removed")
    total_l = round(sum(w["water_loss_l"] for w in act), 1)
    return render_template("weeds.html", active=act, removed=done[:6], crops=active_crops(uid),
                           total_water_l=total_l, today=today_s())


@app.post("/weeds/add")
@login_required
def weed_add():
    cid = request.form.get("crop_id", type=int)
    plot = fstr("plot", "Plot A", 30)
    if cid:
        c = owned("crops", cid)
        plot = fstr("plot") or c["plot"]
    ex("INSERT INTO weeds(user_id,crop_id,plot,weed_type,coverage_pct,detected_on,note) VALUES(?,?,?,?,?,?,?)",
       (g.user["id"], cid or None, plot, fstr("weed_type", "Unknown grass", 50), ffloat("coverage_pct", 10, 0.5, 100),
        fdate("detected_on"), fstr("note", n=200)))
    flash("Weed report saved.", "ok")
    return redirect(url_for("weeds"))


@app.post("/weeds/<int:wid>/update")
@login_required
def weed_update(wid):
    owned("weeds", wid)
    ex("UPDATE weeds SET coverage_pct=?, detected_on=? WHERE id=?", (ffloat("coverage_pct", 10, 0.5, 100), today_s(), wid))
    flash("Coverage updated.", "ok")
    return redirect(url_for("weeds"))


@app.post("/weeds/<int:wid>/remove")
@login_required
def weed_remove(wid):
    owned("weeds", wid)
    ex("UPDATE weeds SET status='removed', removed_on=?, method=? WHERE id=?",
       (today_s(), fstr("method", "Manual weeding", 40), wid))
    flash("Marked as removed.", "ok")
    return redirect(url_for("weeds"))


@app.post("/weeds/<int:wid>/delete")
@login_required
def weed_delete(wid):
    owned("weeds", wid)
    ex("DELETE FROM weeds WHERE id=?", (wid,))
    return redirect(url_for("weeds"))


# ==========================================================================
# 5. watering schedule
# ==========================================================================
@app.route("/watering")
@login_required
def watering():
    uid = g.user["id"]
    scheds = rows("""SELECT s.*, c.name AS crop_name FROM watering_schedules s
                     LEFT JOIN crops c ON c.id=s.crop_id WHERE s.user_id=? ORDER BY s.time""", (uid,))
    for s in scheds:
        s["day_list"] = [int(x) for x in s["days"].split(",") if x != ""]
    week = rows("""SELECT done_on, SUM(liters) AS liters FROM watering_logs
                   WHERE user_id=? AND status='done' AND done_on>=? GROUP BY done_on ORDER BY done_on""",
                (uid, (today() - timedelta(days=6)).isoformat()))
    by_day = {w["done_on"]: w["liters"] for w in week}
    chart = [{"d": (today() - timedelta(days=i)).strftime("%a"), "l": by_day.get((today() - timedelta(days=i)).isoformat(), 0)}
             for i in range(6, -1, -1)]
    history = rows("""SELECT l.*, c.name AS crop_name FROM watering_logs l
                      LEFT JOIN watering_schedules s ON s.id=l.schedule_id LEFT JOIN crops c ON c.id=s.crop_id
                      WHERE l.user_id=? ORDER BY l.done_at DESC LIMIT 8""", (uid,))
    return render_template("watering.html", scheds=scheds, grid=water_timetable(uid), chart=chart,
                           history=history, crops=active_crops(uid))


@app.post("/watering/add")
@login_required
def watering_add():
    days = sorted({d for d in request.form.getlist("days") if d in "0123456"})
    if not days:
        flash("Pick at least one day.", "error")
        return redirect(url_for("watering"))
    cid = request.form.get("crop_id", type=int)
    if cid:
        owned("crops", cid)
    ex("INSERT INTO watering_schedules(user_id,crop_id,time,days,duration_min,liters) VALUES(?,?,?,?,?,?)",
       (g.user["id"], cid or None, ftime("time"), ",".join(days), fint("duration_min", 30, 1, 600), ffloat("liters", 100, 1, 1000000)))
    flash("Watering schedule added.", "ok")
    return redirect(url_for("watering"))


@app.post("/watering/<int:sid>/toggle")
@login_required
def watering_toggle(sid):
    s = owned("watering_schedules", sid)
    ex("UPDATE watering_schedules SET active=? WHERE id=?", (0 if s["active"] else 1, sid))
    return redirect(url_for("watering"))


@app.post("/watering/<int:sid>/delete")
@login_required
def watering_delete(sid):
    owned("watering_schedules", sid)
    ex("DELETE FROM watering_schedules WHERE id=?", (sid,))
    flash("Schedule deleted.", "ok")
    return redirect(url_for("watering"))


@app.post("/watering/<int:sid>/log")
@login_required
def watering_log(sid):
    s = owned("watering_schedules", sid)
    status = "skipped" if request.form.get("status") == "skipped" else "done"
    if q("SELECT 1 FROM watering_logs WHERE schedule_id=? AND done_on=?", (sid, today_s()), one=True):
        flash("Already recorded for today.", "info")
    else:
        ex("INSERT INTO watering_logs(user_id,schedule_id,done_on,done_at,liters,status) VALUES(?,?,?,?,?,?)",
           (g.user["id"], sid, today_s(), now().strftime(DT), s["liters"] if status == "done" else 0, status))
        flash("Watering marked as done." if status == "done" else "Watering skipped for today.", "ok")
    return back("watering")


# ==========================================================================
# 6. fertilizer + bottle timetable
# ==========================================================================
@app.route("/fertilizer")
@login_required
def fertilizer():
    uid = g.user["id"]
    plans = fert_plans(uid)
    bottles = rows("SELECT * FROM bottles WHERE user_id=? ORDER BY label", (uid,))
    for b in bottles:
        b["pct"] = round(b["remaining_ml"] / b["capacity_ml"] * 100) if b["capacity_ml"] else 0
    return render_template("fertilizer.html", plans=plans, bottles=bottles, grid=fert_timetable(plans),
                           crops=active_crops(uid), today=today_s())


@app.post("/fertilizer/bottles/add")
@login_required
def bottle_add():
    cap = ffloat("capacity_ml", 1000, 1, 1000000)
    rem = ffloat("remaining_ml", cap, 0, cap)
    ex("INSERT INTO bottles(user_id,label,product,capacity_ml,remaining_ml) VALUES(?,?,?,?,?)",
       (g.user["id"], fstr("label", "Bottle", 30), fstr("product", "Fertilizer", 60), cap, rem))
    flash("Bottle added.", "ok")
    return redirect(url_for("fertilizer"))


@app.post("/fertilizer/bottles/<int:bid>/refill")
@login_required
def bottle_refill(bid):
    b = owned("bottles", bid)
    ex("UPDATE bottles SET remaining_ml=capacity_ml WHERE id=?", (bid,))
    flash(f"{b['label']} refilled to {b['capacity_ml']:.0f} ml.", "ok")
    return redirect(url_for("fertilizer"))


@app.post("/fertilizer/bottles/<int:bid>/delete")
@login_required
def bottle_delete(bid):
    owned("bottles", bid)
    ex("DELETE FROM bottles WHERE id=?", (bid,))
    return redirect(url_for("fertilizer"))


@app.post("/fertilizer/plans/add")
@login_required
def plan_add():
    cid, bid = request.form.get("crop_id", type=int), request.form.get("bottle_id", type=int)
    if cid:
        owned("crops", cid)
    if bid:
        owned("bottles", bid)
    product = fstr("product", n=60)
    if not product:
        flash("Enter the fertilizer name.", "error")
        return redirect(url_for("fertilizer"))
    ex("INSERT INTO fertilizer_plans(user_id,crop_id,product,npk,dose_ml,bottle_id,every_days,time,start_date) VALUES(?,?,?,?,?,?,?,?,?)",
       (g.user["id"], cid or None, product, fstr("npk", n=30), ffloat("dose_ml", 100, 1, 100000), bid or None,
        fint("every_days", 15, 1, 365), ftime("time"), fdate("start_date")))
    flash("Fertilizer plan added.", "ok")
    return redirect(url_for("fertilizer"))


@app.post("/fertilizer/plans/<int:pid>/done")
@login_required
def plan_done(pid):
    p = owned("fertilizer_plans", pid)
    ex("UPDATE fertilizer_plans SET last_done=? WHERE id=?", (today_s(), pid))
    ex("INSERT INTO fertilizer_logs(user_id,plan_id,done_at,dose_ml) VALUES(?,?,?,?)",
       (g.user["id"], pid, now().strftime(DT), p["dose_ml"]))
    if p["bottle_id"]:
        ex("UPDATE bottles SET remaining_ml=MAX(remaining_ml-?,0) WHERE id=? AND user_id=?", (p["dose_ml"], p["bottle_id"], g.user["id"]))
    flash(f"{p['product']} recorded. Next due in {p['every_days']} days.", "ok")
    return back("fertilizer")


@app.post("/fertilizer/plans/<int:pid>/toggle")
@login_required
def plan_toggle(pid):
    p = owned("fertilizer_plans", pid)
    ex("UPDATE fertilizer_plans SET active=? WHERE id=?", (0 if p["active"] else 1, pid))
    return redirect(url_for("fertilizer"))


@app.post("/fertilizer/plans/<int:pid>/delete")
@login_required
def plan_delete(pid):
    owned("fertilizer_plans", pid)
    ex("DELETE FROM fertilizer_plans WHERE id=?", (pid,))
    return redirect(url_for("fertilizer"))


# ==========================================================================
# 7. reminders
# ==========================================================================
@app.route("/reminders")
@login_required
def reminders():
    uid = g.user["id"]
    pending = rows("SELECT * FROM reminders WHERE user_id=? AND done=0 ORDER BY due_at", (uid,))
    done = rows("SELECT * FROM reminders WHERE user_id=? AND done=1 ORDER BY due_at DESC LIMIT 8", (uid,))
    cur = now().strftime(DT)
    for r in pending:
        r["overdue"] = r["due_at"] < cur
    default = (now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:00")
    return render_template("reminders.html", pending=pending, done=done, default_due=default)


@app.post("/reminders/add")
@login_required
def reminder_add():
    title, due = fstr("title", n=100), fdatetime("due_at")
    if not title or not due:
        flash("Enter a title and a valid date and time.", "error")
        return redirect(url_for("reminders"))
    rep = request.form.get("repeat", "none")
    ex("INSERT INTO reminders(user_id,title,note,due_at,repeat) VALUES(?,?,?,?,?)",
       (g.user["id"], title, fstr("note", n=200), due, rep if rep in ("none", "daily", "weekly") else "none"))
    flash("Reminder set.", "ok")
    return redirect(url_for("reminders"))


@app.post("/reminders/<int:rid>/done")
@login_required
def reminder_done(rid):
    r = owned("reminders", rid)
    step = {"daily": 1, "weekly": 7}.get(r["repeat"])
    if step:
        due = datetime.strptime(r["due_at"], DT)
        while due <= now():
            due += timedelta(days=step)
        ex("UPDATE reminders SET due_at=? WHERE id=?", (due.strftime(DT), rid))
        flash(f"Done. Next reminder: {due.strftime('%d %b, %I:%M %p')}.", "ok")
    else:
        ex("UPDATE reminders SET done=1 WHERE id=?", (rid,))
        flash("Reminder completed.", "ok")
    return back("reminders")


@app.post("/reminders/<int:rid>/delete")
@login_required
def reminder_delete(rid):
    owned("reminders", rid)
    ex("DELETE FROM reminders WHERE id=?", (rid,))
    return redirect(url_for("reminders"))


@app.post("/api/reminders/quick")
@login_required
def api_reminder_quick():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()[:100]
    due = (data.get("due_at") or "").strip().replace("T", " ")[:16]
    try:
        datetime.strptime(due, DT)
    except ValueError:
        return jsonify(error="Invalid time"), 400
    if not title:
        return jsonify(error="Missing title"), 400
    ex("INSERT INTO reminders(user_id,title,due_at) VALUES(?,?,?)", (g.user["id"], title, due))
    return jsonify(ok=True)


@app.route("/api/due")
@login_required
def api_due():
    """Polled by the browser every 30 s. Returns things that need attention now."""
    uid, n = g.user["id"], now()
    items = []
    for r in q("SELECT * FROM reminders WHERE user_id=? AND done=0 AND due_at<=? ORDER BY due_at",
               (uid, n.strftime(DT))):
        items.append({"key": f"rem-{r['id']}-{r['due_at']}", "type": "reminder", "title": f"Reminder: {r['title']}",
                      "speech": f"Reminder. {r['title']}."})
    for t in today_tasks(uid):
        if t["kind"] == "reminder" or t["state"] not in ("pending", "overdue"):
            continue
        hh, mm = map(int, t["time"].split(":"))
        due = n.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if due <= n and (t["state"] == "overdue" or (n - due).total_seconds() < 3600):
            word = "Time to water" if t["kind"] == "water" else "Time to apply"
            items.append({"key": f"{t['kind']}-{t['id']}-{today_s()}", "type": t["kind"],
                          "title": f"{t['title']} · {t['detail']}",
                          "speech": f"{word}. {t['title']}. {t['detail']}."})
    return jsonify(items=items)


# ==========================================================================
# 8. AI voice farming guide
# ==========================================================================
def first_name():
    return (g.user["full_name"] or "").split(" ")[0]


def build_ctx(uid):
    """Everything the guide needs, as lazy functions so we only do work when asked."""
    low, high = thresholds()

    def briefing():
        h = now().hour
        part = "morning" if h < 12 else "afternoon" if h < 17 else "evening"
        parts = [f"Good {part}, {first_name()}. Here is your farm briefing."]
        s = latest_sensor(uid)
        if s and s["soil_moisture"] is not None:
            parts.append(f"Soil moisture is {s['soil_moisture']:.0f} percent and temperature {s['temperature'] or 0:.0f} degrees.")
        tasks = [t for t in today_tasks(uid) if t["state"] in ("pending", "overdue")]
        if tasks:
            parts.append(f"You have {len(tasks)} pending task{'s' if len(tasks) != 1 else ''} today: "
                         + "; ".join(f"{t['title']} at {t['time']}" for t in tasks[:4]) + ".")
        else:
            parts.append("You have no pending tasks today.")
        al = [a for a in compute_alerts(uid) if a["level"] in ("danger", "warn")]
        if al:
            parts.append("Attention. " + " ".join(a["text"] for a in al[:3]))
        try:
            parts.append(watering_advice(uid)["text"])
        except Exception:
            pass
        return " ".join(parts)

    def weather_text():
        w, adv = farm_weather()
        c, d = w["current"], w["daily"][0]
        txt = (f"It is {c['temp']:.0f} degrees with {c['text'].lower()}. Today's high is {d['tmax']:.0f} and low {d['tmin']:.0f}. "
               f"Chance of rain is {d['rain_prob']:.0f} percent. ")
        txt += " ".join(a["text"] for a in adv["items"])
        if w["simulated"]:
            txt += " Note: the internet forecast is not reachable, so this is demo data."
        return txt

    def reminders_text():
        rs = q("SELECT * FROM reminders WHERE user_id=? AND done=0 ORDER BY due_at LIMIT 4", (uid,))
        if not rs:
            return "You have no pending reminders."
        return "Your next reminders are: " + "; ".join(f"{r['title']} on {r['due_at'][5:10]} at {r['due_at'][11:16]}" for r in rs) + "."

    def weeds_text():
        ws = weeds_list(uid)
        if not ws:
            return "No active weed patches are recorded. Great job."
        top = ws[0]
        return (f"You have {len(ws)} active weed patch{'es' if len(ws) != 1 else ''}. The worst is in {top['plot']}, "
                f"{top['weed_type']} at {top['coverage_pct']:.0f} percent coverage, taking about {top['water_loss_pct']:.0f} percent "
                f"of the water and {top['fert_loss_pct']:.0f} percent of the fertilizer there.")

    def crops_text():
        cs = active_crops(uid)
        if not cs:
            return "You have no active crops yet."
        return "Your crops: " + "; ".join(f"{c['name']} in {c['plot']} is at the {c['stage'].lower()}, day {c['days']} of {c['harvest_days']}" for c in cs) + "."

    def fert_text():
        ps = [p for p in fert_plans(uid) if p["active"]]
        if not ps:
            return "No fertilizer plans yet."
        ps.sort(key=lambda p: p["days_to"])
        p = ps[0]
        when = "is overdue" if p["days_to"] < 0 else "is due today" if p["days_to"] == 0 else f"is due in {p['days_to']} days"
        return f"{p['product']} for {p['crop_name'] or 'your field'} {when}. Use {p['dose_ml']:.0f} ml from {p['bottle_label'] or 'its bottle'}."

    return {
        "name": g.user["full_name"], "assistant": db.get_settings()["assistant_name"],
        "sensor": latest_sensor(uid), "low": low, "high": high,
        "crop_progress": {c["name"].lower(): c["stage"].lower() for c in active_crops(uid)},
        "briefing": briefing, "weather": weather_text, "reminders": reminders_text, "weeds": weeds_text,
        "crops": crops_text, "fertilizer": fert_text, "watering_advice": lambda: watering_advice(uid)["text"],
    }


@app.route("/guide")
@login_required
def guide():
    return render_template("guide.html", crops=sorted(knowledge.CROPS.keys()))


@app.post("/api/guide")
@login_required
def api_guide():
    text = ((request.get_json(silent=True) or {}).get("text") or "").strip()[:300]
    if not text:
        return jsonify(reply="I did not catch that. Please try again.", suggestions=knowledge.DEFAULT_SUGGESTIONS)
    return jsonify(knowledge.answer(text, build_ctx(g.user["id"])))


@app.route("/api/summary")
@login_required
def api_summary():
    return jsonify(reply=build_ctx(g.user["id"])["briefing"]())


# ==========================================================================
# IoT hardware endpoints (ESP32 / NodeMCU)
# ==========================================================================
def _iot_user():
    key = request.headers.get("X-API-Key") or request.args.get("api_key") or (request.get_json(silent=True) or {}).get("api_key")
    if not key:
        return None
    return q("SELECT * FROM users WHERE api_key=? AND active=1", (key,), one=True)


def _num(v, lo, hi):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


@app.post("/api/iot/reading")
def api_iot_reading():
    u = _iot_user()
    if not u:
        return jsonify(error="Invalid API key"), 401
    data = request.get_json(silent=True) or {}
    m, t, h = _num(data.get("soil_moisture"), 0, 100), _num(data.get("temperature"), -40, 85), _num(data.get("humidity"), 0, 100)
    if m is None and t is None and h is None:
        return jsonify(error="Send soil_moisture, temperature and/or humidity"), 400
    add_reading(u["id"], m, t, h, "iot")
    return jsonify(ok=True)


@app.get("/api/iot/command")
def api_iot_command():
    """Lets a relay/pump ask 'should I run now?'. True only inside a scheduled watering window
    and when the soil is not already wet."""
    u = _iot_user()
    if not u:
        return jsonify(error="Invalid API key"), 401
    n, uid = now(), u["id"]
    low, high = thresholds()
    s = latest_sensor(uid)
    for sc in q("SELECT * FROM watering_schedules WHERE user_id=? AND active=1", (uid,)):
        if str(n.weekday()) not in sc["days"].split(","):
            continue
        hh, mm = map(int, sc["time"].split(":"))
        start = n.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if start <= n < start + timedelta(minutes=sc["duration_min"]):
            if q("SELECT 1 FROM watering_logs WHERE schedule_id=? AND done_on=?", (sc["id"], n.date().isoformat()), one=True):
                continue
            if s and s["soil_moisture"] is not None and s["soil_moisture"] > high:
                return jsonify(pump=False, reason="soil already wet")
            return jsonify(pump=True, reason="scheduled window", seconds_left=int((start + timedelta(minutes=sc["duration_min"]) - n).total_seconds()))
    return jsonify(pump=False, reason="no schedule now")


# ==========================================================================
# 9. admin panel
# ==========================================================================
EXPORTABLE = {
    "users": "SELECT id, username, full_name, role, active, created_at FROM users",
    "crops": "SELECT * FROM crops", "growth_logs": "SELECT * FROM growth_logs", "weeds": "SELECT * FROM weeds",
    "watering_schedules": "SELECT * FROM watering_schedules", "watering_logs": "SELECT * FROM watering_logs",
    "bottles": "SELECT * FROM bottles", "fertilizer_plans": "SELECT * FROM fertilizer_plans",
    "reminders": "SELECT * FROM reminders", "sensor_readings": "SELECT * FROM sensor_readings",
    "activity_log": "SELECT * FROM activity_log",
}


@app.route("/admin")
@admin_required
def admin():
    counts = {t: q(f"SELECT COUNT(*) n FROM {t}", one=True)["n"] for t in
              ("users", "crops", "weeds", "watering_schedules", "fertilizer_plans", "reminders", "sensor_readings")}
    users = rows("""SELECT u.id, u.username, u.full_name, u.role, u.active, u.created_at, u.api_key,
                    (SELECT COUNT(*) FROM crops c WHERE c.user_id=u.id) AS crops FROM users u ORDER BY u.id""")
    activity = rows("""SELECT a.ts, a.action, u.username FROM activity_log a LEFT JOIN users u ON u.id=a.user_id
                       ORDER BY a.id DESC LIMIT 12""")
    try:
        size_kb = round(os.path.getsize(db.DB_PATH) / 1024, 1)
    except OSError:
        size_kb = 0
    return render_template("admin.html", counts=counts, users=users, activity=activity, s=db.get_settings(),
                           tables=sorted(EXPORTABLE), size_kb=size_kb)


@app.post("/admin/users/add")
@admin_required
def admin_user_add():
    username, name, pw = fstr("username", n=30).lower(), fstr("full_name", n=60), request.form.get("password", "")
    role = "admin" if request.form.get("role") == "admin" else "farmer"
    if not re.fullmatch(r"[a-z0-9_]{3,30}", username) or len(pw) < 6 or not name:
        flash("Enter a name, a username (3 to 30 letters or numbers) and a password of 6+ characters.", "error")
    elif q("SELECT 1 FROM users WHERE username=?", (username,), one=True):
        flash("That username is taken.", "error")
    else:
        db.add_user(db.get_db(), username, pw, name, role)
        log_activity(f"Admin created user {username}")
        flash(f"User {username} created.", "ok")
    return redirect(url_for("admin"))


@app.post("/admin/users/<int:uid>/<action>")
@admin_required
def admin_user_action(uid, action):
    u = q("SELECT * FROM users WHERE id=?", (uid,), one=True)
    if not u:
        abort(404)
    me = uid == g.user["id"]
    if action == "toggle-active" and not me:
        ex("UPDATE users SET active=? WHERE id=?", (0 if u["active"] else 1, uid))
        flash(f"{u['username']} {'disabled' if u['active'] else 'enabled'}.", "ok")
    elif action == "toggle-role" and not me:
        ex("UPDATE users SET role=? WHERE id=?", ("farmer" if u["role"] == "admin" else "admin", uid))
        flash(f"Role changed for {u['username']}.", "ok")
    elif action == "reset-password":
        pw = request.form.get("password", "")
        if len(pw) < 6:
            flash("New password must be at least 6 characters.", "error")
        else:
            ex("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(pw), uid))
            flash(f"Password changed for {u['username']}.", "ok")
    elif action == "new-key":
        ex("UPDATE users SET api_key=? WHERE id=?", (secrets.token_urlsafe(16), uid))
        flash(f"New IoT key generated for {u['username']}.", "ok")
    elif action == "seed":
        db.seed_demo(db.get_db(), uid)
        flash(f"Demo data loaded for {u['username']}.", "ok")
    elif action == "delete" and not me:
        ex("DELETE FROM users WHERE id=?", (uid,))
        log_activity(f"Admin deleted user {u['username']}")
        flash(f"{u['username']} and all their data were deleted.", "ok")
    else:
        flash("That action is not allowed on your own account.", "error")
    return redirect(url_for("admin"))


@app.post("/admin/settings")
@admin_required
def admin_settings():
    for key, lo, hi in (("latitude", -90, 90), ("longitude", -180, 180), ("moisture_low", 0, 100), ("moisture_high", 0, 100)):
        db.set_setting(key, ffloat(key, float(db.get_settings()[key]), lo, hi))
    if float(db.get_settings()["moisture_low"]) >= float(db.get_settings()["moisture_high"]):
        db.set_setting("moisture_low", 30)
        db.set_setting("moisture_high", 70)
        flash("Low moisture limit must be below the high limit. Reset to 30 and 70.", "error")
    db.set_setting("farm_name", fstr("farm_name", "My Smart Farm", 50) or "My Smart Farm")
    db.set_setting("location_name", fstr("location_name", "", 60))
    db.set_setting("assistant_name", fstr("assistant_name", "Jarvis", 20) or "Jarvis")
    db.set_setting("allow_register", "1" if request.form.get("allow_register") else "0")
    wx._cache.clear()
    log_activity("Admin changed settings")
    flash("Settings saved.", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/export/<table>.csv")
@admin_required
def admin_export(table):
    if table not in EXPORTABLE:
        abort(404)
    cur = db.get_db().execute(EXPORTABLE[table])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c[0] for c in cur.description])
    w.writerows(cur.fetchall())
    out = io.BytesIO(buf.getvalue().encode("utf-8-sig"))
    return send_file(out, mimetype="text/csv", as_attachment=True, download_name=f"agrosmart_{table}.csv")


@app.route("/admin/backup")
@admin_required
def admin_backup():
    return send_file(db.DB_PATH, as_attachment=True, download_name=f"agrosmart_backup_{today_s()}.db")


# ==========================================================================
@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify(error="Not found"), 404
    return render_template("error.html", code=404, msg="That page does not exist."), 404


@app.errorhandler(403)
def forbidden(e):
    return render_template("error.html", code=403, msg="Only administrators can open this page."), 403


@app.errorhandler(400)
def bad_request(e):
    if request.path.startswith("/api/"):
        return jsonify(error=str(e.description)), 400
    return render_template("error.html", code=400, msg=e.description), 400


if __name__ == "__main__":
    print("\n  AgroSmartAI running ->  http://127.0.0.1:5000")
    print("  Admin login : admin / admin123   (change it in Admin panel)")
    print("  Demo farmer : farmer / farmer123\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
            debug=os.environ.get("FLASK_DEBUG") == "1")
