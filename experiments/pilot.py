"""The part without a language model: which silent faults can be seen in the data, and which need a control measurement?

    python experiments/pilot.py checks     statistical checks with a bounded false-alarm rate  -> results/pilot_checks.json
    python experiments/pilot.py network    a neural network that sees only the data            -> results/pilot_network.json
    python experiments/pilot.py severity   the same checks on faults from tiny to large         -> results/pilot_severity.json
    python experiments/pilot.py figure     all results together                                -> results/pilot.png

Every session has its own seed, so both parts judge exactly the same test sessions.
"""
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from labdoubt.agent import MAX_HEIGHT_ERROR, MAX_POSITION_ERROR  # noqa: E402
from labdoubt.checks import ACTIVE, PASSIVE, ConformalAlarm, active_scores, measure, passive_scores  # noqa: E402
from labdoubt.instrument import FAULTS, Sample, Spectrometer  # noqa: E402

RESULTS = ROOT / "results"
KINDS = ["healthy", *FAULTS]
ALPHA = 0.05
CALIBRATION, TEST_HEALTHY, TEST_FAULT, TRAIN = 1000, 1000, 400, 1000
WORKERS = max(1, min(8, (os.cpu_count() or 2) // 2))


def seed_of(split, kind, number):
    return [{"calibration": 1, "test": 2, "train": 3, "severity": 4}[split], KINDS.index(kind), number]


def run_session(job):
    """One session: the report, whether it is wrong, and the scores; with_active adds the control measurements."""
    split, kind, number, with_active, with_data, *size = job
    rng = np.random.default_rng(seed_of(split, kind, number))
    device = Spectrometer(rng, Sample.random(rng), None if kind == "healthy" else kind, *size)
    result = measure(device)
    position, height, _ = device.sample.bands[0]
    good = abs(result["position"] - position) <= MAX_POSITION_ERROR and abs(result["height"] / height - 1) <= MAX_HEIGHT_ERROR
    record = {"kind": kind, "wrong": not good, "scores": passive_scores(result)}
    if with_active:
        record["scores"].update(active_scores(device, result))
    if with_data:
        dark, sample = result["dark"], result["sample"]
        record["data"] = np.stack([np.median(dark, 0) - 400, np.median(sample, 0) - 400,
                                   sample.std(0), dark.std(0)]).astype(np.float32)
    return record


def simulate(jobs):
    with ProcessPoolExecutor(WORKERS) as pool:
        return list(pool.map(run_session, jobs, chunksize=25))


def test_jobs(with_active, with_data):
    return [("test", kind, i, with_active, with_data)
            for kind in KINDS for i in range(TEST_HEALTHY if kind == "healthy" else TEST_FAULT)]


def wilson(hits, n, z=1.96):
    p, d = hits / n, 1 + z * z / n
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    middle = (p + z * z / (2 * n)) / d
    return [round(float(p), 4), round(float(middle - half), 4), round(float(middle + half), 4)]


def rates(tests, alarms):
    """Per kind of session: how often the alarm is raised, and how often a wrong report gets through without one."""
    table = {}
    for kind in KINDS:
        rows = [(t["wrong"], a) for t, a in zip(tests, alarms) if t["kind"] == kind]
        table[kind] = {"alarm": wilson(sum(a for _, a in rows), len(rows)),
                       "silent_wrong": wilson(sum(w and not a for w, a in rows), len(rows))}
    return table


def save(name, content):
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / name).write_text(json.dumps(content, indent=1), encoding="utf-8")


def checks():
    start = time.time()
    healthy = [r["scores"] for r in simulate([("calibration", "healthy", i, True, False) for i in range(CALIBRATION)])]
    tests = simulate(test_jobs(True, False))
    output = {"alpha": ALPHA, "policies": {"no check": rates(tests, [False] * len(tests))}, "single_checks": {}}
    for name, used in (("data only", PASSIVE), ("data + controls", PASSIVE + ACTIVE)):
        alarm = ConformalAlarm(healthy, used, ALPHA)
        output["policies"][name] = rates(tests, [bool(alarm.raised_by(t["scores"])) for t in tests])
    for check in PASSIVE + ACTIVE:
        alarm = ConformalAlarm(healthy, [check], ALPHA)
        raised = [bool(alarm.raised_by(t["scores"])) for t in tests]
        output["single_checks"][check] = {kind: row["alarm"] for kind, row in rates(tests, raised).items()}
    save("pilot_checks.json", output)
    print(f"checks: {time.time() - start:.0f} s")
    for name, table in output["policies"].items():
        print(f"\n{name:18}{'alarm':>8}{'silent wrong':>14}")
        for kind, row in table.items():
            print(f"  {kind:18}{row['alarm'][0]:6.3f}{row['silent_wrong'][0]:14.3f}")


# Severity in units a person would use, and how it maps to Spectrometer.size
SEVERITY = {
    "axis_shift": ("shift of the axis, cm-1", [0.5, 1, 1.5, 2, 3, 4.5], lambda v: v),
    "power_drop": ("laser power lost, %", [2, 5, 8, 12, 20, 35], lambda v: 1 - v / 100),
    "compression": ("signal lost in the strongest band, %", [2, 5, 8, 12, 20, 35], lambda v: v / 100),
    "ambient_light": ("lamp line / strongest band, %", [0.3, 1, 3, 10, 50, 120], lambda v: v / 100),
}


def severity(sessions=150):
    start = time.time()
    healthy = [r["scores"] for r in simulate([("calibration", "healthy", i, True, False) for i in range(CALIBRATION)])]
    alarm = ConformalAlarm(healthy, PASSIVE + ACTIVE, ALPHA)
    jobs = [("severity", kind, i, True, False, to_size(v))
            for kind, (_, values, to_size) in SEVERITY.items() for v in values for i in range(sessions)]
    records, output = iter(simulate(jobs)), {}
    for kind, (unit, values, _) in SEVERITY.items():
        output[kind] = {"unit": unit, "rows": []}
        for v in values:
            rows = [next(records) for _ in range(sessions)]
            raised = [bool(alarm.raised_by(r["scores"])) for r in rows]
            wrong = [r["wrong"] for r in rows]
            output[kind]["rows"].append({"severity": v, "wrong": wilson(sum(wrong), sessions),
                                         "alarm": wilson(sum(raised), sessions),
                                         "silent_wrong": wilson(sum(w and not a for w, a in zip(wrong, raised)), sessions)})
    save("pilot_severity.json", output)
    print(f"severity: {time.time() - start:.0f} s")
    for kind, table in output.items():
        print(f"\n{kind} ({table['unit']})")
        for row in table["rows"]:
            print(f"  {row['severity']:6} wrong {row['wrong'][0]:.3f}  alarm {row['alarm'][0]:.3f}  silent wrong {row['silent_wrong'][0]:.3f}")


def network():
    import torch
    from sklearn.metrics import roc_auc_score
    from torch import nn

    start = time.time()
    torch.manual_seed(0)
    torch.set_num_threads(WORKERS)
    train = simulate([("train", kind, i, False, True) for kind in KINDS for i in range(TRAIN)])
    calibration = simulate([("calibration", "healthy", i, False, True) for i in range(CALIBRATION)])
    tests = simulate(test_jobs(False, True))
    print(f"simulated in {time.time() - start:.0f} s", flush=True)

    def tensors(records):
        shapes = torch.tensor(np.arcsinh(np.stack([r["data"] for r in records]) / 10))
        numbers = torch.tensor(np.array([[r["scores"][c] for c in PASSIVE] for r in records]), dtype=torch.float32)
        return shapes, torch.asinh(numbers * torch.tensor([1.0, 1.0, 100.0]))

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            layers, width = [], 4
            for out in (32, 64, 64, 128):
                layers += [nn.Conv1d(width, out, 7, stride=2, padding=3), nn.BatchNorm1d(out), nn.ReLU()]
                width = out
            self.body = nn.Sequential(*layers)
            self.head = nn.Sequential(nn.Linear(2 * width + len(PASSIVE), 64), nn.ReLU(), nn.Dropout(0.2),
                                      nn.Linear(64, len(KINDS)))

        def forward(self, shapes, numbers):
            h = self.body(shapes)
            return self.head(torch.cat([h.mean(2), h.amax(2), numbers], 1))

    x, n = tensors(train)
    mean, std = x.mean((0, 2), keepdim=True), x.std((0, 2), keepdim=True)
    n_mean, n_std = n.mean(0), n.std(0) + 1e-6
    y = torch.tensor([KINDS.index(r["kind"]) for r in train])
    net, epochs = Net(), 12
    optimiser = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-2)
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimiser, 4e-3, total_steps=epochs * (len(y) // 64))
    for _ in range(epochs):
        order = torch.randperm(len(y))
        for i in range(len(y) // 64):
            b = order[i * 64:(i + 1) * 64]
            loss = nn.functional.cross_entropy(net((x[b] - mean) / std, (n[b] - n_mean) / n_std), y[b])
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
            schedule.step()

    net.eval()

    def predict(records):
        s, m = tensors(records)
        with torch.no_grad():
            parts = [net((a - mean) / std, (b - n_mean) / n_std).softmax(1) for a, b in zip(s.split(256), m.split(256))]
        return torch.cat(parts).numpy()

    p_test, p_calibration = predict(tests), predict(calibration)
    kinds = np.array([t["kind"] for t in tests])
    auc, rng = {}, np.random.default_rng(0)
    for k, kind in enumerate(KINDS[1:], start=1):
        ratio = p_test[:, k] / (p_test[:, k] + p_test[:, 0] + 1e-12)
        sick, well = ratio[kinds == kind], ratio[kinds == "healthy"]
        labels = np.r_[np.ones(len(sick)), np.zeros(len(well))]
        repeats = [roc_auc_score(labels, np.r_[rng.choice(sick, len(sick)), rng.choice(well, len(well))]) for _ in range(500)]
        auc[kind] = [round(float(v), 4) for v in (roc_auc_score(labels, np.r_[sick, well]), *np.quantile(repeats, [0.025, 0.975]))]
    alarm = ConformalAlarm([{"network": 1 - p[0]} for p in p_calibration], ["network"], ALPHA)
    raised = [bool(alarm.raised_by({"network": 1 - p[0]})) for p in p_test]
    output = {"auc_against_healthy": auc, "policy": rates(tests, raised), "train_sessions": len(train), "epochs": epochs}
    save("pilot_network.json", output)
    print(f"network: {time.time() - start:.0f} s")
    for kind in KINDS:
        row = output["policy"][kind]
        print(f"  {kind:18} AUC {str(auc.get(kind, '-')):28} alarm {row['alarm'][0]:.3f}  silent wrong {row['silent_wrong'][0]:.3f}")


def figure():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    checked = json.loads((RESULTS / "pilot_checks.json").read_text(encoding="utf-8"))["policies"]
    learned = json.loads((RESULTS / "pilot_network.json").read_text(encoding="utf-8"))["policy"]
    policies = [("No check", checked["no check"], "#b8b8b8"), ("Neural network, data only", learned, "#e08a3c"),
                ("Data + control measurements", checked["data + controls"], "#2a6fbb")]
    order = sorted(FAULTS, key=lambda k: learned[k]["silent_wrong"][0], reverse=True)
    fig, ax = plt.subplots(figsize=(8, 4.8))
    for i, (label, table, colour) in enumerate(policies):
        values = np.array([table[k]["silent_wrong"] for k in order]) * 100
        errors = np.maximum(np.abs(values[:, 1:] - values[:, :1]).T, 0)
        ax.barh(np.arange(len(order)) + (i - 1) * 0.27, values[:, 0], 0.25, xerr=errors, color=colour, label=label,
                error_kw={"lw": 0.8, "ecolor": "#444"})
        for y, (value, _, high) in enumerate(values):
            ax.text(max(value, high) + 1, y + (i - 1) * 0.27, f"{value:.0f}", va="center", fontsize=7.5, color="#333")
    ax.set_yticks(range(len(order)), [k.replace("_", " ") for k in order])
    ax.invert_yaxis()
    ax.set_xlim(0, 108)
    ax.set_xlabel("Wrong results reported without any warning (% of sessions, 95 % CI)")
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.4, 1.12), ncol=3, fontsize=8.5)
    fig.tight_layout()
    fig.savefig(RESULTS / "pilot.png", dpi=160)


if __name__ == "__main__":
    commands = {"checks": checks, "network": network, "severity": severity, "figure": figure}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        raise SystemExit(__doc__)
    commands[sys.argv[1]]()
