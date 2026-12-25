"""The measurement itself, the checks that can reveal a fault, and their false-alarm guarantee.

A check turns raw spectra into one number, larger = more suspicious. The numbers are not compared with hand-made
thresholds but with the same check on healthy sessions (split conformal p-values), so the false-alarm rate is bounded
for any distribution of the scores, as long as future healthy sessions resemble the calibration ones.
"""
import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.optimize import curve_fit

from .instrument import AXIS, REFERENCE

SECONDS, FRAMES = 10.0, 4
PASSIVE = ("dark_structure", "frames_identical", "frame_trend")
ACTIVE = ("reference_position", "reference_height", "linearity", "laser_off_structure")
MEANING = {  # what a raised check says to an operator
    "dark_structure": "the dark measurement contains structure that a dark should not have",
    "frames_identical": "repeated frames of the sample do not differ by the usual noise",
    "frame_trend": "the band height of the sample changes steadily from frame to frame",
    "reference_position": "the bands of the reference standard are not at their known positions",
    "reference_height": "the bands of the reference standard do not have their known heights",
    "linearity": "the height in counts per second depends on the exposure",
    "laser_off_structure": "there are bands although the laser is off",
}


def _peak(x, height, position, sigma, level, slope):
    return height * np.exp(-0.5 * ((x - position) / sigma) ** 2) + level + slope * (x - x.mean())


def fit_band(rate, near=None):
    """Position and height of the strongest band, or of the band next to `near`. Returns (nan, nan) if the fit fails."""
    flat = rate - median_filter(rate, 61)
    smooth = uniform_filter1d(flat, 3)
    if near is None:
        centre = int(np.argmax(smooth[5:-5])) + 5
    else:
        window = np.flatnonzero(np.abs(AXIS - near) < 15)
        centre = int(window[np.argmax(smooth[window])])
    part = slice(max(centre - 12, 0), centre + 13)
    x, y = AXIS[part], rate[part]
    start = [max(smooth[centre], 1e-3), AXIS[centre], 6.0, np.median(y), 0.0]
    try:
        best, _ = curve_fit(_peak, x, y, p0=start, maxfev=2000,
                            bounds=([0, x[0], 2, -np.inf, -np.inf], [np.inf, x[-1], 20, np.inf, np.inf]))
    except (RuntimeError, ValueError):
        return np.nan, np.nan
    return best[1], best[0]


def structure(spectrum):
    """How strongly the largest narrow feature stands out from the pixel-to-pixel noise."""
    flat = spectrum - median_filter(spectrum, 61)
    noise = 1.4826 * np.median(np.abs(flat - np.median(flat))) + 1e-9
    return float(np.max(uniform_filter1d(flat, 5)) / noise)


def measure(device):
    """The standard procedure: dark, then sample. Returns the raw frames and the reported result."""
    dark = device.measure_dark(SECONDS, FRAMES)
    sample = device.measure_sample(SECONDS, FRAMES)
    rate = (np.median(sample, axis=0) - np.median(dark, axis=0)) / SECONDS
    position, height = fit_band(rate)
    return {"dark": dark, "sample": sample, "rate": rate, "position": position, "height": height}


def passive_scores(result):
    """Checks that need no further measurement."""
    dark, sample = result["dark"], result["sample"]
    change = np.median(np.abs(np.diff(sample, axis=0)))
    level = np.median(dark, axis=0)
    heights = [fit_band((frame - level) / SECONDS, result["position"])[1] for frame in sample] \
        if np.isfinite(result["position"]) else [np.nan]
    trend = np.polyfit(np.arange(len(heights)), heights, 1)[0] / np.mean(heights) if np.all(np.isfinite(heights)) else 1.0
    return {"dark_structure": structure(level), "frames_identical": -float(change), "frame_trend": abs(float(trend))}


def active_scores(device, result):
    """Checks that need a control measurement."""
    level = np.median(result["dark"], axis=0)
    reference = (np.median(device.measure_reference(SECONDS, FRAMES), axis=0) - level) / SECONDS
    found = np.array([fit_band(reference, position) for position, _, _ in REFERENCE])
    known = np.array([(position, height) for position, height, _ in REFERENCE])
    offset = np.median(found[:, 0] - known[:, 0])
    ratio = np.median(found[:, 1] / known[:, 1])

    # The same sample at a quarter of the time: a linear instrument gives the same rate
    short_time = SECONDS / 4
    short_dark = np.median(device.measure_dark(short_time, 2), axis=0)
    short = (np.median(device.measure_sample(short_time, 2), axis=0) - short_dark) / short_time
    short_height = fit_band(short, result["position"])[1] if np.isfinite(result["position"]) else np.nan

    off = np.median(device.measure_laser_off(SECONDS, FRAMES), axis=0)
    fresh_dark = np.median(device.measure_dark(SECONDS, FRAMES), axis=0)
    scores = {"reference_position": abs(offset), "reference_height": abs(ratio - 1),
              "linearity": abs(short_height / result["height"] - 1) if result["height"] else np.nan,
              "laser_off_structure": structure(off - fresh_dark)}
    # A check that could not be computed is itself suspicious
    return {name: float(score) if np.isfinite(score) else np.inf for name, score in scores.items()}


class ConformalAlarm:
    """Raise an alarm when any check is unusual among healthy sessions; P(false alarm) <= alpha for all checks together."""

    def __init__(self, healthy, checks, alpha=0.05):
        self.checks, self.alpha = tuple(checks), alpha
        self.sorted = {c: np.sort([session[c] for session in healthy]) for c in self.checks}
        if 1 / (len(healthy) + 1) > alpha / len(self.checks):
            raise ValueError("too few healthy sessions for this alpha")

    def p_values(self, scores):
        return {c: (1 + len(v) - np.searchsorted(v, scores[c], side="left")) / (len(v) + 1)
                for c, v in self.sorted.items()}

    def raised_by(self, scores):
        """Names of the checks that raise the alarm (Bonferroni over the checks used)."""
        return [c for c, p in self.p_values(scores).items() if p <= self.alpha / len(self.checks)]
