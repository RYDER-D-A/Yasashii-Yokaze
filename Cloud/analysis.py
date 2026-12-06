# Yokaze analysis: every calculation behind the app, used by api.py on the server.
#
# Loading 1-minute averages from the database, the signal check (power spectral density and
# autocorrelation, to justify sampling once a second), indoor vs outdoor (cross-correlation and
# Granger causality), patterns over the day (ANOVA, Kruskal-Wallis, effect size, correlations),
# ventilation (fitting CO2 decays to find the room's time constant), personalisation (a hypothesis
# test on the user's "air feels bad" presses) and the live air status.

import os                            # finds the folder this file is in
import time                          # the current time
import io                            # somewhere to send unwanted printed output
import contextlib                    # lets the code silence printed output
import sqlite3                       # built-in database library
import numpy as np                   # maths on arrays (logs, cumulative sums)
import pandas as pd                  # tables of data
from scipy import signal             # signal processing (spectra)
from scipy import stats              # statistical tests (ANOVA, Kruskal-Wallis)
from scipy.optimize import curve_fit # fits a curve to data
from statsmodels.tsa.stattools import acf, grangercausalitytests   # autocorrelation, Granger causality


# the database next to this file, so it works on the server and the laptop
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readings.db")
METRICS = ["pm1", "pm25", "pm10", "co2", "temp", "rh", "pressure", "voc", "nox"]

#_________________Loading______________________

# opens the database; every part of the cloud code connects through this one function
# (timeout=30: wait if subscriber.py is writing at that moment, instead of failing)
def connect(db_path=DB_PATH):
    return sqlite3.connect(db_path, timeout=30)

# load 1-minute averages since a given time; the database does the averaging, so it stays fast
def load_minutes(db_path=DB_PATH, since=0):
    db = connect(db_path)
    averages = ", ".join(f"AVG({m}) AS {m}" for m in METRICS)
    df = pd.read_sql(
        f"SELECT (timestamp / 60) * 60 AS t, {averages} FROM readings "
        f"WHERE timestamp >= ? GROUP BY timestamp / 60 ORDER BY t",
        db, params=(since,)
    )
    db.close()
    df["time"] = pd.to_datetime(df["t"], unit="s")
    df = df.set_index("time").drop(columns="t")
    return df.asfreq("1min")   # one row per minute; missing minutes become empty (NaN)

# load the user's "air feels bad" presses since the last reset, as a list of timestamps
def load_feedback(db_path=DB_PATH):
    db = connect(db_path)
    rows = db.execute(
        "SELECT timestamp FROM context WHERE context = ? AND timestamp > "
        "(SELECT COALESCE(MAX(timestamp), 0) FROM context WHERE context = ?) ORDER BY timestamp",
        (FEEDBACK_LABEL, RESET_LABEL)
    ).fetchall()
    db.close()
    return [row[0] for row in rows]

#_________________Filters______________________

# remove one-off glitches: replace each value with the median of its neighbours
def median_filter(series, window=5):
    return series.rolling(window, center=True, min_periods=3).median()

#_________________Signal check_________________

# is 1 reading a second fast enough? and how long does the signal "remember" itself?
# raw: 1-second readings of one value (a few hours or more)
# per_minute: 1-minute averages of the same value over several days (for the autocorrelation)
def signal_check(raw, per_minute):
    seconds = raw.groupby(level=0).mean().asfreq("1s")      # exactly one value per second
    repeats = float((seconds.diff() == 0).mean())            # share of readings identical to the one before
    seconds = seconds.interpolate(limit=10).dropna()         # fill tiny gaps only

    # power spectral density with Welch's method (Hann window by default, which limits spectral leakage)
    freqs, power = signal.welch(signal.detrend(seconds.values), fs=1.0,
                                nperseg=min(4096, len(seconds)))
    share = np.cumsum(power) / power.sum()                   # share of the variation below each frequency
    f99 = float(freqs[np.searchsorted(share, 0.99)])
    f999 = float(freqs[np.searchsorted(share, 0.999)])
    needed_hz = 2 * f99                                      # Nyquist: at least twice the highest frequency that matters
    strict_hz = 2 * f999                                     # stricter version, keeping 99.9% of the variation

    # thin the spectrum to about 200 points, evenly spaced on a log scale, for plotting
    keep = np.unique(np.geomspace(1, len(freqs) - 1, 200).astype(int))

    # autocorrelation of 1-minute data over 24 hours
    minutes = per_minute.interpolate(limit=30)
    lags = min(24 * 60, len(minutes.dropna()) // 2)
    corr = acf(minutes, nlags=lags, missing="conservative")
    below = np.where(corr < 0.5)[0]

    return {
        "psd_freq_hz": [float(f) for f in freqs[keep]],
        "psd_power": [float(p) for p in power[keep]],
        "f99_hz": f99,                                       # 99% of the variation is slower than this
        "f999_hz": f999,                                     # 99.9% is slower than this
        "needed_hz": needed_hz,                              # minimum sampling rate by Nyquist
        "needed_every_s": 1 / needed_hz if needed_hz > 0 else None,
        "margin": 1.0 / needed_hz if needed_hz > 0 else None,   # how many times faster 1 Hz is
        "strict_hz": strict_hz,
        "strict_every_s": 1 / strict_hz if strict_hz > 0 else None,
        "repeat_share": repeats,                             # share of readings unchanged from the one before
        "acf_lag_min": list(range(0, lags + 1, 5)),
        "acf": [float(c) for c in corr[::5]],
        "half_memory_min": int(below[0]) if len(below) else None,       # lag where correlation drops below 0.5
        "acf_24h": float(corr[1440]) if lags >= 1440 else None,         # similarity to the same time yesterday
    }

#_________________Indoor vs outdoor____________

# does the past of x help predict y? returns the p-value for each lag (small = yes)
# uses hour-to-hour changes, because Granger's test needs data without long-term drift
def granger(df, x, y, max_lag=6):
    changes = df[[y, x]].diff().dropna()               # column order: the one predicted first
    try:
        with contextlib.redirect_stdout(io.StringIO()):    # some statsmodels versions print every step
            results = grangercausalitytests(changes, maxlag=max_lag)
    except Exception:
        return None                                    # the test can't be computed (e.g. one series predicts the other perfectly)
    return [float(results[lag][0]["ssr_ftest"][1]) for lag in range(1, max_lag + 1)]

# compares one indoor value with the same value outdoors, hour by hour
# indoor and outdoor are hourly series (outdoor comes from Open-Meteo)
def indoor_outdoor(indoor, outdoor, max_lag=12):
    both = pd.DataFrame({"indoor": indoor, "outdoor": outdoor}).dropna()   # hours with both
    # correlation when outdoor is shifted 0, 1, 2... hours earlier (does indoor follow outdoor?)
    cross = [both["indoor"].corr(both["outdoor"].shift(lag)) for lag in range(max_lag + 1)]
    best = int(np.nanargmax(cross))
    return {
        "hours": len(both),
        "ratio": float((both["indoor"] / both["outdoor"]).median()),   # typical indoor / outdoor
        "difference": float((both["indoor"] - both["outdoor"]).median()),   # typical indoor - outdoor
        "difference_spread": float((both["indoor"] - both["outdoor"]).std()),   # how much that difference varies
        "correlation": float(cross[0]),
        "cross_lags_h": list(range(max_lag + 1)),
        "cross": [float(c) for c in cross],
        "best_lag_h": best,
        "best_correlation": float(cross[best]),
        "granger_out_to_in": granger(both, "outdoor", "indoor"),   # does outdoor help predict indoor?
        "granger_in_to_out": granger(both, "indoor", "outdoor"),   # the reverse, as a sanity check
        "points": [[float(o), float(i)] for o, i in zip(both["outdoor"], both["indoor"])],
    }

#_________________Patterns_____________________

# the four parts of the day used for the time-of-day comparison
DAY_PARTS = ["night", "morning", "afternoon", "evening"]   # 0-6, 6-12, 12-18, 18-24 h
PATTERN_METRICS = ["pm25", "pm10", "co2", "temp", "rh", "pressure", "voc", "nox"]

# patterns over the day and between measurements; hourly is a table of hourly averages
def patterns(hourly, metric):
    values = hourly[metric].dropna()
    hours = values.index.hour

    # one-way ANOVA: do the four parts of the day have different averages?
    part = pd.cut(hours, [0, 6, 12, 18, 24], right=False, labels=DAY_PARTS)
    groups = [values[part == name].to_numpy() for name in DAY_PARTS]
    f_stat, p_anova = stats.f_oneway(*groups)
    _, p_kruskal = stats.kruskal(*groups)        # the same question without assuming normal data
    # eta squared: share of all the variation explained by time of day (0 to 1)
    eta2 = sum(len(g) * (g.mean() - values.mean()) ** 2 for g in groups) / ((values - values.mean()) ** 2).sum()

    profile = values.groupby(hours).mean()       # average for each hour of the day
    weekend = values.index.dayofweek >= 5
    corr = hourly[PATTERN_METRICS].corr()        # how strongly each pair moves together (-1 to +1)

    # is the particle-humidity link just occupancy? Partial correlation of PM2.5 and humidity with CO2
    # (a sign someone is in the room) held constant: r_xy.z = (r_xy - r_xz r_yz) / sqrt((1 - r_xz^2)(1 - r_yz^2))
    r_xy, r_xz, r_yz = corr.loc["pm25", "rh"], corr.loc["pm25", "co2"], corr.loc["rh", "co2"]
    pm_rh_partial = (r_xy - r_xz * r_yz) / np.sqrt((1 - r_xz ** 2) * (1 - r_yz ** 2))

    return {
        "hours_used": len(values),
        "profile_hour": [int(h) for h in profile.index],
        "profile": [float(v) for v in profile.values],
        "peak_hour": int(profile.idxmax()),
        "low_hour": int(profile.idxmin()),
        "part_means": {name: float(g.mean()) for name, g in zip(DAY_PARTS, groups)},
        "anova_f": float(f_stat),
        "anova_p": float(p_anova),
        "kruskal_p": float(p_kruskal),
        "eta2": float(eta2),
        "weekday_mean": float(values[~weekend].mean()),
        "weekend_mean": float(values[weekend].mean()),
        "corr_names": PATTERN_METRICS,
        # a value that never changes has no correlation (NaN), sent as null
        "corr": [[round(float(c), 2) if pd.notna(c) else None for c in row] for row in corr.values],
        "pm_rh": round(float(r_xy), 2) if pd.notna(r_xy) else None,
        "pm_rh_without_co2": round(float(pm_rh_partial), 2) if pd.notna(pm_rh_partial) else None,
    }

#_________________Ventilation__________________

# the shape CO2 follows when a room empties: it falls towards a background level
# background + (start - background) * e^(-t / tau)
def decay_curve(t, background, start, tau):
    return background + (start - background) * np.exp(-t / tau)

# finds every time CO2 fell steadily (the room emptying) and measures how fast it cleared
# co2 must be 1-minute data; returns one row per decay, with its time constant tau in minutes
def find_decays(co2, min_minutes=45, min_drop=150, min_fit=0.98):
    smooth = median_filter(co2)                                  # remove one-off glitches
    falling = smooth.diff().rolling(10, min_periods=5).mean() < -1.0   # falling > 1 ppm/min over 10 min
    runs = (falling != falling.shift()).cumsum()                 # number each run of falling / not falling

    decays = []
    for _, run in falling.groupby(runs):
        if not run.iloc[0]:
            continue                                             # this run isn't a fall
        window = smooth[run.index[0] - pd.Timedelta("10min"): run.index[-1]]
        if window.isna().sum() > 5:
            continue                                             # too much missing data to trust
        segment = window.dropna()
        if len(segment) == 0:
            continue
        segment = segment[segment.idxmax():]                     # start the fit at the peak
        drop = segment.iloc[0] - segment.iloc[-1]
        if len(segment) < min_minutes or drop < min_drop:
            continue                                             # too short or too small to fit reliably

        t = (segment.index - segment.index[0]).total_seconds().to_numpy() / 60   # minutes since the peak
        try:
            (background, start, tau), _ = curve_fit(
                decay_curve, t, segment.values,
                p0=[segment.min() - 50, segment.iloc[0], 40],        # starting guesses
                bounds=([300, 0, 2], [segment.min(), 3000, 600]))    # sensible limits
        except RuntimeError:
            continue                                             # the fit didn't converge

        # R² (0 to 1): how well the curve matches the data
        fitted = decay_curve(t, background, start, tau)
        r2 = 1 - ((segment.values - fitted) ** 2).sum() / ((segment.values - segment.mean()) ** 2).sum()
        if r2 < min_fit:
            continue                                             # not a clean decay (e.g. someone came back)

        decays.append({
            "start": int(segment.index[0].timestamp()),
            "minutes": len(segment),
            "start_ppm": round(float(segment.iloc[0])),
            "end_ppm": round(float(segment.iloc[-1])),
            "background_ppm": round(float(background)),
            "tau_min": round(float(tau), 1),
            "r2": round(float(r2), 3),
        })
    return pd.DataFrame(decays)

# minutes until a falling value drops below the threshold, if the room is left empty
def time_until_clear(current, threshold, background, tau):
    if current <= threshold:
        return 0
    if threshold <= background:
        return None                                              # it would never get that low
    return tau * np.log((current - background) / (threshold - background))

#_________________Personalisation______________

EVENT_GAP = 30 * 60      # presses within 30 minutes of an event's first press belong to that event

# groups presses into events, so pressing repeatedly can't make a result look more certain than it is;
# returns the time of each event's first press
def event_starts(presses):
    starts = []
    for t in sorted(presses):
        if not starts or t - starts[-1] > EVENT_GAP:
            starts.append(t)
    return starts

FEEDBACK_LABEL = "Feels bad"               # saved when the user presses the button or taps "Air feels bad"
RESET_LABEL = "Reset personalisation"      # presses before the latest one of these are ignored
PERSONAL_METRICS = ["co2", "pm25", "pm10", "voc"]
MIN_PRESSES = 3          # fewer presses than this can't be tested meaningfully
PRIOR_WEIGHT = 5         # how much the usual level counts, as if it were backed by 5 events of its own
ALPHA = 0.05 / len(PERSONAL_METRICS)       # 5% significance, Bonferroni-corrected for testing 4 values
DEVICE_WARN = {"co2": 800, "pm25": 12, "pm10": 36}   # the device's default amber levels (80% of the limits)

# learns personal warning levels from the user's "air feels bad" presses, using a hypothesis test
# minutes: 1-minute data covering the presses and the weeks before; presses: timestamps from load_feedback
#
# for each value: H0 = the air before a press is no different from normal for this room,
#                 H1 = it is higher. Tested with a one-sided Mann-Whitney U test
#                 (compares ranks, so it doesn't assume normal data and isn't thrown by one extreme value)
# only a value whose test is significant gets a personal level. It moves part of the way from the
# usual level towards the median at the presses (half the times the user said it felt bad, it was
# at least this high). How far it moves depends on the evidence: a weighted average, as in Bayesian
# updating, where the usual level counts as PRIOR_WEIGHT events and the user's presses as n events:
#   new level = usual + n / (n + PRIOR_WEIGHT) * (median at presses - usual)
# so 3 events move it 38% of the way, 10 events 67%, and it never quite reaches the median
def personalise(minutes, presses, calibration, window=10):
    c = calibration
    defaults = {"co2": c["co2_usual_high"], "pm25": c["pm25_unusual"],
                "pm10": c["pm10_unusual"], "voc": c["voc_unusual"]}

    press_times = [pd.to_datetime(t, unit="s") for t in event_starts(presses)]

    # the air in the 10 minutes before each press
    at_press = pd.DataFrame([minutes.loc[t - pd.Timedelta(minutes=window): t, PERSONAL_METRICS].mean()
                             for t in press_times], index=press_times, columns=PERSONAL_METRICS)
    at_press = at_press.dropna(how="all")       # presses with no readings around them can't be used

    # normal air: one 10-minute average per hour (spaced out, so neighbouring samples are less alike),
    # leaving out the hour around each press
    blocks = minutes[PERSONAL_METRICS].resample(f"{window}min").mean()
    baseline = blocks[blocks.index.minute < window]
    for t in press_times:
        baseline = baseline[(baseline.index < t - pd.Timedelta("1h")) | (baseline.index > t + pd.Timedelta("1h"))]

    tests, limits, device_limits = {}, {}, {}
    for m in PERSONAL_METRICS:
        pressed = at_press[m].dropna()
        normal = baseline[m].dropna()
        if len(pressed) < MIN_PRESSES or len(normal) < 24:   # need at least 3 events and a day of normal air
            continue
        u, p = stats.mannwhitneyu(pressed, normal, alternative="greater")
        significant = bool(p < ALPHA)
        level = float(pressed.median())
        weight = len(pressed) / (len(pressed) + PRIOR_WEIGHT)   # share of the way to move
        tests[m] = {
            "presses": len(pressed),
            "median_at_press": round(level, 1),
            "median_normal": round(float(normal.median()), 1),
            "p": float(p),
            # chance that the air at a random press is worse than at a random normal time (0.5 = no difference)
            "prob_higher": round(float(u / (len(pressed) * len(normal))), 2),
            "significant": significant,
            "weight": round(weight, 2),
        }
        # personal levels can only be stricter (lower) than the usual ones, never looser
        if significant and level < defaults[m]:
            limits[m] = round(defaults[m] + weight * (level - defaults[m]), 1)
        if significant and m in DEVICE_WARN and level < DEVICE_WARN[m]:
            device_limits[m] = round(DEVICE_WARN[m] + weight * (level - DEVICE_WARN[m]), 1)

    return {"presses": len(presses), "events": len(press_times), "min_presses": MIN_PRESSES,
            "alpha": ALPHA, "tests": tests,
            "defaults": {m: round(v, 1) for m, v in defaults.items()},
            "limits": limits, "device_limits": device_limits}

# presses in the current event: counts up while presses are still joining the latest event,
# and goes back to 0 once 30 minutes have passed, when the next press would start a new event
def current_event(presses):
    starts = event_starts(presses)
    if not starts or time.time() - starts[-1] > EVENT_GAP:
        return {"current_presses": 0, "next_event": None}
    return {"current_presses": sum(1 for t in presses if t >= starts[-1]), "next_event": starts[-1] + EVENT_GAP}

# a copy of the calibration with the personal levels in place of "usual for this room"
def apply_personal(calibration, personal):
    c = dict(calibration)
    keys = {"co2": "co2_usual_high", "pm25": "pm25_unusual", "pm10": "pm10_unusual", "voc": "voc_unusual"}
    for m, level in personal["limits"].items():
        c[keys[m]] = level
    c["personal"] = list(personal["limits"])
    return c

#_________________Air status___________________

# limits from guidelines: above "poor" is a health concern, outside "comfort" is uncomfortable
CO2_LIMIT = 1000            # ppm, common ventilation guideline
PM25_LIMIT = 15             # µg/m³, WHO 24-hour guideline (checked against a 1-hour average)
PM10_LIMIT = 45             # µg/m³, WHO 24-hour guideline (checked against a 1-hour average)
TEMP_COMFORT = (18, 24)     # °C
RH_COMFORT = (40, 60)       # %

# learns from past data: how fast the room clears, and what's usual for this room
# minutes must be 1-minute data (from load_minutes) covering a few days or more
def calibrate(minutes):
    co2 = minutes["co2"]
    decays = find_decays(co2)
    calibration = {
        "decays": decays,
        "co2_typical": float(co2.median()),            # half the time it's below this
        "co2_usual_high": float(co2.quantile(0.75)),   # three quarters of the time it's below this
        # "unusual for you": higher than 95% of past readings (never below the sensor's normal level)
        "pm25_unusual": float(minutes["pm25"].quantile(0.95)),
        "pm10_unusual": float(minutes["pm10"].quantile(0.95)),
        "voc_unusual": max(float(minutes["voc"].quantile(0.95)), 150),   # VOC index: 100 = normal
        "nox_unusual": max(float(minutes["nox"].quantile(0.95)), 1),     # NOx index: 1 = normal
        "tau_min": None,
        "background_ppm": None,
    }
    if not decays.empty:
        calibration["tau_min"] = float(decays["tau_min"].median())               # typical time constant
        calibration["background_ppm"] = float(decays["background_ppm"].median()) # level it settles towards when empty
    return calibration

# judges the current CO2 against the guideline and the room's own history,
# and estimates how long it would take to return to normal if the room were left empty
def co2_status(current, calibration):
    usual_high = calibration["co2_usual_high"]
    if current > CO2_LIMIT:
        state = "poor"           # above the ventilation guideline
    elif current > usual_high:
        state = "elevated"       # within the guideline, but higher than usual for this room
    else:
        state = "normal"

    tau = calibration["tau_min"]
    background = calibration["background_ppm"]
    to_limit = to_usual = None
    if tau is not None:
        if current > CO2_LIMIT:
            to_limit = time_until_clear(current, CO2_LIMIT, background, tau)
        if current > usual_high:
            to_usual = time_until_clear(current, usual_high, background, tau)

    return {
        "state": state,
        "current_ppm": round(current),
        "health_limit_ppm": CO2_LIMIT,
        "usual_high_ppm": round(usual_high),
        "typical_ppm": round(calibration["co2_typical"]),
        "minutes_to_limit": round(to_limit) if to_limit is not None else None,
        "minutes_to_usual": round(to_usual) if to_usual is not None else None,
    }

# one row of the status table: a value, its state, and a short reason
def judge(name, value, unit, state, reason):
    return {"name": name, "value": round(value, 1), "unit": unit, "state": state, "reason": reason}

# judges every measurement; recent must be 1-minute data covering at least the last hour
def air_status(recent, calibration):
    last5 = recent.iloc[-5:].mean()     # 5-minute averages, for values that matter right away
    last60 = recent.mean()              # 1-hour averages, for particles (guidelines are long-term)
    c = calibration
    rows = []
    personal = c.get("personal", [])

    # the reason shown when a value is above the "unusual" level
    def unusual_reason(key):
        return "above your personal level" if key in personal else "higher than usual for this room"

    if pd.notna(last5["co2"]):
        co2 = co2_status(last5["co2"], c)
        reason = {"poor": "above the 1000 ppm guideline",
                  "elevated": unusual_reason("co2"),
                  "normal": "fine"}[co2["state"]]
        rows.append(judge("CO2", last5["co2"], "ppm", co2["state"], reason))
    else:
        co2 = None

    for name, key, limit, unusual in [("PM2.5", "pm25", PM25_LIMIT, c["pm25_unusual"]),
                                      ("PM10", "pm10", PM10_LIMIT, c["pm10_unusual"])]:
        value = last60[key]
        if pd.isna(value):
            continue
        if value > limit:
            rows.append(judge(name, value, "µg/m³ (1 h)", "poor", f"above the WHO {limit} µg/m³ guideline"))
        elif value > unusual:
            rows.append(judge(name, value, "µg/m³ (1 h)", "elevated", unusual_reason(key)))
        else:
            rows.append(judge(name, value, "µg/m³ (1 h)", "normal", "fine"))

    for name, key, base in [("VOC index", "voc", 100), ("NOx index", "nox", 1)]:
        value = last5[key]
        if pd.isna(value):
            continue
        if value > c[key + "_unusual"]:
            reason = unusual_reason(key) if key in personal else "higher than usual for this room (e.g. cooking, cleaning products)"
            rows.append(judge(name, value, "", "elevated", reason))
        else:
            rows.append(judge(name, value, "", "normal", f"fine ({base} = this sensor's normal level)"))

    for name, key, unit, (low, high), words in [("Temperature", "temp", "°C", TEMP_COMFORT, ("cold", "warm")),
                                                ("Humidity", "rh", "%", RH_COMFORT, ("dry", "humid"))]:
        value = last5[key]
        if pd.isna(value):
            continue
        if value < low:
            rows.append(judge(name, value, unit, "elevated", f"{words[0]} (comfortable is {low}–{high} {unit})"))
        elif value > high:
            rows.append(judge(name, value, unit, "elevated", f"{words[1]} (comfortable is {low}–{high} {unit})"))
        else:
            rows.append(judge(name, value, unit, "normal", "comfortable"))

    # the overall state is the worst of them; the headline names what's causing it
    order = {"normal": 0, "elevated": 1, "poor": 2}
    overall = max((row["state"] for row in rows), key=lambda s: order[s], default="normal")
    causes = [row["name"] for row in rows if row["state"] == overall and overall != "normal"]
    return {"overall": overall, "causes": causes, "metrics": rows, "co2": co2}