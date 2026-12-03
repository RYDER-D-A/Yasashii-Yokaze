// air status: is the air poor right now, and how long until it's back to normal?
const statusHeadline  = document.getElementById("statusHeadline");
const statusDetail    = document.getElementById("statusDetail");
const decaySummary    = document.getElementById("decaySummary");
const ventilationList = document.getElementById("ventilationList");
let statusLoaded = false;   // true once the first result has been shown

// what each state is called on screen
const STATE_TEXT = { poor: "Poorly ventilated", elevated: "Higher than usual", normal: "Normal" };

async function loadStatus() {
  if (!loginUser) return;   // not logged in yet (loginUser comes from main.js)
  try {
    const result = await apiGet("/api/status");
    const now = result.current;

    // the headline and how long until it's back to normal
    if (!now) {
      statusHeadline.textContent = "No readings in the last 5 minutes";
      statusHeadline.className = "";
      statusDetail.textContent = "";
    } else {
      statusHeadline.textContent = STATE_TEXT[now.state] + ": CO2 " + now.current_ppm + " ppm";
      statusHeadline.className = "status-" + now.state;   // colour from default.css

      let detail = "";
      if (now.minutes_to_limit !== null) {
        detail += "About " + now.minutes_to_limit + " min to fall below " + now.health_limit_ppm + " ppm";
      }
      if (now.minutes_to_usual !== null) {
        detail += (detail ? ", and " : "About ") + now.minutes_to_usual +
          " min to return to your usual level (below " + now.usual_high_ppm + " ppm)";
      }
      statusDetail.textContent = detail
        ? detail + ", if the room is left empty."
        : "Your usual level is below " + now.usual_high_ppm + " ppm.";
    }

    // how it's calculated: the decays the room's time constant comes from
    if (result.decays.length === 0) {
      decaySummary.textContent = "How this is calculated: no CO2 decays found yet";
    } else {
      decaySummary.textContent = "How this is calculated: air replaced about " +
        result.air_changes_per_hour + " times an hour (τ = " + result.tau_min +
        " min, from " + result.decays.length + " CO2 decays)";
    }
    ventilationList.innerHTML = "";
    for (const decay of result.decays.slice().reverse()) {   // newest first
      const item = document.createElement("li");
      const when = new Date(decay.start * 1000).toLocaleString([], {
        weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"
      });
      item.textContent = when + ": " + decay.start_ppm + " → " + decay.end_ppm +
        " ppm over " + decay.minutes + " min, τ = " + decay.tau_min + " min, settling towards " +
        decay.background_ppm + " ppm" + (decay.background_ppm > 600 ? " (probably occupied)" : "");
      ventilationList.appendChild(item);
    }
    statusLoaded = true;
  } catch (error) {
    statusHeadline.textContent = "Couldn't load air status: " + error.message;
  }
}

// load as soon as you're logged in, then refresh every minute
setInterval(() => { if (!statusLoaded) loadStatus(); }, 2000);
setInterval(loadStatus, 60000);