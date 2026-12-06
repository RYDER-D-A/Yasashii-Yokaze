// indoor vs outdoor: how much does outdoor air affect the room?
const ioMetric  = document.getElementById("ioMetric");
const ioSummary = document.getElementById("ioSummary");
let ioScatter = null;   // the two graphs, once drawn
let ioCross   = null;

// shows a p-value with what it means at the usual 5% level
function pText(p) {
  return "p = " + p.toFixed(3) + (p < 0.05 ? " (significant)" : " (not significant)");
}

async function runIndoorOutdoor() {
  if (!loginUser) return;   // not logged in (loginUser comes from main.js)
  const name = ioMetric.options[ioMetric.selectedIndex].text;
  ioSummary.textContent = "Working...";

  try {
    const r = await apiGet("/api/indoor_outdoor?metric=" + ioMetric.value + "&days=30");


    let text = "Compared over " + r.hours + " hours with both indoor and outdoor data. ";
    if (ioMetric.value === "pm25" || ioMetric.value === "pm10") {
      text += "Indoor " + name + " is typically " + Math.round(r.ratio * 100) + "% of outdoor. ";
    }
    // pressure is a check on the data: indoors should follow the weather outside, offset by the height difference
    if (ioMetric.value === "pressure") {
      text += "Indoor pressure is typically " + r.difference.toFixed(1) + " hPa from outdoor (varying by ±" +
        r.difference_spread.toFixed(1) + " hPa), a fixed offset from the height difference between the sensor " +
        "and the model's ground level. ";
    }
    text += "Same-hour correlation: " + r.correlation.toFixed(2) + "; strongest when indoor is compared with outdoor " +
      r.best_lag_h + " h earlier (" + r.best_correlation.toFixed(2) + "). ";

    // the strongest Granger result in each direction (smallest p-value) and its lag;
    // not used for pressure, where indoor and outdoor are the same air and the test means nothing
    if (ioMetric.value !== "pressure" && r.granger_out_to_in && r.granger_in_to_out) {
      const pOut = Math.min(...r.granger_out_to_in);
      const lagOut = r.granger_out_to_in.indexOf(pOut) + 1;
      const pIn = Math.min(...r.granger_in_to_out);
      text += "Granger test, outdoor → indoor: " + pText(pOut) + " at a " + lagOut + " h lag. " +
        "Reverse check, indoor → outdoor: " + pText(pIn) + ".";
    }
    ioSummary.textContent = text;
    document.getElementById("ioCharts").hidden = false;   // graphs appear once there is a result

    // scatter: each dot is one hour, outdoor across, indoor up
    if (ioScatter) ioScatter.destroy();
    ioScatter = new Chart(document.getElementById("ioScatter"), {
      type: "scatter",
      data: { datasets: [{
        label: "One hour",
        data: r.points.map(p => ({ x: p[0], y: p[1] })),
        pointRadius: 2,
        backgroundColor: CHART_BLUE
      }] },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: false }, title: { display: true, text: name + ": indoor vs outdoor, hourly" } },
        scales: {
          x: { title: { display: true, text: "Outdoor (modelled)" } },
          y: { title: { display: true, text: "Indoor (Yokaze)" } }
        }
      }
    });

    // cross-correlation: does indoor follow outdoor after a delay?
    if (ioCross) ioCross.destroy();
    ioCross = new Chart(document.getElementById("ioCross"), {
      type: "bar",
      data: {
        labels: r.cross_lags_h,
        datasets: [{ label: "Correlation", data: r.cross, backgroundColor: CHART_PINK }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: false }, title: { display: true, text: name + ": correlation with outdoor N hours earlier" } },
        scales: {
          x: { title: { display: true, text: "Outdoor shifted earlier by (hours)" } },
          y: { min: -1, max: 1, title: { display: true, text: "Correlation" } }
        }
      }
    });
  } catch (error) {
    ioSummary.textContent = "Couldn't compare: " + error.message;
  }
}

document.getElementById("ioButton").addEventListener("click", runIndoorOutdoor);