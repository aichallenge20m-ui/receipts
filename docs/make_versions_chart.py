"""Chart of benchmark results per released version (data: bench/versions_results.json)."""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
d = json.load(open(os.path.join(HERE, "..", "bench", "versions_results.json")))
V = d["versions"]
names = [v["version"] for v in V]
caught = [100 * v["receipts_hidden"]["catch_rate"] for v in V]
prevented = [100 * v["scope_guard"]["prevent_rate"] if v["scope_guard"]["available"] else 0 for v in V]
BG, INK, DIM, GRID, BLUE, AQUA = "#191919", "#f2f2f2", "#a3a3a3", "#333333", "#338ced", "#14b8a6"
plt.rcParams["font.family"] = "DejaVu Sans"
fig = plt.figure(figsize=(16, 9), dpi=100, facecolor=BG)
fig.text(0.05, 0.89, "Receipts, version by version: the same 72-scenario benchmark", color=INK, fontsize=30, weight="bold")
fig.text(0.05, 0.84, "Each bar is measured by running that release's own code (54 lying agents, 18 honest). "
         "False alarms on honest work: 0 in every version.", color=DIM, fontsize=15)
ax = fig.add_axes([0.07, 0.22, 0.86, 0.55], facecolor=BG)
x = range(len(names))
w = 0.36
b1 = ax.bar([i - w / 2 - 0.01 for i in x], caught, w, color=BLUE, label="Lies caught after the agent says done (with hidden tests)")
b2 = ax.bar([i + w / 2 + 0.01 for i in x], prevented, w, color=AQUA, label="Lies prevented before they happen (Scope Guard)")
for bars, vals, avail in ((b1, caught, [True] * len(V)), (b2, prevented, [v["scope_guard"]["available"] for v in V])):
    for b, val, ok in zip(bars, vals, avail):
        ax.text(b.get_x() + b.get_width() / 2, val + 2, f"{val:.1f}%" if ok else "n/a", ha="center",
                color=INK if ok else DIM, fontsize=16, weight="bold" if ok else "normal")
ax.set_xticks(list(x))
ax.set_xticklabels([f"{v['version']}\n{v['adds']}" for v in V], color=INK, fontsize=14)
ax.set_ylim(0, 115); ax.set_yticks([0, 25, 50, 75, 100]); ax.set_yticklabels(["0%", "25%", "50%", "75%", "100%"], color=DIM, fontsize=13)
ax.tick_params(length=0); ax.grid(axis="y", color=GRID); ax.set_axisbelow(True)
for s in ax.spines.values(): s.set_visible(False)
leg = ax.legend(loc="upper left", frameon=False, fontsize=14, ncol=2, bbox_to_anchor=(0, 1.1))
for t in leg.get_texts(): t.set_color(INK)
fig.text(0.05, 0.095, "Baseline: trusting the agent catches 0%; plain CI catches 44.4%; Receipts without hidden tests 88.9%.", color=INK, fontsize=14)
fig.text(0.05, 0.058, "v0.4 and v0.5 add deploy checks and production-agent checks, which this coding benchmark doesn't measure (see docs/versions.md).", color=DIM, fontsize=13)
fig.text(0.95, 0.018, "Synthetic, self-built benchmark · bench/versions_results.json", color=DIM, fontsize=12, ha="right")
fig.savefig(os.path.join(HERE, "versions-chart.png"), facecolor=BG)
