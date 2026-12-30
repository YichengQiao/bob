#!/usr/bin/env python3
"""Benchmark figures for Bob vs Sculta (formerly Forma) vs Blender, on US Letter pages.

Reads bench/results/blender.json (written by bench/blender_bench.py) and
bench/results/steps.json (bench/steps/), and writes
bench/results/figures/benchmarks.pdf, plus one PNG per page.

  python3 bench/figures.py
"""
import json
import math
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.ticker import FixedLocator, LogLocator, NullFormatter

ROOT = Path(__file__).resolve().parent
DATA = json.loads((ROOT / "results" / "blender.json").read_text())
OUT = ROOT / "results" / "figures"

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Liberation Serif", "Times New Roman", "DejaVu Serif"],
    "font.size": 11,
    "axes.linewidth": 1.0,
    "xtick.major.width": 1.0,
    "ytick.major.width": 1.0,
    "pdf.fonttype": 42,
})

GREY = "#d3d3d3"
NAMES = ("Blender", "Sculta", "Bob")
STEPS = json.loads((ROOT / "results" / "steps.json").read_text())
EXCLUDED = ("chess_pawn",)
TASKS = [t for t in DATA["tasks"] if t["task"] not in EXCLUDED]
N = len(TASKS)


def geomean(key):
    return math.exp(sum(math.log(t[key]) for t in TASKS) / len(TASKS))


def fmt(v):
    if v >= 100:
        return f"{v:,.0f}"
    if v >= 10:
        return f"{v:.1f}".rstrip("0").rstrip(".")
    return f"{v:.2f}".rstrip("0").rstrip(".") if v < 1 else f"{v:.2f}"


def style(ax, log_axis=None):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    if log_axis == "x":
        ax.set_xscale("log")
        ax.xaxis.set_minor_locator(LogLocator(subs=(2, 3, 4, 5)))
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.grid(axis="x", which="major", color="#e3e3e3", linewidth=1.0)
        ax.set_axisbelow(True)
    if log_axis == "y":
        ax.set_yscale("log")
        ax.yaxis.set_minor_locator(LogLocator(subs=(2, 3, 4, 5)))
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.grid(axis="y", which="major", color="#e3e3e3", linewidth=1.0)
        ax.set_axisbelow(True)


def decade_labels(ax, lo, hi, axis):
    ticks = [10 ** e for e in range(lo, hi + 1)]
    labels = [f"{t:g}" if t >= 1 else f"{t:g}" for t in ticks]
    if axis == "x":
        ax.set_xlim(ticks[0], ticks[-1])
        ax.xaxis.set_major_locator(FixedLocator(ticks))
        ax.set_xticklabels(labels)
    else:
        ax.set_ylim(ticks[0], ticks[-1])
        ax.yaxis.set_major_locator(FixedLocator(ticks))
        ax.set_yticklabels(labels)


def bars_v(ax, values, sub=None, log=True, lo=0, hi=3, ylabel="", unit=""):
    x = range(len(values))
    colors = [GREY] * (len(values) - 1) + ["black"]
    ax.bar(x, values, width=0.62, color=colors, edgecolor="black", linewidth=1.0)
    style(ax, "y" if log else None)
    if log:
        decade_labels(ax, lo, hi, "y")
    ax.set_xticks(list(x))
    ax.set_xticklabels(NAMES[-len(values):] if sub is None else [n for n in sub])
    ax.get_xticklabels()[-1].set_fontweight("bold")
    ax.tick_params(axis="x", length=0, pad=8)
    ax.set_title(ylabel, loc="left", fontsize=11, pad=12)
    for i, v in enumerate(values):
        y = v * 1.18 if log else v + (ax.get_ylim()[1] * 0.02)
        ax.text(i, y, fmt(v) + unit, ha="center", va="bottom",
                fontweight="bold" if i == len(values) - 1 else "normal")


def caption(fig, y, text):
    fig.text(0.1, y, "\n".join(textwrap.wrap(text, 96)), ha="left", va="top", fontsize=11, linespacing=1.55)


def panel_label(ax, text):
    ax.text(0.5, -0.27, text, transform=ax.transAxes, ha="center", va="top")


def page1(pdf):
    fig = plt.figure(figsize=(8.5, 11))
    s = DATA["sizes"]
    blender_mb = (s["blender_binary"] + s["blender_share_dir"]) / 1e6
    blender_all = blender_mb + s["blender_shared_libs"] / 1e6
    sculta_mb = s["sculta_binary"] / 1e6
    bob_mb = s["bob_binary"] / 1e6

    # Figure 1: footprint, horizontal, log.
    ax = fig.add_axes([0.30, 0.70, 0.58, 0.20])
    vals = [blender_mb, sculta_mb, bob_mb]
    ax.barh([2, 1, 0], vals, height=0.42, color=[GREY, GREY, "black"], edgecolor="black", linewidth=1.0)
    style(ax, "x")
    decade_labels(ax, 0, 3, "x")
    ax.set_yticks([2, 1, 0])
    ax.set_yticklabels(["Blender 4.0.2", "Sculta 0.6.0", "Bob"])
    ax.get_yticklabels()[-1].set_fontweight("bold")
    ax.tick_params(axis="y", length=0, pad=10)
    ax.set_xlabel("Installed size (MB, log scale)", labelpad=10)
    for yy, v in zip([2, 1, 0], vals):
        ax.text(v * 1.12, yy, fmt(v), va="center", fontweight="bold" if yy == 0 else "normal")
    caption(fig, 0.625, (
        f"Figure 1. Installed footprint. Bob is one {bob_mb:.2f} MB executable that links nothing beyond libc. "
        f"Sculta (formerly Forma), built from its repository, is a {sculta_mb:.2f} MB executable. Blender is {blender_mb:.0f} MB of "
        f"program and data, and maps a further {s['blender_shared_libs'] / 1e6:.0f} MB of shared libraries "
        f"({blender_all:.0f} MB in all). Lower is better; note the log scale ({blender_mb / bob_mb:.0f}x)."))

    # Figure 2: cold start and peak memory.
    cs = DATA["cold_start"]
    ax1 = fig.add_axes([0.12, 0.25, 0.33, 0.24])
    bars_v(ax1, [cs["blender"]["wall_ms"], cs["sculta"]["wall_ms"], cs["bob"]["wall_ms"]], lo=-1, hi=3,
           ylabel="Milliseconds (log)")
    panel_label(ax1, "(a) Cold start")
    ax2 = fig.add_axes([0.58, 0.25, 0.33, 0.24])
    bars_v(ax2, [geomean("blender_rss_mb"), geomean("sculta_rss_mb"), geomean("bob_rss_mb")], lo=0, hi=3,
           ylabel="MB (log)")
    panel_label(ax2, "(b) Peak memory per task")
    caption(fig, 0.135, (
        f"Figure 2. (a) Time to start and exit: each program's version command, and Blender with an empty script; "
        f"Bob starts {cs['blender']['wall_ms'] / cs['bob']['wall_ms']:.0f}x faster than Blender. (b) Peak resident "
        f"memory, geometric mean over the {N} parts: Bob uses {geomean('sculta_rss_mb') / geomean('bob_rss_mb'):.1f}x "
        f"less than Sculta and {geomean('blender_rss_mb') / geomean('bob_rss_mb'):.0f}x less than Blender."))
    pdf.savefig(fig)
    fig.savefig(OUT / "benchmarks-1.png", dpi=200)
    plt.close(fig)


def page2(pdf):
    fig = plt.figure(figsize=(8.5, 11))
    m = DATA["machine"]

    # Figure 3: whole run and modeling time.
    ax1 = fig.add_axes([0.12, 0.68, 0.33, 0.22])
    bw, sw, xw = geomean("bob_wall_ms"), geomean("sculta_wall_ms"), geomean("blender_wall_ms")
    bars_v(ax1, [xw, sw, bw], lo=0, hi=3, ylabel="Milliseconds (log)")
    panel_label(ax1, "(a) Whole run: start, build, save GLB")
    ax2 = fig.add_axes([0.58, 0.68, 0.33, 0.22])
    bm, sm, xm = geomean("bob_model_ms"), geomean("sculta_model_ms"), geomean("blender_model_ms")
    bars_v(ax2, [xm, sm, bm], lo=0, hi=3, ylabel="Milliseconds (log)")
    panel_label(ax2, "(b) Modeling step only")
    caption(fig, 0.585, (
        f"Figure 3. Time per part, geometric mean over {N} test parts, median of {DATA['reps']} runs each "
        f"({m['cores']}-core Intel Xeon). (a) Bob is {sw / bw:.1f}x faster than Sculta and "
        f"{xw / bw:.0f}x faster than Blender. (b) In-process modeling alone: {sm / bm:.1f}x and {xm / bm:.0f}x. "
        f"One of the 32 benchmark parts is left out because Blender's script for it uses no boolean, "
        f"so it is not the same job."))

    # Figure 4: script tokens, and per-task speedup over Sculta.
    ax3 = fig.add_axes([0.12, 0.22, 0.33, 0.22])
    full, body, bob = geomean("bpy_tokens_with_header"), geomean("bpy_tokens"), geomean("bob_tokens")
    x = [0, 1, 2]
    ax3.bar(x, [full, body, bob], width=0.62, color=[GREY, GREY, "black"], edgecolor="black", linewidth=1.0)
    style(ax3)
    ax3.set_ylim(0, 800)
    ax3.set_xticks(x)
    ax3.set_xticklabels(["Blender\n(bpy + helpers)", "Blender\n(bpy body)", "Bob = Sculta\n(.pipe)"])
    ax3.get_xticklabels()[-1].set_fontweight("bold")
    ax3.tick_params(axis="x", length=0, pad=6)
    ax3.set_title("o200k tokens", loc="left", fontsize=11, pad=12)
    for i, v in enumerate([full, body, bob]):
        ax3.text(i, v + 16, f"{v:.0f}", ha="center", va="bottom", fontweight="bold" if i == 2 else "normal")
    panel_label(ax3, "(a) Script the agent writes")

    ax4 = fig.add_axes([0.58, 0.22, 0.33, 0.22])
    sp = sorted(t["sculta_wall_ms"] / t["bob_wall_ms"] for t in TASKS)
    ax4.bar(range(len(sp)), sp, width=0.75, color="black", edgecolor="black", linewidth=0.5)
    ax4.axhline(1.0, color="black", linestyle=(0, (4, 3)), linewidth=1.0)
    style(ax4)
    ax4.set_ylim(0, math.ceil(max(sp) * 2) / 2)
    ax4.set_xticks([])
    ax4.set_xlabel(f"{N} test parts, sorted", labelpad=6)
    ax4.set_title("Speedup over Sculta (x)", loc="left", fontsize=11, pad=12)
    panel_label(ax4, "(b) Bob vs Sculta, part by part")
    caption(fig, 0.105, (
        f"Figure 4. (a) Size of the script for each part in OpenAI's o200k tokens, geometric mean. Bob reads "
        f"Sculta's pipe language, so both run the same {bob:.0f}-token script; Blender needs {body / bob:.1f}x as many "
        f"in the body alone, or {full / bob:.0f}x with the bmesh helpers it relies on. (b) Whole-run speedup of Bob "
        f"over Sculta on each part, from {sp[0]:.2f}x to {sp[-1]:.2f}x; the dashed line is the same speed."))
    pdf.savefig(fig)
    fig.savefig(OUT / "benchmarks-2.png", dpi=200)
    plt.close(fig)


def page3(pdf):
    fig = plt.figure(figsize=(8.5, 11))
    parts = STEPS["parts"]
    tops = [0.71, 0.44, 0.17]
    names = {"gear_blank": "Gear blank", "pipe_tee": "Pipe tee", "pegboard": "Pegboard"}
    for k, (p, d) in enumerate(parts.items()):
        ax = fig.add_axes([0.30, tops[k], 0.60, 0.19])
        bl = d["blender"]
        rows = [("Blender", ["start"] + d["steps"] + ["save GLB", "exit"],
                 [bl["start"]] + bl["steps"] + [bl["export"], bl["exit"]], GREY),
                ("Sculta", d["steps"], d["sculta"], GREY),
                ("Bob", d["steps"], d["bob"], "black")]
        for r, (eng, labs, ts, col) in enumerate(rows):
            y = 2 - r
            ax.barh(y, ts[-1], height=0.5, color=col, edgecolor="black", linewidth=1.0)
            for t in ts[:-1]:
                ax.plot([t, t], [y - 0.25, y + 0.25], color="white" if col == "black" else "black", linewidth=1.0)
            ax.text(ts[-1] * 1.12, y, fmt(ts[-1]) + " ms", va="center", fontweight="bold" if eng == "Bob" else "normal")
        style(ax, "x")
        decade_labels(ax, -1, 3, "x")
        ax.set_yticks([2, 1, 0])
        ax.set_yticklabels(["Blender 4.0.2", "Sculta 0.6.0", "Bob"])
        ax.get_yticklabels()[-1].set_fontweight("bold")
        ax.tick_params(axis="y", length=0, pad=10)
        ax.set_ylim(-0.6, 2.6)
        ax.set_title(f"({'abc'[k]}) {names[p]}: " + ", then ".join(d["steps"]), loc="left", fontsize=11, pad=10)
        if k == 2:
            ax.set_xlabel("Milliseconds from launch (log scale)", labelpad=8)
    g = parts["gear_blank"]
    caption(fig, 0.105, (
        "Figure 5. The same part built step by step. Each bar runs from launch to exit; the ticks inside it mark "
        "when each step finished. Bob and Sculta: median of 21 runs of the script cut off after each step "
        "(build and save GLB). Blender: time stamps printed inside the run, median of 9. Blender spends "
        f"{g['blender']['start']:.0f} ms starting before its first step; Bob finishes the whole gear in "
        f"{g['bob'][-1]:.1f} ms, against {g['sculta'][-1]:.1f} ms for Sculta and {g['blender']['exit']:.0f} ms for Blender."))
    pdf.savefig(fig)
    fig.savefig(OUT / "benchmarks-3.png", dpi=200)
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with PdfPages(OUT / "benchmarks.pdf") as pdf:
        page1(pdf)
        page2(pdf)
        page3(pdf)
    print("wrote", OUT / "benchmarks.pdf")


if __name__ == "__main__":
    main()
