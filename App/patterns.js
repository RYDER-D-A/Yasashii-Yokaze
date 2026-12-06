// patterns: how a value changes over the day, and how all the values relate to each other
const patternMetric  = document.getElementById("patternMetric");
const patternSummary = document.getElementById("patternSummary");
const corrTable      = document.getElementById("corrTable");
let profileChart = null;   // the hour-of-day graph, once drawn

// shows an hour as "08:00"
function hourText(hour) {
  return String(hour).padStart(2, "0") + ":00";
}

async function runPatterns() {
  if (!loginUser) return;   // not logged in (loginUser comes from main.js)
  const name = patternMetric.options[patternMetric.selectedIndex].text;
  patternSummary.textContent = "Working...";

  try {
    const r = await apiGet("/api/patterns?metric=" + patternMetric.value + "&days=30");
    const m = r.part_means;

    // the findings, in plain words
    patternSummary.textContent =
      "Over " + r.hours_used + " hours. " + name + " is highest around " + hourText(r.peak_hour) +
      " and lowest around " + hourText(r.low_hour) + " (UTC, the same as UK time in winter). " +
      "Averages: night " + m.night.toFixed(1) + ", morning " + m.morning.toFixed(1) +
      ", afternoon " + m.afternoon.toFixed(1) + ", evening " + m.evening.toFixed(1) + ". " +
      "ANOVA across the four parts of the day: F = " + r.anova_f.toFixed(1) +
      ", p = " + r.anova_p.toExponential(1) + " (Kruskal-Wallis p = " + r.kruskal_p.toExponential(1) + "); " +
      "time of day explains " + Math.round(r.eta2 * 100) + "% of the variation. " +
      "Weekdays average " + r.weekday_mean.toFixed(1) + ", weekends " + r.weekend_mean.toFixed(1) + ".";

    document.getElementById("patternCharts").hidden = false;   // graph and table appear once there is a result

    // average for each hour of the day
    if (profileChart) profileChart.destroy();
    profileChart = new Chart(document.getElementById("profileChart"), {
      type: "bar",
      data: {
        labels: r.profile_hour.map(hourText),
        datasets: [{ label: name, data: r.profile, backgroundColor: CHART_BLUE }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: false }, title: { display: true, text: name + ": average by hour of day" } },
        scales: { x: { ticks: { maxTicksLimit: 12 } } }
      }
    });

    // dust and humidity: how much of their link is just someone being in the room (CO2)?
    document.getElementById("partialNote").textContent = r.pm_rh === null ? "" :
      "PM2.5 and humidity: correlation " + r.pm_rh.toFixed(2) + "; with CO2 (someone in the room) held constant, " +
      r.pm_rh_without_co2.toFixed(2) + " (partial correlation).";

    // correlation table: blue for values that rise together, pink for opposite
    corrTable.innerHTML = "";
    const header = document.createElement("tr");
    header.appendChild(document.createElement("td"));
    for (const key of r.corr_names) {
      const cell = document.createElement("td");
      cell.textContent = METRIC_INFO[key].short;
      header.appendChild(cell);
    }
    corrTable.appendChild(header);
    r.corr.forEach((row, i) => {
      const tr = document.createElement("tr");
      const label = document.createElement("td");
      label.textContent = METRIC_INFO[r.corr_names[i]].short;
      tr.appendChild(label);
      for (const value of row) {
        const cell = document.createElement("td");
        if (value === null) {               // a value that never changed: no correlation to show
          cell.textContent = "–";
          tr.appendChild(cell);
          continue;
        }
        cell.textContent = value.toFixed(2);
        const strength = Math.abs(value) * 0.6;   // stronger correlation = stronger colour
        cell.style.background = value >= 0
          ? "rgba(91, 127, 214, " + strength + ")"     // blue
          : "rgba(217, 112, 156, " + strength + ")";   // pink
        tr.appendChild(cell);
      }
      corrTable.appendChild(tr);
    });
  } catch (error) {
    patternSummary.textContent = "Couldn't show patterns: " + error.message;
  }
}

document.getElementById("patternButton").addEventListener("click", runPatterns);