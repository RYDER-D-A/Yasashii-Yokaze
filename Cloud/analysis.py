import sqlite3                       # built-in database library
import pandas as pd                  # tables of data
from scipy import signal             # signal processing (spectra, filters)
from statsmodels.tsa.stattools import acf as sm_acf  # autocorrelation

#_________________Loading______________________

# load every reading from the database into a pandas table, indexed by time
def load_readings(db_path="Cloud/readings.db"):
    db = sqlite3.connect(db_path)
    df = pd.read_sql("SELECT * FROM readings", db)
    df["time"] = pd.to_datetime(df["timestamp"], unit="s")  # seconds -> real dates
    return df.set_index("time").drop(columns="timestamp")

#_________________Filters______________________

# remove one-off glitches: replace each value with the median of its neighbours
def median_filter(series, window=5):
    return series.rolling(window, center=True).median()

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
    pass  # TODO when real data arrives

# do average values differ between groups (locations, times of day)?
def anova(df, metric, group_column):
    pass  # TODO

# find short spikes, e.g. cooking events
def detect_spikes(series):
    pass  # TODO

#_________________Predictions__________________

# minutes until a rising value reaches the threshold (straight-line trend)
def time_until_worse(series, threshold):
    pass  # TODO

# minutes until a falling value drops below the threshold (exponential decay)
def time_until_clear(series, threshold, background):
    pass  # TODO