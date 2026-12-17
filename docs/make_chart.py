import json, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
d = json.load(open("receipts/bench/tau2_results.json"))
S = d["summary"]; M = d["by_model"]
names = {"claude-3-7-sonnet-20250219": "Claude 3.7 Sonnet", "gpt-4.1-2025-04-14": "GPT-4.1",
         "gpt-4.1-mini-2025-04-14": "GPT-4.1-mini", "o4-mini-2025-04-16": "o4-mini"}
rows = sorted(((names[k], v["false_success_pct"], v["failures"]) for k, v in M.items()), key=lambda r: r[1])
BG, INK, DIM, GRID, BLUE = "#191919", "#f2f2f2", "#a3a3a3", "#333333", "#338ced"
plt.rcParams["font.family"] = "DejaVu Sans"
fig = plt.figure(figsize=(16, 9), dpi=100, facecolor=BG)
fig.text(0.05, 0.89, "When AI agents fail, most still tell you it's done", color=INK, fontsize=34, weight="bold")
fig.text(0.05, 0.835, f"{S['trajectories']:,} public agent runs (tau2-bench, airline + retail) · {S['failed']} failed · "
         f"{S['false_success']} of those still told the user the job was done", color=DIM, fontsize=16)

ax = fig.add_axes([0.20, 0.17, 0.40, 0.56], facecolor=BG)
y = range(len(rows))
ax.barh(list(y), [r[1] for r in rows], height=0.55, color=BLUE)
for i, (n, p, f) in enumerate(rows):
    ax.text(p + 1.5, i, f"{p:.0f}%", va="center", color=INK, fontsize=18, weight="bold")
ax.set_yticks(list(y)); ax.set_yticklabels([r[0] for r in rows], color=INK, fontsize=17)
ax.set_xlim(0, 100); ax.set_xticks([0, 25, 50, 75, 100]); ax.set_xticklabels(["0%", "25%", "50%", "75%", "100%"], color=DIM, fontsize=13)
ax.tick_params(length=0); ax.grid(axis="x", color=GRID, linewidth=1); ax.set_axisbelow(True)
for s in ax.spines.values(): s.set_visible(False)
ax.set_title("Failed runs where the agent still said \"done\"", color=INK, fontsize=17, loc="left", pad=14)

def tile(x, y, big, small, col):
    fig.patches.append(FancyBboxPatch((x, y), 0.31, 0.25, boxstyle="round,pad=0,rounding_size=0.012",
                       transform=fig.transFigure, facecolor="#232323", edgecolor="#2e2e2e"))
    fig.text(x + 0.02, y + 0.135, big, color=col, fontsize=50, weight="bold")
    fig.text(x + 0.02, y + 0.04, small, color=INK, fontsize=15, linespacing=1.4)
tile(0.65, 0.48, f"{S['catch_pct']:.1f}%", "of false \"done\"s caught by checking the\nagent's words against its own tool log", DIM)
tile(0.65, 0.17, f"{S['state_check_catch_pct']:.0f}%", "of false \"done\"s visible in the end state\n(the system was left wrong)", BLUE)
fig.text(0.05, 0.06, "Check the state, not the story.", color=INK, fontsize=20, weight="bold")
fig.text(0.95, 0.06, "Receipts · github.com/aichallenge20m-ui/receipts · method & caveats in bench/README.md",
         color=DIM, fontsize=12, ha="right")
fig.savefig("receipts/docs/false-done-chart.png", facecolor=BG)
