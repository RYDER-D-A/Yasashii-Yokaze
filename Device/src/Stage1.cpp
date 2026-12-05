// Yokaze device firmware (ESP32, Freenove WROOM-32E)
//
// Reads the SEN66 (particles, CO2, temperature, humidity, VOC and NOx indexes) and the BME280
// (pressure) once a second, and sends each reading as JSON over Bluetooth Low Energy to the web app,
// which forwards it to the cloud. While no phone is connected, readings are saved to flash and sent
// later. The NeoPixel ring shows the air quality, decided on the device itself so it works offline,
// and the button lets the user say "the air feels bad", which the cloud uses to personalise the
// warning levels it sends back.

#include <Arduino.h>
#include <ArduinoJson.h>        // building and reading JSON messages
#include <Wire.h>               // I2C communication with the sensors
#include <Adafruit_BME280.h>    // BME280 library
#include <SensirionI2cSen66.h>  // SEN66 library
#include <BLEDevice.h>          // Bluetooth Low Energy
#include <BLEServer.h>          // lets the ESP32 act as a device the phone connects to
#include <BLE2902.h>            // lets the phone switch notifications on
#include <LittleFS.h>           // file storage in the ESP32's flash memory
#include <Adafruit_NeoPixel.h>  // the status light
#include <time.h>               // keeps track of the time once the phone sets it
#include <sys/time.h>           // lets the code set the ESP32's clock

//_________________Bluetooth____________________
// unique IDs for this device's service and its two characteristics ("slots"); they must match main.js
#define SERVICE_UUID  "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e01"
#define READING_UUID  "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e02"   // device -> app: readings and button presses
#define TIME_UUID     "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e03"   // app -> device: the time and personal levels

BLECharacteristic* readingChar;   // the slot each reading (and each button press) is placed in
BLE2902* readingSwitch;           // shows whether the app has switched notifications on
bool bleConnected = false;        // true while a phone is connected

// runs automatically when a phone connects or disconnects
class ConnectionCallbacks : public BLEServerCallbacks {
    void onConnect(BLEServer* server) {
        bleConnected = true;
        Serial.println("Phone connected");
    }
    void onDisconnect(BLEServer* server) {
        bleConnected = false;
        Serial.println("Phone disconnected");
        server->startAdvertising();   // become visible again so the phone can reconnect
    }
};

void applyLimits(String json);   // defined further down, with the status light

// runs automatically when the app writes to the device: either the current time (a number),
// or the user's personal warning levels (JSON, starting with "{")
class TimeCallbacks : public BLECharacteristicCallbacks {
    void onWrite(BLECharacteristic* characteristic) {
        String value = characteristic->getValue().c_str();   // the text the app sent
        if (value.startsWith("{")) {
            applyLimits(value);
            return;
        }
        unsigned long seconds = strtoul(value.c_str(), nullptr, 10);   // text -> number

        struct timeval now = { (time_t)seconds, 0 };   // seconds, plus 0 microseconds
        settimeofday(&now, nullptr);                   // set the ESP32's clock
        Serial.print("Time set to ");
        Serial.println(seconds);
    }
};

//_________________Sensors______________________
Adafruit_BME280 bme;          // the BME280 (pressure)
SensirionI2cSen66 sen66;      // the SEN66 (PM, CO2, temperature, humidity, VOC, NOx)
bool bmeFound = false;        // true if the BME280 started properly
bool senFound = false;        // true if the SEN66 started properly
char errorMessage[64];        // room for SEN66 error text

//_________________Offline storage______________
const char* BUFFER_FILE = "/buffer.bin";  // readings saved here while the phone isn't connected
size_t sendOffset = 0;                    // how far through the saved file has been sent (in bytes)
unsigned long lastBacklogSend = 0;        // time (ms) the last saved reading was sent
const unsigned long BacklogGap = 20;      // send one saved reading every 20 ms (about 50 a second)
const time_t TIME_VALID = 1700000000;     // any time before Nov 2023 means the clock hasn't been set yet

//_________________Timing_______________________
unsigned long ClockLast = 0;            // time (ms) of the last reading
const unsigned long ClockStamp = 1000;  // take one reading every 1000 ms (1 per second)

//_________________Healthy thresholds___________
// the same guidelines the cloud uses, so the light and the app agree
const float CO2_LIMIT  = 1000.0;  // ppm, common ventilation guideline
const float PM25_LIMIT = 15.0;    // µg/m³, WHO 24-hour guideline
const float PM10_LIMIT = 45.0;    // µg/m³, WHO 24-hour guideline
const float WARN_SHARE = 0.8;     // default: amber once a value reaches 80% of its limit

// personal warning levels (amber), learned in the cloud from the user's button presses;
// they start at the defaults and can only go lower, never above the defaults
float co2Warn  = CO2_LIMIT * WARN_SHARE;
float pm25Warn = PM25_LIMIT * WARN_SHARE;
float pm10Warn = PM10_LIMIT * WARN_SHARE;
const char* LIMITS_FILE = "/limits.bin";   // personal levels saved here, so they survive a restart

//_________________Status light_________________
const int LED_PIN = 4;            // GPIO the NeoPixel ring's DI (data in) is wired to
const int LED_COUNT = 12;         // number of LEDs on the ring
Adafruit_NeoPixel pixels(LED_COUNT, LED_PIN, NEO_GRB + NEO_KHZ800);

// a moving average: smooths the readings so one noisy value can't change the light
struct Average {
    float value = NAN;            // the current average (NAN until the first valid reading)
    unsigned long count = 0;      // how many readings it is based on
};
// the same averaging periods as the cloud's air status (api.py), so the light and the app agree
Average co2Avg;                   // CO2 over about 5 minutes
Average pm25Avg;                  // particles over about 1 hour (the guidelines are long-term)
Average pm10Avg;

enum AirState { UNKNOWN, GOOD, WARNING, POOR };
AirState airState = UNKNOWN;      // what the light should show
uint32_t shownColour = 1;         // colour shown now (1 is never used, so the first update always happens)
unsigned long flashUntil = 0;     // time (ms) a button-press flash ends

//_________________Button_______________________
const int BUTTON_PIN = 18;        // one leg to GPIO 18, the diagonally opposite leg to GND
bool lastButton = HIGH;           // HIGH = not pressed (the internal pull-up holds it high)
unsigned long lastButtonChange = 0;
const unsigned long DEBOUNCE = 50;   // ignore bounces shorter than 50 ms

// presses waiting to be sent to the app; each is stored as the millis() time of the press,
// and turned into a real time once the phone has set the clock, so presses made before then aren't lost
const int MAX_PRESSES = 20;
unsigned long pressQueue[MAX_PRESSES];
int pressCount = 0;

//_________________Reading Data_________________
// one reading of every value; a struct lets ReadData() return them all together
struct Reading {
    unsigned long timestamp;  // when the reading was taken, so stored data stays in order
    float pm1, pm25, pm10, co2, temp, rh, pressure, voc, nox;
};

// lists every device that answers on the I2C bus (for checking the wiring)
void scanI2C() {
    Serial.println("Scanning I2C bus...");
    for (byte address = 1; address < 127; address++) {
        Wire.beginTransmission(address);
        if (Wire.endTransmission() == 0) {     // 0 means a device answered
            Serial.print("  Found device at 0x");
            Serial.println(address, HEX);
        }
    }
}

// starts both sensors and reports whether each one was found
void startSensors() {
    Wire.begin(21, 22);   // SDA = GPIO 21, SCL = GPIO 22
    scanI2C();

    // BME280: try both possible addresses
    if (bme.begin(0x76, &Wire) || bme.begin(0x77, &Wire)) {
        bmeFound = true;
        // normal mode, oversampling and IIR filter set explicitly (see datasheet "Recommended modes")
        bme.setSampling(Adafruit_BME280::MODE_NORMAL,
                        Adafruit_BME280::SAMPLING_X2,     // temperature
                        Adafruit_BME280::SAMPLING_X16,    // pressure
                        Adafruit_BME280::SAMPLING_X1,     // humidity
                        Adafruit_BME280::FILTER_X4,       // smooths out short pressure disturbances
                        Adafruit_BME280::STANDBY_MS_500); // new measurement roughly twice a second
        Serial.println("BME280 started");
    } else {
        Serial.println("BME280 NOT found");
    }

    // SEN66: reset, then start measuring
    sen66.begin(Wire, SEN66_I2C_ADDR_6B);
    int16_t error = sen66.deviceReset();
    if (error == 0) {
        delay(1200);                                  // the SEN66 needs time after a reset
        error = sen66.startContinuousMeasurement();
    }
    if (error == 0) {
        senFound = true;
        Serial.println("SEN66 started (values take a few seconds to settle)");
    } else {
        errorToString(error, errorMessage, sizeof(errorMessage));
        Serial.print("SEN66 NOT working: ");
        Serial.println(errorMessage);
    }
}

// keeps a value only if it is within the sensor's real range; otherwise it is treated as missing.
// For the first few seconds after starting, the SEN66 sends "not available" codes instead of
// readings (e.g. 6553.5 µg/m³ or 65535 ppm), which must not be mistaken for real air.
float checked(float value, float lowest, float highest) {
    return (value < lowest || value > highest) ? NAN : value;
}

// reads the SEN66 and BME280; a failed or out-of-range value is saved as missing (NAN), not as 0
Reading ReadData() {
    Reading r = {};
    r.timestamp = time(nullptr);  // current time in seconds (correct once the phone sets it)
    r.pm1 = r.pm25 = r.pm10 = r.co2 = r.temp = r.rh = r.pressure = r.voc = r.nox = NAN;

    if (senFound) {
        float pm1, pm25, pm4, pm10, rh, temp, voc, nox;
        uint16_t co2;
        int16_t error = sen66.readMeasuredValues(pm1, pm25, pm4, pm10, rh, temp, voc, nox, co2);
        if (error == 0) {
            // ranges from the SEN66 datasheet; pm4 is measured but not used
            r.pm1  = checked(pm1, 0, 1000);   r.pm25 = checked(pm25, 0, 1000);   r.pm10 = checked(pm10, 0, 1000);
            r.co2  = checked(co2, 0, 40000);
            r.temp = checked(temp, -10, 60);  r.rh   = checked(rh, 0, 100);
            r.voc  = checked(voc, 1, 500);    r.nox  = checked(nox, 1, 500);
        }
    }

    if (bmeFound) {
        r.pressure = checked(bme.readPressure() / 100.0, 300, 1100);   // Pa -> hPa
    }
    return r;
}

// turns one Reading into a JSON text message (missing values become null)
String buildRow(Reading r) {
    JsonDocument doc;               // an empty JSON object to fill in

    doc["timestamp"] = r.timestamp; // each line adds one labelled value
    doc["pm1"]       = r.pm1;
    doc["pm25"]      = r.pm25;
    doc["pm10"]      = r.pm10;
    doc["co2"]       = r.co2;
    doc["temp"]      = r.temp;
    doc["rh"]        = r.rh;
    doc["pressure"]  = r.pressure;
    doc["voc"]       = r.voc;
    doc["nox"]       = r.nox;

    String out;
    serializeJson(doc, out);        // converts the object into text
    return out;
}

// saves one reading to flash while the phone isn't connected
void storeReading(Reading r) {
    // leave a little space spare; if storage is full, keep what's already saved
    if (LittleFS.totalBytes() - LittleFS.usedBytes() < 8192) return;

    File f = LittleFS.open(BUFFER_FILE, FILE_APPEND);   // add to the end of the file
    if (!f) return;
    f.write((uint8_t*)&r, sizeof(Reading));              // save the 40 raw bytes of the reading
    Serial.print("Stored offline: ");
    Serial.print(f.size() / sizeof(Reading));            // file size / 40 bytes = number of readings saved
    Serial.println(" readings saved");
    f.close();
}

// sends saved readings to the phone, one at a time, without pausing the loop
void sendBacklog() {
    if (!bleConnected) return;                            // nobody to send to
    if (millis() - lastBacklogSend < BacklogGap) return;  // not time for the next one yet
    lastBacklogSend = millis();
    if (!LittleFS.exists(BUFFER_FILE)) return;           // nothing saved

    File f = LittleFS.open(BUFFER_FILE, FILE_READ);
    if (!f) return;

    // when starting a new backlog, say how many readings are waiting
    if (sendOffset == 0) {
        Serial.print("Sending backlog of ");
        Serial.print(f.size() / sizeof(Reading));
        Serial.println(" readings");
    }

    // everything has been sent: delete the file and start again next time
    if (sendOffset + sizeof(Reading) > f.size()) {
        f.close();
        LittleFS.remove(BUFFER_FILE);
        sendOffset = 0;
        Serial.println("Backlog sent");
        return;
    }

    Reading r;
    f.seek(sendOffset);                       // jump to the next unsent reading
    f.read((uint8_t*)&r, sizeof(Reading));    // read its 40 bytes back into a Reading
    f.close();
    sendOffset += sizeof(Reading);

    String row = buildRow(r);
    readingChar->setValue((uint8_t*)row.c_str(), row.length());
    readingChar->notify();
}

// sends a reading to the phone over BLE, or saves it if the phone isn't connected
void Push(Reading r, String row) {
    if ((time_t)r.timestamp < TIME_VALID) return;   // clock not set yet: the timestamp would be wrong

    if (bleConnected) {
        readingChar->setValue((uint8_t*)row.c_str(), row.length());  // put the JSON in the slot
        readingChar->notify();                                       // tell the phone it's there
    } else {
        storeReading(r);
    }
}

//_________________Personal levels______________

// saves the personal levels to flash
void saveLimits() {
    File f = LittleFS.open(LIMITS_FILE, FILE_WRITE);
    if (!f) return;
    float values[3] = {co2Warn, pm25Warn, pm10Warn};
    f.write((uint8_t*)values, sizeof(values));
    f.close();
}

// loads saved personal levels, if there are any
void loadLimits() {
    if (!LittleFS.exists(LIMITS_FILE)) return;
    File f = LittleFS.open(LIMITS_FILE, FILE_READ);
    if (!f) return;
    float values[3];
    if (f.read((uint8_t*)values, sizeof(values)) == sizeof(values)) {
        co2Warn = values[0];  pm25Warn = values[1];  pm10Warn = values[2];
    }
    f.close();
}

// keeps a personal level between a sensible floor and the default, so it can only get stricter
float clampWarn(float value, float limit, float lowest) {
    float def = limit * WARN_SHARE;
    if (isnan(value) || value > def) return def;
    if (value < lowest) return lowest;
    return value;
}

// sets new personal levels sent by the app, e.g. {"co2":784,"pm25":11}
// a value left out goes back to its default, so {} resets everything
void applyLimits(String json) {
    JsonDocument doc;
    if (deserializeJson(doc, json)) return;   // not valid JSON
    co2Warn  = clampWarn(doc["co2"]  | NAN, CO2_LIMIT, 450);
    pm25Warn = clampWarn(doc["pm25"] | NAN, PM25_LIMIT, 3);
    pm10Warn = clampWarn(doc["pm10"] | NAN, PM10_LIMIT, 5);
    saveLimits();
    Serial.printf("Personal levels: CO2 %.0f, PM2.5 %.1f, PM10 %.1f\n", co2Warn, pm25Warn, pm10Warn);
}

//_________________Button_______________________

// checks the button; a new press is queued and the ring flashes white to show it registered
void checkButton() {
    bool now = digitalRead(BUTTON_PIN);
    if (now == lastButton || millis() - lastButtonChange < DEBOUNCE) return;
    lastButtonChange = millis();
    lastButton = now;
    if (now != LOW) return;                          // only react to the press, not the release

    flashUntil = millis() + 400;
    if (pressCount < MAX_PRESSES) pressQueue[pressCount++] = millis();
    Serial.println("Button pressed: air feels bad");
}

// sends queued presses to the app through the readings slot, as {"press": time}, one per loop,
// once the app is listening and has set the clock (the app tells them apart from readings)
void sendPresses() {
    if (!bleConnected || pressCount == 0) return;
    if (!readingSwitch->getNotifications()) return;  // the app isn't listening yet
    time_t now = time(nullptr);
    if (now < TIME_VALID) return;                    // clock not set yet: wait for the phone

    // the press's real time: now, minus how long ago it happened
    unsigned long secondsAgo = (millis() - pressQueue[0]) / 1000;
    String message = "{\"press\":" + String((unsigned long)(now - secondsAgo)) + "}";
    readingChar->setValue((uint8_t*)message.c_str(), message.length());
    readingChar->notify();

    for (int i = 1; i < pressCount; i++) pressQueue[i - 1] = pressQueue[i];   // move the rest up
    pressCount--;
    Serial.println("Press sent to the app");
}

//_________________Status light_________________

// adds a reading to a moving average that covers roughly the last `seconds` readings.
// Until there are that many, it is a plain average of all readings so far, so the light
// is right straight after switching on rather than taking an hour to settle.
void smooth(Average &average, float value, unsigned long seconds) {
    if (isnan(value)) return;                        // a missing reading changes nothing
    average.count++;
    if (average.count == 1) {
        average.value = value;
        return;
    }
    unsigned long n = min(average.count, seconds);
    average.value += (value - average.value) / n;
}

// decides on the device itself whether the air is good, getting worse or poor,
// so the light works with no phone or internet
void checkLocalFlags(Reading r) {
    smooth(co2Avg, r.co2, 300);
    smooth(pm25Avg, r.pm25, 3600);
    smooth(pm10Avg, r.pm10, 3600);

    AirState before = airState;
    float co2 = co2Avg.value, pm25 = pm25Avg.value, pm10 = pm10Avg.value;
    if (isnan(co2) && isnan(pm25)) {
        airState = UNKNOWN;                          // no sensor data yet
    } else if (co2 > CO2_LIMIT || pm25 > PM25_LIMIT || pm10 > PM10_LIMIT) {
        airState = POOR;
    } else if (co2 > co2Warn || pm25 > pm25Warn || pm10 > pm10Warn) {
        airState = WARNING;
    } else {
        airState = GOOD;
    }

    // say why whenever the colour changes, so it can be checked against the app
    if (airState != before) {
        const char* names[] = {"waiting", "good", "warning", "poor"};
        Serial.printf("Light: %s (CO2 %.0f ppm over 5 min, PM2.5 %.1f and PM10 %.1f µg/m³ over 1 h)\n",
                      names[airState], co2, pm25, pm10);
    }
}

// sets the ring's colour; only talks to the LEDs when the colour changes
void setOutput() {
    uint32_t colour;
    if (millis() < flashUntil)    colour = pixels.Color(255, 255, 255); // white: button press registered
    else if (airState == POOR)    colour = pixels.Color(255, 0, 0);     // red
    else if (airState == WARNING) colour = pixels.Color(255, 120, 0);   // amber
    else if (airState == GOOD)    colour = pixels.Color(0, 255, 0);     // green
    else                          colour = pixels.Color(0, 0, 255);     // blue: waiting for data
    if (colour == shownColour) return;
    pixels.fill(colour);
    pixels.show();
    shownColour = colour;
}

//_________________Setup and loop_______________

// runs once at power-on: storage, light, button, sensors and Bluetooth
void setup() {
    Serial.begin(115200);  // start printing to the computer (matches monitor_speed)
    delay(1000);           // give the Serial Monitor time to open

    // start file storage; "true" formats it the first time if it isn't set up yet
    if (LittleFS.begin(true)) {
        Serial.print("Storage ready: ");
        Serial.print(LittleFS.usedBytes());
        Serial.print(" of ");
        Serial.print(LittleFS.totalBytes());
        Serial.println(" bytes used");
    } else {
        Serial.println("Storage FAILED to start");
    }

    loadLimits();                 // personal levels from last time, if any
    pinMode(BUTTON_PIN, INPUT_PULLUP);
    pixels.begin();
    pixels.setBrightness(40);     // out of 255: visible without being dazzling, and saves power
    setOutput();                  // blue until the first readings arrive

    startSensors();

    BLEDevice::init("Yokaze");    // the name the phone sees when it scans
    BLEDevice::setMTU(517);       // allow messages big enough for a full JSON reading

    BLEServer* server = BLEDevice::createServer();
    server->setCallbacks(new ConnectionCallbacks());   // use the connect/disconnect functions above

    BLEService* service = server->createService(SERVICE_UUID);
    readingChar = service->createCharacteristic(
        READING_UUID,
        BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_NOTIFY  // phone can read it and be notified
    );
    readingSwitch = new BLE2902();               // needed for notifications to work
    readingChar->addDescriptor(readingSwitch);
    BLECharacteristic* timeChar = service->createCharacteristic(
        TIME_UUID,
        BLECharacteristic::PROPERTY_WRITE         // the phone can write to this one
    );
    timeChar->setCallbacks(new TimeCallbacks());   // run onWrite above when it's written to
    service->start();

    BLEAdvertising* advertising = BLEDevice::getAdvertising();
    advertising->addServiceUUID(SERVICE_UUID);    // tell scanning phones what this device offers
    BLEDevice::startAdvertising();                // become visible to phones
    Serial.println("Bluetooth ready, waiting for a phone...");
}

// runs over and over, forever
void loop() {
    checkButton();   // has the user said the air feels bad?
    sendPresses();   // send any button presses to the app
    sendBacklog();   // send any saved readings, one at a time, while connected
    setOutput();     // keep the ring up to date (including ending the white flash)

    // only runs once per second, without pausing the rest of the loop
    if (millis() - ClockLast >= ClockStamp) {
        ClockLast += ClockStamp;      // move the clock on exactly 1 s, so timing doesn't drift
        Reading r = ReadData();       // take a reading
        String row = buildRow(r);     // turn it into JSON text
        Serial.println(row);          // print it to check it looks right
        Push(r, row);                 // send it to the phone, or save it if not connected
        checkLocalFlags(r);           // decide the air state on the device
    }
}