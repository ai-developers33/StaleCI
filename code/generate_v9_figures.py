#!/usr/bin/env python3
"""
Generate all 8 enlarged V9 vector PDF figures from single-source CSV/JSON tables,
including the new Figure 8 Equal-Budget Capacity Curves (`10%..100%`) comparing the
pre-frozen `Adaptive-Risk-Tiered-Gate` against hard gates and `Imports-First` across
the Seen-9 baseline, the Unseen-4 V9 Holdout, and the 3,006 Seeded Parallel-Agent Queue.

Supports `--out <dir>` so `code/verify_v9.py` regenerates all figures in an isolated
temporary directory without mutating tracked files in `paper/figures/`.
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


def make_fig5_v9_intervals_and_gha(v9_sum: dict, out_dir: Path) -> None:
    pi = v9_sum["paired_intervals"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 3.85), gridspec_kw={"width_ratios": [1.35, 1.0]})

    items = [
        ("Seen-9 Trees vs. File (719)", pi["seen9_trees_vs_file"], g6.TEAL),
        ("Seen-9 Trees vs. Imports (719)", pi["seen9_trees_vs_imports"], g6.TEAL),
        ("Unseen-4 V9 Trees vs. File (258)", pi["unseen4_v9_trees_vs_file"], g6.GREEN),
        ("Seen-9 ID Fixes vs. File (401)", pi["seen9_fixes_vs_file"], g6.SLATE),
        ("Seen-9 ID Fixes vs. Imports (401)", pi["seen9_fixes_vs_imports"], g6.SLATE),
        ("Pooled-12 ID Fixes vs. Imports (439)", pi["pooled12_fixes_vs_imports_v8_ledger"], g6.CORAL),
    ]
    y_pos = np.arange(len(items))[::-1]
    ax1.axvline(0.0, color="#222222", lw=1.1, ls="--")
    ax1.axhspan(-0.48, 0.48, color="#fde8e0", alpha=0.55, zorder=0)
    for yp, (lbl, rec, col) in zip(y_pos, items):
        diff = rec["diff_pp"]
        lo, hi = rec["ci95"]
        ax1.errorbar(
            diff, yp, xerr=[[diff - lo], [hi - diff]],
            fmt="o", color=col, ecolor=col, elinewidth=2.1, capsize=4, markersize=6.0, zorder=3,
        )
        txt = f"{diff:+.2f} [{lo:+.2f}, {hi:+.2f}]"
        ax1.text(hi + 0.8, yp, txt, va="center", ha="left", fontsize=8.0, fontweight="bold", color="#1a1a1a")
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels([it[0] for it in items], fontsize=8.5)
    ax1.set_xlim(-11, 68)
    ax1.set_xlabel("Symmetric-Hybrid Minus Comparator (pp)")
    ax1.set_title("(a) 95% Patch-Cluster Intervals Across Seen & Unseen Suites", fontsize=10.1, fontweight="bold")
    ax1.grid(axis="x", alpha=0.25)

    sig_rows = list(csv.DictReader((ROOT / "analysis/signals.csv").open(encoding="utf-8")))
    budgets = [0, 60, 300, 600, 1800, 3600]
    blbls = ["0s", "1m", "5m", "10m", "30m", "60m"]
    by_mode = {"any": [], "same": [], "end": []}
    sig_map = {(r["mode"], int(r["budget"])): int(r["signals"]) for r in sig_rows}
    for b in budgets:
        for m in by_mode:
            by_mode[m].append(sig_map[(m, b)])
    bx = np.arange(len(budgets))
    ax2.plot(bx, by_mode["any"], marker="o", lw=2.0, color=g6.CORAL, label="Any Failed Job")
    ax2.plot(bx, by_mode["same"], marker="s", lw=1.9, color=g6.TEAL, label="Same Job Name")
    ax2.plot(bx, by_mode["end"], marker="^", lw=1.9, color=g6.NAVY, label="Run Completed Red")
    ax2.axhline(34, color=g6.SLATE, ls="--", lw=1.0, label="Failing Runs (34)")
    ax2.set_xticks(bx)
    ax2.set_xticklabels(blbls, fontsize=8.5)
    ax2.set_ylim(0, 38)
    ax2.set_xlabel("Observation Window After Late Old-Commit Signal")
    ax2.set_ylabel("Observable Failure Signals (of 34)")
    ax2.set_title("(b) Public GitHub Actions Timing (6,886 Runs)", fontsize=10.1, fontweight="bold")
    ax2.legend(loc="lower right", frameon=True, fontsize=8.2)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(out_dir / "fig5_oss_live_pytest_and_gha.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    plt.close(fig)


def make_fig8_v9_equal_budget_curves(out_dir: Path) -> None:
    with (ROOT / "analysis/v9_tables/equal_budget_curves_v9.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(13.5, 3.85))

    def plot_queue(ax, qname: str, caps: list[int], xlabels: list[str], title: str, ylabel: str = "Expected ID-Verified Fixes") -> None:
        sub = [r for r in rows if r["queue"] == qname and int(r["budget_slots"]) in caps]
        series_specs = [
            ("adaptive_risk_tiered", "Adaptive-Tiered (Pre-Frozen)", g6.NAVY, "o", "-", 2.3),
            ("imports_first_then_line", "Direct-Imports -> Line", g6.GOLD, "s", "--", 1.9),
            ("line", "Line-Only (Random Sub.)", g6.SLATE, "^", "-.", 1.8),
            ("hybrid", "Hard Sym-Hybrid Gate", g6.TEAL, "D", "-", 1.9),
            ("random_all", "Random Candidate", "#999999", "x", ":", 1.5),
        ]
        xp = np.arange(len(caps))
        for pol, lbl, col, mk, ls, lw in series_specs:
            ymap = {int(r["budget_slots"]): float(r["expected_recoveries"]) for r in sub if r["policy"] == pol}
            yv = [ymap[c] for c in caps]
            ax.plot(xp, yv, marker=mk, ls=ls, lw=lw, color=col, label=lbl, markersize=5.4)
        ax.set_xticks(xp)
        ax.set_xticklabels(xlabels, fontsize=8.3)
        ax.set_xlabel("Retest Slot Budget (% of Queue)")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=9.9, fontweight="bold")
        ax.grid(alpha=0.25)

    plot_queue(
        ax1,
        "seeded_3006_parallel_agents",
        [301, 752, 1020, 1503, 2254, 3006],
        ["10%", "25%", "34%\n(1020)", "50%", "75%", "100%"],
        "(a) Seeded Parallel Agents (N=3,006)",
        ylabel="Expected Valid Green Repairs",
    )
    plot_queue(
        ax2,
        "seen9_600_all_comparable",
        [60, 150, 210, 300, 450, 600],
        ["10%", "25%", "35%\n(210)", "50%", "75%", "100%"],
        "(b) Seen-9 All Comparable (N=600)",
    )
    plot_queue(
        ax3,
        "unseen4_v9_134_all_comparable",
        [13, 34, 67, 100, 134],
        ["10%\n(13)", "25%\n(34)", "50%\n(67)", "75%\n(100)", "100%\n(134)"],
        "(c) Unseen-4 V9 Holdout (N=134)",
    )
    ax1.legend(loc="lower right", frameon=True, fontsize=7.6)

    fig.tight_layout(pad=0.8)
    fig.savefig(out_dir / "fig8_equal_budget_adaptive_v9.pdf", bbox_inches="tight", metadata={"CreationDate": None})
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
    v9_sum = json.loads((ROOT / "analysis/v9_audit_summary.json").read_text(encoding="utf-8"))

    g6.make_fig1_pathology_and_u0()
    g6.make_fig2_agent_replays_and_contrasts(t3)
    g6.make_fig3_controlled_pairs(t4)
    g6.make_fig4_quixbugs_stress_and_noise(pols, v6_sum)
    make_fig5_v9_intervals_and_gha(v9_sum, out_dir)
    g6.make_fig6_latency_and_12runner_contention(v6_sum)
    g6.make_fig7_cascade_and_artifacts()
    make_fig8_v9_equal_budget_curves(out_dir)
    print("Generated all 8 V9 vector PDF figures in", out_dir)


if __name__ == "__main__":
    main()
