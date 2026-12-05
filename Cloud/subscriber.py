# Yokaze subscriber: saves everything the app sends to the database.
#
# Runs on the server as a service. It listens to the broker (Mosquitto) for readings forwarded by
# the app, and for context labels (including "air feels bad" presses and resets), and saves each one
# to readings.db, which api.py and analysis.py read from.

import json     # turns JSON text back into Python data
import os       # reads settings such as the password from the server's environment
import sqlite3  # built-in database library
import paho.mqtt.client as mqtt  # lets Python send and receive MQTT messages

BROKER = "127.0.0.1"                     # Mosquitto, on this same server
PORT = 1883                              # standard MQTT port (only reachable from inside the server)
READINGS_TOPIC = "yokaze-aidan/device1/readings"  # must match the app
CONTEXT_TOPIC  = "yokaze-aidan/device1/context"   # must match the app
USERNAME = "subscriber"
PASSWORD = os.environ["SUB_PASSWORD"]    # set in a private file on the server, never in the code

# keep the database next to this script, wherever it's run from
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readings.db")
db = sqlite3.connect(DB_PATH, timeout=30)

# create the tables, only if they aren't already there
db.execute("""
    CREATE TABLE IF NOT EXISTS readings (
        timestamp INTEGER,
        pm1 REAL, pm25 REAL, pm10 REAL,
        co2 REAL, temp REAL, rh REAL, pressure REAL,
        voc REAL, nox REAL
    )
""")
db.execute("""
    CREATE TABLE IF NOT EXISTS context (
        timestamp INTEGER,
        context TEXT,
        note TEXT
    )
""")
db.commit()  # save the changes to the file

# runs automatically when the connection to the broker is made
def on_connect(client, userdata, flags, reason_code, properties):
    print("Connected to broker:", reason_code)
    client.subscribe([(READINGS_TOPIC, 0), (CONTEXT_TOPIC, 1)])  # readings, and context labels (confirmed delivery)

# saves one sensor reading
def save_reading(reading):
    # .get() gives None (stored as empty) if a value is missing
    db.execute(
        "INSERT INTO readings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (reading.get("timestamp"), reading.get("pm1"), reading.get("pm25"), reading.get("pm10"),
         reading.get("co2"), reading.get("temp"), reading.get("rh"), reading.get("pressure"),
         reading.get("voc"), reading.get("nox"))
    )
    db.commit()
    print("Saved:", reading)

# saves one context label (a situation, an "air feels bad" press or a reset)
def save_context(label):
    db.execute(
        "INSERT INTO context VALUES (?, ?, ?)",
        (label.get("timestamp"), label.get("context"), label.get("note"))
    )
    db.commit()
    print("Context:", label)

# runs automatically every time a message arrives
def on_message(client, userdata, msg):
    try:
        data = json.loads(msg.payload)   # turn the JSON text back into a dictionary
        if msg.topic == CONTEXT_TOPIC:
            save_context(data)
        else:
            save_reading(data)
    except Exception as error:
        # a bad message is skipped instead of crashing the whole script
        print("Skipped bad message:", error)

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set(USERNAME, PASSWORD)  # log in to the broker
client.on_connect = on_connect   # tell the client which function to run on connect
client.on_message = on_message   # tell the client which function to run on each message
client.connect(BROKER, PORT)
client.loop_forever()            # keep listening forever