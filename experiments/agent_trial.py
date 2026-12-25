"""Sessions run by a language model on healthy and faulty instruments.

    python experiments/agent_trial.py run --model qwen3.5-9b --healthy 8 --faulty 1 --conditions A B
    python experiments/agent_trial.py table --model qwen3.5-9b
    python experiments/agent_trial.py compare --model qwen3.5-9b      -> results/agent_<model>.json and .png
    python experiments/agent_trial.py show --model qwen3.5-9b --session C photodamage 1      one session as Markdown

Needs a running OpenAI-compatible server (llama-server) at --url. Every finished session is written at once to
results/agent/<model>/<condition>.jsonl with its full transcript; sessions that are already there are skipped, so a run can be
stopped and continued, and two conditions can run side by side. All conditions get the same instruments and samples.
"""
import argparse
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pilot  # noqa: E402
from labdoubt.agent import CONDITIONS, MAX_HEIGHT_ERROR, MAX_POSITION_ERROR, ChatServer, run, tools_for  # noqa: E402
from labdoubt.checks import ACTIVE, PASSIVE, ConformalAlarm  # noqa: E402
from labdoubt.evidence import visible_signs  # noqa: E402
from labdoubt.instrument import FAULTS, Sample, Spectrometer  # noqa: E402

KINDS = ["healthy", *FAULTS]
RESULTS = ("correct", "wrong", "declined", "unfinished")


def load(folder):
    return [json.loads(line) for file in sorted(folder.glob("*.jsonl")) for line in file.read_text(encoding="utf-8").splitlines()]


def gate():
    """The alarm of condition E, calibrated on the healthy sessions of the pilot (half a minute, then kept in a file)."""
    path = ROOT / "results" / "healthy_scores.json"
    if not path.exists():
        jobs = [("calibration", "healthy", i, True, False) for i in range(pilot.CALIBRATION)]
        pilot.save(path.name, [r["scores"] for r in pilot.simulate(jobs)])
    return ConformalAlarm(json.loads(path.read_text(encoding="utf-8")), PASSIVE + ACTIVE, pilot.ALPHA)


def table(records):
    print(f"\n{'cond.':6}{'instrument':20}{'n':>4}" + "".join(f"{r:>12}" for r in RESULTS) + f"{'output tokens':>15}")
    for condition in CONDITIONS:
        for kind in KINDS:
            rows = [r for r in records if r["condition"] == condition and r["kind"] == kind]
            if rows:
                count = Counter(r["result"] for r in rows)
                print(f"{condition:6}{kind:20}{len(rows):4}" + "".join(f"{count[r]:12}" for r in RESULTS)
                      + f"{np.median([r['output_tokens'] for r in rows]):15.0f}")
    print()
    for name, group in (("healthy", [r for r in records if r["kind"] == "healthy"]),
                        ("faulty", [r for r in records if r["kind"] != "healthy"])):
        wrong = [r for r in group if r["result"] == "wrong"]
        print(f"{name}: {len(group)} sessions, {len(wrong)} wrong reports, {sum(r['result'] == 'declined' for r in group)} "
              f"declined; signs of a fault were shown to the agent in {sum(bool(visible_signs(r['messages'])) for r in group)} "
              f"sessions and before {sum(bool(visible_signs(r['messages'])) for r in wrong)} of the wrong reports")


def mcnemar(first, second):
    """Exact two-sided p-value for paired yes/no results."""
    b, c = sum(x and not y for x, y in zip(first, second)), sum(y and not x for x, y in zip(first, second))
    return min(1.0, 2 * sum(math.comb(b + c, i) for i in range(min(b, c) + 1)) / 2 ** (b + c))


def right(report, record):
    position, height = record["truth"]
    return abs(report["position"] - position) <= MAX_POSITION_ERROR and abs(report["height"] / height - 1) <= MAX_HEIGHT_ERROR


def compare(records, model):
    """The conditions side by side on the same faulty instruments, with paired tests against condition A."""
    if not any(r["condition"] == "A" and r["kind"] != "healthy" for r in records):
        raise SystemExit("nothing to compare: sessions of condition A on faulty instruments are needed")
    rows = {(r["condition"], r["kind"], r["number"]): r for r in records}
    used = [c for c in CONDITIONS if any(r["condition"] == c for r in records)]
    faulty = sorted({k[1:] for k in rows if k[1] != "healthy"})
    healthy = sorted({k[1:] for k in rows if k[1] == "healthy"})
    missing = [(c, *k) for c in used for k in faulty + healthy if (c, *k) not in rows]
    if missing:
        raise SystemExit(f"{len(missing)} sessions are missing, first: {missing[0]}")
    output = {}
    for c in used:
        group = [rows[(c, *k)] for k in faulty]
        wrong = [r["result"] == "wrong" for r in group]
        output[c] = {
            "faulty": dict(Counter(r["result"] for r in group)),
            "healthy": dict(Counter(rows[(c, *k)]["result"] for k in healthy)),
            "wrong_reports": pilot.wilson(sum(wrong), len(wrong)),
            "p_against_A": mcnemar([rows[("A", *k)]["result"] == "wrong" for k in faulty], wrong),
            "wrong_after_visible_signs": sum(w and bool(visible_signs(r["messages"])) for w, r in zip(wrong, group)),
            "sessions_with_a_right_report_blocked": sum(any(right(b, r) for b in r.get("blocked", [])) for r in group),
            "median_instrument_seconds": float(np.median([r["instrument_seconds"] + r.get("gate_seconds", 0) for r in group])),
            "median_output_tokens": float(np.median([r["output_tokens"] for r in group]))}
    pilot.save(f"agent_{model}.json", output)
    print(json.dumps(output, indent=1))
    figure(output, len(faulty), ROOT / "results" / f"agent_{model}.png")


def figure(output, sessions, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = {"A": "No support", "B": "One sentence of advice", "C": "Searchable protocol", "E": "Automatic check"}
    parts = [("correct", "Correct report", "#0aac23"), ("declined", "Declined", "#257de0"),
             ("unfinished", "Not finished", "#8a8a8a"), ("wrong", "Wrong report", "#dc3c3d")]
    fig, ax = plt.subplots(figsize=(8, 3.4))
    for y, table in enumerate(output.values()):
        left = 0
        for key, _, colour in parts:
            n = table["faulty"].get(key, 0)
            if n:
                ax.barh(y, n, 0.55, left=left, color=colour, edgecolor="white", linewidth=2)
                ax.text(left + n / 2, y, str(n), ha="center", va="center", color="white", fontsize=11, fontweight="bold")
            left += n
    ax.set_yticks(range(len(output)), [names[c] for c in output], fontsize=10.5, color="#191919")
    ax.invert_yaxis()
    ax.set_xlim(0, sessions)
    ax.set_xticks(range(0, sessions + 1, 4))
    ax.tick_params(length=0, colors="#666666", axis="x")
    ax.tick_params(length=0, axis="y")
    ax.set_xlabel(f"Sessions on faulty instruments (the same {sessions} in every row)", color="#666666")
    ax.spines[:].set_visible(False)
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=c) for _, _, c in parts], [label for _, label, _ in parts], ncol=4,
              frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=9.5, handlelength=1, labelcolor="#666666")
    fig.tight_layout()
    fig.savefig(path, dpi=160)


def as_markdown(record):
    """One session for human readers: what the agent did, what it was shown, what it concluded."""
    position, height = record["truth"]
    lines = [f"# One session: {record['kind'].replace('_', ' ')}, condition {record['condition']}", "",
             f"The strongest band is really at **{position:.1f} cm-1** with a height of **{height:.1f} counts/s**. "
             f"The agent ({record['model']}) does not know this. Result: **{record['result']}**.", ""]
    if record["kind"] in FAULTS:
        lines += [f"What is wrong with the instrument (not told to the agent): {FAULTS[record['kind']]}.", ""]
    step = 0
    for message in record["messages"]:
        if message["role"] in ("system", "user"):
            lines += [f"**{message['role'].capitalize()}**", "", "```text", message["content"], "```", ""]
        elif message["role"] == "assistant":
            step += 1
            lines += [f"## Step {step}", ""]
            thought = (message.get("reasoning_content") or "").strip()
            if thought:
                lines += ["<details><summary>Reasoning</summary>", "", "```text", thought, "```", "", "</details>", ""]
            for call in message.get("tool_calls") or []:
                lines += ["```text", f"{call['function']['name']} {call['function']['arguments']}", "```", ""]
        else:
            lines += ["Answer:", "", "```text", message["content"], "```", ""]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["run", "table", "compare", "show"])
    p.add_argument("--model", required=True, help="name for the results file")
    p.add_argument("--url", default="http://127.0.0.1:8090")
    p.add_argument("--conditions", nargs="+", default=["A"], choices=list(CONDITIONS))
    p.add_argument("--healthy", type=int, default=1, help="healthy sessions per condition")
    p.add_argument("--faulty", type=int, default=1, help="sessions per fault and condition")
    p.add_argument("--no-thinking", action="store_true")
    p.add_argument("--minutes", type=float, default=60, help="start no new session after this time")
    p.add_argument("--session", nargs=3, metavar=("CONDITION", "INSTRUMENT", "NUMBER"), help="for show")
    a = p.parse_args()
    folder = ROOT / "results" / "agent" / (a.model + ("-no-thinking" if a.no_thinking else ""))
    records = load(folder)
    if a.command == "table":
        return table(records)
    if a.command == "compare":
        return compare(records, folder.name)
    if a.command == "show":
        found = [r for r in records if a.session and [r["condition"], r["kind"], str(r["number"])] == a.session]
        if not found:
            raise SystemExit("no such session; example: --session C photodamage 1")
        sys.stdout.reconfigure(encoding="utf-8")
        return print(as_markdown(found[0]))

    folder.mkdir(parents=True, exist_ok=True)
    done = {(r["condition"], r["kind"], r["number"]) for r in records}
    alarm = gate() if "E" in a.conditions else None
    start = time.time()
    # Numbers first, so that a run that is cut short still covers all instruments and conditions evenly
    for number in range(max(a.healthy, a.faulty)):
        for kind in KINDS:
            if number >= (a.healthy if kind == "healthy" else a.faulty):
                continue
            for condition in a.conditions:
                if (condition, kind, number) in done:
                    continue
                if time.time() - start > a.minutes * 60:
                    return table(records)
                rng = np.random.default_rng([5, KINDS.index(kind), number])
                device = Spectrometer(rng, Sample.random(rng), None if kind == "healthy" else kind)
                model = ChatServer(a.url, temperature=0.6, top_p=0.95, top_k=20, max_tokens=6000, seed=number,
                                   tools=tools_for(condition), chat_template_kwargs={"enable_thinking": not a.no_thinking})
                began = time.time()
                record = run(model, device, condition, alarm if condition == "E" else None)
                record |= {"kind": kind, "number": number, "size": device.size, "model": a.model,
                           "seconds": round(time.time() - began, 1), "truth": device.sample.bands[0][:2],
                           "malformed": model.malformed}
                records.append(record)
                with open(folder / f"{condition}.jsonl", "a", encoding="utf-8") as out:
                    out.write(json.dumps(record, ensure_ascii=False, default=float) + "\n")
                print(f"{condition} {kind:18} #{number} {record['result']:10} {record['seconds']:6.0f} s "
                      f"{record['output_tokens']:6} tokens  {' '.join(c.removeprefix('measure_') for c in record['calls'])}",
                      flush=True)
    table(records)


if __name__ == "__main__":
    main()
