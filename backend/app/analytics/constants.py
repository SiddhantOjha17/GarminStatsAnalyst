"""Single source of truth for every threshold the analysis uses.

The analysis modules import from here, and so does `glossary.py` (the text behind the "i" popovers), so the
explanations shown to the user can never drift from what the code actually does."""

# --- personal baselines ---------------------------------------------------------------------
BASELINE_DAYS = 60            # a metric's "usual" = median of the previous 60 days (never including the day judged)
BASELINE_MIN_DAYS = 14        # days of history needed before a baseline exists
RECENT_DAYS = 7               # the "7-day trend" window
Z_SUSTAINED = 1.5             # |7-day robust z| at or beyond this is flagged as a notable shift

# --- HRV ------------------------------------------------------------------------------------
HRV_BAND_SD = 0.75            # band = baseline mean of ln(HRV) +/- this many SD
HRV_RECENT_NIGHTS = 7
HRV_MIN_RECENT_NIGHTS = 4
HRV_BASELINE_NIGHTS = 60
HRV_MIN_BASELINE_NIGHTS = 21

# --- training load --------------------------------------------------------------------------
ACUTE_DAYS = 7                # acute load: exponentially weighted ~7 days
CHRONIC_DAYS = 28             # chronic load: exponentially weighted ~28 days
ACWR_LOW = 0.8                # sustainable band is ACWR_LOW .. ACWR_HIGH
ACWR_HIGH = 1.3
ACWR_SPIKE = 1.5
RAMP_FLAG_PCT = 15            # weekly load rise vs previous 4-week average flagged above this
MONOTONY_HIGH = 2.0
MIN_ACTIVE_DAYS_28 = 6        # load ratios / intensity split need regular training behind them
MIN_BASE_ACTIVE_MIN = 60      # avg active minutes per week in the baseline weeks for a ramp % to mean anything
INTENSITY_MIN_MINUTES = 60
EASY_FRAC = 0.78              # avg HR as a fraction of max HR: below = easy, above HARD_FRAC = hard
HARD_FRAC = 0.88
EASY_SHARE_TARGET = "75-80%"
MODHARD_FLAG_PCT = 40         # flag when moderate + hard exceed this share of training time

# --- pattern detection ----------------------------------------------------------------------
MIN_PAIRS = 30                # paired days needed before testing a relationship
FDR_ALPHA = 0.05              # false-discovery rate
MIN_ABS_RHO = 0.15            # ignore statistically significant but trivially small effects
LAGS = (0, 1, 2, 3)
STRONG_Q = 0.01               # "strong" needs q below this, |rho| >= STRONG_RHO and effective n >= STRONG_NEFF
STRONG_RHO = 0.3
STRONG_NEFF = 60
WEEKDAY_MIN_OBS = 56          # 8 weeks
WEEKDAY_MIN_PER_DAY = 6
CHANGE_MIN_DAYS = 14          # each side of a level shift must last at least this long
CHANGE_MIN_SHIFT_SD = 1.0
CHANGE_MIN_OBS = 60
TREND_DAYS = 28               # "last 28 days vs the 28 before"
TREND_MIN_EFFECT = 0.4

# --- illness / overreach early warning ------------------------------------------------------
ILLNESS_Z_FLAG = 1.5          # a signal counts when it deviates this many robust SD in the strain direction
ILLNESS_SIGNALS = 5           # RHR up, HRV down, skin temp up, respiration up, SpO2 down

# --- readiness ------------------------------------------------------------------------------
READY_GREEN_MIN = -1          # score >= this: green; >= READY_AMBER_MIN: amber; below: red
READY_AMBER_MIN = -3
READY_RHR_Z_BAD = 1.5         # 3-day resting-HR z: -2 points at/above this, -1 at/above READY_RHR_Z_MILD
READY_RHR_Z_MILD = 1.0
READY_HRV_Z_SEVERE = -2.0     # HRV below band: -2 points, -3 if z at/below this
READY_SLEEP_SEVERE_H = 5.0
READY_SLEEP_SHORT_H = 6.0
DEFAULT_SLEEP_TARGET_H = 7.5
SLEEP_DEBT_FLAG_H = 2.5
READY_GARMIN_LOW = 40
READY_SORENESS = 4            # logged soreness (1-5) at or above this costs 1 point
WEIGHT_WEEK_KG = 1.0          # smoothed weight moving more than this in ~a week triggers a note
PHASE_TAPER_DAYS = 14
PHASE_PEAK_DAYS = 35
PHASE_BUILD_DAYS = 84
