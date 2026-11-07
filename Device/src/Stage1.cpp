#include <Arduino.h>
#include <ArduinoJson.h>
#include <Wire.h>               // I2C communication with the sensors
#include <Adafruit_BME280.h>    // BME280 library
#include <SensirionI2cSen66.h>  // SEN66 library
#include <BLEDevice.h>   // Bluetooth Low Energy
#include <BLEServer.h>   // lets the ESP32 act as a device the phone connects to
#include <BLE2902.h>     // lets the phone switch notifications on
#include <LittleFS.h>    // file storage in the ESP32's flash memory
#include <time.h>        // keeps track of the time once the phone sets it
#include <sys/time.h>    // lets us set the ESP32's clock

//_________________Bluetooth____________________
// unique IDs for this device's data, so the app knows what it's reading
#define SERVICE_UUID  "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e01"
#define READING_UUID  "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e02"
#define TIME_UUID     "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e03"

BLECharacteristic* readingChar;   // the "slot" each new reading is placed in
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

// runs automatically when the phone writes the current time to the device
class TimeCallbacks : public BLECharacteristicCallbacks {
    void onWrite(BLECharacteristic* characteristic) {
        String value = characteristic->getValue().c_str();  // the text the phone sent
        unsigned long seconds = strtoul(value.c_str(), nullptr, 10);  // turn the text into a number

        struct timeval now = { (time_t)seconds, 0 };  // seconds, plus 0 microseconds
        settimeofday(&now, nullptr);                  // set the ESP32's clock
        Serial.print("Time set to ");
        Serial.println(seconds);
    }
};

//_________________Sensors______________________
Adafruit_BME280 bme;          // the BME280 (pressure)
SensirionI2cSen66 sen66;      // the SEN66 (PM, CO2, temp, humidity, VOC, NOx)
bool bmeFound = false;        // true if the BME280 started properly
bool senFound = false;        // true if the SEN66 started properly
char errorMessage[64];        // room for SEN66 error text

//_________________Offline storage______________
const char* BUFFER_FILE = "/buffer.bin";  // readings saved here while the phone isn't connected
size_t sendOffset = 0;                    // how far through the saved file we've sent (in bytes)
unsigned long lastBacklogSend = 0;        // time (ms) the last saved reading was sent
const unsigned long BacklogGap = 20;      // send one saved reading every 20 ms (about 50 a second)
const time_t TIME_VALID = 1700000000;     // any time before Nov 2023 means the clock hasn't been set yet

//_________________Timing_______________________
unsigned long ClockLast = 0;            // time (ms) of the last reading
const unsigned long ClockStamp = 1000;  // take one reading every 1000 ms (1 per second)

//_________________Healhty Thresholds___________
float pm25Lower = 15.0;   // PM2.5 limit (µg/m³)
float pm10Lower = 45.0;   // PM10 limit (µg/m³)
float co2Lower = 1500.0;  // CO2 limit (ppm)

//_________________Reading Data_________________
struct Reading {
    //this allows the ReadData() function to return 1 value.
    unsigned long timestamp;  // when the reading was taken, so stored data stays in order
    float pm1, pm25, pm10, co2, temp, rh, pressure, voc, nox;
};
unsigned long RowNumber = 0;   // counts how many readings have been taken
bool buttonPressed = false;    // set to true when the user presses the button

// lists every device that answers on the I2C bus (for checking wiring)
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
                        Adafruit_BME280::SAMPLING_X2,    // temperature
                        Adafruit_BME280::SAMPLING_X16,   // pressure
                        Adafruit_BME280::SAMPLING_X1,    // humidity
                        Adafruit_BME280::FILTER_X4,      // smooths out short pressure disturbances
                        Adafruit_BME280::STANDBY_MS_500);// new measurement roughly twice a second
        Serial.println("BME280 started");
    } else {
        Serial.println("BME280 NOT found");
    }

    // SEN66: reset, then start measuring
    sen66.begin(Wire, SEN66_I2C_ADDR_6B);
    int16_t error = sen66.deviceReset();
    if (error == 0) {
        delay(1200);                                  // SEN66 needs time after a reset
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

Reading ReadData() {
    // reads the SEN66 and BME280 and fills in r
    Reading r = {};
    r.timestamp = time(nullptr);  // current time in seconds (correct once the phone sets it)

    // start every value as NAN ("not a number") so a failed sensor shows as missing, not as 0
    r.pm1 = r.pm25 = r.pm10 = r.co2 = r.temp = r.rh = r.pressure = r.voc = r.nox = NAN;

    if (senFound) {
        float pm1, pm25, pm4, pm10, rh, temp, voc, nox;
        uint16_t co2;
        int16_t error = sen66.readMeasuredValues(pm1, pm25, pm4, pm10, rh, temp, voc, nox, co2);
        if (error == 0) {
            r.pm1 = pm1;  r.pm25 = pm25;  r.pm10 = pm10;   // pm4 is measured but not used
            r.co2 = co2;
            r.temp = temp;  r.rh = rh;                     // SEN66's compensated temp and humidity
            r.voc = voc;  r.nox = nox;
        }
    }

    if (bmeFound) {
        r.pressure = bme.readPressure() / 100.0;  // Pa -> hPa
    }
    return r;
}

// takes one Reading and returns it as a JSON text message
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
    serializeJson(doc, out);        // converts the object into text, stored in out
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

void MedianData() {
    //takes the mini matrix and creates a median base matrix, helps prevent noisy data
}
void Scale() {
    //uses thresholds to decide device reaction
}
void event() {
    //when button clicked, registers an event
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

void Subscribe() {}        // will listen for messages sent to the device
void checkLocalFlags() {}  // will compare the reading against the thresholds
void setOutput() {}        // will update the NeoPixel ring and vibration motor

void setup() {
    // runs once at power-on: start sensors, Bluetooth, etc.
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

    startSensors();

    BLEDevice::init("Yokaze");   // the name the phone sees when it scans
    BLEDevice::setMTU(517);      // allow messages big enough for a full JSON reading

    BLEServer* server = BLEDevice::createServer();
    server->setCallbacks(new ConnectionCallbacks());   // use the connect/disconnect functions above

    BLEService* service = server->createService(SERVICE_UUID);
    readingChar = service->createCharacteristic(
        READING_UUID,
        BLECharacteristic::PROPERTY_READ | BLECharacteristic::PROPERTY_NOTIFY  // phone can read it and be notified
    );
    readingChar->addDescriptor(new BLE2902());   // needed for notifications to work
    BLECharacteristic* timeChar = service->createCharacteristic(
        TIME_UUID,
        BLECharacteristic::PROPERTY_WRITE   // the phone can write to this one
    );
    timeChar->setCallbacks(new TimeCallbacks());   // run onWrite above when it's written to
    service->start();

    BLEAdvertising* advertising = BLEDevice::getAdvertising();
    advertising->addServiceUUID(SERVICE_UUID);   // tell scanning phones what this device offers
    BLEDevice::startAdvertising();               // become visible to phones
    Serial.println("Bluetooth ready, waiting for a phone...");
}

void loop() {
    // runs over and over, forever
    if (buttonPressed) event();

    sendBacklog();   // send any saved readings, one at a time, while connected

    // only runs once per second, without pausing the rest of the loop
    if (millis() - ClockLast >= ClockStamp) {
        ClockLast += ClockStamp;      // move the clock on exactly 1 s, so timing doesn't drift
        Reading r = ReadData();       // take a reading and keep it in r
        String row = buildRow(r);     // turn the reading into JSON text
        Serial.println(row);          // print it so we can check it looks right
        Push(r, row);                 // send it to the phone, or save it if not connected
        checkLocalFlags(); setOutput();
    }
}