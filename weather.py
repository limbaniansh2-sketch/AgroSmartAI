"""Weather service for AgroSmartAI.

Uses the free Open-Meteo API (no API key needed). If the internet is not
available the module falls back to clearly-labelled simulated data, so the
demo never breaks during a viva.
"""
import json
import math
import random
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

TTL_OK, TTL_FAIL = 600, 120      # cache seconds
_cache = {}

WMO = {
    0: ("Clear sky", "☀️"), 1: ("Mainly clear", "🌤️"), 2: ("Partly cloudy", "⛅"), 3: ("Overcast", "☁️"),
    45: ("Fog", "🌫️"), 48: ("Fog", "🌫️"),
    51: ("Light drizzle", "🌦️"), 53: ("Drizzle", "🌦️"), 55: ("Heavy drizzle", "🌧️"),
    56: ("Freezing drizzle", "🌧️"), 57: ("Freezing drizzle", "🌧️"),
    61: ("Light rain", "🌦️"), 63: ("Rain", "🌧️"), 65: ("Heavy rain", "🌧️"),
    66: ("Freezing rain", "🌧️"), 67: ("Freezing rain", "🌧️"),
    71: ("Light snow", "🌨️"), 73: ("Snow", "🌨️"), 75: ("Heavy snow", "🌨️"), 77: ("Snow grains", "🌨️"),
    80: ("Rain showers", "🌦️"), 81: ("Rain showers", "🌧️"), 82: ("Violent showers", "⛈️"),
    85: ("Snow showers", "🌨️"), 86: ("Snow showers", "🌨️"),
    95: ("Thunderstorm", "⛈️"), 96: ("Thunderstorm with hail", "⛈️"), 99: ("Thunderstorm with hail", "⛈️"),
}


def describe(code):
    try:
        return WMO.get(int(code), ("Unknown", "🌡️"))
    except (TypeError, ValueError):
        return ("Unknown", "🌡️")


def get_weather(lat, lon):
    """Return current + 7-day + next-24h weather (cached)."""
    key = (round(float(lat), 3), round(float(lon), 3))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < hit[2]:
        return hit[1]
    try:
        data = _fetch(lat, lon)
        ttl = TTL_OK
    except Exception:
        data = _simulate(lat, lon)
        ttl = TTL_FAIL
    _cache[key] = (time.time(), data, ttl)
    return data


def _fetch(lat, lon):
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
        "hourly": "temperature_2m,precipitation_probability",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max",
        "forecast_days": 7,
        "timezone": "auto",
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "AgroSmartAI/1.0"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        j = json.load(resp)

    c = j["current"]
    text, icon = describe(c.get("weather_code"))
    current = {
        "temp": c.get("temperature_2m"),
        "feels": c.get("apparent_temperature"),
        "humidity": c.get("relative_humidity_2m"),
        "wind": c.get("wind_speed_10m"),
        "rain": c.get("precipitation", 0),
        "code": c.get("weather_code"),
        "text": text,
        "icon": icon,
    }
    dd = j["daily"]
    daily = []
    for i, day in enumerate(dd["time"]):
        t, ic = describe(dd["weather_code"][i])
        dt = datetime.strptime(day, "%Y-%m-%d")
        daily.append({
            "date": day,
            "day": "Today" if i == 0 else dt.strftime("%a"),
            "tmax": dd["temperature_2m_max"][i],
            "tmin": dd["temperature_2m_min"][i],
            "rain_mm": dd["precipitation_sum"][i] or 0,
            "rain_prob": dd["precipitation_probability_max"][i] or 0,
            "wind": dd["wind_speed_10m_max"][i] or 0,
            "text": t,
            "icon": ic,
        })
    hh = j["hourly"]
    start = 0
    cur_hour = (c.get("time") or "")[:13]
    for i, tt in enumerate(hh["time"]):
        if tt[:13] >= cur_hour:
            start = i
            break
    hourly = [
        {"time": hh["time"][i][11:16], "temp": hh["temperature_2m"][i], "rain_prob": hh["precipitation_probability"][i] or 0}
        for i in range(start, min(start + 24, len(hh["time"])))
    ]
    return {"current": current, "daily": daily, "hourly": hourly, "simulated": False,
            "updated": datetime.now().strftime("%H:%M")}


# Typical (max, min) deg C for Gujarat by month - only used for the offline fallback
_BASE = {1: (28, 12), 2: (31, 15), 3: (36, 20), 4: (40, 25), 5: (42, 28), 6: (38, 28),
         7: (33, 26), 8: (32, 25), 9: (33, 24), 10: (35, 21), 11: (32, 17), 12: (29, 13)}


def _simulate(lat, lon):
    rnd = random.Random(date.today().toordinal())
    today = date.today()
    now = datetime.now()
    tmax0, tmin0 = _BASE[today.month]
    monsoon = today.month in (6, 7, 8, 9)
    daily = []
    for i in range(7):
        day = today + timedelta(days=i)
        prob = rnd.choice([40, 60, 80]) if monsoon else rnd.choice([0, 0, 0, 5, 10])
        code = 63 if prob >= 60 else (2 if prob >= 40 else rnd.choice([0, 1, 2]))
        text, icon = describe(code)
        daily.append({
            "date": day.isoformat(),
            "day": "Today" if i == 0 else day.strftime("%a"),
            "tmax": round(tmax0 + rnd.uniform(-2, 2), 1),
            "tmin": round(tmin0 + rnd.uniform(-2, 2), 1),
            "rain_mm": round(rnd.uniform(4, 18), 1) if prob >= 60 else 0,
            "rain_prob": prob,
            "wind": round(rnd.uniform(8, 20), 1),
            "text": text,
            "icon": icon,
        })
    t0 = daily[0]
    temp_now = (t0["tmax"] + t0["tmin"]) / 2 + (t0["tmax"] - t0["tmin"]) / 2 * math.sin(2 * math.pi * (now.hour - 9) / 24)
    text, icon = describe(2 if t0["rain_prob"] < 40 else 63)
    current = {"temp": round(temp_now, 1), "feels": round(temp_now + 1.5, 1),
               "humidity": 75 if monsoon else 48, "wind": t0["wind"], "rain": 0,
               "code": 2, "text": text, "icon": icon}
    hourly = []
    for h in range(24):
        t = now + timedelta(hours=h)
        temp = (t0["tmax"] + t0["tmin"]) / 2 + (t0["tmax"] - t0["tmin"]) / 2 * math.sin(2 * math.pi * (t.hour - 9) / 24)
        hourly.append({"time": t.strftime("%H:00"), "temp": round(temp, 1), "rain_prob": t0["rain_prob"]})
    return {"current": current, "daily": daily, "hourly": hourly, "simulated": True,
            "updated": datetime.now().strftime("%H:%M")}


def advice(w):
    """Turn a forecast into plain-language farm advice + yes/no flags."""
    items = []
    flags = {"rain_soon": False, "heat": False, "spray_ok": True}
    today = w["daily"][0]
    tomorrow = w["daily"][1] if len(w["daily"]) > 1 else None
    cur = w["current"]

    if today["rain_prob"] >= 60 or today["rain_mm"] >= 5:
        flags["rain_soon"] = True
        items.append(("info", f"Rain is likely today ({today['rain_prob']:.0f}%, about {today['rain_mm']:.0f} mm). "
                              "Skip irrigation and hold back fertilizer so it is not washed away."))
    elif tomorrow and (tomorrow["rain_prob"] >= 60 or tomorrow["rain_mm"] >= 5):
        items.append(("info", f"Rain is likely tomorrow ({tomorrow['rain_prob']:.0f}%). "
                              "Delay fertilizer and pesticide spraying until after the rain."))
    if today["tmax"] is not None and today["tmax"] >= 38:
        flags["heat"] = True
        items.append(("warn", f"Very hot day ahead (up to {today['tmax']:.0f}°C). Water early morning or late evening and avoid midday irrigation."))
    if today["tmin"] is not None and today["tmin"] <= 5:
        items.append(("warn", "Cold night expected. Cover young seedlings; frost can damage sensitive crops."))
    if (cur.get("wind") or 0) >= 20 or (today.get("wind") or 0) >= 25:
        flags["spray_ok"] = False
        items.append(("warn", "Strong wind expected. Avoid pesticide or foliar spraying because of drift."))
    if (cur.get("humidity") or 0) >= 85:
        items.append(("info", "High humidity favours fungal diseases. Scout leaves for spots or mould."))
    if not items:
        items.append(("ok", "Weather looks favourable for normal farm work today."))
    return {"items": [{"level": a, "text": b} for a, b in items], "flags": flags}
