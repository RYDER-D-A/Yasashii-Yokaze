// patterns: how a value changes over the day, and how all the values relate to each other
const patternMetric  = document.getElementById("patternMetric");
const patternSummary = document.getElementById("patternSummary");
const corrTable      = document.getElementById("corrTable");
let profileChart = null;   // the hour-of-day graph, once drawn

// short names for the correlation table
const SHORT_NAMES = { pm25: "PM2.5", pm10: "PM10", co2: "CO2", temp: "Temp", rh: "RH", voc: "VOC", nox: "NOx" };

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

    // average for each hour of the day
    if (profileChart) profileChart.destroy();
    profileChart = new Chart(document.getElementById("profileChart"), {
      type: "bar",
      data: {
        labels: r.profile_hour.map(hourText),
        datasets: [{ label: name, data: r.profile }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: false }, title: { display: true, text: name + ": average by hour of day" } },
        scales: { x: { ticks: { maxTicksLimit: 12 } } }
      }
    });

    // correlation table: blue for values that rise together, red for opposite
    corrTable.innerHTML = "";
    const header = document.createElement("tr");
    header.appendChild(document.createElement("td"));
    for (const key of r.corr_names) {
      const cell = document.createElement("td");
      cell.textContent = SHORT_NAMES[key];
      header.appendChild(cell);
    }
    corrTable.appendChild(header);
    r.corr.forEach((row, i) => {
      const tr = document.createElement("tr");
      const label = document.createElement("td");
      label.textContent = SHORT_NAMES[r.corr_names[i]];
      tr.appendChild(label);
      for (const value of row) {
        const cell = document.createElement("td");
        cell.textContent = value.toFixed(2);
        const strength = Math.abs(value) * 0.6;   // stronger correlation = stronger colour
        cell.style.background = value >= 0
          ? "rgba(43, 108, 176, " + strength + ")"
          : "rgba(197, 48, 48, " + strength + ")";
        tr.appendChild(cell);
      }
      corrTable.appendChild(tr);
    });
  } catch (error) {
    patternSummary.textContent = "Couldn't show patterns: " + error.message;
  }
}

document.getElementById("patternButton").addEventListener("click", runPatterns);