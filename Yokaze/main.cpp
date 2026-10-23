

unsigned long ClockLast = 0;
const unsigned long ClockStamp = 1000;
struct ReadData() {
    //reads data from sensor and stores into mini matrix
}
int MedianData() {
    //takes the mini matrix and creates a median base matrix, helps prevent noisy data
}
void Scale() {
    //uses thresholds to decide device reaction
}
void event() {
    //when button clicked, registers an event
}
void Push(){}
void Subscribe(){}
void setup() {}

void loop() {
    reconnect();          // non-blocking
    mqtt.loop();          // processes incoming messages
    if (buttonPressed) event();
    if (millis() - ClockLast >= ClockStamp) {
        ClockLast = millis();
        ReadData(); buildRow(); checkLocalFlags(); Push(); setOutput();
    }
}

