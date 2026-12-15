"""Farming knowledge base + question answering engine for the AI voice guide.

This is a rule-based (keyword / intent) assistant, which keeps the project
fully offline and easy to explain in a viva. It combines:
  * a built-in crop library (general guidance for common Indian crops)
  * live farm data passed in by app.py (sensor, tasks, weeds, weather...)

The guidance is general. Always confirm doses and pesticide choices with your
local KVK / agriculture university and the product label.
"""
import re
from datetime import datetime

# --------------------------------------------------------------------------
# Crop library.  "days" = typical crop duration, used to pre-fill the crop form.
# --------------------------------------------------------------------------
CROPS = {
    "wheat": dict(
        aliases=["wheat", "gehu", "gehun"], days=120,
        season="Rabi crop. In Gujarat the best sowing window is roughly mid-November to early December.",
        duration="About 110 to 130 days.",
        sow="Use certified seed, about 40 kg per acre, in rows 20 to 22 cm apart and about 5 cm deep in a moist, well-prepared bed.",
        water="Usually 4 to 6 irrigations. The critical stages are crown root initiation (20 to 25 days after sowing), tillering, jointing, flowering and grain filling. Avoid waterlogging.",
        fertilizer="A common irrigated recommendation is about 120 kg nitrogen, 60 kg phosphorus and 40 kg potash per hectare. Apply all phosphorus and potash with half the nitrogen at sowing, and top-dress the rest at the first irrigation. Confirm with a soil test.",
        weeds="The critical weed-free period is the first 30 to 40 days. Hoe or hand-weed about 30 to 35 days after sowing, and use herbicides only as per the label for your weed type.",
        pests="Watch for aphids, termites and rust. Scout weekly and spray only when the damage crosses the threshold.",
        harvest="Harvest when the grain is hard and the straw turns golden yellow, with grain moisture around 12 to 14 percent.",
        tip="Timely sowing matters. Each week of delay after the ideal window can reduce yield.",
    ),
    "cotton": dict(
        aliases=["cotton", "kapas", "kapaas"], days=170,
        season="Kharif crop. Irrigated cotton in Gujarat is often sown from late May to June, rainfed cotton with the monsoon onset.",
        duration="About 150 to 180 days including picking.",
        sow="Choose a recommended hybrid or variety. Row spacing is commonly 90 to 120 cm depending on the variety. Treat seed before sowing.",
        water="Irrigate roughly every 10 to 15 days depending on soil and weather. Flowering and boll development are the critical stages, so avoid water stress then, and avoid waterlogging.",
        fertilizer="Nitrogen is usually given in 2 to 3 splits, with phosphorus and potash according to the soil test. Hybrids need more than varieties. Follow your state university recommendation.",
        weeds="Keep the field weed-free for the first 60 days with inter-cultivation and hand weeding at about 20 to 25 and 40 to 45 days.",
        pests="Key pests are aphids, jassids, whitefly, thrips and bollworms, including pink bollworm. Use pheromone traps to monitor, avoid unnecessary broad-spectrum sprays and follow local advisories.",
        harvest="Pick fully opened bolls in 3 to 4 pickings during the dry part of the day.",
        tip="Remove weeds early and scout weekly. Most cotton losses come from late pest detection.",
    ),
    "groundnut": dict(
        aliases=["groundnut", "peanut", "mungfali", "moongfali", "singdana"], days=110,
        season="Kharif crop sown with the monsoon in June to July. Summer groundnut is sown in January to February under irrigation.",
        duration="About 100 to 120 days for bunch types and 120 to 130 for spreading types.",
        sow="Use healthy, treated seed. Space rows about 30 cm apart for bunch types, with plants 10 cm apart.",
        water="Water at flowering, pegging and pod development, which are the critical stages. Avoid both drought and waterlogging.",
        fertilizer="Groundnut fixes its own nitrogen, so give a small starter dose with phosphorus. Gypsum, commonly 400 to 500 kg per hectare at flowering and pegging, supplies calcium for pod filling.",
        weeds="Keep the crop weed-free for the first 40 to 45 days. Do not disturb the soil after pegging starts.",
        pests="Watch for leaf miner, tikka leaf spot and collar rot. Treat seed to reduce soil-borne disease.",
        harvest="Harvest when leaves yellow and most pods show dark inner shell markings. Dry pods well before storing.",
        tip="Calcium at pegging is the most overlooked step. Gypsum improves pod filling.",
    ),
    "tomato": dict(
        aliases=["tomato", "tamatar", "tameta"], days=110,
        season="Grown in all seasons with care. In Gujarat the main plantings are for winter and spring.",
        duration="About 90 to 140 days depending on the variety.",
        sow="Raise seedlings in a nursery for 25 to 30 days, then transplant. Stake the plants for upright growth.",
        water="Water regularly, with drip irrigation being ideal. Uneven watering causes fruit cracking and blossom-end rot. Roughly every 3 to 5 days is common, more often in summer.",
        fertilizer="Heavy feeder. Split nitrogen and potash across the crop and supply calcium to prevent blossom-end rot. Micronutrient sprays often help flowering.",
        weeds="Mulching cuts weeds and saves water. Weed during the first 30 to 40 days and keep the drip line clear.",
        pests="Watch for fruit borer, whitefly, which spreads leaf curl virus, and early or late blight. Use yellow sticky traps and remove infected plants.",
        harvest="Pick at the breaker or pink stage for transport, or fully red for local sale, every 3 to 4 days.",
        tip="Consistent soil moisture is the secret to good tomatoes.",
    ),
    "potato": dict(
        aliases=["potato", "aloo", "batata", "bataka"], days=100,
        season="Rabi crop sown from late October to November.",
        duration="About 90 to 110 days.",
        sow="Use healthy, sprouted seed tubers of 30 to 40 g. Plant on ridges about 60 cm apart.",
        water="Light and frequent irrigation, roughly every 7 to 10 days. Avoid waterlogging. Stop irrigation about 10 days before harvest.",
        fertilizer="Needs good phosphorus and potash. Split the nitrogen, with part at earthing up around 25 to 30 days.",
        weeds="Earthing up at 25 to 30 days controls weeds and covers tubers so they do not turn green.",
        pests="Late blight is the major threat in cool, humid weather. Also watch for aphids and tuber moth.",
        harvest="Harvest when the haulms dry up. Cure tubers in the shade before storage.",
        tip="Never let tubers be exposed to sunlight. Green potatoes are unsafe to eat.",
    ),
    "onion": dict(
        aliases=["onion", "pyaz", "kanda", "dungli"], days=130,
        season="Rabi crop. Nursery in October to November, transplanting in November to December.",
        duration="About 120 to 150 days.",
        sow="Transplant 6 to 8 week old seedlings at about 15 by 10 cm spacing.",
        water="Light irrigation every 7 to 10 days in the rabi season. Stop irrigation 10 to 15 days before harvest so bulbs cure well.",
        fertilizer="Responds well to sulphur and potash. Split nitrogen into 2 to 3 doses and do not apply nitrogen late in the crop.",
        weeds="Onion is a poor competitor. Keep the crop weed-free for the first 45 to 60 days.",
        pests="Watch for thrips and purple blotch. Humid, cloudy weather increases disease.",
        harvest="Harvest when 50 to 70 percent of tops fall over. Cure in the field or shade for a week before storage.",
        tip="Stopping water on time before harvest is key to bulb quality and storage life.",
    ),
    "maize": dict(
        aliases=["maize", "corn", "makai", "makka"], days=100,
        season="Grown in kharif and rabi, and as a summer crop with irrigation.",
        duration="About 90 to 110 days.",
        sow="Sow in rows 60 cm apart with plants about 20 to 25 cm apart.",
        water="Critical stages are knee-high, tasseling and silking. Water stress at silking can cut yield sharply.",
        fertilizer="Heavy nitrogen feeder. Apply nitrogen in 3 splits: at sowing, knee-high and just before tasseling.",
        weeds="Weed-free for the first 30 to 35 days is important.",
        pests="Fall armyworm is a serious pest. Scout whorls early, and look for ragged leaves and frass.",
        harvest="Harvest when husks dry and kernels are hard with a black layer at the base.",
        tip="Scout for fall armyworm every few days in the first six weeks.",
    ),
    "rice": dict(
        aliases=["rice", "paddy", "dhan", "chawal"], days=125,
        season="Kharif crop. Nursery in June, transplanting 25 to 30 days later.",
        duration="About 110 to 150 days depending on the variety.",
        sow="Transplant 2 to 3 seedlings per hill at about 20 by 15 cm.",
        water="Keep a shallow 2 to 5 cm layer of standing water through most of the crop. Drain the field about 10 days before harvest.",
        fertilizer="Apply nitrogen in 2 to 3 splits with phosphorus and potash at transplanting, based on the soil test.",
        weeds="Control weeds in the first 30 to 40 days. Standing water itself suppresses many weeds.",
        pests="Watch for stem borer, brown planthopper and blast disease.",
        harvest="Harvest when about 80 to 85 percent of grains turn golden.",
        tip="Alternate wetting and drying can save a lot of water without hurting yield for many varieties.",
    ),
    "sugarcane": dict(
        aliases=["sugarcane", "cane", "ganna", "shelaDi"], days=365,
        season="Planted in February to March (spring) or October (autumn).",
        duration="About 10 to 18 months.",
        sow="Use healthy 2 or 3 bud setts, treated before planting.",
        water="Irrigate every 7 to 10 days in summer and every 15 to 20 days in winter. Early growth and the grand-growth phase are critical.",
        fertilizer="Heavy feeder. Split nitrogen into several doses and add organic matter such as press mud or compost.",
        weeds="Keep the field weed-free for the first 90 to 120 days. Trash mulching helps.",
        pests="Watch for early shoot borer, top borer and red rot.",
        harvest="Harvest when the crop is mature, with the highest sugar content, as advised by the mill.",
        tip="Trash mulching saves water and suppresses weeds.",
    ),
    "mango": dict(
        aliases=["mango", "aam", "keri"], days=120,
        season="Flowers in December to February and fruits ripen from April to June.",
        duration="Perennial tree. Fruit takes about 100 to 130 days from fruit set.",
        sow="Plant grafted saplings at the start of the monsoon with proper spacing.",
        water="Avoid irrigation during flowering until fruit set. After fruit set, irrigate lightly every 10 to 15 days in summer.",
        fertilizer="Apply the main fertilizer dose after harvest, with organic manure. The dose rises with tree age. Follow local recommendations.",
        weeds="Keep the basin clean and mulch to save moisture.",
        pests="Watch for mango hoppers and powdery mildew during flowering, and fruit fly near harvest.",
        harvest="Harvest at proper maturity, when the shoulders fill out and the skin colour begins to change. Handle gently.",
        tip="Do not water during flowering. It can drop the flowers.",
    ),
    "banana": dict(
        aliases=["banana", "kela", "kelu"], days=360,
        season="Can be planted for most of the year, with June to July and February to March being common in Gujarat.",
        duration="About 11 to 14 months.",
        sow="Use healthy tissue-culture plants. Plant in pits enriched with compost.",
        water="Needs regular, even moisture. Drip irrigation works very well. Never let it dry out or become waterlogged.",
        fertilizer="Banana is a heavy potash feeder. Apply nitrogen and potash in many small splits through the crop.",
        weeds="Mulch heavily and remove excess suckers, keeping one follower.",
        pests="Watch for sigatoka leaf spot, Panama wilt and nematodes.",
        harvest="Harvest when the fingers become rounded and the angles disappear, usually 90 to 120 days after bunch emergence.",
        tip="Support heavy bunches with props to stop the plant from toppling.",
    ),
    "castor": dict(
        aliases=["castor", "arandi", "erand"], days=170,
        season="Kharif crop sown in July. It is widely grown in Gujarat.",
        duration="About 150 to 180 days with multiple spike harvests.",
        sow="Space rows about 90 to 120 cm apart depending on the hybrid.",
        water="Tolerates dry spells but gives better yield with 2 or 3 irrigations at spike formation and capsule development.",
        fertilizer="Moderate nitrogen in splits, plus phosphorus according to the soil test.",
        weeds="Weed-free for the first 45 to 60 days.",
        pests="Watch for semilooper, capsule borer and wilt.",
        harvest="Harvest spikes as capsules turn brown, in several pickings.",
        tip="Do not over-irrigate. Castor roots are sensitive to waterlogging.",
    ),
    "cumin": dict(
        aliases=["cumin", "jeera", "jira"], days=110,
        season="Rabi crop. In Gujarat sowing is usually in mid-November.",
        duration="About 100 to 120 days.",
        sow="Sow in lines about 30 cm apart on a fine seedbed. Treat seed to reduce wilt.",
        water="Needs light, careful irrigation: right after sowing, again at 7 to 10 days, and then a few more times at 15 to 20 day intervals. Too much water raises disease.",
        fertilizer="Needs only a modest dose. Use organic manure and a balanced basal dose as per the soil test.",
        weeds="Hand-weed at about 20 and 40 days after sowing. Cumin is a slow starter and weeds smother it.",
        pests="Cloudy, humid weather brings blight, powdery mildew and aphids. Scout often and act early.",
        harvest="Harvest when the plants turn yellowish-brown and seeds are mature. Dry in the shade.",
        tip="Cumin hates cloudy, humid spells. Keep a close eye on the weather forecast.",
    ),
    "chickpea": dict(
        aliases=["chickpea", "gram", "chana", "bengal gram"], days=100,
        season="Rabi crop sown from October to mid-November.",
        duration="About 90 to 110 days.",
        sow="Treat seed with rhizobium culture and fungicide. Sow in rows 30 cm apart.",
        water="Usually 1 or 2 irrigations, at branching and pod filling. Avoid over-irrigating.",
        fertilizer="As a legume it needs little nitrogen. Apply phosphorus and use rhizobium culture.",
        weeds="Weed once or twice in the first 30 to 45 days.",
        pests="Pod borer (Helicoverpa) and wilt are the main problems.",
        harvest="Harvest when leaves turn yellow-brown and pods are dry.",
        tip="Seed treatment with rhizobium and a fungicide is cheap and effective.",
    ),
    "bajra": dict(
        aliases=["bajra", "pearl millet", "millet"], days=85,
        season="Mainly a kharif crop sown with the monsoon in June to July.",
        duration="About 70 to 90 days.",
        sow="Sow in rows about 45 cm apart and thin to about 10 to 15 cm between plants.",
        water="Mostly rainfed. One or two protective irrigations at tillering and flowering help in a dry spell.",
        fertilizer="Apply nitrogen in two splits with a basal phosphorus dose.",
        weeds="Weed at 20 to 25 days after sowing.",
        pests="Watch for downy mildew and ergot. Use resistant varieties and treated seed.",
        harvest="Harvest when the ear heads are firm and grains hard.",
        tip="Use certified, treated seed to avoid downy mildew.",
    ),
}

# --------------------------------------------------------------------------
# general topics
# --------------------------------------------------------------------------
GENERAL = {
    "water": "Water deeply but less often so roots grow down. Irrigate in the early morning or evening to cut evaporation. Check the soil by pressing a finger about 5 cm deep. If it is dry, water. Drip irrigation can save 30 to 50 percent of water. Skip irrigation when rain is expected, and never let crops dry out at flowering and grain or fruit filling.",
    "fertilizer": "Nitrogen drives leafy growth, phosphorus supports roots and flowering, and potash improves fruit quality and stress tolerance. Split nitrogen into 2 or 3 doses instead of one big dose. Apply fertilizer when the soil is moist but not just before heavy rain. A soil test or Soil Health Card tells you what your field really needs. Never exceed the label dose.",
    "weeds": "Weeds compete with crops for water, nutrients and light, especially in the first 30 to 45 days. Remove them early by hand weeding or hoeing, mulch to suppress them, and use herbicides only as per the label for your crop. Check the Weed Monitor page to see how much water and fertilizer your weeds are taking.",
    "pests": "Use integrated pest management. Scout your field every week, use yellow sticky traps and pheromone traps, keep field edges clean, and encourage beneficial insects. Use neem-based products first and chemical sprays only when damage crosses the threshold, strictly as per the label. Spray in the evening and when the wind is calm.",
    "soil": "Most crops prefer soil pH between 6 and 7.5. Get your soil tested every 2 to 3 years. Add compost or farmyard manure to improve structure and water holding. Avoid working wet soil, and rotate crops to protect soil health.",
    "harvest": "Each crop has its own maturity signs, such as colour change, dry leaves or hard grain. Harvest in dry weather, handle gently and dry or cure the produce before storage. Tell me the crop and I will share its harvest signs.",
    "sow": "Good sowing needs the right season, treated certified seed, a moist well-prepared bed and correct spacing. Tell me the crop and I will share its sowing details.",
}

SEASON_BY_MONTH = {
    1: "January is good for summer vegetables like okra and cucurbits, and for summer groundnut. Sugarcane planting begins in February.",
    2: "February suits summer groundnut, sugarcane planting, okra and cucurbits.",
    3: "March is for zaid crops such as fodder maize, summer bajra, cucurbits and mung.",
    4: "April is for fodder crops and preparing land for kharif. Deep summer ploughing helps control pests.",
    5: "May is for land preparation. Irrigated cotton sowing starts in late May.",
    6: "June is the start of kharif. Sow cotton, groundnut and bajra with the monsoon, and raise the rice nursery.",
    7: "July is for groundnut, castor, bajra, maize, rice transplanting and kharif vegetables.",
    8: "August is for late kharif sowing, rice transplanting and weeding of standing crops.",
    9: "September is for pest scouting in kharif crops and preparing for rabi.",
    10: "October is for the onion nursery, chickpea, mustard and early potato.",
    11: "November is rabi sowing time. Good choices are wheat and cumin from mid-November, chickpea, onion transplanting and early potato.",
    12: "December is for finishing wheat and cumin sowing, onion transplanting and caring for winter vegetables.",
}

TOPIC_WORDS = {
    "water": ["water", "irrigat", "paani", "pani", "drip", "sprinkler", "watering"],
    "fertilizer": ["fertili", "khad", "urea", "dap", "npk", "manure", "compost", "nutrient", "potash"],
    "weeds": ["weed", "grass", "ghas", "ghaas", "herbicide", "nindan"],
    "pests": ["pest", "insect", "disease", "bug", "worm", "fung", "spray", "keeda", "rog", "blight", "mildew"],
    "harvest": ["harvest", "ripe", "ripen", "when to pick", "katai"],
    "sow": ["sow", "seed", "transplant", "plant ", "planting", "when to grow", "vavetar"],
    "soil": ["soil", "ph$", "clay", "sandy", "mitti"],
}

CROP_TOPIC_KEY = {"water": "water", "fertilizer": "fertilizer", "weeds": "weeds",
                  "pests": "pests", "harvest": "harvest", "sow": "sow", "soil": None}


def _norm(text):
    return " " + re.sub(r"[^\w\s:%.]", " ", text.lower()) + " "


def _has(t, words):
    for w in words:
        pat = r"\b" + re.escape(w[:-1]) + r"\b" if w.endswith("$") else r"\b" + re.escape(w.strip())
        if re.search(pat, t):
            return True
    return False


def find_crop(t):
    for name, c in CROPS.items():
        for a in c["aliases"]:
            if re.search(r"\b" + re.escape(a.lower()) + r"s?\b", t):
                return name
    return None


def find_topic(t):
    for topic, words in TOPIC_WORDS.items():
        if _has(t, words):
            return topic
    return None


def crop_overview(name):
    c = CROPS[name]
    return (f"{name.title()}: {c['season']} {c['duration']} {c['tip']} "
            f"Ask me about watering, fertilizer, weeds, pests, sowing or harvest for {name}.")


def _sugg_for_crop(name):
    n = name
    return [f"Water for {n}", f"Fertilizer for {n}", f"Weeds in {n}", f"Pests in {n}", f"Harvest {n}"]


DEFAULT_SUGGESTIONS = ["Brief me", "Soil moisture now", "Weather advice", "What should I sow this month?", "Any weeds in my farm?"]


def answer(text, ctx):
    """ctx holds live farm data (see app.build_ctx). Returns {reply, suggestions}."""
    t = _norm(text)
    name = (ctx.get("name") or "").split(" ")[0]
    me = ctx.get("assistant", "Jarvis")
    crop = find_crop(t)
    topic = find_topic(t)

    def out(reply, sugg=None):
        return {"reply": reply, "suggestions": sugg or DEFAULT_SUGGESTIONS}

    # ---- small talk ---------------------------------------------------------
    if _has(t, ["thank", "shukriya", "dhanyavad"]):
        return out("You are welcome. I am here whenever you need me.")
    if _has(t, ["who are you", "your name", "what can you do", "help$", "what do you do"]):
        return out(f"I am {me}, your farming assistant. I can brief you on today's tasks, read your soil moisture, "
                   "check the weather and rain advice, report weeds in your plots, set reminders, and guide you on "
                   "watering, fertilizer, weeds, pests and harvest for common crops. Just ask.")
    if _has(t, ["hello", "hi$", "hey", "good morning", "good afternoon", "good evening", "namaste"]) and len(t.split()) <= 6:
        h = datetime.now().hour
        part = "morning" if h < 12 else "afternoon" if h < 17 else "evening"
        return out(f"Good {part}{', ' + name if name else ''}. How can I help on the farm today?")

    # ---- live data intents ----------------------------------------------------
    topical = _has(t, ["water", "irrigat", "weather", "rain", "moisture", "weed", "fertili", "remind"])
    if _has(t, ["brief", "briefing", "status", "summary", "today", "what should i do", "tasks", "to do", "todo", "how is my farm"]) and not crop and not topical:
        return out(ctx["briefing"](), ["Soil moisture now", "Weather advice", "Any weeds in my farm?", "My reminders"])

    if _has(t, ["moisture", "soil moisture", "how wet", "how dry"]) and not crop:
        s = ctx.get("sensor")
        if not s or s.get("soil_moisture") is None:
            return out("I have no soil moisture reading yet. Add a reading on the dashboard or connect the sensor.")
        m = s["soil_moisture"]
        low, high = ctx["low"], ctx["high"]
        verdict = ("This is low. Irrigate as soon as possible, preferably early morning or evening." if m < low else
                   "This is higher than needed. Hold irrigation and make sure the field drains." if m > high else
                   "This is in the healthy range, so no extra watering is needed right now.")
        return out(f"Soil moisture is {m:.0f} percent. Temperature is {s.get('temperature') or 0:.0f} degrees and humidity "
                   f"{s.get('humidity') or 0:.0f} percent. {verdict}", ["Should I water today?", "Weather advice", "Brief me"])

    if _has(t, ["should i water", "water today", "need water", "irrigate today", "water now", "watering advice"]):
        return out(ctx["watering_advice"](), ["Soil moisture now", "Weather advice", "Brief me"])

    if _has(t, ["weather", "rain", "mausam", "forecast", "barish", "baarish", "temperature"]) and not crop:
        return out(ctx["weather"](), ["Should I water today?", "Soil moisture now", "Brief me"])

    if _has(t, ["reminder", "remind"]):
        return out(ctx["reminders"](), ["Brief me", "Weather advice"])

    if topic == "weeds" and not crop:
        if _has(t, ["my", "farm", "plot", "any", "how much", "current", "status", "monitor", "report", "now"]):
            return out(ctx["weeds"]() + " " + GENERAL["weeds"], ["Brief me", "Weeds in cotton", "Water for cotton"])

    if _has(t, ["my crop", "my crops", "crop status", "growth", "how are my crops"]) and not crop:
        return out(ctx["crops"](), ["Brief me", "Any weeds in my farm?"])

    if _has(t, ["fertilizer due", "next fertilizer", "bottle", "bottles"]):
        return out(ctx["fertilizer"](), ["Brief me", "My reminders"])

    # ---- crop knowledge ------------------------------------------------------------
    if _has(t, ["this month", "what to grow", "what should i grow", "what should i sow", "what to sow", "season", "kharif", "rabi", "zaid"]) and not crop:
        return out(SEASON_BY_MONTH[datetime.now().month], ["Wheat", "Cumin", "Chickpea", "Onion"])

    if crop:
        c = CROPS[crop]
        mine = ctx.get("crop_progress", {}).get(crop)
        extra = f" Your {crop} is at the {mine} right now." if mine else ""
        key = CROP_TOPIC_KEY.get(topic) if topic else None
        if key:
            return out(f"{crop.title()} {topic if topic != 'sow' else 'sowing'}: {c[key]}{extra}", _sugg_for_crop(crop))
        return out(crop_overview(crop) + extra, _sugg_for_crop(crop))

    if topic and GENERAL.get(topic):
        return out(GENERAL[topic], ["Water for cotton", "Fertilizer for wheat", "Brief me"])

    return out("I am not sure about that yet. You can ask about your soil moisture, today's tasks, weather, weeds, "
               "reminders, or ask about watering, fertilizer, pests and harvest for crops like wheat, cotton, groundnut "
               "and tomato.")
