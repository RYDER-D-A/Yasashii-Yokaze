// signal check: is 1 reading a second fast enough, and how long does the signal "remember" itself?
const signalMetric  = document.getElementById("signalMetric");
const signalDay     = document.getElementById("signalDay");
const signalSummary = document.getElementById("signalSummary");
let psdChart = null;   // the two graphs, once drawn
let acfChart = null;

// shows seconds as "45 s" or "3.2 min"
function niceTime(seconds) {
  return seconds < 120 ? Math.round(seconds) + " s" : (seconds / 60).toFixed(1) + " min";
}

async function runSignalCheck() {
  if (!loginUser) return;   // not logged in (loginUser comes from main.js)
  const name = signalMetric.options[signalMetric.selectedIndex].text;
  signalSummary.textContent = "Working... (this analyses a full day of 1-second readings)";

  try {
    let path = "/api/signal?metric=" + signalMetric.value;
    if (signalDay.value) path += "&day=" + signalDay.value;
    const r = await apiGet(path);

    // the findings, in plain words
    let text =
      "Day analysed: " + r.day + ". 99% of " + name + "'s variation is slower than one cycle every " +
      niceTime(1 / r.f99_hz) + ". By Nyquist it needs a reading at least every " + niceTime(r.needed_every_s) +
      ", so Yokaze's 1 reading a second is " + Math.round(r.margin) + "× faster than needed" +
      " (keeping 99.9%: every " + niceTime(r.strict_every_s) + "). " +
      "Readings are unchanged from the previous one " + Math.round(r.repeat_share * 100) +
      "% of the time: the sensor updates more slowly than once a second.";
    if (r.half_memory_min !== null) {
      text += " Its correlation with itself falls below 0.5 after " + niceTime(r.half_memory_min * 60) + ".";
    }
    if (r.acf_24h !== null) {
      text += " Correlation with the same time a day earlier: " + r.acf_24h.toFixed(2) + ".";
    }
    signalSummary.textContent = text;
    document.getElementById("signalCharts").hidden = false;   // graphs appear once there is a result

    // power spectral density, on log scales
    if (psdChart) psdChart.destroy();
    psdChart = new Chart(document.getElementById("psdChart"), {
      type: "scatter",
      data: { datasets: [{
        label: "Power spectral density",
        data: r.psd_freq_hz.map((f, i) => ({ x: f, y: r.psd_power[i] })),
        showLine: true, pointRadius: 0, borderWidth: 2, borderColor: CHART_BLUE
      }] },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: false }, title: { display: true, text: name + ": power spectral density" } },
        scales: {
          x: { type: "logarithmic", title: { display: true, text: "Frequency (Hz)" } },
          y: { type: "logarithmic", title: { display: true, text: "Power" } }
        }
      }
    });

    // autocorrelation, with the lag in hours
    if (acfChart) acfChart.destroy();
    acfChart = new Chart(document.getElementById("acfChart"), {
      type: "line",
      data: {
        labels: r.acf_lag_min.map(m => (m / 60).toFixed(1)),
        datasets: [{ label: "Autocorrelation", data: r.acf, pointRadius: 0, borderWidth: 2, borderColor: CHART_PINK }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { display: false }, title: { display: true, text: name + ": autocorrelation over 24 hours" } },
        scales: {
          x: { title: { display: true, text: "Time shift (hours)" }, ticks: { maxTicksLimit: 9 } },
          y: { min: -0.5, max: 1, title: { display: true, text: "Correlation" } }
        }
      }
    });
  } catch (error) {
    signalSummary.textContent = "Couldn't run the check: " + error.message;
  }
}

document.getElementById("signalButton").addEventListener("click", runSignalCheck);