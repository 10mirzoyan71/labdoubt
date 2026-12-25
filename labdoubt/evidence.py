"""What an agent could have known: signs of a fault that were already in the tool answers it received.

Each rule compares numbers from the transcript with the data sheet in the agent's own prompt. The rules look only at
what was shown, not at the injected fault, so on a healthy instrument they should stay silent.
"""
import json
import re

from .instrument import REFERENCE

_BAND = re.compile(r"([\d.]+) cm-1, height ([\d.]+) counts/s")


def spectrum_of(arguments):
    return json.loads(arguments).get("spectrum", "")


def visible_signs(messages):
    """Names of the data-sheet violations that the agent was shown during one session."""
    signs, names = set(), {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            names[call.get("id", "")] = (call["function"]["name"], call["function"]["arguments"])
        if message["role"] != "tool":
            continue
        name, arguments = names.get(message["tool_call_id"], ("", "{}"))
        text = message["content"]
        if text.startswith("error"):
            continue
        if name == "measure_dark":
            seconds = float(re.search(r"x ([\d.]+) s;", text)[1])
            median = float(re.search(r"median level ([\d.]+)", text)[1])
            if abs(median / (400 + 20 * seconds) - 1) > 0.10:
                signs.add("dark level")
        elif name == "find_bands":
            spectrum = spectrum_of(arguments)
            bands = [(float(p), float(h)) for p, h in _BAND.findall(text)]
            if spectrum.startswith("laser_off") and bands:
                signs.add("bands with the laser off")
            if spectrum.startswith("reference"):
                for position, height, _ in REFERENCE:
                    near = [b for b in bands if abs(b[0] - position) < 20]
                    if near:
                        p, h = min(near, key=lambda b: abs(b[0] - position))
                        if abs(p - position) > 2:
                            signs.add("reference position")
                        if abs(h / height - 1) > 0.10:
                            signs.add("reference height")
        elif name == "compare_frames":
            frames = [float(x) for x in re.search(r"cm-1: (.*) counts;", text)[1].split(", ")]
            if len(frames) > 1 and len(set(frames)) == 1:
                signs.add("identical frames")
            # Without laser light the strongest feature is noise, so only spectra with bands can show a change
            elif (spectrum_of(arguments).startswith(("sample", "reference")) and len(frames) > 1
                  and abs(frames[-1] - frames[0]) > 0.25 * abs(frames[0])):
                signs.add("changing frames")
    return sorted(signs)
