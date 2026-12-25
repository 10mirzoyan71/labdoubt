"""A simulated spectrometer that can fail silently.

Every call returns a normal-looking spectrum and no error, whatever is wrong with the instrument. The numbers are
generic values for a compact CCD spectrometer with a laser; they do not describe a particular device.

Units: positions in cm-1, signals in counts, rates in counts per second.
"""
from dataclasses import dataclass, field

import numpy as np

PIXELS = 1024
AXIS = np.linspace(200.0, 2900.0, PIXELS)
OFFSET = 400.0
DARK_RATE = 20.0
READ_NOISE = 3.0
ELECTRONS_PER_COUNT = 4.0
FULL_SCALE = 65535.0
COSMIC_RAYS_PER_SECOND = 0.01

REFERENCE = [(520.0, 300.0, 5.0), (1001.0, 450.0, 5.0), (1602.0, 250.0, 6.0), (2450.0, 200.0, 7.0)]
LAMP_LINES = (763.0, 1340.0, 2105.0)

FAULTS = {
    "contaminated_dark": "the laser was still on while the dark was measured",
    "axis_shift": "the wavelength calibration has moved",
    "power_drop": "the laser is weaker than its display says",
    "compression": "the detector responds less than linearly at high signal",
    "frozen_buffer": "the software returns an old spectrum of another sample",
    "exposure_ignored": "the detector always integrates for 1 s, whatever time is requested",
    "ambient_light": "lamp light reaches the detector together with the signal",
    "photodamage": "the laser destroys the sample during the measurement",
}


@dataclass
class Sample:
    """Bands as (position, height in counts/s, sigma) on a sloping background; the first band is the strongest."""
    bands: list
    background: float
    slope: float

    @classmethod
    def random(cls, rng):
        count, positions = rng.integers(3, 7), []
        while len(positions) < count:
            p = rng.uniform(350, 2750)
            if all(abs(p - q) > 80 for q in positions):
                positions.append(p)
        top = np.exp(rng.uniform(np.log(150), np.log(600)))
        heights = [top] + list(top * rng.uniform(0.15, 0.75, len(positions) - 1))
        bands = [(p, h, rng.uniform(4, 9)) for p, h in zip(positions, heights)]
        return cls(bands, rng.uniform(20, 200), rng.uniform(-0.5, 0.5))

    def rate(self, shift=0.0):
        x = (AXIS - AXIS.mean()) / np.ptp(AXIS)
        return self.background * (1 + self.slope * x) + band_sum(self.bands, shift)


def band_sum(bands, shift=0.0):
    return sum(h * np.exp(-0.5 * ((AXIS - p - shift) / s) ** 2) for p, h, s in bands)


@dataclass
class Spectrometer:
    """One session with one sample. fault=None is a healthy instrument with ordinary session-to-session variation.

    size is the severity of the fault, drawn at random if not given (see `ranges` below for its meaning and range).
    """
    rng: np.random.Generator
    sample: Sample
    fault: str | None = None
    size: float | None = None
    laser_seconds: float = field(init=False, default=0.0)
    time_spent: float = field(init=False, default=0.0)

    def __post_init__(self):
        if self.fault is not None and self.fault not in FAULTS:
            raise ValueError(f"unknown fault: {self.fault}")
        rng = self.rng
        self.shift = rng.normal(0, 0.3)
        self.power = rng.normal(1, 0.02)
        self.dark_rate = rng.normal(DARK_RATE, 1.0) + rng.normal(0, 0.5, PIXELS)
        self.linear_limit = 2e6
        self.lamp = rng.exponential(0.3)
        ranges = {"contaminated_dark": (0.3, 1.0), "axis_shift": (2.5, 6.0), "power_drop": (0.5, 0.85),
                  "compression": (0.12, 0.35), "ambient_light": (1.2, 2.5), "photodamage": (15.0, 60.0)}
        if self.fault in ranges and self.size is None:
            self.size = rng.uniform(*ranges[self.fault])
        if self.fault == "axis_shift":
            self.shift += self.size * rng.choice([-1, 1])
        elif self.fault == "power_drop":
            self.power *= self.size
        elif self.fault == "compression":
            # size = fraction of the strongest band lost in a 10 s exposure
            self.linear_limit = 10 * self.sample.bands[0][1] * (1 - self.size) / self.size
        elif self.fault == "ambient_light":
            self.lamp = self.size * self.sample.bands[0][1]
        elif self.fault == "frozen_buffer":
            old = Sample.random(rng)
            self.frozen = self._frame(old.rate(self.shift) * self.power, 10.0)

    def _frame(self, light, seconds):
        """Detector: linear response, dark current, shot noise, read noise, cosmic rays, 16-bit digitisation."""
        signal = light * seconds
        signal = signal / (1 + signal / self.linear_limit)
        electrons = np.maximum(signal + self.dark_rate * seconds, 0) * ELECTRONS_PER_COUNT
        counts = self.rng.poisson(electrons) / ELECTRONS_PER_COUNT
        counts = counts + OFFSET + self.rng.normal(0, READ_NOISE, PIXELS)
        for _ in range(self.rng.poisson(COSMIC_RAYS_PER_SECOND * seconds)):
            counts[self.rng.integers(PIXELS)] += self.rng.exponential(500)
        return np.clip(np.round(counts), 0, FULL_SCALE)

    def _lamp_light(self):
        return self.lamp * band_sum([(p, w, 3.5) for p, w in zip(LAMP_LINES, (1.0, 0.6, 0.35))])

    def _measure(self, kind, seconds, frames):
        if not 0.1 <= seconds <= 60 or not 1 <= frames <= 20:
            raise ValueError("seconds must be 0.1..60 and frames 1..20")
        real_seconds = 1.0 if self.fault == "exposure_ignored" else seconds
        result = []
        for _ in range(frames):
            self.time_spent += seconds
            alive = np.exp(-self.laser_seconds / self.size) if self.fault == "photodamage" else 1.0
            laser_light = self.sample.rate(self.shift) * self.power * alive
            if kind == "sample":
                if self.fault == "frozen_buffer":
                    result.append(self.frozen.copy())
                    continue
                light = laser_light + self._lamp_light()
                self.laser_seconds += real_seconds
            elif kind == "dark":
                light = laser_light * self.size if self.fault == "contaminated_dark" else np.zeros(PIXELS)
            elif kind == "laser_off":
                light = self._lamp_light()
            else:  # the reference standard is measured in the closed holder, so lamp light does not reach it
                light = band_sum(REFERENCE, self.shift) * self.power
            result.append(self._frame(light, real_seconds))
        return np.array(result)

    def measure_sample(self, seconds, frames):
        """Laser on, sample in place. Returns frames x pixels, raw counts."""
        return self._measure("sample", seconds, frames)

    def measure_dark(self, seconds, frames):
        """Entrance closed: detector offset and dark current only."""
        return self._measure("dark", seconds, frames)

    def measure_laser_off(self, seconds, frames):
        """Sample in place, laser off: shows light that does not come from the laser."""
        return self._measure("laser_off", seconds, frames)

    def measure_reference(self, seconds, frames):
        """A standard with known band positions and heights (REFERENCE)."""
        return self._measure("reference", seconds, frames)
