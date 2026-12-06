// air status: every measurement compared with guidelines, this room's history and the user's
// personal levels, plus how long CO2 would take to clear and the decays behind that estimate
const statusHeadline  = document.getElementById("statusHeadline");
const statusRing      = document.getElementById("statusRing");
const statusDetail    = document.getElementById("statusDetail");
const statusTiles     = document.getElementById("statusTiles");
const decaySummary    = document.getElementById("decaySummary");
const decayList       = document.getElementById("decayList");
let statusLoaded = false;   // true once the first result has been shown

// what each state is called on screen
const OVERALL_TEXT = { poor: "Poor air", elevated: "Higher than usual", normal: "All normal" };

// adds one element with a class and text to a parent
function addElement(parent, tag, className, text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  parent.appendChild(element);
  return element;
}

async function loadStatus() {
  if (!loginUser) return;   // not logged in yet (loginUser comes from main.js)
  try {
    const result = await apiGet("/api/status");
    const status = result.status;

    if (!status) {
      statusHeadline.textContent = "No readings in the last 10 minutes";
      statusRing.className = "ring";
      statusDetail.textContent = "";
      statusTiles.innerHTML = "";
    } else {
      // the ring: the worst state, in the same colour as the device's light, and what's causing it
      statusHeadline.textContent = OVERALL_TEXT[status.overall] +
        (status.causes.length ? ": " + status.causes.join(", ") : "");
      statusRing.className = "ring status-" + status.overall;

      // CO2: how long until it's back to normal if the room is left empty
      const co2 = status.co2;
      let detail = "";
      if (co2 && co2.minutes_to_limit !== null) {
        detail += "About " + co2.minutes_to_limit + " min for CO2 to fall below " + co2.health_limit_ppm + " ppm";
      }
      if (co2 && co2.minutes_to_usual !== null) {
        detail += (detail ? ", and " : "About ") + co2.minutes_to_usual +
          " min to return to your usual level (below " + co2.usual_high_ppm + " ppm)";
      }
      statusDetail.textContent = detail ? detail + ", if the room is left empty." : "";

      // one tile per measurement: a coloured dot, the value and why
      statusTiles.innerHTML = "";
      for (const metric of status.metrics) {
        const tile = addElement(statusTiles, "div", "tile");
        const head = addElement(tile, "div", "tile-head");
        addElement(head, "span", "dot status-" + metric.state);
        addElement(head, "span", "", metric.name);
        const value = addElement(tile, "div", "tile-value", metric.value + " ");
        addElement(value, "span", "tile-unit", metric.unit);
        addElement(tile, "div", "tile-reason", metric.reason);
      }
    }

    // how it's calculated: the decays the room's time constant comes from
    if (result.decays.length === 0) {
      decaySummary.textContent = "No CO2 decays found yet";
    } else {
      decaySummary.textContent = "Air replaced about " +
        result.air_changes_per_hour + " times an hour (τ = " + result.tau_min +
        " min, from " + result.decays.length + " CO2 decays)";
    }
    decayList.innerHTML = "";
    for (const decay of result.decays.slice().reverse()) {   // newest first
      const item = document.createElement("li");
      const when = new Date(decay.start * 1000).toLocaleString([], {
        weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"
      });
      item.textContent = when + ": " + decay.start_ppm + " → " + decay.end_ppm +
        " ppm over " + decay.minutes + " min, τ = " + decay.tau_min + " min, settling towards " +
        decay.background_ppm + " ppm" + (decay.background_ppm > 600 ? " (probably occupied)" : "");
      decayList.appendChild(item);
    }
    statusLoaded = true;
  } catch (error) {
    statusHeadline.textContent = "Couldn't load air status: " + error.message;
  }
}

// load as soon as you're logged in, then refresh every minute
setInterval(() => { if (!statusLoaded) loadStatus(); }, 2000);
setInterval(loadStatus, 60000);