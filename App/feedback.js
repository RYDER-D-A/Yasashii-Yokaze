// personalisation: the user says when the air feels bad (on the app or with the device's button),
// the cloud learns personal warning levels from it, and they are sent back to the device's light
const FEEDBACK_LABEL = "Feels bad";                // must match FEEDBACK_LABEL in analysis.py
const RESET_LABEL    = "Reset personalisation";    // must match RESET_LABEL in analysis.py

const personalSummary = document.getElementById("personalSummary");
const feedbackShort   = document.getElementById("feedbackShort");   // one line on the Home page
const personalTable   = document.getElementById("personalTable");
const feedbackStatus  = document.getElementById("feedbackStatus");

let limitsChar = null;         // where personal levels are written on the device (its time slot), once connected
let waitingFeedback = [];      // presses that couldn't be sent because the cloud was offline

// shows a value with its unit, e.g. "780 ppm"
function withUnit(metric, value) {
  const unit = METRIC_INFO[metric].unit;   // METRIC_INFO is in main.js
  return value + (unit ? " " + unit : "");
}

// saves a label to the cloud through the context topic, where subscriber.py stores it
function publishLabel(timestamp, label, note) {
  if (!cloud || !cloud.connected) return false;
  const message = { timestamp: timestamp, context: label, note: note };
  cloud.publish(CONTEXT_TOPIC, JSON.stringify(message), { qos: 1 });   // qos 1: the broker confirms it arrived
  return true;
}

// records that the air feels bad at this moment; source is "app" or "button"
function sendFeedback(timestamp, source) {
  if (publishLabel(timestamp, FEEDBACK_LABEL, source)) {
    feedbackStatus.textContent = "Saved: air feels bad (" + source + ", " +
      new Date(timestamp * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) + ")";
    setTimeout(refreshPersonal, 2000);   // give the subscriber a moment to save it
  } else {
    waitingFeedback.push({ timestamp: timestamp, source: source });
    feedbackStatus.textContent = "Cloud offline: " + waitingFeedback.length + " press(es) waiting to be saved";
  }
}

// tries again to save presses that arrived while the cloud was offline
function sendWaitingFeedback() {
  while (waitingFeedback.length && cloud && cloud.connected) {
    const press = waitingFeedback.shift();
    sendFeedback(press.timestamp, press.source);
  }
}
setInterval(sendWaitingFeedback, 30000);

// sends the personal levels to the device, so its light uses them even without a phone.
// Bluetooth only allows one operation at a time, so writes wait in a queue; levels the
// device already has aren't sent again
let deviceQueue = Promise.resolve();
let lastSentLimits = null;

function sendLimitsToDevice(deviceLimits) {
  const text = JSON.stringify(deviceLimits);
  deviceQueue = deviceQueue.then(async () => {
    if (!limitsChar || text === lastSentLimits) return;
    for (let attempt = 1; attempt <= 3; attempt++) {
      try {
        await limitsChar.writeValue(new TextEncoder().encode(text));
        lastSentLimits = text;
        return;
      } catch (error) {
        if (attempt === 3) feedbackStatus.textContent = "Couldn't update the device's levels: " + error.message;
        else await new Promise(resolve => setTimeout(resolve, 500));   // wait, then try again
      }
    }
  });
  return deviceQueue;
}

// asks the cloud what it has learned, shows the hypothesis test for each value,
// and passes any personal levels on to the device
async function loadPersonal() {
  const p = await apiGet("/api/personal");

  // presses in the current event; back to 0 once a new event can start
  let current = "Presses in the current event: " + p.current_presses;
  if (p.next_event) {
    current += " (a new event can start after " +
      new Date(p.next_event * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) + ")";
  }
  current += ". ";

  // the short version for the Home page; the full test results are on the Research page
  const learnedShort = Object.keys(p.limits).map(m => METRIC_INFO[m].name + " " + withUnit(m, p.limits[m]));
  feedbackShort.textContent = (p.current_presses ? "Presses in the current event: " + p.current_presses + ". " : "") +
    (p.events < p.min_presses
      ? p.events + " of " + p.min_presses + " events needed to personalise."
      : (learnedShort.length ? "Your warning levels: " + learnedShort.join(", ") + "."
                             : p.events + " events so far; no levels changed yet."));

  if (p.events < p.min_presses) {
    personalSummary.textContent = p.events + " event(s) since the last reset (presses within 30 minutes count as one). " +
      current + "At least " + p.min_presses + " events are needed before anything can be tested, so the usual levels are used.";
  } else {
    const learned = Object.keys(p.limits).map(m => METRIC_INFO[m].name + " at " + withUnit(m, p.limits[m]));
    personalSummary.textContent = p.events + " event(s) since the last reset. " + current +
      "A value only changes if the air before your presses was significantly worse than normal " +
      "(one-sided Mann-Whitney U test, p < " + p.alpha.toFixed(4) + " after correcting for testing 4 values), " +
      "and then only part of the way, further the more events there are. " +
      (learned.length ? "Personal warning levels: " + learned.join("; ") + "."
                      : "No app warning level has changed yet.");
  }

  // one row per value: the test and its result (nothing until there are enough events to test)
  personalTable.innerHTML = "";
  if (Object.keys(p.tests).length === 0) {
    await sendLimitsToDevice(p.device_limits);
    return;
  }
  const header = document.createElement("tr");
  for (const title of ["Value", "Events", "Median at press", "Normal median", "p", "Chance worse", "Result"]) {
    const cell = document.createElement("th");
    cell.textContent = title;
    header.appendChild(cell);
  }
  personalTable.appendChild(header);
  for (const [metric, test] of Object.entries(p.tests)) {
    let result = "Not significant: no change";
    if (test.significant) {
      const moves = [];
      if (metric in p.limits) moves.push("app warning now " + withUnit(metric, p.limits[metric]));
      if (metric in p.device_limits) moves.push("light amber from " + withUnit(metric, p.device_limits[metric]));
      result = moves.length
        ? "Significant: moved " + Math.round(test.weight * 100) + "% towards " +
          withUnit(metric, test.median_at_press) + " (" + moves.join(", ") + ")"
        : "Significant, but already flagged at the usual level";
    }
    const cells = [METRIC_INFO[metric].name, test.presses, withUnit(metric, test.median_at_press),
                   withUnit(metric, test.median_normal), test.p.toExponential(1),
                   Math.round(test.prob_higher * 100) + "%", result];
    const row = document.createElement("tr");
    row.className = test.significant ? "status-elevated" : "";
    for (const value of cells) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    personalTable.appendChild(row);
  }

  await sendLimitsToDevice(p.device_limits);
}

// reloads the personal levels and the air status that uses them
async function refreshPersonal() {
  try {
    await loadPersonal();
    if (typeof loadStatus === "function") loadStatus();   // from airstatus.js
  } catch (error) {
    personalSummary.textContent = "Couldn't load personal levels: " + error.message;
  }
}

// called by connect() in main.js once the device is connected; button presses arrive with
// the readings (handleReading in main.js), and personal levels go back through the time slot
async function setupFeedback(service) {
  limitsChar = await service.getCharacteristic(TIME_UUID);
  lastSentLimits = null;                    // a newly connected device needs the levels again
  if (loginUser) await refreshPersonal();   // give the device the latest levels straight away
}

document.getElementById("feedbackButton").addEventListener("click", () => {
  sendFeedback(Math.floor(Date.now() / 1000), "app");
});

document.getElementById("resetButton").addEventListener("click", () => {
  if (!confirm("Forget all your 'air feels bad' presses and go back to the usual levels?")) return;
  if (publishLabel(Math.floor(Date.now() / 1000), RESET_LABEL, "")) {
    feedbackStatus.textContent = "Personalisation reset";
    setTimeout(refreshPersonal, 2000);
  } else {
    feedbackStatus.textContent = "Not reset: cloud offline";
  }
});

// load once logged in (the login happens in main.js)
const personalStart = setInterval(() => {
  if (!loginUser) return;
  clearInterval(personalStart);
  refreshPersonal();
  setInterval(() => loadPersonal().catch(() => {}), 60000);   // so the press count goes back to 0 on its own
}, 2000);