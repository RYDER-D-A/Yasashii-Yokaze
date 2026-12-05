# Yokaze backup: makes a dated copy of the database and keeps the last 7.
# Run every night at 03:00 on the server by cron; backup.ps1 downloads the copies to the laptop.

import datetime  # today's date, for the backup's file name
import glob      # finds files matching a pattern
import os        # folders and file paths
import sqlite3   # built-in database library

FOLDER = os.path.dirname(os.path.abspath(__file__))   # the folder this script is in
DB_PATH = os.path.join(FOLDER, "readings.db")          # the live database
BACKUP_DIR = os.path.join(FOLDER, "backups")           # where the copies go
KEEP = 7                                               # how many daily copies to keep

os.makedirs(BACKUP_DIR, exist_ok=True)   # create the backups folder if it doesn't exist

# e.g. backups/readings-2026-11-08.db
dest_path = os.path.join(BACKUP_DIR, "readings-" + datetime.date.today().isoformat() + ".db")

# copy the database safely, even while subscriber.py is writing to it
source = sqlite3.connect(DB_PATH, timeout=30)
dest = sqlite3.connect(dest_path)
source.backup(dest)
dest.close()
source.close()

# delete the oldest copies, keeping only the newest KEEP
backups = sorted(glob.glob(os.path.join(BACKUP_DIR, "readings-*.db")))
for old in backups[:-KEEP]:
    os.remove(old)

print("Backed up to", dest_path)