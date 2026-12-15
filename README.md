# AgroSmartAI

Smart farming assistant with a Jarvis-style AI voice. Final-year diploma engineering project.

| Layer | Technology |
|---|---|
| Main program | Python 3 |
| Backend | Flask |
| Frontend | HTML, CSS, JavaScript |
| Database | SQLite (file `agrosmart.db`, created automatically) |
| Charts | Chart.js |
| AI voice | Browser Web Speech API (speech in + speech out), rule-based farming knowledge engine |
| Weather | Open-Meteo (free, no key). Falls back to labelled demo data when offline |
| Optional hardware | ESP32 + soil moisture sensor + DHT22 + relay/pump |

## Screenshots

| Landing page | Crop growth |
|---|---|
| ![Landing page](docs/screenshots/01-landing.png) | ![Crop growth](docs/screenshots/03-crops.png) |

| AI voice guide |
|---|
| ![AI voice guide](docs/screenshots/06-voice-guide.png) |


## Run it

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000 (the landing page is at `/welcome`; sign in to reach the dashboard)

| Account | Username | Password |
|---|---|---|
| Admin | `admin` | `admin123` |
| Demo farmer | `farmer` | `farmer123` |

Change the admin password in Admin panel -> Users -> Reset before showing it to anyone.
Delete `agrosmart.db` to start again with fresh demo data.

**Charts offline (do this once before your viva):** the charts use Chart.js, which loads from the internet by default. Download https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js and save it as `static/js/chart.umd.min.js`. The app then uses that local copy and the charts work with no internet. The weather page also falls back to labelled demo data when offline.

Use **Google Chrome or Microsoft Edge** for voice. Open the site through `localhost` (or HTTPS) so the browser allows the microphone.

## Where each of your 9 features is

| # | Feature | Page | What it does |
|---|---|---|---|
| 1 | Dashboard | `/` | Live soil moisture, temperature, humidity, charts, today's tasks, alerts, smart watering advice |
| 2 | Weather monitoring | `/weather` | Current weather, 7-day forecast, hourly chart, plain-language farm advice (rain, heat, wind) |
| 3 | Crop growth monitoring | `/crops` | Growth stage and progress per crop, height and health log, growth chart, harvest date |
| 4 | Extra grass (weed) monitoring | `/weeds` | Weed coverage per plot, estimate of water and fertilizer the weeds take, mark removed |
| 5 | Watering schedule | `/watering` | Weekly timetable, per-crop schedules, mark done or skipped, water-used chart |
| 6 | Fertilizer and bottle timetable | `/fertilizer` | Repeating plans, weekly timetable, bottle levels that drop when you apply, low-bottle alerts |
| 7 | Reminders | `/reminders` | One-time, daily or weekly. Spoken aloud by the assistant when due |
| 8 | AI voice farming guide | `/guide` and the green orb on every page | Ask by voice or typing. Knows 15 crops, your live farm data, voice navigation and voice reminders |
| 9 | Admin panel | `/admin` | Users, roles, IoT keys, farm settings, CSV export, database backup |

## Talking to Jarvis

Click the green orb (bottom right) or the big microphone on the guide page. Examples:

- "Brief me"
- "What is my soil moisture?"
- "Should I water today?"
- "Any weeds in my farm?"
- "How much water does wheat need?" / "Fertilizer for cotton" / "Pests in tomato"
- "Open weather"
- "Remind me to check the pump at 5:30 pm" / "Remind me to spray in 30 minutes"
- Turn on **Wake word** on the guide page, then say "Jarvis, what is the weather?" hands-free.

The assistant name (and wake word) can be changed in the Admin panel.

## How the "AI" works (for your viva)

1. **Intent matching**: the question is normalised and matched against keyword groups (weather, moisture, weeds, reminders, crop names, topics such as water or pests).
2. **Live data**: for farm questions it reads your database (sensor, tasks, weeds, bottles) and the weather forecast.
3. **Knowledge base**: for crop questions it answers from a built-in library (`knowledge.py`).
4. **Voice**: the browser converts speech to text, the server returns text, and the browser reads it aloud.

It is a rule-based expert system, not a large language model, so it works offline and is easy to explain. To upgrade it later, replace `knowledge.answer()` with a call to an LLM API and pass the same farm data as context.

## Weed estimate

For each weed patch: water taken = 60% of the coverage, fertilizer taken = 50% of the coverage (both capped). These are multiplied by what you give that crop each day. It is a planning estimate to show why early weeding saves water and money, not a lab measurement. Say so in your presentation.

## IoT hardware (optional)

The software works fully without hardware: use **Simulate reading** or enter readings by hand on the dashboard.

To add hardware, flash `iot/agrosmart_esp32.ino` to an ESP32 (wiring and libraries are in the file's header):

1. Run the server so the ESP32 can reach it: `HOST=0.0.0.0 python app.py` (on Windows: `set HOST=0.0.0.0` then `python app.py`).
2. Copy the IoT API key from Admin panel -> Users.
3. Put your WiFi, server address and key in the sketch and upload.

API used by the device:

- `POST /api/iot/reading` with header `X-API-Key` and JSON `{"soil_moisture": 40, "temperature": 28, "humidity": 60}`
- `GET /api/iot/command` returns `{"pump": true/false}`. It is true only inside a scheduled watering window and only if the soil is not already wet. The sketch also has a 20 minute safety cut-off and turns the pump off if the server cannot be reached.

## Project structure

```
app.py            Flask routes, business logic, admin, IoT API
db.py             SQLite schema, helpers, demo data
weather.py        Open-Meteo client, offline fallback, farm advice
knowledge.py      Crop library and voice-assistant answer engine
templates/        HTML pages (Jinja2)
static/css        Stylesheet
static/js         app.js (helpers), jarvis.js (voice assistant)
iot/              ESP32 sketch
```

## Security notes

- Passwords are hashed. Forms are CSRF protected. Each farmer only sees their own data.
- For a real deployment, set `SECRET_KEY` and `ADMIN_PASSWORD` environment variables and run behind HTTPS with a production server (for example waitress or gunicorn), not the built-in one.

## Limits to mention honestly

- Crop advice is general guidance. Confirm fertilizer doses and pesticide use with your local KVK or the product label.
- Voice recognition quality depends on the browser and microphone. Hindi and Gujarati are not understood as full sentences, only English commands plus a few keywords.
- Reminders are spoken while the site is open in a browser tab. There is no background SMS or phone push.
