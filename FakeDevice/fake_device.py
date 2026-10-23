import json    # turns Python data into JSON text
import random  # makes random numbers
import time    # gives the current time and lets us wait
import paho.mqtt.client as mqtt  # lets Python send and receive MQTT messages

BROKER = "broker.hivemq.com"        # a free public broker for testing
TOPIC = "yokaze-aidan/device1/readings"  # the label readings are published under

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)  # create an MQTT connection
client.connect(BROKER, 1883)  # connect to the broker (1883 is the standard MQTT port)
client.loop_start()           # handle network traffic in the background

while True:  # repeat forever, like loop() on the ESP32
    reading = {
        "timestamp": int(time.time()),               # current time in seconds
        "pm1":      round(random.uniform(2, 6), 1),
        "pm25":     round(random.uniform(4, 10), 1),
        "pm10":     round(random.uniform(6, 15), 1),
        "co2":      round(random.uniform(450, 800)),
        "temp":     round(random.uniform(19, 23), 1),
        "rh":       round(random.uniform(35, 55), 1),
        "pressure": round(random.uniform(1005, 1020), 1),
        "voc":      round(random.uniform(80, 120)),
        "nox":      round(random.uniform(1, 3)),
    }
    message = json.dumps(reading)    # convert to JSON text
    client.publish(TOPIC, message)   # send it to the broker under our topic
    print("Sent:", message)          # show what was sent
    time.sleep(1)                    # wait 1 second