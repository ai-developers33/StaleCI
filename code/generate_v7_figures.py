#!/usr/bin/env python3
"""
Generate all 7 enlarged V7 vector PDF figures from single-source CSV/JSON tables,
incorporating the 1,081-observation 9-repository pre-frozen prospective untouched holdout
(719 verified trees, 405 untouched live pytest fixes, 450 pooled 12-repo live pytest fixes).
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import generate_v6_figures as g6

FIG_DIR = ROOT / "paper" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)


def make_fig5_v7_prospective_oss_and_gha(v6_sum: dict, v7_sum: dict) -> None:
    oss3 = v6_sum["part_d_oss_v6_and_row_reconciliation"]["oss_v6_policies_and_collections"]["all"]
    ut_v = v7_sum["untouched_9repo_verified_admit"]
    ut_f = v7_sum["untouched_9repo_live_fixes"]
    p12 = v7_sum["pooled_12repo_oss_totals"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 3.9))

    cats = [
        "Core 3-Repo\nTrees (155)",
        "Prospective 9\nTrees (719)",
        "Prospective 9\nLive Fix (405)",
        "Pooled 12-Repo\nLive Fix (450)",
    ]
    file_pct = [
        100 * oss3["verified_admit"]["file"] / 155,
        100 * ut_v["file"] / ut_v["n"],
        100 * ut_f["file"] / ut_f["n"],
        100 * p12["live_fixes_file"] / p12["live_fixes_n"],
    ]
    imp_pct = [
        100 * oss3["verified_admit"]["line_imports"] / 155,
        100 * ut_v["line_imports"] / ut_v["n"],
        100 * ut_f["line_imports"] / ut_f["n"],
        100 * p12["live_fixes_line_imports"] / p12["live_fixes_n"],
    ]
    hyb_pct = [
        100 * oss3["verified_admit"]["symmetric_hybrid"] / 155,
        100 * ut_v["symmetric_hybrid"] / ut_v["n"],
        100 * ut_f["symmetric_hybrid"] / ut_f["n"],
        100 * p12["live_fixes_symmetric_hybrid"] / p12["live_fixes_n"],
    ]
    meth_pct = [
        100 * oss3["verified_admit"]["symmetric_hybrid"] / 155,
        100 * ut_v["method_only_hybrid_exploratory"] / ut_v["n"],
        100 * ut_f["method_only_hybrid_exploratory"] / ut_f["n"],
        100 * (oss3["live_fixes_admit"]["symmetric_hybrid"] + ut_f["method_only_hybrid_exploratory"]) / p12["live_fixes_n"],
    ]

    x = np.arange(len(cats))
    w = 0.20
    ax1.bar(x - 1.5 * w, file_pct, width=w, color=g6.SLATE, label="File-Overlap")
    ax1.bar(x - 0.5 * w, imp_pct, width=w, color=g6.GOLD, label="Line + Direct-Imports")
    ax1.bar(x + 0.5 * w, hyb_pct, width=w, color=g6.TEAL, label="Pre-Frozen Sym-Hybrid")
    ax1.bar(x + 1.5 * w, meth_pct, width=w, color=g6.GREEN, alpha=0.88, label="Method-Only AST (Explor.)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(cats, fontsize=9.1)
    ax1.set_ylim(0, 106)
    ax1.set_ylabel("Admitted / Retained (%)")
    ax1.set_title("(a) 12-Repo OSS Trees (874) & Live Fixes (450)")
    ax1.legend(loc="upper left", frameon=True, fontsize=8.3)
    ax1.grid(axis="y", alpha=0.25)

    sig_rows = list(csv.DictReader((ROOT / "analysis/signals.csv").open(encoding="utf-8")))
    budgets = [0, 60, 300, 600, 1800, 3600]
    blbls = ["0s", "1m", "5m", "10m", "30m", "60m"]
    by_mode = {"any": [], "same": [], "end": []}
    sig_map = {(r["mode"], int(r["budget"])): int(r["signals"]) for r in sig_rows}
    for b in budgets:
        for m in by_mode:
            by_mode[m].append(sig_map[(m, b)])

    bx = np.arange(len(budgets))
    ax2.plot(bx, by_mode["any"], marker="o", lw=2.1, color=g6.CORAL, label="Any Failed Job on Newer Run")
    ax2.plot(bx, by_mode["same"], marker="s", lw=2.0, color=g6.TEAL, label="Matching Failed Job Name")
    ax2.plot(bx, by_mode["end"], marker="^", lw=2.0, color=g6.NAVY, label="Completed Failed Workflow Run")
    ax2.axhline(34, color=g6.SLATE, ls="--", lw=1.1, label="Total Failing Target Runs (34)")
    ax2.set_xticks(bx)
    ax2.set_xticklabels(blbls)
    ax2.set_ylim(0, 38)
    ax2.set_xlabel("Observation Window After Late Old-Commit Signal")
    ax2.set_ylabel("Observable Failure Signals (of 34)")
    ax2.set_title("(b) Public GitHub Actions Timing (6,886 Runs)")
    ax2.legend(loc="lower right", frameon=True, fontsize=8.5)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig5_oss_live_pytest_and_gha.pdf", bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    pols = g6.load_policies()
    t3 = g6.load_table3()
    t4 = g6.load_table4()
    v6_sum = json.loads((ROOT / "analysis/v6_reconciliation_summary.json").read_text())
    v7_sum = json.loads((ROOT / "analysis/v7_prospective_9repo_summary.json").read_text())

    g6.make_fig1_pathology_and_u0()
    g6.make_fig2_agent_replays_and_contrasts(t3)
    g6.make_fig3_controlled_pairs(t4)
    g6.make_fig4_quixbugs_stress_and_noise(pols, v6_sum)
    make_fig5_v7_prospective_oss_and_gha(v6_sum, v7_sum)
    g6.make_fig6_latency_and_12runner_contention(v6_sum)
    g6.make_fig7_cascade_and_artifacts()
    print("Generated all 7 V7 vector PDF figures in", FIG_DIR)


if __name__ == "__main__":
    main()
