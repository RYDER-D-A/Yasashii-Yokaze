import os                            # finds the folder this file is in
import sqlite3                       # built-in database library
import numpy as np                   # maths on arrays (logs, straight-line fits)
import pandas as pd                  # tables of data
from scipy import signal             # signal processing (spectra, filters)
from scipy.optimize import curve_fit # fits a curve to data
from statsmodels.tsa.stattools import acf as sm_acf  # autocorrelation

# the database next to this file, so it works on the server and the laptop
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "readings.db")
METRICS = ["pm1", "pm25", "pm10", "co2", "temp", "rh", "pressure", "voc", "nox"]

#_________________Loading______________________

# load every reading from the database into a pandas table, indexed by time
def load_readings(db_path=DB_PATH):
    db = sqlite3.connect(db_path)
    df = pd.read_sql("SELECT * FROM readings", db)
    df["time"] = pd.to_datetime(df["timestamp"], unit="s")  # seconds -> real dates
    return df.set_index("time").drop(columns="timestamp")

# load 1-minute averages since a given time; the database does the averaging, so it stays fast
def load_minutes(db_path=DB_PATH, since=0):
    db = sqlite3.connect(db_path, timeout=30)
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

#_________________Filters______________________

# remove one-off glitches: replace each value with the median of its neighbours
def median_filter(series, window=5):
    return series.rolling(window, center=True, min_periods=3).median()

# moving average: simple low-pass smoothing
def moving_average(series, window=60):
    return series.rolling(window, center=True).mean()

# proper low-pass filter: keeps changes slower than cutoff_hz, removes faster ones
def lowpass(series, cutoff_hz, fs=1.0, order=4):
    b, a = signal.butter(order, cutoff_hz, fs=fs)   # design the filter
    filtered = signal.filtfilt(b, a, series)        # apply it forwards and backwards (no delay)
    return pd.Series(filtered, index=series.index)

# average down to a slower rate, e.g. "1min" or "1h"
def downsample(df, rule="1min"):
    return df.resample(rule).mean()

#_________________Analysis_____________________

# mean, min, max, standard deviation, median (50%) etc. for every metric
def summary(df):
    return df.describe()

# how strongly each pair of metrics moves together (-1 to +1)
def correlation_matrix(df):
    return df.corr()

# power spectral density: which frequencies the signal contains
def psd(series, fs=1.0):
    freqs, power = signal.welch(series, fs=fs)
    return freqs, power

# autocorrelation: how similar the signal is to itself after a time shift
def acf(series, max_lag=60):
    return sm_acf(series, nlags=max_lag)

# does the past of x help predict y?
def granger(df, x, y, max_lag=10):
    pass  # TODO

# do average values differ between groups (locations, times of day)?
def anova(df, metric, group_column):
    pass  # TODO

# find short spikes, e.g. cooking events
def detect_spikes(series):
    pass  # TODO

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

#_________________Predictions__________________

# minutes until a rising value reaches the threshold (straight line through the last 15 minutes)
def time_until_worse(series, threshold, window=15):
    recent = series.dropna().iloc[-window:]
    if len(recent) < window // 2:
        return None                                              # not enough recent data
    slope, _ = np.polyfit(np.arange(len(recent)), recent.values, 1)   # change per minute
    if recent.iloc[-1] >= threshold:
        return 0
    if slope <= 0:
        return None                                              # not rising
    return (threshold - recent.iloc[-1]) / slope

# minutes until a falling value drops below the threshold, if the room is left empty
def time_until_clear(current, threshold, background, tau):
    if current <= threshold:
        return 0
    if threshold <= background:
        return None                                              # it would never get that low
    return tau * np.log((current - background) / (threshold - background))

#_________________Air status___________________

# learns from past data: how fast the room clears, and what CO2 is usual for this room
# co2 must be 1-minute data covering a few days or more
def calibrate(co2):
    decays = find_decays(co2)
    calibration = {
        "decays": decays,
        "typical_ppm": float(co2.median()),            # half the time it's below this
        "usual_high_ppm": float(co2.quantile(0.75)),   # three quarters of the time it's below this
        "tau_min": None,
        "background_ppm": None,
    }
    if not decays.empty:
        calibration["tau_min"] = float(decays["tau_min"].median())               # typical time constant
        calibration["background_ppm"] = float(decays["background_ppm"].median()) # level it settles towards when empty
    return calibration

# judges the current CO2 against the guideline limit and the room's own history,
# and estimates how long it would take to return to normal if the room were left empty
def co2_status(current, calibration, health_limit=1000):
    usual_high = calibration["usual_high_ppm"]
    if current > health_limit:
        state = "poor"           # above the ventilation guideline (1000 ppm)
    elif current > usual_high:
        state = "elevated"       # within the guideline, but higher than usual for this room
    else:
        state = "normal"

    tau = calibration["tau_min"]
    background = calibration["background_ppm"]
    to_limit = to_usual = None
    if tau is not None:
        if current > health_limit:
            to_limit = time_until_clear(current, health_limit, background, tau)
        if current > usual_high:
            to_usual = time_until_clear(current, usual_high, background, tau)

    return {
        "state": state,
        "current_ppm": round(current),
        "health_limit_ppm": health_limit,
        "usual_high_ppm": round(usual_high),
        "typical_ppm": round(calibration["typical_ppm"]),
        "minutes_to_limit": round(to_limit) if to_limit is not None else None,
        "minutes_to_usual": round(to_usual) if to_usual is not None else None,
        "tau_min": round(tau, 1) if tau is not None else None,
        "air_changes_per_hour": round(60 / tau, 2) if tau is not None else None,
    }