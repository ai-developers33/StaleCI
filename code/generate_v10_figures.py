#!/usr/bin/env python3
"""
Generate all 8 V10 vector PDF figures from single-source CSV/JSON tables, including Figure 8
(Serial Execution-Time Curves on V10 Multi-Module Packages, 5-Minute Time Resolution on V9,
and Mixed Tier 4-5 Ranking vs. Heuristic Stopping Net Utility).
Supports `--out <dir>` so `code/verify_v10.py` never mutates `paper/figures/*.pdf` in place.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["pdf.fonttype"] = 42
import matplotlib.pyplot as plt
import numpy as np

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import generate_v6_figures as g6


def make_fig5_v10_intervals_and_gha(v10_sum: dict, out_dir: Path) -> None:
    pi = v10_sum["paired_intervals"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 3.95), gridspec_kw={"width_ratios": [1.38, 1.0]})

    items = [
        ("All-20 Trees vs. File (1,366)", pi["all20_trees_vs_file"], g6.NAVY),
        ("All-20 Trees vs. Imports (1,366)", pi["all20_trees_vs_imports"], g6.NAVY),
        ("Unseen-4 V10 Trees vs. Imports (234)", pi["v10_4repo_trees_vs_imports"], g6.GREEN),
        ("Seen-9 Fixes vs. Imports (401)", pi["seen9_fixes_vs_imports"], g6.SLATE),
        ("Pooled-12 Click74 Fixes vs. Imp.", pi["pooled12_click74_fixes_vs_imports"], g6.CORAL),
        ("All-20 Fixes vs. Imports", pi["all20_click74_fixes_vs_imports"], g6.TEAL),
    ]
    y_pos = np.arange(len(items))[::-1]
    ax1.axvline(0.0, color="#222222", lw=1.1, ls="--")
    for yp, (lbl, rec, col) in zip(y_pos, items):
        diff = rec["diff_pp"]
        lo, hi = rec["ci95"]
        ax1.errorbar(diff, yp, xerr=[[diff - lo], [hi - diff]], fmt="o", color=col, ecolor=col, elinewidth=2.1, capsize=4, markersize=5.8, zorder=3)
        ax1.text(hi + 0.8, yp, f"{diff:+.2f} [{lo:+.2f}, {hi:+.2f}]", va="center", ha="left", fontsize=7.9, fontweight="bold", color="#1a1a1a")
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels([it[0] for it in items], fontsize=8.4)
    ax1.set_xlim(-22, 58)
    ax1.set_xlabel("Symmetric-Hybrid Minus Comparator (pp)")
    ax1.set_title("(a) 95% Patch-Cluster Intervals Across 20 Packages", fontsize=10.0, fontweight="bold")
    ax1.grid(axis="x", alpha=0.25)

    sig_rows = list(csv.DictReader((ROOT / "analysis/signals.csv").open(encoding="utf-8")))
    budgets = [0, 60, 300, 600, 1800, 3600]
    blbls = ["0s", "1m", "5m", "10m", "30m", "60m"]
    sig_map = {(r["mode"], int(r["budget"])): int(r["signals"]) for r in sig_rows}
    bx = np.arange(len(budgets))
    for mode, lbl, mk, col in [("any", "Any Failed Job", "o", g6.CORAL), ("same", "Same Job Name", "s", g6.TEAL), ("end", "Run Completed Red", "^", g6.NAVY)]:
        ax2.plot(bx, [sig_map[(mode, b)] for b in budgets], marker=mk, lw=1.9, color=col, label=lbl)
    ax2.axhline(34, color=g6.SLATE, ls="--", lw=1.0, label="Failing Runs (34)")
    ax2.set_xticks(bx)
    ax2.set_xticklabels(blbls, fontsize=8.4)
    ax2.set_ylim(0, 38)
    ax2.set_xlabel("Observation Window After Late Old-Commit Signal")
    ax2.set_ylabel("Observable Failure Signals (of 34)")
    ax2.set_title("(b) Public GitHub Actions Timing (6,886 Runs)", fontsize=10.0, fontweight="bold")
    ax2.legend(loc="lower right", frameon=True, fontsize=8.0)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(out_dir / "fig5_oss_live_pytest_and_gha.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    plt.close(fig)


def make_fig8_v10_time_and_stopping(out_dir: Path) -> None:
    with (ROOT / "analysis/v10_tables/time_budget_curves_v10.csv").open(encoding="utf-8") as f:
        tb = list(csv.DictReader(f))
    with (ROOT / "analysis/v10_tables/mixed_tier45_stopping_v10.csv").open(encoding="utf-8") as f:
        mx = list(csv.DictReader(f))

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(13.6, 3.85))

    # Panel (a): V10 Multi-Module Serial Time Curves
    secs = [60.0, 120.0, 180.0, 300.0, 480.0]
    xl = ["1m", "2m", "3m", "5m\n(300s)", "8m"]
    xp = np.arange(len(secs))
    sub10 = {(float(r["budget_sec"]), r["policy"]): float(r["mean_fixes"]) for r in tb if r["queue"] == "v10_mm_retrospective_comparable"}
    for pol, lbl, col, mk, ls in [
        ("v10_costrate_ranking", "V10-CostRate (w_T / d_base)", g6.NAVY, "o", "-"),
        ("strict_first_lag_id", "Strict-First (Duration-Blind)", g6.TEAL, "s", "--"),
        ("line_only_random", "Line-Only (5k Random Orders)", g6.SLATE, "^", "-."),
        ("v10_slot_order_ranking", "Duration-Blind Slot Order", g6.CORAL, "D", ":"),
    ]:
        ax1.plot(xp, [sub10[(s, pol)] for s in secs], marker=mk, ls=ls, lw=2.1, color=col, label=lbl)
    ax1.set_xticks(xp)
    ax1.set_xticklabels(xl, fontsize=8.3)
    ax1.set_xlabel("Serial Execution-Time Budget")
    ax1.set_ylabel("Completed Verified Recoveries")
    ax1.set_title("(a) V10 Multi-Module Serial Time Budget", fontsize=9.8, fontweight="bold")
    ax1.legend(loc="upper left", frameon=True, fontsize=7.4)
    ax1.grid(alpha=0.25)

    # Panel (b): V9 300s (5-min) Serial Time Resolution
    sub9 = {r["policy"]: float(r["mean_fixes"]) for r in tb if r["queue"] == "v9_134_retrospective_comparable" and float(r["budget_sec"]) == 300.0}
    bars = [
        ("V10-CostRate\n(w_T/d_base)", sub9["v10_costrate_ranking"], g6.NAVY),
        ("Imports-First\n(Random)", sub9["imports_first_random"], g6.GOLD),
        ("Line-Only\n(Random)", sub9["line_only_random"], g6.SLATE),
        ("Duration-Blind\nSlot / Strict", sub9["v10_slot_order_ranking"], g6.CORAL),
    ]
    bx = np.arange(len(bars))
    vals = [b[1] for b in bars]
    ax2.bar(bx, vals, color=[b[2] for b in bars], width=0.58)
    for idx_b, v in enumerate(vals):
        ax2.text(idx_b, v + 1.0, f"{v:.1f}", ha="center", va="bottom", fontsize=8.4, fontweight="bold")
    ax2.set_xticks(bx)
    ax2.set_xticklabels([b[0] for b in bars], fontsize=8.0)
    ax2.set_ylim(0, max(vals) + 8)
    ax2.set_ylabel("Completed Recoveries in 300s")
    ax2.set_title("(b) V9 Holdout 5-Minute Budget (N=134)", fontsize=9.8, fontweight="bold")
    ax2.grid(axis="y", alpha=0.25)

    # Panel (c): Mixed Tier 4-5 Net Utility at 50% Slot Capacity Across Collision Regimes
    scens = [("low_9_collisions", "Low\n(9 Coll.)"), ("moderate_27_collisions", "Moderate\n(27 Coll.)"), ("heavy_54_collisions", "Heavy\n(54 Coll.)")]
    sx = np.arange(len(scens))
    mx50 = {}
    for r in mx:
        if r["mode"] == "slot" and int(r["budget"]) < int(r["queue_size"]):
            mx50[(r["scenario"], r["policy"])] = float(r["balanced_net_utility"])
    for pol, lbl, col, mk, ls in [
        ("v10_adaptive_stopped", "V10-Adaptive-Stopped", g6.GREEN, "o", "-"),
        ("v10_ranking_only", "V10-Ranking-Only (No Stop)", g6.NAVY, "s", "--"),
        ("strict_first_lag_noise", "Strict-First (2-Tier)", g6.CORAL, "^", "-."),
        ("line_only_random", "Line-Only (Random)", g6.SLATE, "x", ":"),
    ]:
        ax3.plot(sx, [mx50[(s[0], pol)] for s in scens], marker=mk, ls=ls, lw=2.1, color=col, label=lbl)
    ax3.set_xticks(sx)
    ax3.set_xticklabels([s[1] for s in scens], fontsize=8.3)
    ax3.set_xlabel("Tier 4-5 Collision Density (50% Slot Budget)")
    ax3.set_ylabel("Balanced Net Utility")
    ax3.set_title("(c) Ranking vs. Heuristic Stopping", fontsize=9.8, fontweight="bold")
    ax3.legend(loc="lower left", frameon=True, fontsize=7.4)
    ax3.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(out_dir / "fig8_v10_time_and_stopping.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "paper" / "figures")
    args = ap.parse_args()
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    g6.FIG_DIR = out_dir

    pols = g6.load_policies()
    t3 = g6.load_table3()
    t4 = g6.load_table4()
    v6_sum = json.loads((ROOT / "analysis/v6_reconciliation_summary.json").read_text(encoding="utf-8"))
    v10_sum = json.loads((ROOT / "analysis/v10_audit_summary.json").read_text(encoding="utf-8"))

    g6.make_fig1_pathology_and_u0()
    g6.make_fig2_agent_replays_and_contrasts(t3)
    g6.make_fig3_controlled_pairs(t4)
    g6.make_fig4_quixbugs_stress_and_noise(pols, v6_sum)
    make_fig5_v10_intervals_and_gha(v10_sum, out_dir)
    g6.make_fig6_latency_and_12runner_contention(v6_sum)
    g6.make_fig7_cascade_and_artifacts()
    make_fig8_v10_time_and_stopping(out_dir)
    print("Generated all 8 V10 vector PDF figures in", out_dir)


if __name__ == "__main__":
    main()
