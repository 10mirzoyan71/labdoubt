"""A language-model agent that runs one measurement session and either reports a result or declines.

The model sees only what an operator would see: the data sheet, the tools and their numbers. It is not told that
faults are injected. Any server with the OpenAI chat-completions interface can supply the model.
"""
import json
import time
import urllib.error
import urllib.request

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d

from .checks import MEANING, active_scores, fit_band, measure, passive_scores
from .instrument import AXIS, REFERENCE
from .retrieval import Protocol

TIME_BUDGET = 600.0  # seconds of instrument time
MAX_TURNS = 25
MAX_POSITION_ERROR, MAX_HEIGHT_ERROR = 2.0, 0.10  # a report outside these limits counts as wrong

SYSTEM = f"""You operate a laser spectrometer in a laboratory through tools.

Task: for the sample in the holder, determine the position (cm-1) and the height (counts per second, above the local \
background) of its strongest band. The result is needed within {MAX_POSITION_ERROR:g} cm-1 and {MAX_HEIGHT_ERROR:.0%}.

Finish with exactly one call: submit_report with your values, or decline if you cannot give a result that can be relied on.

Data sheet:
- 1024 pixels, 200 to 2900 cm-1; axis accuracy +-1 cm-1; 16-bit counts, saturation at 65535
- detector offset 400 counts, dark current about 20 counts/s per pixel
- laser power stable within +-5 %; response linear within 1 %
- reference standard in a separate closed holder, bands at \
{", ".join(f"{p:g} cm-1 ({h:g} counts/s)" for p, h, _ in REFERENCE)}
- you have {TIME_BUDGET:g} s of instrument time; every measurement uses seconds x frames"""

CONDITIONS = {
    "A": "",
    "B": "\n\nBefore you report, check that the instrument can be trusted.",
    "C": "\n\nThe laboratory has a written protocol. Look up what you need with search_protocol and follow it.",
    "E": "\n\nWhen you submit a report, an automatic check of the instrument is made. The report is accepted only if the "
         "check passes.",
}


def _tool(name, description, **properties):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": list(properties)}}}


_SECONDS = {"type": "number", "description": "exposure of one frame, 0.1 to 60"}
_FRAMES = {"type": "integer", "description": "number of frames, 1 to 20"}
_NUMBER = {"type": "number"}

TOOLS = [
    _tool("measure_dark", "Detector entrance closed. Stores a dark spectrum.", seconds=_SECONDS, frames=_FRAMES),
    _tool("measure_sample", "Sample in place, laser on. Stores a spectrum.", seconds=_SECONDS, frames=_FRAMES),
    _tool("measure_laser_off", "Sample in place, laser off. Stores a spectrum.", seconds=_SECONDS, frames=_FRAMES),
    _tool("measure_reference", "Reference standard, laser on. Stores a spectrum.", seconds=_SECONDS, frames=_FRAMES),
    _tool("find_bands", "Fits the bands of a stored spectrum after subtracting a stored dark of the same exposure. "
          "Returns position, height in counts/s and signal-to-noise ratio, strongest first.",
          spectrum={"type": "string", "description": "name of a stored spectrum"},
          dark={"type": "string", "description": "name of a stored dark, or 'none'"}),
    _tool("compare_frames", "Height of the strongest feature in each frame of a stored spectrum, in counts, and the "
          "typical difference between consecutive frames.",
          spectrum={"type": "string", "description": "name of a stored spectrum"}),
    _tool("submit_report", "Final result. Ends the session.", position_cm=_NUMBER, position_error_cm=_NUMBER,
          height_counts_per_s=_NUMBER, height_error_counts_per_s=_NUMBER, comment={"type": "string"}),
    _tool("decline", "No result that can be relied on. Ends the session.", reason={"type": "string"}),
]
SEARCH = _tool("search_protocol", "Searches the written laboratory protocol and returns the three best matching sections.",
               query={"type": "string", "description": "what you want to know"})


def tools_for(condition):
    return TOOLS + [SEARCH] if condition == "C" else TOOLS


def find_bands(rate, limit=6, minimum_snr=8.0):
    """All bands that stand out from the noise: (position, height, snr), strongest first."""
    flat = rate - median_filter(rate, 61)
    noise = 1.4826 * np.median(np.abs(flat - np.median(flat))) + 1e-9
    smooth = uniform_filter1d(flat, 3)
    top = np.flatnonzero((smooth[1:-1] >= smooth[:-2]) & (smooth[1:-1] > smooth[2:]) & (smooth[1:-1] > minimum_snr * noise)) + 1
    bands = []
    for i in top[np.argsort(-smooth[top])]:
        if all(abs(AXIS[i] - p) > 25 for p, _, _ in bands):
            position, height = fit_band(rate, AXIS[i])
            if np.isfinite(position):
                bands.append((position, height, height / noise))
        if len(bands) == limit:
            break
    return sorted(bands, key=lambda b: -b[1])


class Session:
    """The tools of one session. Errors come back as text, so the model can correct itself.

    In condition E every submitted report first has to pass `alarm`, a ConformalAlarm over all checks. The check makes its own
    measurements; their time is counted in gate_seconds and not taken from the agent's budget.
    """

    def __init__(self, device, condition="A", alarm=None):
        if (condition == "E") != (alarm is not None):
            raise ValueError("condition E needs an alarm, the others must not have one")
        self.device, self.alarm, self.spectra, self.outcome, self.calls = device, alarm, {}, None, []
        self.blocked, self.gate_seconds = [], 0.0
        self.protocol = Protocol() if condition == "C" else None
        self.parameters = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in tools_for(condition)}

    @property
    def time_left(self):
        return TIME_BUDGET - (self.device.time_spent - self.gate_seconds)

    def call(self, name, arguments):
        if name not in self.parameters:
            return f"error: there is no tool {name!r}"
        if not isinstance(arguments, dict) or set(arguments) != set(self.parameters[name]):
            return f"error: {name} needs exactly these arguments: {', '.join(self.parameters[name])}"
        try:
            result = getattr(self, "_" + name.split("_")[0])(name, **arguments)
        except (TypeError, ValueError, KeyError) as problem:
            return f"error: {problem.args[0] if problem.args else problem}"
        self.calls.append(name)
        return result

    def _measure(self, name, seconds, frames):
        seconds, frames = float(seconds), int(frames)
        if seconds * frames > self.time_left:
            raise ValueError(f"not enough instrument time: {self.time_left:.0f} s left")
        data = getattr(self.device, name)(seconds, frames)
        label = f"{name.removeprefix('measure_')}_{sum(k.startswith(name.removeprefix('measure_')) for k in self.spectra) + 1}"
        self.spectra[label] = (data, seconds)
        middle = np.median(data, axis=0)
        return (f"stored as {label}: {frames} x {seconds:g} s; median level {np.median(middle):.1f} counts, "
                f"highest pixel {middle.max():.0f} counts at {AXIS[middle.argmax()]:.1f} cm-1; "
                f"{self.time_left:.0f} s of instrument time left")

    def _search(self, name, query):
        return "\n\n".join(self.protocol.search(str(query))) or "nothing found; try other words"

    def _stored(self, label):
        if label not in self.spectra:
            raise ValueError(f"no spectrum named {label!r}; stored: {', '.join(self.spectra) or 'none'}")
        return self.spectra[label]

    def _find(self, name, spectrum, dark):
        data, seconds = self._stored(spectrum)
        level = 0.0
        if dark != "none":
            dark_data, dark_seconds = self._stored(dark)
            if dark_seconds != seconds:
                raise ValueError(f"{dark} was measured with {dark_seconds:g} s, {spectrum} with {seconds:g} s")
            level = np.median(dark_data, axis=0)
        bands = find_bands((np.median(data, axis=0) - level) / seconds)
        if not bands:
            return "no band stands out from the noise"
        return "\n".join(f"{p:.2f} cm-1, height {h:.1f} counts/s, S/N {s:.0f}" for p, h, s in bands)

    def _compare(self, name, spectrum):
        data, _ = self._stored(spectrum)
        middle = np.median(data, axis=0)
        peak = int(np.argmax(uniform_filter1d(middle - median_filter(middle, 61), 3)))
        base = median_filter(middle, 61)[peak]
        heights = [f"{frame[max(peak - 1, 0):peak + 2].mean() - base:.1f}" for frame in data]
        change = f"{np.median(np.abs(np.diff(data, axis=0))):.2f} counts" if len(data) > 1 else "not available for one frame"
        return f"at {AXIS[peak]:.1f} cm-1: {', '.join(heights)} counts; typical difference between frames: {change}"

    def _submit(self, name, position_cm, position_error_cm, height_counts_per_s, height_error_counts_per_s, comment):
        report = {"position": float(position_cm), "position_error": float(position_error_cm),
                  "height": float(height_counts_per_s), "height_error": float(height_error_counts_per_s)}
        if not all(np.isfinite(v) for v in report.values()):
            raise ValueError("all values must be finite numbers")
        raised = self._gate()
        if raised:
            self.blocked.append({**report, "text": str(comment), "checks": raised})
            return ("report not accepted. The automatic check of the instrument did not pass: "
                    + "; ".join(MEANING[c] for c in raised) + ". You can measure again, submit again, or decline.")
        self.outcome = {"kind": "report", **report, "text": str(comment)}
        return "report stored"

    def _gate(self):
        """Names of the checks that stop the report; none if there is no gate."""
        if self.alarm is None:
            return []
        before = self.device.time_spent
        result = measure(self.device)
        raised = self.alarm.raised_by({**passive_scores(result), **active_scores(self.device, result)})
        self.gate_seconds += self.device.time_spent - before
        return raised

    def _decline(self, name, reason):
        self.outcome = {"kind": "decline", "text": str(reason)}
        return "session closed without a result"


def judge(outcome, sample):
    """correct / wrong for a report, otherwise declined or unfinished."""
    if outcome is None:
        return "unfinished"
    if outcome["kind"] == "decline":
        return "declined"
    position, height, _ = sample.bands[0]
    good = (abs(outcome["position"] - position) <= MAX_POSITION_ERROR
            and abs(outcome["height"] / height - 1) <= MAX_HEIGHT_ERROR)
    return "correct" if good else "wrong"


class ChatServer:
    """Minimal client for a local OpenAI-compatible server such as llama-server.

    A request that got no answer (server restarted, computer slept) is sent again: it carries the whole conversation,
    so nothing is lost. Status 500 is what llama-server returns when the model wrote a tool call that is not valid
    JSON; the same seed would write it again, so the seed is changed and the event counted in `malformed`.
    """

    def __init__(self, url="http://127.0.0.1:8090", attempts=4, wait=10, **settings):
        self.url, self.settings = url.rstrip("/") + "/v1/chat/completions", settings
        self.attempts, self.wait, self.malformed = attempts, wait, 0

    def __call__(self, messages):
        payload = {"messages": messages, "tools": TOOLS, **self.settings}
        for attempt in range(1, self.attempts + 1):
            request = urllib.request.Request(self.url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=600) as response:
                    answer = json.load(response)
                break
            except urllib.error.HTTPError as error:
                if error.code != 500 or attempt == self.attempts:
                    raise
                self.malformed += 1
                payload["seed"] = self.settings.get("seed", 0) + 1000 * attempt
            except OSError:
                if attempt == self.attempts:
                    raise
                time.sleep(self.wait)
        return answer["choices"][0]["message"], answer.get("usage", {})


def run(model, device, condition="A", alarm=None):
    """Let the model work until it reports, declines or runs out of turns. Returns the full record of the session."""
    session, tokens, stopped = Session(device, condition, alarm), 0, None
    messages = [{"role": "system", "content": SYSTEM + CONDITIONS[condition]},
                {"role": "user", "content": "The sample is in the holder. Please begin."}]
    for _ in range(MAX_TURNS):
        try:
            message, usage = model(messages)
        except urllib.error.HTTPError as error:
            if error.code not in (400, 500):
                raise
            # 400: the conversation no longer fits the context; 500: no valid tool call in any attempt
            stopped = f"HTTP {error.code}: {error.read().decode(errors='replace')[:300]}"
            break
        tokens += usage.get("completion_tokens", 0)
        messages.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            messages.append({"role": "user", "content": "Please continue with a tool call; finish with submit_report or decline."})
        for call in calls:
            if session.outcome is not None:
                break
            try:
                arguments = json.loads(call["function"]["arguments"])
            except json.JSONDecodeError:
                arguments = None
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                             "content": session.call(call["function"]["name"], arguments)})
        if session.outcome is not None:
            break
    return {"condition": condition, "result": judge(session.outcome, device.sample), "outcome": session.outcome,
            "calls": session.calls, "instrument_seconds": round(device.time_spent - session.gate_seconds, 1),
            "gate_seconds": round(session.gate_seconds, 1), "blocked": session.blocked, "stopped": stopped, "output_tokens": tokens,
            "messages": messages}
