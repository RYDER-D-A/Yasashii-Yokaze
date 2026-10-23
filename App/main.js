// must match the UUIDs in the ESP32 code
const SERVICE_UUID = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e01";
const READING_UUID = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e02";
const TIME_UUID    = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e03";

// your own broker, through Caddy's secure connection (must match subscriber.py's topic)
const BROKER_URL = "wss://yokaze.spaincentral.cloudapp.azure.com/mqtt";
const TOPIC      = "yokaze-aidan/device1/readings";

// BROKER_USER and BROKER_PASSWORD come from config.js (not uploaded to GitHub)

// the parts of the page we'll update
const statusText  = document.getElementById("status");
const cloudStatus = document.getElementById("cloudStatus");
const output      = document.getElementById("output");

//_________________Cloud (MQTT)_________________
// connect to the broker as soon as the page loads
const cloud = mqtt.connect(BROKER_URL, {
  username: BROKER_USER,
  password: BROKER_PASSWORD
});

cloud.on("connect", () => { cloudStatus.textContent = "Cloud: connected"; });
cloud.on("offline", () => { cloudStatus.textContent = "Cloud: offline"; });
cloud.on("error",   (error) => { cloudStatus.textContent = "Cloud error: " + error.message; });

//_________________Device (Bluetooth)___________
// run connect() when the button is clicked
document.getElementById("connectButton").addEventListener("click", connect);

async function connect() {
  try {
    statusText.textContent = "Searching...";

    // ask the browser to find a device offering our service (shows a picker)
    const device = await navigator.bluetooth.requestDevice({
      filters: [{ services: [SERVICE_UUID] }]
    });

    // update the page if the device disconnects
    device.addEventListener("gattserverdisconnected", () => {
      statusText.textContent = "Disconnected";
    });

    const server  = await device.gatt.connect();                   // connect to the device
    const service = await server.getPrimaryService(SERVICE_UUID);  // find our service

    // send the current time (in seconds) to the device
    const timeChar = await service.getCharacteristic(TIME_UUID);
    const now = Math.floor(Date.now() / 1000).toString();
    await timeChar.writeValue(new TextEncoder().encode(now));

    // switch on notifications, and run handleReading() for every new reading
    const readingChar = await service.getCharacteristic(READING_UUID);
    readingChar.addEventListener("characteristicvaluechanged", handleReading);
    await readingChar.startNotifications();

    statusText.textContent = "Connected";
  } catch (error) {
    statusText.textContent = "Error: " + error.message;
  }
}

// runs automatically every time the device sends a reading
function handleReading(event) {
  const text    = new TextDecoder().decode(event.target.value);  // bytes -> text
  const reading = JSON.parse(text);                              // text -> JavaScript object
  output.textContent = JSON.stringify(reading, null, 2);         // show it neatly, one value per line

  // forward the reading to the cloud
  if (cloud.connected) {
    cloud.publish(TOPIC, text);
  }
  // TODO: store readings locally if the cloud is offline
}