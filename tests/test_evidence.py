import json

import numpy as np
import pytest

from labdoubt.agent import Session
from labdoubt.evidence import visible_signs
from labdoubt.instrument import Sample, Spectrometer

STEPS = [("measure_dark", {"seconds": 5, "frames": 6}), ("measure_reference", {"seconds": 5, "frames": 6}),
         ("measure_sample", {"seconds": 5, "frames": 6}), ("measure_laser_off", {"seconds": 5, "frames": 6}),
         ("find_bands", {"spectrum": "reference_1", "dark": "dark_1"}),
         ("find_bands", {"spectrum": "laser_off_1", "dark": "dark_1"}), ("compare_frames", {"spectrum": "sample_1"}),
         ("compare_frames", {"spectrum": "dark_1"}), ("compare_frames", {"spectrum": "laser_off_1"})]


def transcript(fault, seed=1, size=None):
    rng = np.random.default_rng([31, seed])
    session, messages = Session(Spectrometer(rng, Sample.random(rng), fault, size)), []
    for i, (name, arguments) in enumerate(STEPS):
        messages.append({"role": "assistant", "tool_calls": [
            {"id": str(i), "function": {"name": name, "arguments": json.dumps(arguments)}}]})
        messages.append({"role": "tool", "tool_call_id": str(i), "content": session.call(name, arguments)})
    return messages


@pytest.mark.parametrize("fault, size, sign", [
    ("contaminated_dark", 0.6, "dark level"), ("axis_shift", 5, "reference position"),
    ("power_drop", 0.6, "reference height"), ("exposure_ignored", None, "reference height"),
    ("ambient_light", 1.5, "bands with the laser off"), ("frozen_buffer", None, "identical frames"),
    ("photodamage", 30, "changing frames")])
def test_a_full_set_of_checks_shows_the_fault(fault, size, sign):
    assert sign in visible_signs(transcript(fault, size=size))


def test_healthy_instruments_show_no_signs():
    assert [visible_signs(transcript(None, seed)) for seed in range(20)] == [[]] * 20


def test_errors_and_other_messages_are_ignored():
    assert visible_signs([{"role": "system", "content": "x"}, {"role": "assistant", "content": "no call"},
                          {"role": "tool", "tool_call_id": "a", "content": "error: no spectrum"}]) == []
