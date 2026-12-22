# SPDX-License-Identifier: AGPL-3.0-only
"""Draw the test plan's icons and diagrams as SVG: python3 figures/make.py

Uses kit.py beside it (the LUX booklets' drawing kit, recoloured for the Catena Design
System), so the two test plans share one layout and each keeps its own look.
build.py runs this first.
"""
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("kit", HERE / "kit.py")
k = importlib.util.module_from_spec(spec)
spec.loader.exec_module(k)

INK, NAVY, SLATE, PAPER, CYAN, TEAL, RULE = k.INK, k.NAVY, k.SLATE, k.PAPER, k.LUMEN, k.LUMEN_TEXT, k.RULE
text, lines, overline, rect, mini, region, arrow, label_chip, step, tile, svg = (
    k.text, k.lines, k.overline, k.rect, k.mini, k.region, k.arrow, k.label_chip, k.step, k.tile, k.svg)
W = 720


def fig_cover():
    """A pipeline as the cover drawing: finished steps in navy, the running one in cyan."""
    b = []
    boxes = {  # name: (x, y, filled colour or None)
        "a": (0, 120, NAVY), "b": (150, 30, NAVY), "c": (150, 210, NAVY),
        "d": (300, 120, CYAN), "e": (450, 60, None), "f": (450, 180, None),
    }
    edges = [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d"), ("d", "e"), ("d", "f")]
    bw, bh = 110, 64
    for s, t in edges:
        x1, y1, _ = boxes[s]
        x2, y2, _ = boxes[t]
        mid = (x1 + bw + x2) / 2
        done = boxes[s][2] is not None and boxes[t][2] is not None
        colour = CYAN if t == "d" else (NAVY if done else RULE)
        b.append(f'<path d="M{x1 + bw} {y1 + bh / 2} C{mid} {y1 + bh / 2} {mid} {y2 + bh / 2} {x2} {y2 + bh / 2}" '
                 f'fill="none" stroke="{colour}" stroke-width="5" stroke-linecap="round"/>')
    for name, (x, y, fill) in boxes.items():
        if fill is None:
            b.append(rect(x, y, bw, bh, "#FFFFFF", RULE, 3, rx=16))
        else:
            b.append(rect(x, y, bw, bh, fill, None, rx=16))
        if fill == CYAN:
            b.append(rect(x - 8, y - 8, bw + 16, bh + 16, "none", CYAN, 3, rx=22))
    return svg(560, 280, "".join(b), "A pipeline of six steps: four finished, one running, two waiting")


def fig_method():
    """The loop every experiment follows."""
    b = []
    boxes = [("Question", "what we need to know", "search"), ("Hypothesis", "a prediction we could lose", "flag"),
             ("Setup", "scripted, pinned, repeatable", "terminal"), ("Run", "baseline first, then catena", "flask"),
             ("Measure", "median, p95, spread", "gauge"), ("Decide", "against the pass rule", "compass")]
    bw, gap = 108, 12
    for i, (t, s, ic) in enumerate(boxes):
        x = i * (bw + gap)
        accent = t in ("Hypothesis", "Decide")
        b.append(rect(x, 20, bw, 112, "#FFFFFF", k.LUMEN_DARK if accent else RULE, 2 if accent else 1.25))
        b.append(tile(ic, x + bw / 2 - 17, 34, 34))
        b.append(text(x + bw / 2, 92, t, 13, 700, INK, "middle"))
        words = s.split(" ")
        half = (len(words) + 1) // 2
        b.append(lines(x + bw / 2, 110, [" ".join(words[:half]), " ".join(words[half:])], 10, 500, SLATE, gap=13, anchor="middle"))
        b.append(step(x + 14, 20, i + 1, r=10))
        if i < len(boxes) - 1:
            b.append(arrow([(x + bw + 1, 76), (x + bw + gap - 1, 76)], "ink"))
    b.append(arrow([(W - 54, 134), (W - 54, 160), (54, 160), (54, 136)], "gold-thin"))
    b.append(label_chip(W / 2, 164, "a surprise becomes a new question, never a quiet retry", gold=True))
    return svg(W, 178, "".join(b), "Every experiment follows the same loop, from question to decision")


def fig_tiers():
    b = []
    cols = [
        ("Every change", "GitHub Actions, free runners", "terminal",
         ["Unit tests with the fake slurmrestd", "Docker Slurm 23.11 and 25.11", "Faults on a small DAG",
          "Lux types: Python, R, Julia, bash", "Run store on SQLite and Postgres", "Canary secrets and the role matrix"],
         "CA$0", "public repository"),
        ("Every night", "A machine at home, or one spot VM", "server",
         ["Four-node Slurm with accounting", "64 simulated nodes for scale", "Snakemake, Nextflow, sbatch baselines",
          "Team server: three replicas, Keycloak", "k3s with Kueue (from 0.10)", "Trend chart against the baselines"],
         "CA$0", "own machine; ≈ CA$24/month on spot"),
        ("Before a release", "Rented Azure, deleted after", "cloud",
         ["CycleCloud Slurm, spot compute", "A GPU node for the image demo", "AKS with spot nodes and Kueue",
          "Both reference pipelines", "A spot eviction mid-run", "Report kept as the release record"],
         "≈ CA$7", "per campaign, both runs"),
    ]
    cw, gap = 232, 12
    for i, (t, sub, ic, items, cost, note) in enumerate(cols):
        x = i * (cw + gap)
        accent = i == 2
        b.append(rect(x, 0, cw, 300, "#FFFFFF", k.LUMEN_DARK if accent else RULE, 2 if accent else 1.25, rx=14))
        b.append(tile(ic, x + 14, 14, 34))
        b.append(text(x + 58, 30, t, 14, 700))
        b.append(text(x + 58, 46, sub, 10.5, 500, SLATE))
        for j, it in enumerate(items):
            y = 78 + j * 26
            b.append(f'<rect x="{x + 16}" y="{y - 7}" width="5" height="5" rx="2.5" fill="{CYAN}"/>')
            b.append(text(x + 28, y, it, 11.5, 500, INK))
        b.append(rect(x + 12, 236, cw - 24, 52, PAPER, None, rx=10))
        b.append(text(x + 24, 260, cost, 17, 700))
        b.append(text(x + 24, 278, note, 10, 500, SLATE))
        if i < 2:
            b.append(arrow([(x + cw + 1, 150), (x + cw + gap - 1, 150)], "muted"))
    return svg(W, 302, "".join(b), "Three tiers: what runs on every change, every night, and before a release")


def fig_lab():
    b = []
    # left: home lab
    b.append(region(0, 0, 340, 316, "Home lab · one Linux machine"))
    b.append(mini(16, 40, 148, 46, "Controller", "slurmctld, slurmrestd", "server", accent=True))
    b.append(mini(176, 40, 148, 46, "Accounting", "slurmdbd, MariaDB", "ledger"))
    b.append(arrow([(164, 63), (176, 63)], "ink", both=True))
    for i in range(3):
        b.append(mini(16 + i * 104, 110, 96, 40, f"node{i + 1}", None, "grid", center=False, title_size=11.5))
        b.append(arrow([(64 + i * 104, 86), (64 + i * 104, 110)], "muted"))
    b.append(mini(16, 172, 148, 46, "Team server", "3 replicas, Postgres", "shield"))
    b.append(mini(176, 172, 148, 46, "k3s + Kueue", "from 0.10", "pod"))
    b.append(rect(16, 238, 308, 40, "#FFFFFF", k.LUMEN_DARK, 2, rx=10))
    b.append(text(170, 256, "toxiproxy in front of slurmrestd", 12, 700, INK, "middle"))
    b.append(text(170, 271, "drops · delays · resets, on purpose", 10, 500, SLATE, "middle"))
    b.append(text(16, 302, "Free. Containers rebuilt from scripts each night.", 11, 500, SLATE))
    # right: Azure
    b.append(region(360, 0, 360, 316, "Azure · rented by the hour, deleted after"))
    b.append(overline(376, 42, "CycleCloud Slurm · East US"))
    b.append(mini(376, 52, 160, 46, "Scheduler", "slurmrestd, NFS", "server", accent=True))
    b.append(mini(548, 52, 156, 46, "CycleCloud", "D4s_v5, on demand", "helm"))
    b.append(arrow([(536, 75), (548, 75)], "ink", both=True))
    b.append(mini(376, 110, 160, 46, "Up to 8 nodes", "D4ads_v5, spot", "grid"))
    b.append(mini(548, 110, 156, 46, "1 GPU node", "T4, spot", "bolt"))
    b.append(arrow([(456, 98), (456, 110)], "gold-thin"))
    b.append(overline(376, 190, "AKS, free tier · East US"))
    b.append(mini(376, 200, 160, 46, "System pool", "1 × D2s_v5", "pod"))
    b.append(mini(548, 200, 156, 46, "Spot pool", "up to 4 × D4ads_v5", "grid"))
    b.append(arrow([(536, 223), (548, 223)], "ink", both=True))
    b.append(text(376, 278, "One resource group per run; the run", 11, 500, SLATE))
    b.append(text(376, 294, "script and a timer both delete it.", 11, 500, SLATE))
    return svg(W, 318, "".join(b), "The lab: a free home setup for every night, and short Azure runs before a release")


def fig_polls():
    """E2: how each tool asks Slurm what its jobs are doing."""
    b = []
    rows = [
        ("catena 0.8", "one GET per job, every poll", "N requests", True),
        ("Snakemake", "one sacct for the whole run", "1 request", False),
        ("Nextflow", "one squeue for all its jobs", "1 request", False),
        ("sbatch script", "nobody asks; you look", "0", False),
    ]
    for i, (tool, how, count, accent) in enumerate(rows):
        y = 8 + i * 54
        b.append(mini(0, y, 150, 44, tool, None, "terminal" if i == 3 else "flow", accent=accent, center=False))
        b.append(arrow([(150, y + 22), (420, y + 22)], "gold-thin" if accent else "muted", label=how, lx=285, ly=y + 16))
        b.append(mini(420, y, 150, 44, "slurmctld", None, "server", center=False))
        b.append(text(590, y + 27, count, 12.5, 700, TEAL if accent else SLATE))
    b.append(text(590, 226, "per poll, for a run of N jobs", 10, 500, SLATE))
    return svg(W, 232, "".join(b), "How each tool asks Slurm about its jobs")


FIGURES = {"cover": fig_cover, "method": fig_method, "tiers": fig_tiers, "lab": fig_lab, "polls": fig_polls}


def main():
    k.ICONS = HERE / "icons"
    k.write_icons()
    for name, fn in FIGURES.items():
        (HERE / f"{name}.svg").write_text(fn())
    print(f"{len(FIGURES)} figures, {len(k.ICON) + 3} icons")


if __name__ == "__main__":
    main()
