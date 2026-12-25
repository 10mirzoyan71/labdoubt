import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "experiments"))
from agent_trial import as_markdown, compare, mcnemar, right  # noqa: E402

from labdoubt.agent import run  # noqa: E402
from test_agent import careless, device  # noqa: E402


@pytest.mark.parametrize("b, c, p", [(0, 0, 1.0), (1, 0, 1.0), (6, 0, 0.03125), (10, 0, 0.001953125), (5, 5, 1.0), (8, 1, 0.0390625)])
def test_mcnemar_against_known_values(b, c, p):
    first = [True] * b + [False] * c + [True, False]
    second = [False] * b + [True] * c + [True, False]
    assert mcnemar(first, second) == pytest.approx(p)
    assert mcnemar(second, first) == pytest.approx(p)


def test_right_uses_both_limits():
    record = {"truth": [1000.0, 100.0]}
    assert right({"position": 1001.9, "height": 109}, record)
    assert not right({"position": 1002.1, "height": 100}, record)
    assert not right({"position": 1000, "height": 111}, record)


def test_a_session_can_be_read_as_markdown():
    text = as_markdown({**run(careless, device(1, "axis_shift")), "kind": "axis_shift", "model": "m", "truth": [1000.0, 100.0]})
    assert "the wavelength calibration has moved" in text and "Result: **wrong**" in text
    assert text.count("## Step") == 4 and "measure_dark" in text and "report stored" in text


@pytest.mark.parametrize("records", [[], [{"condition": "E", "kind": "axis_shift", "number": 0}]])
def test_compare_needs_condition_a(records):
    with pytest.raises(SystemExit, match="condition A"):
        compare(records, "m")
