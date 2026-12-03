import hmac      # compares passwords safely
import os        # reads the password from the server's environment
import sqlite3   # built-in database library
import time      # current time, to work out "the last N hours"
import analysis  # ventilation and prediction functions (Cloud/analysis.py)
import json
import pandas as pd
from flask import Flask, jsonify, request   # Flask: turns Python functions into web addresses


API_USER = "app"                            # same login as the app uses for the broker
API_PASSWORD = os.environ["APP_PASSWORD"]   # set in the server's private secrets file

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readings.db")
METRICS = ["pm1", "pm25", "pm10", "co2", "temp", "rh", "pressure", "voc", "nox"]

app = Flask(__name__)

# opens the database; row_factory lets each row be turned into a dictionary
def get_db():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    return db

# an index on timestamp makes "readings since X" fast, even with millions of rows
db = get_db()
db.execute("CREATE INDEX IF NOT EXISTS idx_readings_time ON readings(timestamp)")
db.commit()
db.close()

# runs before every request: rejects anyone without the right username and password
@app.before_request
def check_login():
    auth = request.authorization
    ok = (auth is not None
          and hmac.compare_digest(auth.username or "", API_USER)
          and hmac.compare_digest(auth.password or "", API_PASSWORD))
    if not ok:
        return jsonify({"error": "login required"}), 401

# the newest reading
@app.get("/api/latest")
def latest():
    db = get_db()
    row = db.execute("SELECT * FROM readings ORDER BY timestamp DESC LIMIT 1").fetchone()
    db.close()
    return jsonify(dict(row) if row else {})

# readings for the last N hours, averaged into chunks so there aren't too many points
@app.get("/api/history")
def history():
    hours = min(float(request.args.get("hours", 12)), 24 * 31)   # at most a month at a time
    since = int(time.time() - hours * 3600)

    # choose the chunk size from the time range
    if hours <= 1:
        bucket = 10        # every reading
    elif hours <= 48:
        bucket = 60       # 1-minute averages
    else:
        bucket = 600      # 10-minute averages

    averages = ", ".join(f"AVG({m}) AS {m}" for m in METRICS)
    rows = get_db().execute(
        f"SELECT (timestamp / {bucket}) * {bucket} AS bucket_time, {averages} "
        f"FROM readings WHERE timestamp >= ? "
        f"GROUP BY timestamp / {bucket} ORDER BY bucket_time",
        (since,)
    ).fetchall()

    readings = []
    for row in rows:
        reading = dict(row)
        reading["timestamp"] = reading.pop("bucket_time")
        readings.append(reading)
    return jsonify({"bucket_seconds": bucket, "readings": readings})

# context labels for the last N hours
@app.get("/api/context")
def context():
    hours = min(float(request.args.get("hours", 12)), 24 * 31)
    since = int(time.time() - hours * 3600)
    rows = get_db().execute(
        "SELECT * FROM context WHERE timestamp >= ? ORDER BY timestamp", (since,)
    ).fetchall()
    return jsonify([dict(row) for row in rows])

# outdoor air quality and weather (hourly, from Open-Meteo) for the last N hours
@app.get("/api/outdoor")
def outdoor():
    hours = min(float(request.args.get("hours", 12)), 24 * 31)
    since = int(time.time() - hours * 3600) - 3600   # one extra hour, so short ranges still get a value
    db = get_db()
    rows = db.execute(
        "SELECT * FROM outdoor WHERE timestamp >= ? ORDER BY timestamp", (since,)
    ).fetchall()
    db.close()
    return jsonify([dict(row) for row in rows])


# how quickly the room clears: fits every CO2 decay in the last N days
# learned at most once an hour from the last 14 days: how fast the room clears and what's usual
calibration_cache = {"time": 0, "value": None}

# learned at most once an hour from the last 14 days: how fast the room clears and what's usual
calibration_cache = {"time": 0, "value": None}

def get_calibration():
    if calibration_cache["value"] is None or time.time() - calibration_cache["time"] > 3600:
        minutes = analysis.load_minutes(DB_PATH, since=int(time.time() - 14 * 86400))
        calibration_cache["value"] = analysis.calibrate(minutes)
        calibration_cache["time"] = time.time()
    return calibration_cache["value"]

# how every measurement compares with guidelines and this room's history, right now
@app.get("/api/status")
def status():
    calibration = get_calibration()
    recent = analysis.load_minutes(DB_PATH, since=int(time.time()) - 3600)   # the last hour
    fresh = len(recent) > 0 and time.time() - recent.index[-1].timestamp() < 600   # data in the last 10 min

    tau = calibration["tau_min"]
    return jsonify({
        "status": analysis.air_status(recent, calibration) if fresh else None,
        "tau_min": round(tau, 1) if tau is not None else None,
        "air_changes_per_hour": round(60 / tau, 2) if tau is not None else None,
        "decays": json.loads(calibration["decays"].to_json(orient="records")),
    })

# signal check for one value on one day: is 1 reading a second fast enough?
@app.get("/api/signal")
def signal_check():
    metric = request.args.get("metric", "co2")
    if metric not in analysis.METRICS:
        return jsonify({"error": "unknown metric"}), 400   # only known column names reach the SQL
    db = get_db()

    # the chosen day (UTC), or the latest day with nearly a full day of readings
    day = request.args.get("day")
    if day:
        start = int(pd.Timestamp(day).timestamp())
    else:
        row = db.execute(
            "SELECT timestamp / 86400 AS d FROM readings GROUP BY d "
            "HAVING COUNT(*) > 72000 ORDER BY d DESC LIMIT 1"
        ).fetchone()
        if row is None:
            db.close()
            return jsonify({"error": "no full day of readings yet"}), 400
        start = row["d"] * 86400
    end = start + 86400

    rows = db.execute(
        f"SELECT timestamp, {metric} AS value FROM readings "
        f"WHERE timestamp >= ? AND timestamp < ? ORDER BY timestamp",
        (start, end)
    ).fetchall()
    db.close()
    if len(rows) < 3600:
        return jsonify({"error": "not enough readings on that day (need at least an hour)"}), 400

    raw = pd.Series([r["value"] for r in rows],
                    index=pd.to_datetime([r["timestamp"] for r in rows], unit="s"), dtype=float)
    week = analysis.load_minutes(DB_PATH, since=end - 7 * 86400)[metric]
    week = week[:pd.to_datetime(end, unit="s")]   # the week up to the end of that day

    result = analysis.signal_check(raw, week)
    result["day"] = pd.to_datetime(start, unit="s").strftime("%Y-%m-%d")
    return jsonify(result)

# indoor vs outdoor for one value, hour by hour, over the last N days
@app.get("/api/indoor_outdoor")
def indoor_outdoor():
    metric = request.args.get("metric", "pm25")
    if metric not in ["pm25", "pm10", "temp", "rh"]:
        return jsonify({"error": "no outdoor data for that value"}), 400   # also keeps the SQL safe
    days = min(float(request.args.get("days", 30)), 60)
    since = int(time.time() - days * 86400)

    indoor = analysis.load_minutes(DB_PATH, since=since)[metric].resample("1h").mean()   # hourly averages
    db = get_db()
    rows = db.execute(
        f"SELECT timestamp, {metric} AS value FROM outdoor WHERE timestamp >= ? ORDER BY timestamp",
        (since,)
    ).fetchall()
    db.close()
    outdoor = pd.Series([r["value"] for r in rows],
                        index=pd.to_datetime([r["timestamp"] for r in rows], unit="s"), dtype=float)

    result = analysis.indoor_outdoor(indoor, outdoor)
    if result["hours"] < 48:
        return jsonify({"error": "need at least 2 days of hours with both indoor and outdoor data"}), 400
    return jsonify(result)

# patterns over the day for one value, plus correlations between all values
@app.get("/api/patterns")
def patterns():
    metric = request.args.get("metric", "co2")
    if metric not in ["pm25", "pm10", "co2", "temp", "rh", "voc", "nox"]:
        return jsonify({"error": "unknown metric"}), 400
    days = min(float(request.args.get("days", 30)), 60)
    hourly = analysis.load_minutes(DB_PATH, since=int(time.time() - days * 86400)).resample("1h").mean()
    hourly = hourly.dropna(how="all")   # drop hours with no readings at all
    if len(hourly) < 48:
        return jsonify({"error": "need at least 2 days of readings"}), 400
    return jsonify(analysis.patterns(hourly, metric))