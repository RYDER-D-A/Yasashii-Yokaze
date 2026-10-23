import json     # turns JSON text back into Python data
import os       # reads settings such as the password from the server's environment
import sqlite3  # built-in database library
import paho.mqtt.client as mqtt  # lets Python send and receive MQTT messages

BROKER = "127.0.0.1"                     # Mosquitto, on this same server
PORT = 1883                              # standard MQTT port (only reachable from inside the server)
TOPIC = "yokaze-aidan/device1/readings"  # must match the app
USERNAME = "subscriber"
PASSWORD = os.environ["SUB_PASSWORD"]    # set in a private file on the server, never in the code

# keep the database next to this script, wherever it's run from
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readings.db")
db = sqlite3.connect(DB_PATH)

# create the table, only if it isn't already there
db.execute("""
    CREATE TABLE IF NOT EXISTS readings (
        timestamp INTEGER,
        pm1 REAL, pm25 REAL, pm10 REAL,
        co2 REAL, temp REAL, rh REAL, pressure REAL,
        voc REAL, nox REAL
    )
""")
db.commit()  # save the change to the file

# runs automatically when the connection to the broker is made
def on_connect(client, userdata, flags, reason_code, properties):
    print("Connected to broker:", reason_code)
    client.subscribe(TOPIC)  # ask the broker to send us messages on this topic

# runs automatically every time a message arrives
def on_message(client, userdata, msg):
    try:
        reading = json.loads(msg.payload)  # turn the JSON text back into a dictionary

        # add the reading as a new row; .get() gives None (stored as empty) if a value is missing
        db.execute(
            "INSERT INTO readings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (reading.get("timestamp"), reading.get("pm1"), reading.get("pm25"), reading.get("pm10"),
             reading.get("co2"), reading.get("temp"), reading.get("rh"), reading.get("pressure"),
             reading.get("voc"), reading.get("nox"))
        )
        db.commit()  # save it to the file straight away
        print("Saved:", reading)
    except Exception as error:
        # a bad message is skipped instead of crashing the whole script
        print("Skipped bad message:", error)

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.username_pw_set(USERNAME, PASSWORD)  # log in to the broker
client.on_connect = on_connect   # tell the client which function to run on connect
client.on_message = on_message   # tell the client which function to run on each message
client.connect(BROKER, PORT)
client.loop_forever()            # keep listening forever