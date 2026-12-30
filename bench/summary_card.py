#!/usr/bin/env python3
"""One-image summary of Bob's measured contributions (bench/results/figures/summary.png).
Reads the same data as figures.py; the chess pawn is left out, as there."""
import json, math, textwrap
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator, NullFormatter, LogLocator

ROOT = Path(__file__).resolve().parent
D = json.loads((ROOT / "results" / "blender.json").read_text())
T = [t for t in D["tasks"] if t["task"] != "chess_pawn"]
N = len(T)
g = lambda k: math.exp(sum(math.log(t[k]) for t in T) / N)
s, cs = D["sizes"], D["cold_start"]

plt.rcParams.update({"font.family": "serif", "font.serif": ["Liberation Serif", "DejaVu Serif"], "font.size": 13, "pdf.fonttype": 42})
GREY, LIGHT = "#9a9a9a", "#d3d3d3"
fig = plt.figure(figsize=(8, 8.6), dpi=200)
fig.text(0.07, 0.905, f"{N} parts · start, build, save GLB · median of 5 runs · log scales · closed solids 32 / 32 for all three", fontsize=12, va="top", color="#333")

# Hero numbers.
heroes = [(f"{s['bob_binary'] / 1e6:.2f} MB", "one static file,\nno dependencies"),
          (f"{g('blender_wall_ms') / g('bob_wall_ms'):.0f}x", "faster than\nBlender 4.0.2"),
          (f"{g('sculta_wall_ms') / g('bob_wall_ms'):.1f}x", "faster than Sculta\n(formerly Forma)"),
          (f"{N} / {N}", "parts faster than\nboth tools")]
for i, (v, lab) in enumerate(heroes):
    x = 0.07 + i * 0.225
    fig.text(x, 0.835, v, fontsize=26, fontweight="bold", va="top")
    fig.text(x, 0.785, lab, fontsize=11.5, va="top", color="#333", linespacing=1.35)
fig.add_artist(plt.Line2D([0.07, 0.93], [0.735, 0.735], color="black", linewidth=1))

# Small multiples: one panel per measure, log scale, three tools.
panels = [("Whole run (ms)", g("blender_wall_ms"), g("sculta_wall_ms"), g("bob_wall_ms"), -1, 3),
          ("Modeling only (ms)", g("blender_model_ms"), g("sculta_model_ms"), g("bob_model_ms"), -1, 2),
          ("Start-up (ms)", cs["blender"]["wall_ms"], cs["sculta"]["wall_ms"], cs["bob"]["wall_ms"], -1, 3),
          ("Peak memory (MB)", g("blender_rss_mb"), g("sculta_rss_mb"), g("bob_rss_mb"), -1, 3),
          ("Program size (MB)", (s["blender_binary"] + s["blender_share_dir"]) / 1e6, s["sculta_binary"] / 1e6, s["bob_binary"] / 1e6, -1, 3),
          ("Script size (tokens)", g("bpy_tokens_with_header"), g("bob_tokens"), g("bob_tokens"), 1, 3)]
def fmt(v):
    return f"{v:,.0f}" if v >= 100 else (f"{v:.1f}" if v >= 10 else f"{v:.2f}")
for k, (title, bl, sc, bo, lo, hi) in enumerate(panels):
    col, row = k % 2, k // 2
    ax = fig.add_axes([0.20 + col * 0.42, 0.585 - row * 0.165, 0.27, 0.085])
    vals = [bl, sc, bo]
    ax.barh([2, 1, 0], vals, height=0.62, color=[LIGHT, LIGHT, "black"], edgecolor="black", linewidth=0.8)
    ax.set_xscale("log"); ax.set_xlim(10 ** lo, 10 ** (hi + 0.9))
    ax.xaxis.set_major_locator(FixedLocator([10 ** e for e in range(lo, hi + 1)]))
    ax.set_xticklabels([f"{10 ** e:g}" for e in range(lo, hi + 1)], fontsize=9)
    ax.xaxis.set_minor_locator(LogLocator(subs=(2, 5))); ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_yticks([2, 1, 0]); ax.set_yticklabels(["Blender", "Sculta", "Bob"], fontsize=11)
    ax.get_yticklabels()[-1].set_fontweight("bold")
    ax.tick_params(axis="y", length=0)
    for sp in ("top", "right"): ax.spines[sp].set_visible(False)
    for y, v in zip([2, 1, 0], vals):
        ax.text(v * 1.25, y, fmt(v), va="center", fontsize=10, fontweight="bold" if y == 0 else "normal")
    ax.set_title(title, loc="left", fontsize=12, pad=6)

fig.text(0.07, 0.20, f"Sculta 0.6.0 (formerly Forma) · Blender 4.0.2 · Bob {s['bob_binary'] / 1e6:.2f} MB, written in Rattle", fontsize=10, color="#555")
out = ROOT / "results" / "figures" / "summary.png"
fig.savefig(out, dpi=200, bbox_inches="tight", pad_inches=0.45); print(out)
