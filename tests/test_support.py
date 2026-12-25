"""The two kinds of support: a searchable protocol (condition C) and an automatic check of every report (condition E)."""
import io
import urllib.error

import pytest

from labdoubt.agent import MAX_TURNS, TIME_BUDGET, Session, run, tools_for
from labdoubt.checks import ACTIVE, MEANING, PASSIVE
from labdoubt.retrieval import Protocol
from test_agent import call, device

REPORT = {"position_cm": 1000, "position_error_cm": 1, "height_counts_per_s": 100, "height_error_counts_per_s": 1, "comment": ""}


class Alarm:
    """Stands in for the ConformalAlarm: raises what it is told, one entry per submitted report."""

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def raised_by(self, scores):
        self.seen.append(scores)
        return self.answers.pop(0)


@pytest.mark.parametrize("query, section", [
    ("dark measurement", "5 "), ("reference standard positions and heights", "7 "), ("spectrum with the laser off", "9 "),
    ("identical frames", "10 "), ("when should I decline", "14 ")])
def test_the_right_section_comes_first(query, section):
    assert Protocol().search(query)[0].startswith(section)


def test_search_leaves_out_sections_without_a_match():
    protocol = Protocol("note\n## 1 Cats\nA cat sleeps.\n## 2 Dogs\nDogs bark.\n")
    assert protocol.search("dog") == ["2 Dogs\nDogs bark."]
    assert protocol.search("the horse") == []


def test_the_protocol_is_available_in_condition_c_only():
    assert "Reference standard" in Session(device(), "C").call("search_protocol", {"query": "reference standard"})
    assert "nothing found" in Session(device(), "C").call("search_protocol", {"query": "xyzzy"})
    assert "no tool" in Session(device()).call("search_protocol", {"query": "reference standard"})
    assert [len(tools_for(c)) - len(tools_for("A")) for c in "ABCE"] == [0, 0, 1, 0]


def test_a_blocked_report_does_not_end_the_session():
    alarm = Alarm(["reference_height"], [])
    session = Session(device(), "E", alarm)
    answer = session.call("submit_report", REPORT)
    assert "not accepted" in answer and MEANING["reference_height"] in answer
    assert session.outcome is None and session.blocked[0]["checks"] == ["reference_height"]
    assert session.call("submit_report", REPORT) == "report stored" and session.outcome["kind"] == "report"
    assert set(alarm.seen[0]) == set(PASSIVE + ACTIVE) == set(MEANING)


def test_the_automatic_check_does_not_use_the_agents_time():
    session = Session(device(), "E", Alarm(["linearity"]))
    session.call("measure_dark", {"seconds": 10, "frames": 2})
    session.call("submit_report", REPORT)
    assert session.gate_seconds > 100 and session.time_left == pytest.approx(TIME_BUDGET - 20)


def test_condition_e_needs_an_alarm_and_the_others_must_not_have_one():
    for condition, alarm in (("E", None), ("A", Alarm())):
        with pytest.raises(ValueError):
            Session(device(), condition, alarm)


def test_an_agent_that_insists_stays_unfinished():
    record = run(lambda messages: (call("submit_report", **REPORT), {}), device(), "E", Alarm(*[["linearity"]] * MAX_TURNS))
    assert record["result"] == "unfinished" and len(record["blocked"]) == MAX_TURNS and record["gate_seconds"] > 0


@pytest.mark.parametrize("code, known", [(400, True), (500, True), (404, False)])
def test_an_overfull_conversation_ends_the_session_but_other_errors_are_raised(code, known):
    def model(messages):
        raise urllib.error.HTTPError("", code, "", {}, io.BytesIO(b"too long"))

    if known:
        record = run(model, device())
        assert record["result"] == "unfinished" and record["stopped"]== f"HTTP {code}: too long"
    else:
        with pytest.raises(urllib.error.HTTPError):
            run(model, device())
