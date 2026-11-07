// must match the UUIDs in the ESP32 code
const SERVICE_UUID = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e01";
const READING_UUID = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e02";
const TIME_UUID    = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e03";

// your own broker, through Caddy's secure connection (must match subscriber.py's topic)
const BROKER_URL = "wss://yokaze.spaincentral.cloudapp.azure.com/mqtt";
const TOPIC      = "yokaze-aidan/device1/readings";

// the parts of the page we'll update
const loginSection  = document.getElementById("loginSection");
const appSection    = document.getElementById("appSection");
const usernameInput = document.getElementById("usernameInput");
const passwordInput = document.getElementById("passwordInput");
const rememberInput = document.getElementById("rememberInput");
const loginMessage  = document.getElementById("loginMessage");
const statusText    = document.getElementById("status");
const cloudStatus   = document.getElementById("cloudStatus");
const output        = document.getElementById("output");

let cloud = null;              // the MQTT connection, created when you log in
let deviceConnected = false;   // true while this page is connected to the device over Bluetooth
let latestShown = 0;           // timestamp of the newest reading shown, so older ones don't replace it

// shows a reading on the page, but only if it's newer than the one already shown
function showReading(reading, source) {
  if (reading.timestamp < latestShown) return;   // an older backlog reading: don't go backwards
  latestShown = reading.timestamp;

  const ageSeconds = Math.round(Date.now() / 1000 - reading.timestamp);
  output.textContent =
    "From: " + source + " (" + ageSeconds + " s ago)\n\n" +
    JSON.stringify(reading, null, 2);            // show it neatly, one value per line
}

// switches between the login screen and the main app
function showApp(loggedIn) {
  loginSection.hidden = loggedIn;
  appSection.hidden = !loggedIn;
}

//_________________Cloud (MQTT)_________________
// connects to the broker with the username and password you entered
function connectCloud(username, password) {
  loginMessage.textContent = "Connecting...";
  cloud = mqtt.connect(BROKER_URL, { username: username, password: password });

  cloud.on("connect", () => {
    // remember the login on this device only if the box is ticked
    if (rememberInput.checked) {
      localStorage.setItem("yokazeUser", username);
      localStorage.setItem("yokazePass", password);
    } else {
      localStorage.removeItem("yokazeUser");
      localStorage.removeItem("yokazePass");
    }
    loginMessage.textContent = "";
    showApp(true);
    cloudStatus.textContent = "Cloud: connected";
    cloud.subscribe(TOPIC);   // listen for readings forwarded by any gateway (this page or another)
  });

  cloud.on("offline", () => { cloudStatus.textContent = "Cloud: offline"; });

  cloud.on("error", (error) => {
    // code 5 (or 135) means the broker rejected the username or password
    if (error.code === 5 || error.code === 135) {
      cloud.end(true);   // stop trying to reconnect with the wrong password
      cloud = null;
      localStorage.removeItem("yokazeUser");
      localStorage.removeItem("yokazePass");
      showApp(false);
      loginMessage.textContent = "Wrong username or password";
    } else {
      cloudStatus.textContent = "Cloud error: " + error.message;
    }
  });

  // runs automatically when a reading arrives from the cloud
  cloud.on("message", (topic, message) => {
    if (deviceConnected) return;   // this page has the device itself, so its readings are already shown
    const reading = JSON.parse(message.toString());
    showReading(reading, "cloud");
  });
}

//_________________Login and logout_____________
document.getElementById("loginButton").addEventListener("click", () => {
  const username = usernameInput.value.trim();
  const password = passwordInput.value;
  if (!username || !password) {
    loginMessage.textContent = "Enter a username and password";
    return;
  }
  connectCloud(username, password);
});

document.getElementById("logoutButton").addEventListener("click", () => {
  if (cloud) cloud.end(true);   // close the connection to the broker
  cloud = null;
  localStorage.removeItem("yokazeUser");   // forget the saved login on this device
  localStorage.removeItem("yokazePass");
  passwordInput.value = "";
  showApp(false);
});

// when the page opens, log in automatically if a login was saved on this device
const savedUser = localStorage.getItem("yokazeUser");
const savedPass = localStorage.getItem("yokazePass");
if (savedUser && savedPass) {
  connectCloud(savedUser, savedPass);
}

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
      deviceConnected = false;
      statusText.textContent = "Disconnected (showing cloud readings)";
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

    deviceConnected = true;
    statusText.textContent = "Connected to device";
  } catch (error) {
    statusText.textContent = "Error: " + error.message;
  }
}

// runs automatically every time the device sends a reading
function handleReading(event) {
  const text    = new TextDecoder().decode(event.target.value);  // bytes -> text
  const reading = JSON.parse(text);                              // text -> JavaScript object
  showReading(reading, "device");

  // forward the reading to the cloud
  if (cloud && cloud.connected) {
    cloud.publish(TOPIC, text);
  }
  // TODO: store readings locally if the cloud is offline
}