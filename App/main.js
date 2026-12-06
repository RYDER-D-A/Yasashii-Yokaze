// Yokaze web app: the core of the app, and the gateway between the device and the cloud.
//
// Handles logging in, the connection to the cloud (MQTT over a secure WebSocket), the Bluetooth
// connection to the device, forwarding each reading from the device to the cloud, the history graph
// (from the API) and the context labels. The other sections of the page are in their own files:
// airstatus.js, feedback.js, signal.js, indooroutdoor.js and patterns.js.

// must match the UUIDs in the ESP32 code
const SERVICE_UUID = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e01";
const READING_UUID = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e02";
const TIME_UUID    = "a7f3c2d0-5b1e-4c8a-9f2d-1e6b3c4d5e03";

// my broker on the server, through Caddy's secure connection (topics must match subscriber.py)
const BROKER_URL    = "wss://yokaze.spaincentral.cloudapp.azure.com/mqtt";
const TOPIC         = "yokaze-aidan/device1/readings";
const CONTEXT_TOPIC = "yokaze-aidan/device1/context";

// the situations you can label; edit this list to add or rename them
const CONTEXTS = ["At desk", "Sleeping", "Cooking", "Lecture", "Commute", "Outdoors", "Room empty", "Other"];

// every measurement's name, short name and unit, shared by all the app's sections
const METRIC_INFO = {
  pm1:      { name: "PM1",         short: "PM1",   unit: "µg/m³" },
  pm25:     { name: "PM2.5",       short: "PM2.5", unit: "µg/m³" },
  pm10:     { name: "PM10",        short: "PM10",  unit: "µg/m³" },
  co2:      { name: "CO2",         short: "CO2",   unit: "ppm" },
  temp:     { name: "Temperature", short: "Temp",  unit: "°C" },
  rh:       { name: "Humidity",    short: "RH",    unit: "%" },
  pressure: { name: "Pressure",    short: "Pres.", unit: "hPa" },
  voc:      { name: "VOC index",   short: "VOC",   unit: "" },
  nox:      { name: "NOx index",   short: "NOx",   unit: "" }
};

// device values that Open-Meteo also provides, so they can be compared on the graph
const OUTDOOR_MATCH = { pm25: "pm25", pm10: "pm10", temp: "temp", rh: "rh", pressure: "pressure" };

// colours for the graphs, matching default.css
const CHART_BLUE = "#5b7fd6";
const CHART_PINK = "#d9709c";
Chart.defaults.font.family = "Nunito Sans, system-ui, sans-serif";
Chart.defaults.color = "#66708a";

// the parts of the page this file updates
const loginSection     = document.getElementById("loginSection");
const appSection       = document.getElementById("appSection");
const usernameInput    = document.getElementById("usernameInput");
const passwordInput    = document.getElementById("passwordInput");
const rememberInput    = document.getElementById("rememberInput");
const loginMessage     = document.getElementById("loginMessage");
const statusText       = document.getElementById("status");
const connectButton    = document.getElementById("connectButton");
const cloudStatus      = document.getElementById("cloudStatus");
const contextButtons   = document.getElementById("contextButtons");
const noteInput        = document.getElementById("noteInput");
const contextStatus    = document.getElementById("contextStatus");
const rangeButtons     = document.getElementById("rangeButtons");
const metricSelect     = document.getElementById("metricSelect");
const showOutdoorInput = document.getElementById("showOutdoorInput");
const outdoorNow       = document.getElementById("outdoorNow");
const historyStatus    = document.getElementById("historyStatus");
const contextList      = document.getElementById("contextList");
const output           = document.getElementById("output");

let cloud = null;              // the MQTT connection, created when you log in
let loginUser = null;          // the login, kept while logged in so the API can be asked for data
let loginPass = null;
let deviceConnected = false;   // true while this page is connected to the device over Bluetooth
let latestShown = 0;           // timestamp of the newest reading shown, so older ones don't replace it
let historyHours = 12;         // the time range the graph is showing
let historyChart = null;       // the Chart.js graph, once it's been drawn
let historyTimer = null;       // refreshes the graph every minute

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
    loginUser = username;   // keep the login for API requests while the page is open
    loginPass = password;

    loginMessage.textContent = "";
    showApp(true);
    cloudStatus.textContent = "Cloud: connected";
    cloud.subscribe(TOPIC);   // listen for readings forwarded by any gateway (this page or another)

    // draw the graph now, then refresh it every minute
    loadHistory();
    if (!historyTimer) historyTimer = setInterval(loadHistory, 60000);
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
    if (topic !== TOPIC) return;   // only readings are shown here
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
  loginUser = null;
  loginPass = null;
  clearInterval(historyTimer);  // stop refreshing the graph
  historyTimer = null;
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

//_________________History (API)________________
// asks the API for data, sending the login with the request
async function apiGet(path) {
  const response = await fetch(path, {
    headers: { Authorization: "Basic " + btoa(loginUser + ":" + loginPass) }
  });
  if (!response.ok) throw new Error("API error " + response.status);
  return response.json();
}

// turns a timestamp into a short label for the graph's time axis
function timeLabel(timestamp) {
  const date = new Date(timestamp * 1000);
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (historyHours <= 24) return time;
  return date.toLocaleDateString([], { weekday: "short" }) + " " + time;   // e.g. "Mon 14:30"
}

// shows the latest outdoor values in one line above the graph
function showOutdoorNow(outdoor) {
  if (outdoor.length === 0) {
    outdoorNow.textContent = "Outdoor: no data yet";
    return;
  }
  const latest = outdoor[outdoor.length - 1];
  const hour = new Date(latest.timestamp * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  outdoorNow.textContent =
    "Outdoor (" + hour + "): PM2.5 " + latest.pm25 + " µg/m³, PM10 " + latest.pm10 +
    " µg/m³, NO2 " + latest.no2 + " µg/m³, ozone " + latest.o3 + " µg/m³, " +
    latest.temp + " °C, " + latest.rh + "% humidity";
}

// fetches the history for the chosen time range and draws the graph
async function loadHistory() {
  if (!loginUser) return;
  historyStatus.textContent = "Loading...";

  // outdoor data (hourly); if it isn't available, carry on without it
  let outdoor = [];
  try {
    outdoor = await apiGet("/api/outdoor?hours=" + historyHours);
  } catch (error) {
    outdoor = [];
  }
  showOutdoorNow(outdoor);

  try {
    const history = await apiGet("/api/history?hours=" + historyHours);
    const metric = metricSelect.value;
    const outdoorColumn = OUTDOOR_MATCH[metric];   // undefined for CO2, VOC and NOx (no outdoor equivalent)
    const gapLimit = history.bucket_seconds * 3;   // a jump bigger than this counts as missing data

    // build the labels and both lines, inserting a break wherever indoor data is missing
    const labels = [];
    const values = [];
    const outdoorValues = [];
    let previous = null;
    let o = 0;   // position in the outdoor list
    for (const reading of history.readings) {
      if (previous !== null && reading.timestamp - previous > gapLimit) {
        labels.push("");
        values.push(null);          // null makes Chart.js break the line instead of joining across the gap
        outdoorValues.push(null);
      }

      // move along the outdoor list to the latest hour at or before this reading
      while (o + 1 < outdoor.length && outdoor[o + 1].timestamp <= reading.timestamp) o++;
      const hour = outdoor[o];
      const hasOutdoor = outdoorColumn && hour && hour.timestamp <= reading.timestamp;

      labels.push(timeLabel(reading.timestamp));
      values.push(reading[metric]);
      outdoorValues.push(hasOutdoor ? hour[outdoorColumn] : null);
      previous = reading.timestamp;
    }

    // the indoor line, plus the outdoor line if it's switched on and this value has an outdoor equivalent
    const datasets = [{
      label: "Indoor (Yokaze)",
      data: values,
      borderColor: CHART_BLUE,
      pointRadius: 0,    // no dots, just the line
      borderWidth: 2,
      spanGaps: false    // leave gaps where data is missing
    }];
    if (showOutdoorInput.checked && outdoorColumn && outdoor.length > 0) {
      datasets.push({
        label: "Outdoor (modelled, hourly)",
        data: outdoorValues,
        borderColor: CHART_PINK,
        pointRadius: 0,
        borderWidth: 2,
        borderDash: [6, 4],   // dashed, so it's clearly a different kind of data
        stepped: true,        // flat steps: one value per hour
        spanGaps: false
      });
    }

    // replace the old graph with a new one
    if (historyChart) historyChart.destroy();
    historyChart = new Chart(document.getElementById("historyChart"), {
      type: "line",
      data: { labels: labels, datasets: datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,   // fill the chartBox's height
        animation: false,
        scales: { x: { ticks: { maxTicksLimit: 6 } } },   // at most 6 time labels, so they don't overlap
        plugins: { legend: { display: datasets.length > 1 } }   // show the key only when there are two lines
      }
    });

    historyStatus.textContent =
      history.readings.length + " points (" + history.bucket_seconds + " s averages)";
  } catch (error) {
    historyStatus.textContent = "Couldn't load history: " + error.message;
  }

  // context labels for the same time range, listed under the graph
  try {
    const labels = await apiGet("/api/context?hours=" + historyHours);
    contextList.innerHTML = "";
    for (const label of labels) {
      const item = document.createElement("li");
      const when = new Date(label.timestamp * 1000).toLocaleString([], {
        weekday: "short", hour: "2-digit", minute: "2-digit"
      });
      item.textContent = when + " – " + label.context + (label.note ? " (" + label.note + ")" : "");
      contextList.appendChild(item);
    }
  } catch (error) {
    contextList.innerHTML = "";   // no context labels yet: just show nothing
  }
}

// range buttons: change the time range and redraw
for (const button of rangeButtons.children) {
  button.addEventListener("click", () => {
    historyHours = Number(button.dataset.hours);
    for (const other of rangeButtons.children) other.classList.toggle("active", other === button);
    loadHistory();
  });
}

// metric dropdown: redraw for the chosen value
metricSelect.addEventListener("change", loadHistory);

// outdoor tick box: remember the choice on this device and redraw
showOutdoorInput.checked = localStorage.getItem("yokazeShowOutdoor") !== "false";
showOutdoorInput.addEventListener("change", () => {
  localStorage.setItem("yokazeShowOutdoor", showOutdoorInput.checked);
  loadHistory();
});

//_________________Context labels_______________
// highlights the button for the current context
function highlightContext(label) {
  for (const button of contextButtons.children) {
    button.classList.toggle("active", button.textContent === label);
  }
}

// sends a new context label to the cloud, where subscriber.py saves it
function setContext(label) {
  if (!cloud || !cloud.connected) {
    contextStatus.textContent = "Not saved: cloud offline";
    return;
  }
  const message = {
    timestamp: Math.floor(Date.now() / 1000),   // when the situation changed
    context: label,
    note: noteInput.value.trim()                 // optional extra detail
  };
  cloud.publish(CONTEXT_TOPIC, JSON.stringify(message), { qos: 1 });   // qos 1: the broker confirms it arrived

  localStorage.setItem("yokazeContext", label);
  localStorage.setItem("yokazeContextTime", new Date().toLocaleTimeString());
  contextStatus.textContent = "Current: " + label + " (since " + new Date().toLocaleTimeString() + ")";
  noteInput.value = "";
  highlightContext(label);
}

// create one button for each context in the list
for (const label of CONTEXTS) {
  const button = document.createElement("button");
  button.textContent = label;
  button.addEventListener("click", () => setContext(label));
  contextButtons.appendChild(button);
}

// show the last context chosen on this device, if any
const savedContext = localStorage.getItem("yokazeContext");
if (savedContext) {
  contextStatus.textContent = "Current: " + savedContext + " (since " + localStorage.getItem("yokazeContextTime") + ")";
  highlightContext(savedContext);
}

//_________________Pages________________________
// the bottom bar switches between Home (everyday use) and Research (the analysis)
const pages = { home: document.getElementById("homePage"), research: document.getElementById("researchPage") };
const navButtons = { home: document.getElementById("navHome"), research: document.getElementById("navResearch") };

function showPage(name) {
  for (const key in pages) {
    pages[key].hidden = key !== name;
    navButtons[key].classList.toggle("active", key === name);
  }
  localStorage.setItem("yokazePage", name);   // open on the same page next time
  window.scrollTo(0, 0);
}
navButtons.home.addEventListener("click", () => showPage("home"));
navButtons.research.addEventListener("click", () => showPage("research"));
showPage(localStorage.getItem("yokazePage") === "research" ? "research" : "home");

//_________________Device (Bluetooth)___________
// run connect() when the button is clicked
connectButton.addEventListener("click", connect);

async function connect() {
  try {
    statusText.textContent = "Device: searching...";

    // ask the browser to find a device offering our service (shows a picker)
    const device = await navigator.bluetooth.requestDevice({
      filters: [{ services: [SERVICE_UUID] }]
    });

    // update the page if the device disconnects
    device.addEventListener("gattserverdisconnected", () => {
      deviceConnected = false;
      statusText.textContent = "Device: disconnected (showing cloud readings)";
      connectButton.disabled = false;
      connectButton.textContent = "Connect to device";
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

    await setupFeedback(service);   // button presses from the device, and personal levels to it (feedback.js)

    deviceConnected = true;
    statusText.textContent = "Device: connected";
    connectButton.disabled = true;
    connectButton.textContent = "Device connected";
  } catch (error) {
    statusText.textContent = "Device: " + error.message;
  }
}

// runs automatically every time the device sends a reading
function handleReading(event) {
  const text    = new TextDecoder().decode(event.target.value);  // bytes -> text
  const reading = JSON.parse(text);                              // text -> JavaScript object

  // a button press on the device, not a reading: save it as "air feels bad" (feedback.js)
  if (reading.press !== undefined) {
    sendFeedback(reading.press, "button");
    return;
  }
  showReading(reading, "device");

  // forward the reading to the cloud (if the cloud is offline the reading isn't saved:
  // a known limitation, since the device thinks it has been delivered)
  if (cloud && cloud.connected) {
    cloud.publish(TOPIC, text);
  }
}