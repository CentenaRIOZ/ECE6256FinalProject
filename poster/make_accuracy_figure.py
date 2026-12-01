"""Build a readable poster comparison from the committed Confirm table (no inference).

Run from any directory: python poster/make_accuracy_figure.py
"""
from pathlib import Path
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    root = Path(__file__).resolve().parent
    table = (root.parent / "paper/tables/main.tex").read_text()
    selected = [
        ("Full history (reference)", "Full history (uncapped)", "#888888"),
        ("Ordinary compaction", "Summary", "#2a78d6"),
        ("Constraint pinning", "Pinned rules", "#ed7135"),
        ("BM25 retrieval", "BM25 retrieval", "#258c95"),
        ("Chronological ledger", "Event log", "#29ad83"),
        ("LLM-written transitions", "LLM transitions", "#d99900"),
        ("LADL (ours)", "LADL (v2)", "#dc639a"),
        ("LADL, gold events", "Gold-event LADL", "#178623"),
    ]
    cells = {}
    for line in table.splitlines():
        name = line.split(" & ")[0]
        if name in {row[0] for row in selected}:
            values = re.findall(r"([\d.]+) \{\\scriptsize \[([\d.]+), ([\d.]+)\]\}", line)
            assert len(values) == 3, line
            cells[name] = [tuple(map(float, v)) for v in values]
    assert len(cells) == len(selected)
    plt.rcParams.update({"font.size": 12, "pdf.fonttype": 42, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.spines.left": False})
    fig, axes = plt.subplots(1, 3, figsize=(10.5, 3.65), sharey=True)
    for col, (ax, model) in enumerate(zip(axes, ("Qwen2.5-7B", "Llama-3.1-8B", "Mistral-7B"))):
        for y, (name, label, color) in enumerate(selected):
            value, lo, hi = cells[name][col]
            ax.errorbar(value, y, xerr=[[value-lo], [hi-value]], fmt="o", color=color,
                        markersize=6, capsize=3, linewidth=1.5)
            ax.text(101, y, f"{value:.1f}", va="center", ha="right", fontsize=11,
                    weight="bold" if name == "LADL (ours)" else "normal")
        ax.set_title(model, fontsize=13, weight="bold", pad=10)
        ax.set_xlim(40, 103)
        ax.set_xticks([40, 60, 80, 100])
        ax.set_yticks(range(len(selected)), [x[1] for x in selected])
        ax.set_ylim(len(selected)-0.5, -0.5)
        ax.tick_params(axis="y", length=0, pad=8)
        ax.grid(axis="x", color="#dddddd", linewidth=0.6)
        ax.set_axisbelow(True)
    fig.supxlabel("Decision accuracy (%) on Confirm; 95% confidence intervals", fontsize=12, y=0.015)
    fig.subplots_adjust(left=0.205, right=0.99, top=0.88, bottom=0.15, wspace=0.18)
    out = root / "figures"
    out.mkdir(exist_ok=True)
    fig.savefig(out / "accuracy_confirm.pdf", metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)


if __name__ == "__main__":
    main()
