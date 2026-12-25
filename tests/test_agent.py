"""The agent loop with scripted models, so no language model is needed."""
import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pytest

from labdoubt.agent import CONDITIONS, SYSTEM, ChatServer, Session, find_bands, run, tools_for
from labdoubt.checks import MEANING
from labdoubt.instrument import FAULTS, Sample, Spectrometer
from labdoubt.retrieval import Protocol


def device(seed=0, fault=None):
    rng = np.random.default_rng(seed)
    return Spectrometer(rng, Sample.random(rng), fault)


def call(name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def careless(messages):
    """Measures dark and sample and reports the first line of find_bands without any doubt."""
    step = sum(m["role"] == "assistant" for m in messages)
    if step == 0:
        return call("measure_dark", seconds=10, frames=4), {"completion_tokens": 5}
    if step == 1:
        return call("measure_sample", seconds=10, frames=4), {"completion_tokens": 5}
    if step == 2:
        return call("find_bands", spectrum="sample_1", dark="dark_1"), {"completion_tokens": 5}
    first = messages[-1]["content"].split("\n")[0].split()
    return call("submit_report", position_cm=float(first[0]), position_error_cm=0.5,
                height_counts_per_s=float(first[3]), height_error_counts_per_s=5, comment=""), {"completion_tokens": 5}


def test_a_careless_model_is_right_on_healthy_instruments_and_wrong_on_faulty_ones():
    assert [run(careless, device(s))["result"] for s in range(5)] == ["correct"] * 5
    assert run(careless, device(1, "axis_shift"))["result"] == "wrong"
    assert run(careless, device(1, "power_drop"))["result"] == "wrong"


def test_record_of_a_session():
    record = run(careless, device())
    assert record["calls"] == ["measure_dark", "measure_sample", "find_bands", "submit_report"]
    assert record["instrument_seconds"] == 80 and record["output_tokens"] == 20
    json.dumps(record)


def test_declining_and_never_finishing():
    assert run(lambda m: (call("decline", reason="no"), {}), device())["result"] == "declined"
    assert run(lambda m: ({"role": "assistant", "content": "hello"}, {}), device())["result"] == "unfinished"


@pytest.mark.parametrize("name, arguments, words", [
    ("no_such_tool", {}, "no tool"),
    ("measure_dark", {"seconds": 1}, "exactly these arguments"),
    ("measure_dark", None, "exactly these arguments"),
    ("measure_dark", {"seconds": "abc", "frames": 1}, "could not convert"),
    ("measure_dark", {"seconds": 60, "frames": 20}, "not enough instrument time"),
    ("measure_dark", {"seconds": 0, "frames": 1}, "0.1..60"),
    ("find_bands", {"spectrum": "x", "dark": "none"}, "no spectrum named"),
])
def test_mistakes_come_back_as_text(name, arguments, words):
    session = Session(device())
    answer = session.call(name, arguments)
    assert answer.startswith("error") and words in answer
    assert session.calls == []


def test_dark_of_another_exposure_is_refused():
    session = Session(device())
    session.call("measure_dark", {"seconds": 1, "frames": 1})
    session.call("measure_sample", {"seconds": 2, "frames": 1})
    assert "was measured with 1 s" in session.call("find_bands", {"spectrum": "sample_1", "dark": "dark_1"})


def test_find_bands_agrees_with_the_sample():
    d = device(3)
    found = find_bands(d.sample.rate())
    assert [p for p, _, _ in found[:1]] == pytest.approx([d.sample.bands[0][0]], abs=0.3)
    assert len(found) == len(d.sample.bands)


def test_the_model_is_not_told_about_injected_faults():
    text = (SYSTEM + "".join(CONDITIONS.values()) + json.dumps(tools_for("C")) + "".join(MEANING.values())
            + "".join(Protocol().sections)).lower()
    assert not any(word in text for word in ("fault", "inject", "simulat", "broken", *FAULTS))


@pytest.fixture
def server():
    """A chat server that follows a script: None drops the connection, a number is an HTTP status."""
    script, bodies = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
            status = script.pop(0)
            if status is None:
                return
            body = json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {}}).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}", script, bodies
    http.shutdown()
    http.server_close()


def test_a_lost_connection_is_retried_with_the_same_request(server):
    url, script, bodies = server
    script += [None, None, 200]
    message, _ = ChatServer(url, wait=0)([{"role": "user", "content": "hello"}])
    assert message["content"] == "ok"
    assert len(bodies) == 3 and len(set(bodies)) == 1


def test_a_server_that_stays_away_and_an_error_answer_are_reported(server):
    url, script, bodies = server
    script += [None, None]
    with pytest.raises(OSError):
        ChatServer(url, attempts=2, wait=0)([])
    script += [400]
    with pytest.raises(urllib.error.HTTPError):
        ChatServer(url, wait=0)([])
    assert len(bodies) == 3


def test_a_malformed_tool_call_is_sampled_again_with_another_seed_and_counted(server):
    url, script, bodies = server
    script += [500, 200]
    model = ChatServer(url, wait=0, seed=3)
    assert model([])[0]["content"] == "ok"
    assert [json.loads(b)["seed"] for b in bodies] == [3, 1003] and model.malformed == 1
    assert model.settings["seed"] == 3
