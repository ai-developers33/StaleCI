#!/usr/bin/env python3
"""
Generate all 9 V19 vector PDF figures with enlarged, publication-legible typography (Type 42 fonts),
including `fig8_v19_time_and_stopping.pdf` and `fig16_v19_four_policies_fresh_holdout.pdf`
(synthesizing all four pre-frozen V19 policies across Dev-20, Cohort A, Cohort B, Brand-New Cohort C,
Total 12-Package Unseen Holdout, All-32 Packages, and the 4 failing-tip stress suites).
Supports `--out <dir>` so `code/verify_v19.py` never modifies `paper/figures/*.pdf` in place.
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


def make_fig5_v19_intervals_and_gha(v19_sum: dict, out_dir: Path) -> None:
    pi = v19_sum["paired_intervals"]
    pi15 = v19_sum["v15_paired_intervals"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.9, 4.35), gridspec_kw={"width_ratios": [1.48, 1.0]})

    items = [
        ("All-20 Replays vs. File (1,366)", pi["all20_trees_vs_file"], g6.NAVY),
        ("All-20 Replays vs. Imports (1,366)", pi["all20_trees_vs_imports"], g6.NAVY),
        ("V10-4 Replays vs. Imports (234)", pi["v10_4repo_trees_vs_imports"], g6.GREEN),
        ("All-20 Fixes vs. Imports (664)", pi["all20_click74_fixes_vs_imports"], g6.TEAL),
        ("Cohort A Replays vs. Imports (198)", pi15["v15_4repo_trees_vs_imports"], g6.CORAL),
        ("Cohort A Fixes vs. Imports (137)", pi15["v15_4repo_fixes_vs_imports"], "#7b2cbf"),
        ("24-Pkg Fixes vs. Imports (801)", pi15["all24_fixes_vs_imports"], g6.SLATE),
    ]
    y_pos = np.arange(len(items))[::-1]
    ax1.axvline(0.0, color="#222222", lw=1.2, ls="--")
    for yp, (lbl, rec, col) in zip(y_pos, items):
        diff = rec["diff_pp"]
        lo, hi = rec["ci95"]
        ax1.errorbar(diff, yp, xerr=[[diff - lo], [hi - diff]], fmt="o", color=col, ecolor=col, elinewidth=2.3, capsize=4.5, markersize=6.2, zorder=3)
        ax1.text(hi + 0.9, yp, f"{diff:+.2f} [{lo:+.2f}, {hi:+.2f}]", va="center", ha="left", fontsize=9.2, fontweight="bold", color="#1a1a1a")
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels([it[0] for it in items], fontsize=9.5)
    ax1.tick_params(axis="x", labelsize=9.4)
    ax1.set_xlim(-22, 76)
    ax1.set_xlabel("Symmetric-Hybrid Minus Comparator (pp)", fontsize=10.0, fontweight="bold")
    ax1.set_title("(a) Baseline Hybrid vs. Imports CIs (24 Packages)", fontsize=10.7, fontweight="bold")
    ax1.grid(axis="x", alpha=0.25)

    sig_rows = list(csv.DictReader((ROOT / "analysis/signals.csv").open(encoding="utf-8")))
    budgets = [0, 60, 300, 600, 1800, 3600]
    blbls = ["0s", "1m", "5m", "10m", "30m", "60m"]
    sig_map = {(r["mode"], int(r["budget"])): int(r["signals"]) for r in sig_rows}
    bx = np.arange(len(budgets))
    for mode, lbl, mk, col in [("any", "Any Failed Job", "o", g6.CORAL), ("same", "Same Job Name", "s", g6.TEAL), ("end", "Run Completed Red", "^", g6.NAVY)]:
        ax2.plot(bx, [sig_map[(mode, b)] for b in budgets], marker=mk, lw=2.1, markersize=5.8, color=col, label=lbl)
    ax2.axhline(34, color=g6.SLATE, ls="--", lw=1.2, label="Failing Runs (34)")
    ax2.set_xticks(bx)
    ax2.set_xticklabels(blbls, fontsize=9.5)
    ax2.tick_params(axis="y", labelsize=9.4)
    ax2.set_ylim(0, 38)
    ax2.set_xlabel("Window After Late Old-Commit Signal", fontsize=10.0, fontweight="bold")
    ax2.set_ylabel("Observable Failure Signals (of 34)", fontsize=10.0, fontweight="bold")
    ax2.set_title("(b) GitHub Actions Timing (6,886 Runs)", fontsize=10.8, fontweight="bold")
    ax2.legend(loc="lower right", frameon=True, fontsize=9.0)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.9)
    fig.savefig(out_dir / "fig5_oss_live_pytest_and_gha.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    plt.close(fig)


def make_fig8_v19_time_and_stopping(out_dir: Path) -> None:
    t_dir = ROOT / "analysis/v19_tables"
    with (t_dir / "serial_time_comparison_v19.csv").open(encoding="utf-8") as f:
        tb = list(csv.DictReader(f))
    with (t_dir / "mixed_controls_v19.csv").open(encoding="utf-8") as f:
        mx = list(csv.DictReader(f))

    fig, ((ax1, ax2), (ax3, ax4)) = plt.subplots(2, 2, figsize=(10.8, 7.0))

    secs = [60, 120, 180, 300, 480]
    xl = ["1m", "2m", "3m", "5m (300s)", "8m"]
    xp = np.arange(len(secs))

    with (t_dir / "first_pass_sensitivity_v19.csv").open(encoding="utf-8") as f_fp:
        fp_tb = list(csv.DictReader(f_fp))
    sub146 = {(int(r["budget_sec"]), r["policy"]): float(r["fixes"]) for r in tb if r["queue"] == "v10_bp_validated_146"}
    for r in fp_tb:
        if r["queue"] == "v10_bp_validated_146" and r["policy"] == "pass_short":
            sub146[(int(r["budget_sec"]), "one_pass_then_shortest_exp")] = float(r["cases"])
    for pol, lbl, col, mk, ls in [
        ("shortest_first", "Shortest-First (127 / 30p, post)", g6.GOLD, "P", "-"),
        ("five_tier_costrate", "Five-Tier Cost-Rate (127 / 30p, froz.)", g6.NAVY, "o", "--"),
        ("one_pass_then_shortest_exp", "1-Pass+Shortest (108 / 34p, exp.)", "#7b2cbf", "*", "-."),
        ("round_robin_costrate", "Round-Robin Cost (77 / 34p, post)", g6.GREEN, "v", "-"),
        ("strict_first_no_duration", "Strict-First No-Dur (72 / 34p, froz.)", g6.TEAL, "s", "--"),
        ("line_only_random_5k", "Line-Only Random (67.8, froz.)", g6.SLATE, "^", ":"),
    ]:
        ax1.plot(xp, [sub146[(s, pol)] for s in secs], marker=mk, ls=ls, lw=2.1, markersize=5.8, color=col, label=lbl)
    ax1.set_xticks(xp); ax1.set_xticklabels(xl, fontsize=9.4); ax1.tick_params(axis="y", labelsize=9.4)
    ax1.set_xlabel("Serial Execution-Time Budget", fontsize=9.8, fontweight="bold")
    ax1.set_ylabel("Validated Repair Recoveries", fontsize=9.8, fontweight="bold")
    ax1.set_title("(a) V10 Validated Queue (N=146, 34 Fix Patches)", fontsize=10.5, fontweight="bold")
    ax1.legend(loc="lower right", frameon=True, fontsize=8.0)
    ax1.grid(alpha=0.25)

    with (t_dir / "v17_unseen_holdout_time_v19.csv").open(encoding="utf-8") as f_15:
        v15_tb = [r for r in csv.DictReader(f_15) if r["queue"] == "v15_bp_validated_138"]
    secs15 = ["30s", "60s", "120s", "50pct_queue", "300s", "480s"]
    xl15 = ["30s", "1m", "2m", "50% (187.53s)", "5m", "8m"]
    xp15 = np.arange(len(secs15))
    sub138 = {(r["budget_tag"], r["policy"]): float(r["cases"]) for r in v15_tb}
    ax2.axvline(3, color="#555555", lw=1.1, ls=":")
    for pol, lbl, col, mk, ls in [
        ("shortest_first", "Shortest-First (110 / 27p @ 50%)", g6.GOLD, "P", "-"),
        ("five_tier_costrate", "Five-Tier Cost-Rate (109 / 31p @ 50%)", g6.NAVY, "o", "--"),
        ("one_pass_then_shortest", "1-Pass+Shortest (108 / 35p @ 50%, froz.)", "#7b2cbf", "*", "-."),
        ("strict_first_no_duration", "Strict-First No-Dur (73 / 35p @ 50%)", g6.TEAL, "s", "--"),
        ("round_robin_costrate", "Round-Robin Cost (64 / 35p @ 50%)", g6.GREEN, "v", "-"),
    ]:
        ax2.plot(xp15, [sub138[(st_tag, pol)] for st_tag in secs15], marker=mk, ls=ls, lw=2.1, markersize=5.8, color=col, label=lbl)
    ax2.set_xticks(xp15); ax2.set_xticklabels(xl15, fontsize=9.1); ax2.tick_params(axis="y", labelsize=9.4)
    ax2.set_xlabel("Serial Execution-Time Budget (Pre-Frozen V15)", fontsize=9.8, fontweight="bold")
    ax2.set_ylabel("Unseen-Repo Validated Recoveries", fontsize=9.8, fontweight="bold")
    ax2.set_title("(b) Prior Holdout Cohort A (N=138, 35 Patches)", fontsize=10.5, fontweight="bold")
    ax2.legend(loc="lower right", frameon=True, fontsize=8.0)
    ax2.grid(alpha=0.25)

    p2f_scens = [("low_9_p2f", "Low (9)"), ("moderate_27_p2f", "Moderate (27)"), ("heavy_54_p2f", "Heavy (54)")]
    sx = np.arange(len(p2f_scens))
    mx_p2f = {}
    for r in mx:
        if r["suite"] == "passing_tip_p2f" and r["injected_lag"] == "original_1to3" and r["mode"] == "slot_1000perm" and int(r["budget"]) in (93, 102, 116):
            mx_p2f[(r["scenario"], r["policy"])] = float(r["net_utility"])
    for pol, lbl, col, mk, ls in [
        ("hybrid_first_random_ties", "Hybrid-First (Random Ties)", g6.GOLD, "P", "-"),
        ("hard_hybrid_no_spillover", "Hard Hybrid (No Spillover)", g6.TEAL, "D", "--"),
        ("five_tier_adaptive_stop", "Five-Tier + Heuristic Stop", g6.GREEN, "o", "-"),
        ("five_tier_no_stop", "Five-Tier (No Stop)", g6.NAVY, "s", "--"),
        ("strict_first_lag", "Strict-First (Lag+Tie)", g6.CORAL, "^", "-."),
    ]:
        ax3.plot(sx, [mx_p2f[(s[0], pol)] for s in p2f_scens], marker=mk, ls=ls, lw=2.1, markersize=5.8, color=col, label=lbl)
    ax3.set_xticks(sx); ax3.set_xticklabels([s[1] for s in p2f_scens], fontsize=9.4); ax3.tick_params(axis="y", labelsize=9.4)
    ax3.set_xlabel("Passing-Tip Collisions (50% Slots, Lag 1..3)", fontsize=9.8, fontweight="bold")
    ax3.set_ylabel("Balanced Net Utility", fontsize=9.8, fontweight="bold")
    ax3.set_title("(c) Passing-Tip Stress Test (9 Cases x 1,3,6)", fontsize=10.5, fontweight="bold")
    ax3.legend(loc="lower left", frameon=True, fontsize=8.3)
    ax3.grid(alpha=0.25)

    f2f_scens = [("low_6_f2f", "Low (6)"), ("moderate_18_f2f", "Moderate (18)"), ("heavy_36_f2f", "Heavy (36)")]
    mx_f2f = {}
    for r in mx:
        if r["suite"] == "failing_tip_f2f_bp_valid" and r["mode"] == "time_300s_det1":
            mx_f2f[(r["scenario"], r["policy"])] = float(r["net_utility"])
    for pol, lbl, col, mk, ls in [
        ("hard_hybrid_costrate", "Hard Hybrid Cost-Rate", g6.TEAL, "D", "--"),
        ("five_tier_costrate_stop", "Five-Tier Cost-Rate + Stop", g6.GREEN, "o", "-"),
        ("five_tier_costrate_no_stop", "Five-Tier Cost-Rate (No Stop)", g6.NAVY, "s", "--"),
        ("two_weight_strict_costrate", "Two-Weight Cost-Rate", g6.GOLD, "v", "-."),
        ("failing_H_first_shortest", "Failing-H-First + Shortest", g6.CORAL, "^", ":"),
    ]:
        ax4.plot(sx, [mx_f2f[(s[0], pol)] for s in f2f_scens], marker=mk, ls=ls, lw=2.1, markersize=5.8, color=col, label=lbl)
    ax4.set_xticks(sx); ax4.set_xticklabels([s[1] for s in f2f_scens], fontsize=9.4); ax4.tick_params(axis="y", labelsize=9.4)
    ax4.set_xlabel("Failing-Tip Collisions (300s Budget, Lag 1..5)", fontsize=9.8, fontweight="bold")
    ax4.set_ylabel("Balanced Net Utility", fontsize=9.8, fontweight="bold")
    ax4.set_title("(d) Failing-Tip Stress Test (exit_H=1, 6 Cases x 1,3,6)", fontsize=10.5, fontweight="bold")
    ax4.legend(loc="lower left", frameon=True, fontsize=8.3)
    ax4.grid(alpha=0.25)

    fig.tight_layout(pad=1.0)
    fig.savefig(out_dir / "fig8_v19_time_and_stopping.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    plt.close(fig)


def make_fig16_v19_four_policies_fresh_holdout(v19_sum: dict, out_dir: Path) -> None:
    """
    V19 2x2 vector PDF figure (`fig16_v19_four_policies_fresh_holdout.pdf`) synthesizing all 4
    pre-frozen V19 policies across Brand-New Cohort C, all 7 screening cohorts (100% CIs > 0),
    realistic mixed-queue Two-Tier utility gains, and 4 zero-regression failing-tip stress suites.
    """
    t_dir = ROOT / "analysis/v19_tables"
    sched = {(r["queue"], r["budget_tag"], r["policy"]): r for r in csv.DictReader((t_dir / "v19_short_budget_and_twotier_v19.csv").open(encoding="utf-8"))}
    real_mix = {(r["realistic_queue"], int(float(r["budget_sec"])), r["policy"]): r for r in csv.DictReader((t_dir / "v19_twotier_realistic_mixed_utility_v19.csv").open(encoding="utf-8"))}
    stress = {(r["stress_suite"], int(float(r["budget_sec"])), r["policy"]): r for r in csv.DictReader((t_dir / "v19_regression_prevention_stress_v19.csv").open(encoding="utf-8"))}
    v19_info = v19_sum["v19_fresh_cohort_c_and_four_policies"]
    sel_ci = v19_info["ctor_leaf_selective_hybrid_intervals"]

    fig, ((ax1, ax2), (ax3, ax4)) = plt.subplots(2, 2, figsize=(11.1, 7.3))

    # Panel (a): Policy 1 (`budget_adaptive_one_pass` & `queue_scaled_adaptive_one_pass`) on Brand-New Cohort C (N=125, 28p, 790.08s)
    b_tags = ["30s", "60s", "120s", "180s", "300s", "50pct_queue", "480s"]
    b_lbls = ["30s", "60s", "120s", "180s*", "300s", "50% (380s)", "480s"]
    xp = np.arange(len(b_tags))
    ax1.axvline(3, color="#666666", lw=1.1, ls=":")
    for pol, lbl, col, mk, ls in [
        ("queue_scaled_adaptive_one_pass", "Queue-Scaled Adaptive 1-Pass (85/22p@180s, 98/28p@50%)", g6.GREEN, "D", "-"),
        ("budget_adaptive_one_pass", "Budget-Adaptive 1-Pass (51/18p@60s, 71/20p@120s, 98/28p@50%)", "#7b2cbf", "*", "--"),
        ("one_pass_then_shortest", "Old 1-Pass+Shortest (20/20p@60s, 24/24p@120s)", g6.CORAL, "v", ":"),
        ("two_tier_risk_costrate", "Two-Tier Risk Cost-Rate (92/26p@300s, 98/28p@50%)", g6.TEAL, "o", "-."),
        ("shortest_first", "Shortest-First (92/22p@300s, 98/23p@50%)", g6.GOLD, "P", "--"),
    ]:
        ys = [int(sched[("cohort_c_v19_bp_125", bt, pol)]["cases"]) for bt in b_tags]
        ax1.plot(xp, ys, marker=mk, ls=ls, lw=2.1, markersize=5.6, color=col, label=lbl)
    ax1.set_xticks(xp); ax1.set_xticklabels(b_lbls, fontsize=8.7); ax1.tick_params(axis="y", labelsize=9.2)
    ax1.set_xlabel("Serial Budget (*180s Cutoff Preserves Exact 1-Pass)", fontsize=9.5, fontweight="bold")
    ax1.set_ylabel("Validated Recoveries (of 125)", fontsize=9.5, fontweight="bold")
    ax1.set_title("(a) Brand-New Cohort C (N=125, 28 Patches, 760s)", fontsize=10.3, fontweight="bold")
    ax1.legend(loc="lower right", frameon=True, fontsize=7.3)
    ax1.grid(alpha=0.25)

    # Panel (b): Policy 2 Ctor-Leaf-Selective-Hybrid 95% Patch-Cluster CIs Across All 7 Cohorts (All Exclude 0.00!)
    ci_items = [
        ("Dev-20 Fixes vs. Sym-Hyb (664)", sel_ci["dev_20_packages"]["fixes_vs_sym_hybrid"], g6.NAVY),
        ("Cohort A Fixes vs. Sym-Hyb (137)", sel_ci["cohort_a_unseen_4pkg"]["fixes_vs_sym_hybrid"], "#7b2cbf"),
        ("Cohort B Fixes vs. Sym-Hyb (103)", sel_ci["cohort_b_fresh_4pkg"]["fixes_vs_sym_hybrid"], g6.GREEN),
        ("Cohort C Fixes vs. Sym-Hyb (125)", sel_ci["cohort_c_brand_new_4pkg"]["fixes_vs_sym_hybrid"], g6.CORAL),
        ("Cohort C Fixes vs. Dir-Imp (125)", sel_ci["cohort_c_brand_new_4pkg"]["fixes_vs_direct_imports"], g6.GOLD),
        ("Fresh-8 (B+C) vs. Sym-Hyb (228)", sel_ci["fresh_8pkg_bc"]["fixes_vs_sym_hybrid"], g6.TEAL),
        ("Unseen-12 (A+B+C) vs. Sym-Hyb (365)", sel_ci["total_12pkg_unseen_abc"]["fixes_vs_sym_hybrid"], "#1d3557"),
        ("All-32 Fixes vs. Sym-Hyb (1,029)", sel_ci["all_32_packages"]["fixes_vs_sym_hybrid"], "#2a9d8f"),
    ]
    yp2 = np.arange(len(ci_items))[::-1]
    ax2.axvline(0.0, color="#222222", lw=1.2, ls="--")
    for yv, (lbl, rec, col) in zip(yp2, ci_items):
        d = rec["diff_pp"]
        lo, hi = rec["ci95"]
        ax2.errorbar(d, yv, xerr=[[d - lo], [hi - d]], fmt="o", color=col, ecolor=col, elinewidth=2.2, capsize=4.0, markersize=5.5, zorder=3)
        ax2.text(hi + 0.8, yv, f"{d:+.2f} [{lo:+.2f}, {hi:+.2f}]", va="center", ha="left", fontsize=8.2, fontweight="bold", color="#1a1a1a")
    ax2.set_yticks(yp2); ax2.set_yticklabels([x[0] for x in ci_items], fontsize=8.5); ax2.tick_params(axis="x", labelsize=9.0)
    ax2.set_xlim(-2, 76)
    ax2.set_xlabel("Ctor-Leaf-Selective-Hybrid Gain (pp, 50/50 Collisions Blocked)", fontsize=9.3, fontweight="bold")
    ax2.set_title("(b) All 7 Cohorts Exclude 0.00 (6.8x-8.2x Speedup)", fontsize=10.3, fontweight="bold")
    ax2.grid(axis="x", alpha=0.25)

    # Panel (c): Policy 3 Two-Tier Risk Cost-Rate vs. Five-Tier & Shortest-First Net Utility on Realistic Candidate+Collision Queue
    m_secs = [60, 120, 180, 300, 480]
    m_lbls = ["60s", "120s", "180s", "300s", "480s"]
    xm = np.arange(len(m_secs))
    for pol, lbl, col, mk, ls in [
        ("two_tier_risk_costrate_stopped", "Two-Tier Risk + Stop (48.0@120s, 94.0@300s)", g6.GREEN, "D", "-"),
        ("two_tier_risk_costrate", "Two-Tier Risk Cost-Rate (+14.5@120s, +9.0@300s vs Short)", g6.TEAL, "o", "-"),
        ("five_tier_costrate", "Five-Tier Cost-Rate (39.3@120s, 88.0@300s)", g6.NAVY, "s", ":"),
        ("shortest_first", "Shortest-First (33.5@120s, 85.0@300s)", g6.GOLD, "P", "--"),
    ]:
        ym = [float(real_mix[("v10_unfiltered_177_plus_12_f2f", bs, pol)]["net_utility"]) for bs in m_secs]
        ax3.plot(xm, ym, marker=mk, ls=ls, lw=2.1, markersize=5.6, color=col, label=lbl)
    ax3.set_xticks(xm); ax3.set_xticklabels(m_lbls, fontsize=9.0); ax3.tick_params(axis="y", labelsize=9.2)
    ax3.set_xlabel("Serial Budget on Realistic Candidate + Moderate-Collision Queue", fontsize=9.3, fontweight="bold")
    ax3.set_ylabel("Balanced Net Utility", fontsize=9.5, fontweight="bold")
    ax3.set_title("(c) Two-Tier vs. Five-Tier & Shortest-First Net Utility", fontsize=10.3, fontweight="bold")
    ax3.legend(loc="lower right", frameon=True, fontsize=7.6)
    ax3.grid(alpha=0.25)

    # Panel (d): Policy 4 Net Utility & Admitted Regressions on V10+6 (300s) and Brand-New Cohort C+6 (480s)
    cats = ["Coll-Aware\n1-Pass (V19)", "V18 Coll-\nAware", "Hard\nHybrid", "Hard\nImports", "Unscreened\n1-Pass"]
    p_keys = ["collision_aware_one_pass", "v18_collision_aware_one_pass", "hard_hybrid_one_pass", "hard_direct_imports_one_pass", "one_pass_then_shortest"]
    x4 = np.arange(len(cats))
    w = 0.36
    v10_ut = [float(stress[("existing_disjoint_6_f2f", 300, pk)]["net_utility"]) for pk in p_keys]
    v10_hm = [int(stress[("existing_disjoint_6_f2f", 300, pk)]["new_failures"]) for pk in p_keys]
    cC_ut = [float(stress[("fresh_cohort_c_6_f2f", 480, pk)]["net_utility"]) for pk in p_keys]
    cC_hm = [int(stress[("fresh_cohort_c_6_f2f", 480, pk)]["new_failures"]) for pk in p_keys]

    b1 = ax4.bar(x4 - w / 2, v10_ut, width=w, color=g6.NAVY, label="V10+6 Disjoint Utility @ 300s")
    b2 = ax4.bar(x4 + w / 2, cC_ut, width=w, color=g6.TEAL, label="Cohort C+6 Utility @ 480s")
    for rect, ut_v, hm_v in zip(b1, v10_ut, v10_hm):
        ax4.text(rect.get_x() + rect.get_width() / 2, rect.get_height() + 1.3, f"{ut_v:.1f}\n({hm_v}f)", ha="center", va="bottom", fontsize=7.6, fontweight="bold", color="#b00020" if hm_v > 0 else "#0b5d1e")
    for rect, ut_v, hm_v in zip(b2, cC_ut, cC_hm):
        ax4.text(rect.get_x() + rect.get_width() / 2, rect.get_height() + 1.3, f"{ut_v:.1f}\n({hm_v}f)", ha="center", va="bottom", fontsize=7.6, fontweight="bold", color="#b00020" if hm_v > 0 else "#0b5d1e")
    ax4.set_xticks(x4); ax4.set_xticklabels(cats, fontsize=8.3); ax4.tick_params(axis="y", labelsize=9.2)
    ax4.set_ylim(0, 136)
    ax4.set_ylabel("Balanced Net Utility (Admitted Harms Nf)", fontsize=9.3, fontweight="bold")
    ax4.set_title("(d) Zero-Regression Stress Utility (0f Beats Unscreened)", fontsize=10.3, fontweight="bold")
    ax4.legend(loc="upper center", ncol=1, frameon=True, fontsize=7.7)
    ax4.grid(axis="y", alpha=0.25)

    fig.tight_layout(pad=0.95)
    fig.savefig(out_dir / "fig16_v19_four_policies_fresh_holdout.pdf", bbox_inches="tight", metadata={"CreationDate": None})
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
    v19_sum = json.loads((ROOT / "analysis/v19_audit_summary.json").read_text(encoding="utf-8"))

    g6.make_fig1_pathology_and_u0()
    g6.make_fig2_agent_replays_and_contrasts(t3)
    g6.make_fig3_controlled_pairs(t4)
    g6.make_fig4_quixbugs_stress_and_noise(pols, v6_sum)
    make_fig5_v19_intervals_and_gha(v19_sum, out_dir)
    g6.make_fig6_latency_and_12runner_contention(v6_sum)
    g6.make_fig7_cascade_and_artifacts()
    make_fig8_v19_time_and_stopping(out_dir)
    make_fig16_v19_four_policies_fresh_holdout(v19_sum, out_dir)

    for old_name in ("fig8_v15_time_and_stopping.pdf", "fig8_v17_time_and_stopping.pdf", "fig8_v18_time_and_stopping.pdf", "fig16_v18_four_policies_fresh_holdout.pdf"):
        old_f = out_dir / old_name
        if old_f.exists() and out_dir == (ROOT / "paper" / "figures").resolve():
            old_f.unlink()
    print("Generated all 9 V19 vector PDF figures in", out_dir)


if __name__ == "__main__":
    main()
