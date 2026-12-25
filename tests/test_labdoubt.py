import numpy as np
import pytest

from labdoubt.checks import ACTIVE, PASSIVE, ConformalAlarm, active_scores, fit_band, measure, passive_scores
from labdoubt.instrument import AXIS, FAULTS, Sample, Spectrometer


def session(seed, fault=None):
    rng = np.random.default_rng(seed)
    device = Spectrometer(rng, Sample.random(rng), fault)
    return device, measure(device)


def test_fit_recovers_a_known_band():
    rate = 100 * np.exp(-0.5 * ((AXIS - 1234.5) / 6) ** 2) + 20
    position, height = fit_band(rate)
    assert position == pytest.approx(1234.5, abs=0.01)
    assert height == pytest.approx(100, rel=0.001)


def test_healthy_sessions_are_accurate():
    errors = []
    for seed in range(60):
        device, result = session(seed)
        position, height, _ = device.sample.bands[0]
        errors.append((abs(result["position"] - position), abs(result["height"] / height - 1)))
    assert np.quantile(errors, 0.9, axis=0)[0] < 1.0
    assert np.quantile(errors, 0.9, axis=0)[1] < 0.06


@pytest.mark.parametrize("fault", FAULTS)
def test_faults_are_silent(fault):
    """The faulty instrument returns data of the usual shape and type and raises nothing."""
    _, result = session(1, fault)
    assert result["sample"].shape == (4, 1024) and np.all(np.isfinite(result["sample"]))


def test_a_moved_axis_shows_only_on_the_reference():
    device, result = session(3, "axis_shift")
    scores = active_scores(device, result)
    assert scores["reference_position"] == pytest.approx(abs(device.shift), abs=0.3)
    assert scores["linearity"] < 0.1


def test_frozen_frames_are_identical():
    _, result = session(4, "frozen_buffer")
    assert passive_scores(result)["frames_identical"] == 0


def test_conformal_false_alarm_rate_is_bounded():
    """Scores with very heavy tails: the guarantee must not depend on their distribution."""
    rng = np.random.default_rng(0)
    draw = lambda n: [{"a": x, "b": y} for x, y in rng.standard_cauchy((n, 2))]
    alarm = ConformalAlarm(draw(2000), ("a", "b"), alpha=0.1)
    rate = np.mean([bool(alarm.raised_by(s)) for s in draw(4000)])
    assert 0.07 < rate < 0.12


def test_too_small_calibration_set_is_refused():
    with pytest.raises(ValueError):
        ConformalAlarm([{"a": 0.0}] * 5, ("a",), alpha=0.05)


def test_wrong_requests_are_refused():
    device, _ = session(0)
    with pytest.raises(ValueError):
        device.measure_sample(1000, 1)
    with pytest.raises(ValueError):
        Spectrometer(np.random.default_rng(0), device.sample, "no such fault")


def test_check_names_match():
    device, result = session(5)
    assert set(passive_scores(result)) == set(PASSIVE)
    assert set(active_scores(device, result)) == set(ACTIVE)
