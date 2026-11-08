import hmac      # compares passwords safely
import os        # reads the password from the server's environment
import sqlite3   # built-in database library
import time      # current time, to work out "the last N hours"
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