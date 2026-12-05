# Exports a downloaded database (from backup.ps1) to compressed CSV files in Data/, for sharing
# with the code. Run from the project folder: python Export/Export_data.py Backups/readings-YYYY-MM-DD.db

import os         # folders and file paths
import sqlite3    # built-in database library
import sys        # reads the database path from the command line
import pandas as pd   # tables of data

DB_PATH = sys.argv[1]   # the downloaded database, given when running the script
OUT_DIR = "Data"
os.makedirs(OUT_DIR, exist_ok=True)

db = sqlite3.connect(DB_PATH)

# raw readings, skipping test readings from before the clock was set
readings = pd.read_sql("SELECT * FROM readings WHERE timestamp > 1700000000 ORDER BY timestamp", db)
readings.insert(1, "time_utc", pd.to_datetime(readings["timestamp"], unit="s"))   # readable time next to the timestamp
readings.to_csv(os.path.join(OUT_DIR, "readings.csv.gz"), index=False, compression="gzip")

# a 1-minute average version, smaller and easier to explore
per_minute = readings.set_index("time_utc").drop(columns="timestamp").resample("1min").mean()
per_minute.to_csv(os.path.join(OUT_DIR, "readings_1min.csv.gz"), compression="gzip")

# outdoor data and context labels
for table in ["outdoor", "context"]:
    data = pd.read_sql(f"SELECT * FROM {table} ORDER BY timestamp", db)
    data.insert(1, "time_utc", pd.to_datetime(data["timestamp"], unit="s"))
    data.to_csv(os.path.join(OUT_DIR, table + ".csv.gz"), index=False, compression="gzip")

for name in sorted(os.listdir(OUT_DIR)):
    size_mb = os.path.getsize(os.path.join(OUT_DIR, name)) / 1_000_000
    print(f"{name}: {size_mb:.1f} MB")