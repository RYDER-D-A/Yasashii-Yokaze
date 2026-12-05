# Yokaze outdoor data: fetches outdoor air quality and weather for London from Open-Meteo.
#
# Run every hour on the server by cron. It saves each hour to the "outdoor" table, next to the
# device's readings, so the app can compare indoor with outdoor. Open-Meteo's air quality is
# modelled (CAMS) for a fixed point, not measured by a station.

import json            # turns the API's JSON text into Python data
import os              # finds the folder this script is in
import sqlite3         # built-in database library
import time            # current time, to skip forecast hours
import urllib.request  # built-in library for fetching web pages and APIs

# a fixed point in London (South Kensington), used as the outdoor reference
LATITUDE = 51.4988
LONGITUDE = -0.1749

# same database as subscriber.py, in the same folder
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readings.db")

# Open-Meteo addresses: hourly values for the last 2 days, with times as Unix timestamps
AIR_URL = ("https://air-quality-api.open-meteo.com/v1/air-quality"
           f"?latitude={LATITUDE}&longitude={LONGITUDE}"
           "&hourly=pm2_5,pm10,nitrogen_dioxide,ozone"
           "&past_days=2&forecast_days=1&timeformat=unixtime")
WEATHER_URL = ("https://api.open-meteo.com/v1/forecast"
               f"?latitude={LATITUDE}&longitude={LONGITUDE}"
               "&hourly=temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m"
               "&past_days=2&forecast_days=1&timeformat=unixtime")

# asks an API for data and returns it as a Python dictionary
def fetch(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read())

air = fetch(AIR_URL)["hourly"]
weather = fetch(WEATHER_URL)["hourly"]

# match each weather value to its hour, so the two APIs line up by time
weather_index = {t: i for i, t in enumerate(weather["time"])}

# timeout=30: wait if subscriber.py is writing at the same moment, instead of failing
db = sqlite3.connect(DB_PATH, timeout=30)
db.execute("""
    CREATE TABLE IF NOT EXISTS outdoor (
        timestamp INTEGER PRIMARY KEY,
        pm25 REAL, pm10 REAL, no2 REAL, o3 REAL,
        temp REAL, rh REAL, pressure REAL, wind REAL
    )
""")

now = time.time()
saved = 0
for i, t in enumerate(air["time"]):
    if t > now:
        continue   # skip future hours: those are forecasts, not what actually happened
    j = weather_index.get(t)
    if j is None:
        continue   # no weather value for this hour
    # INSERT OR REPLACE: if this hour is already saved, update it with the latest values
    db.execute(
        "INSERT OR REPLACE INTO outdoor VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (t, air["pm2_5"][i], air["pm10"][i], air["nitrogen_dioxide"][i], air["ozone"][i],
         weather["temperature_2m"][j], weather["relative_humidity_2m"][j],
         weather["surface_pressure"][j], weather["wind_speed_10m"][j])
    )
    saved += 1

db.commit()
print("Saved", saved, "hours of outdoor data")