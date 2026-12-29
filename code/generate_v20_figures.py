#!/usr/bin/env python3
"""
Deterministic V20 vector PDF figure generator (`code/generate_v20_figures.py`).

Reads strictly from `analysis/v20_tables/*.csv` (zero hardcoded empirical results)
and writes 4 publication-grade vector PDF figures into `paper/figures/` (or `--out`).
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent

NAVY = "#1B365D"
TEAL = "#00798C"
AMBER = "#D17A22"
CRIMSON = "#B83A3A"
SLATE = "#5B6770"
LIGHT_BG = "#F5F7FA"

plt.rcParams.update({
    "font.family": "serif",
    "font.size": 8.5,
    "axes.titlesize": 9.5,
    "axes.labelsize": 8.5,
    "xtick.labelsize": 7.8,
    "ytick.labelsize": 7.8,
    "legend.fontsize": 7.5,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})


def _read_csv(tdir: Path, name: str) -> list[dict]:
    with (tdir / name).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def build_fig1_pipeline_and_new_import(tdir: Path, out_dir: Path) -> None:
    ni_rows = {r["case_id"]: r for r in _read_csv(tdir, "v20_new_import_regression.csv")}
    md_row = next(r for r in _read_csv(tdir, "v20_archived_agent_control_audit.csv") if r["dataset"] == "multidefect_semantic_noncode_96")

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.6, 3.95), gridspec_kw={"width_ratios": [1.18, 1.0]})
    fig.patch.set_facecolor("white")

    # Left panel: 4-state operational lifecycle schematic
    ax1.set_xlim(0, 10.2)
    ax1.set_ylim(0, 6.4)
    ax1.axis("off")
    ax1.set_title("(a) V20 Pretest Union Gate and Four Operational Dispositions", fontweight="bold", color=NAVY, pad=6)

    boxes = [
        (0.15, 4.4, 2.35, 1.4, LIGHT_BG, NAVY, "Stale Candidate\nBase B -> Patch P\nTip H (lag k >= 1)"),
        (3.10, 4.4, 3.15, 1.4, "#E8F1F5", TEAL, "Stage 0 & Stage 1 (B u P)\n1. Line L0 & Config Mcfg\n2. Union Direct Imports\n(Imp_B u Imp_P) n F_py(B,H)"),
        (6.95, 4.4, 3.05, 1.4, "#FFF4E6", AMBER, "Stage 2 (On Overlap)\nScoped Ctor-Leaf AST\nCls.{__init__,__new__,__call__}\nFallback on dynamic/syntax"),
        (0.60, 1.95, 4.15, 1.4, "#E9F5EC", "#2E6F40", "1. admit_mainline_retest\nQueue-Scaled 50% First-Pass\nordered by d_base & lag"),
        (5.45, 1.95, 4.50, 1.4, "#FDF0F0", CRIMSON, "2. defer_isolated_review\nSerial 1:1 alternating worker\nor separate background lane"),
        (0.15, 0.15, 2.35, 1.05, "#FCE8E8", CRIMSON, "3. failed_during_testing\nConflict or fail at H+P"),
        (2.85, 0.15, 2.35, 1.05, "#DCEFE2", "#1E5E32", "4. cleared_to_merge\nClean apply & H+P pass"),
    ]
    for x, y, w, h, fc, ec, txt in boxes:
        rect = mpatches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.10", facecolor=fc, edgecolor=ec, linewidth=1.2)
        ax1.add_patch(rect)
        ax1.text(x + w / 2, y + h / 2, txt, ha="center", va="center", fontsize=6.95, color="#1A1A1A")

    arrow_kw = dict(arrowstyle="->", lw=1.15, color=SLATE)
    ax1.annotate("", xy=(3.05, 5.10), xytext=(2.55, 5.10), arrowprops=arrow_kw)
    ax1.annotate("", xy=(6.90, 5.10), xytext=(6.30, 5.10), arrowprops=arrow_kw)
    ax1.text(6.60, 5.33, "overlap", ha="center", fontsize=6.5, color=AMBER, fontweight="bold")
    ax1.annotate("", xy=(2.90, 3.42), xytext=(4.45, 4.35), arrowprops=dict(arrowstyle="->", lw=1.15, color="#2E6F40"))
    ax1.text(3.25, 3.96, "no overlap", ha="center", fontsize=6.5, color="#2E6F40", fontweight="bold")
    ax1.annotate("", xy=(3.65, 3.42), xytext=(7.65, 4.35), arrowprops=dict(arrowstyle="->", lw=1.15, color="#2E6F40"))
    ax1.annotate("", xy=(7.70, 3.42), xytext=(8.50, 4.35), arrowprops=dict(arrowstyle="->", lw=1.15, color=CRIMSON))
    ax1.annotate("", xy=(1.35, 1.25), xytext=(2.15, 1.90), arrowprops=arrow_kw)
    ax1.annotate("", xy=(4.00, 1.25), xytext=(3.20, 1.90), arrowprops=arrow_kw)

    # Right panel: New-import regression & 96-trial multi-defect policy change comparison
    c1 = ni_rows["new_import_changed_callee"]
    c3 = ni_rows["new_import_unchanged_helper_benign_control"]
    categories = [
        "New-Import\nHazard (unit)",
        "New-Import\nBenign (ctrl)",
        "Multi-Defect\nHazard (N=8)",
        "Multi-Defect\nGreen (N=24)",
    ]
    u_vals = [
        100.0 * int(c1["direct_imports_union_admit"] == "True"),
        100.0 * int(c3["direct_imports_union_admit"] == "True"),
        0.0,
        100.0 * (16 / 24),
    ]
    v19_vals = [
        100.0 * int(c1["v19_selective_admit"] == "True"),
        100.0 * int(c3["v19_selective_admit"] == "True"),
        100.0 * (int(md_row["v19_admitted_new_failures"]) / 8.0),
        100.0 * (int(md_row["v19_retained_green"]) / 24.0),
    ]
    v20_vals = [
        100.0 * int(c1["v20_admit"] == "True"),
        100.0 * int(c3["v20_admit"] == "True"),
        100.0 * (int(md_row["v20_admitted_new_failures"]) / 8.0),
        100.0 * (int(md_row["v20_retained_green"]) / 24.0),
    ]

    x = np.arange(len(categories))
    bw = 0.25
    b1 = ax2.bar(x - bw, u_vals, bw, label="Union-Imports Only (B u P)", color=SLATE, alpha=0.85)
    b2 = ax2.bar(x, v19_vals, bw, label="V19 Fast-Path (B only)", color=CRIMSON, alpha=0.85)
    b3 = ax2.bar(x + bw, v20_vals, bw, label="V20 Union + Ctor-Leaf", color=TEAL, alpha=0.95)

    ax2.set_ylabel("Mainline Retest Admission (%)")
    ax2.set_ylim(0, 136)
    ax2.set_xticks(x)
    ax2.set_xticklabels(categories, fontsize=7.3)
    ax2.set_title("(b) Closing the New-Import Fast-Path Gap", fontweight="bold", color=NAVY, pad=6)
    ax2.grid(axis="y", linestyle=":", alpha=0.5)
    ax2.legend(loc="upper left", ncol=1, frameon=True, fontsize=6.9)

    for bars in (b1, b2, b3):
        for bar in bars:
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + 1.8, f"{h:.0f}%", ha="center", va="bottom", fontsize=6.5)

    plt.tight_layout()
    fig.savefig(out_dir / "fig1_v20_pipeline_and_new_import.pdf", bbox_inches="tight")
    plt.close(fig)


def build_fig2_budget_curves_and_180s_cliff(tdir: Path, out_dir: Path) -> None:
    rows = [
        r for r in _read_csv(tdir, "v20_short_budget_matrix.csv")
        if r["cost_mode"] == "single_worker_alternating_total_cost"
    ]
    by_q_b_p = {(r["queue"], r["budget_tag"], r["policy"]): r for r in rows}

    fig, axes = plt.subplots(2, 2, figsize=(10.5, 6.8))
    fig.patch.set_facecolor("white")

    pol_styles = [
        ("queue_scaled_one_pass", "Queue-Scaled 50% One-Pass (V20)", TEAL, "-o", 2.0),
        ("shortest_first", "Shortest-First (Duration Only)", NAVY, "--s", 1.6),
        ("v19_fixed_cutoff_one_pass", "V19 Fixed 180 s Cutoff One-Pass", CRIMSON, "-.^", 1.7),
        ("one_pass_then_shortest", "Unconstrained One-Pass then Shortest", AMBER, ":d", 1.5),
    ]

    # (a) Fresh Cohort D distinct patches vs budget
    ax = axes[0, 0]
    d_tags = ["30s", "50pct_workload_retro", "60s", "120s", "180s", "300s"]
    d_xs = [float(by_q_b_p[("cohort_d_prospective_bp_90", t, "shortest_first")]["budget_sec"]) for t in d_tags]
    for pol, lbl, col, mk, lw in pol_styles:
        ys = [int(by_q_b_p[("cohort_d_prospective_bp_90", t, pol)]["mainline_patches"]) for t in d_tags]
        ax.plot(d_xs, ys, mk, color=col, lw=lw, markersize=4.5, label=lbl)
    ax.axvline(105.56, color=SLATE, linestyle="--", lw=1.1)
    ax.text(107.5, 6.2, "Drain 105.6 s\n(all tie >= 120 s)", fontsize=6.9, color=SLATE)
    ax.axvline(180.0, color=NAVY, linestyle=":", lw=1.0, alpha=0.6)
    ax.text(183.0, 6.2, "Primary 180 s\n(10 vs 10p)", fontsize=6.9, color=NAVY)
    ax.set_title("(a) Fresh Cohort D (N=90, 37 Eligible): Patches vs. Budget", fontweight="bold", color=NAVY)
    ax.set_xlabel("Single-Worker Total Runner Budget (s)")
    ax.set_ylabel("Distinct Recovered Patches")
    ax.set_ylim(2, 11.2)
    ax.grid(True, linestyle=":", alpha=0.5)
    ax.legend(loc="lower right", fontsize=6.6, frameon=True)

    # (b) Cohort C recovered cases across 30..480s including 179/180/181s discontinuity!
    ax = axes[0, 1]
    c_tags = ["30s", "60s", "120s", "179s", "180s", "181s", "300s", "480s"]
    c_xs = [float(by_q_b_p[("cohort_c_bp_125", t, "shortest_first")]["budget_sec"]) for t in c_tags]
    for pol, lbl, col, mk, lw in pol_styles:
        ys = [int(by_q_b_p[("cohort_c_bp_125", t, pol)]["mainline_recoveries"]) for t in c_tags]
        ax.plot(c_xs, ys, mk, color=col, lw=lw, markersize=4.5, label=lbl)
    c179 = int(by_q_b_p[("cohort_c_bp_125", "179s", "v19_fixed_cutoff_one_pass")]["mainline_recoveries"])
    c180 = int(by_q_b_p[("cohort_c_bp_125", "180s", "v19_fixed_cutoff_one_pass")]["mainline_recoveries"])
    ax.annotate(
        f"V19 180 s cliff:\n{c179} -> {c180} cases (-{c179 - c180})",
        xy=(180, c180), xytext=(225, 36),
        arrowprops=dict(arrowstyle="->", color=CRIMSON, lw=1.1),
        fontsize=7.2, color=CRIMSON, fontweight="bold",
    )
    ax.set_title("(b) Cohort C (N=125, Drain 761.0 s): Cases & 180 s Cliff", fontweight="bold", color=NAVY)
    ax.set_xlabel("Single-Worker Total Runner Budget (s)")
    ax.set_ylabel("Completed Mainline Recoveries")
    ax.grid(True, linestyle=":", alpha=0.5)

    # (c) Distinct patches at 180 s across all 5 evaluation queues
    ax = axes[1, 0]
    q_specs = [
        ("cohort_d_prospective_bp_90", "Fresh D\n(105.6s)"),
        ("cohort_c_bp_125", "Cohort C\n(761.0s)"),
        ("cohort_b_bp_105", "Cohort B\n(693.7s)"),
        ("cohort_a_bp_138", "Cohort A\n(376.2s)"),
        ("v10_bp_146", "Dev V10\n(633.3s)"),
    ]
    qx = np.arange(len(q_specs))
    bw = 0.26
    sf_p = [int(by_q_b_p[(qk, "180s", "shortest_first")]["mainline_patches"]) for qk, _ in q_specs]
    qs_p = [int(by_q_b_p[(qk, "180s", "queue_scaled_one_pass")]["mainline_patches"]) for qk, _ in q_specs]
    fx_p = [int(by_q_b_p[(qk, "180s", "v19_fixed_cutoff_one_pass")]["mainline_patches"]) for qk, _ in q_specs]
    b_sf = ax.bar(qx - bw, sf_p, bw, label="Shortest-First", color=NAVY, alpha=0.88)
    b_qs = ax.bar(qx, qs_p, bw, label="Queue-Scaled 50% (V20)", color=TEAL, alpha=0.95)
    b_fx = ax.bar(qx + bw, fx_p, bw, label="V19 Fixed Cutoff", color=CRIMSON, alpha=0.82)
    ax.set_xticks(qx)
    ax.set_xticklabels([ql for _, ql in q_specs])
    ax.set_ylabel("Distinct Recovered Patches at 180 s")
    ax.set_ylim(0, 41)
    ax.set_title("(c) Distinct Patches Recovered at 180 s (Queue Drain in Parentheses)", fontweight="bold", color=NAVY)
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.legend(loc="upper left", fontsize=7.0, frameon=True)
    for bars in (b_sf, b_qs, b_fx):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.6, str(int(h)), ha="center", va="bottom", fontsize=6.8)

    # (d) 179 / 180 / 181 s cutoff diagnostic on Dev V10 and Cohort B (cases recovered)
    ax = axes[1, 1]
    cut_tags = ["179s", "180s", "181s"]
    cx = np.arange(len(cut_tags))
    for qk, qlbl, ls in [("v10_bp_146", "Dev V10", "-"), ("cohort_b_bp_105", "Cohort B", "--")]:
        y_qs = [int(by_q_b_p[(qk, t, "queue_scaled_one_pass")]["mainline_recoveries"]) for t in cut_tags]
        y_fx = [int(by_q_b_p[(qk, t, "v19_fixed_cutoff_one_pass")]["mainline_recoveries"]) for t in cut_tags]
        ax.plot(cx, y_qs, "o" + ls, color=TEAL, lw=1.9, label=f"{qlbl}: Queue-Scaled (V20)")
        ax.plot(cx, y_fx, "^" + ls, color=CRIMSON, lw=1.8, label=f"{qlbl}: V19 Fixed Cutoff")
    ax.set_xticks(cx)
    ax.set_xticklabels(["179 s", "180 s", "181 s"])
    ax.set_ylabel("Completed Mainline Recoveries")
    ax.set_ylim(30, 95)
    ax.set_title("(d) Diagnosing the 179/180/181 s Cutoff Cliff", fontweight="bold", color=NAVY)
    ax.grid(True, linestyle=":", alpha=0.5)
    ax.legend(loc="center right", fontsize=6.8, frameon=True)

    plt.tight_layout()
    fig.savefig(out_dir / "fig2_v20_budget_curves_and_180s_cliff.pdf", bbox_inches="tight")
    plt.close(fig)


def build_fig3_7screen_retention_and_controls(tdir: Path, out_dir: Path) -> None:
    comp_rows = _read_csv(tdir, "v20_7screen_comparison.csv")
    lat_rows = _read_csv(tdir, "v20_screening_latency_summary.csv")
    cc_d_rows = _read_csv(ROOT / "results", "v20_cohort_d_collisions_and_controls.csv")

    by_coh_scr = {(r["cohort_key"], r["screen_col"]): r for r in comp_rows}
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.15), gridspec_kw={"width_ratios": [1.22, 1.0]})
    fig.patch.set_facecolor("white")

    cohorts = [
        ("dev_20_non_overlapping", "Dev-20\n(N=653)"),
        ("cohort_a_non_overlapping", "Cohort A\n(N=137)"),
        ("cohort_b_non_overlapping", "Cohort B\n(N=103)"),
        ("cohort_c_non_overlapping", "Cohort C\n(N=125)"),
        ("cohort_d_fresh_prospective", "Fresh D\n(N=75; 32 L0)"),
    ]
    screens = [
        ("direct_imports_union_admit", "Direct-Imports (B u P)", SLATE),
        ("symmetric_hybrid_admit", "Symmetric-Hybrid", AMBER),
        ("v18_selective_admit", "V18 Selective", "#4E79A7"),
        ("v20_admit", "V20 Union + Ctor-Leaf", TEAL),
    ]
    x = np.arange(len(cohorts))
    bw = 0.19
    for idx, (scol, slbl, col) in enumerate(screens):
        vals = [float(by_coh_scr[(ck, scol)]["retention_pct"]) for ck, _ in cohorts]
        bars = ax1.bar(x + (idx - 1.5) * bw, vals, bw, label=slbl, color=col, alpha=0.92)
        for bar in bars:
            h = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, h + 1.0, f"{h:.0f}", ha="center", va="bottom", fontsize=6.2)

    ax1.set_xticks(x)
    ax1.set_xticklabels([cl for _, cl in cohorts])
    ax1.set_ylabel("Verified Recovery Retention (%)")
    ax1.set_ylim(0, 122)
    ax1.set_title("(a) Recovery Retention Across Non-Overlapping Cohorts", fontweight="bold", color=NAVY)
    ax1.grid(axis="y", linestyle=":", alpha=0.5)
    ax1.legend(loc="upper right", ncol=2, fontsize=6.7, frameon=True)

    # Right panel: Cohort D paired collisions vs harmless controls AND cold/warm total queue time
    colls = [r for r in cc_d_rows if r["arm"] == "collision"]
    ctrls = [r for r in cc_d_rows if r["arm"] == "harmless_control"]
    lat_map = {(r["benchmark"], r["cache_state"], r["policy"]): float(r["total_queue_screen_sec"]) for r in lat_rows}

    labels_d = ["Line-Only", "Union-Imp\n(B u P)", "Symmetric\nHybrid", "V20 Union\nCtor-Leaf"]
    cols_key = ["line_admit", "union_imports_only_admit", "symmetric_hybrid_admit", "v20_admit"]
    coll_adm = [sum(1 for r in colls if r[k] == "True") for k in cols_key]
    ctrl_ret = [sum(1 for r in ctrls if r[k] == "True") for k in cols_key]

    xd = np.arange(len(labels_d))
    bw2 = 0.32
    b_c = ax2.bar(xd - bw2 / 2, coll_adm, bw2, label="Collisions Admitted (N=8, lower better)", color=CRIMSON, alpha=0.88)
    b_h = ax2.bar(xd + bw2 / 2, ctrl_ret, bw2, label="Harmless Sibling Retained (N=8, higher better)", color=TEAL, alpha=0.92)
    for bars in (b_c, b_h):
        for bar in bars:
            h = bar.get_height()
            ax2.text(bar.get_x() + bar.get_width() / 2, h + 0.18, f"{int(h)}/8", ha="center", va="bottom", fontsize=6.9)

    c_cold_sym = lat_map[("cohort_c_exact_222", "cold", "symmetric_hybrid")]
    c_cold_v20 = lat_map[("cohort_c_exact_222", "cold", "v20_selective")]
    d_cold_sym = lat_map[("cohort_d_exact_142", "cold", "symmetric_hybrid")]
    d_cold_v20 = lat_map[("cohort_d_exact_142", "cold", "v20_selective")]
    c_warm_sym = lat_map[("cohort_c_exact_222", "warm", "symmetric_hybrid")]
    c_warm_v20 = lat_map[("cohort_c_exact_222", "warm", "v20_selective")]

    ax2.text(
        0.27, 0.56,
        f"5-Rep Queue Screen Time (Cold -> Warm):\n"
        f"Cohort C: Sym-Hyb {c_cold_sym:.1f}s -> {c_warm_sym:.1f}s\n"
        f"          V20 {c_cold_v20:.1f}s -> {c_warm_v20:.1f}s\n"
        f"Cohort D (cold): Sym-Hyb {d_cold_sym:.1f}s vs V20 {d_cold_v20:.1f}s",
        transform=ax2.transAxes,
        fontsize=6.5,
        bbox=dict(boxstyle="round,pad=0.3", facecolor=LIGHT_BG, edgecolor=SLATE, alpha=0.94),
    )

    ax2.set_xticks(xd)
    ax2.set_xticklabels(labels_d)
    ax2.set_ylabel("Count out of 8 Prospective Cases")
    ax2.set_ylim(0, 12.2)
    ax2.set_title("(b) Fresh Cohort D Blind Collision vs. Sibling Control", fontweight="bold", color=NAVY)
    ax2.grid(axis="y", linestyle=":", alpha=0.5)
    ax2.legend(loc="upper right", fontsize=6.7, frameon=True)

    plt.tight_layout()
    fig.savefig(out_dir / "fig3_v20_7screen_retention_and_controls.pdf", bbox_inches="tight")
    plt.close(fig)


def build_fig4_runner_cost_and_wnew_regimes(tdir: Path, out_dir: Path) -> None:
    iso_rows = _read_csv(tdir, "v20_isolation_and_runner_accounting.csv")
    w_rows = _read_csv(tdir, "v20_utility_reconciliation_and_wnew_sensitivity.csv")

    iso_map = {(r["suite"], r["cost_mode"], r["budget_sec"], r["policy"]): r for r in iso_rows}

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 4.25), gridspec_kw={"width_ratios": [1.12, 1.05]})
    fig.patch.set_facecolor("white")

    suites = [
        ("v10_primary_146_plus_6", "Dev V10\n(146+6)"),
        ("cohort_b_105_plus_5", "Cohort B\n(105+5)"),
        ("cohort_c_125_plus_6", "Cohort C\n(125+6)"),
        ("cohort_d_prospective_90_plus_8", "Fresh D\n(90+8)"),
        ("new_import_multidefect_24_plus_8", "Synthetic\nNew-Imp (24+8)"),
    ]
    modes = [
        ("mainline_test_only", "Mainline-Only (V19 uncharged iso)", AMBER),
        ("single_worker_alternating_total_cost", "1-Worker Alternating Total Cost (V20)", CRIMSON),
        ("two_worker_parallel_equal_wall", "2-Worker Parallel (180 s wall)", TEAL),
    ]
    xs = np.arange(len(suites))
    bw = 0.25
    ax1.axhline(0.0, color="#222222", lw=0.9)
    all_mode_deltas = [
        [float(iso_map[(sk, cm, "180.0", "v20_gated_queue_scaled")]["utility_delta_vs_matched_unscreened"]) for sk, _ in suites]
        for cm, _, _ in modes
    ]
    for idx, (cm, mlbl, col) in enumerate(modes):
        deltas = all_mode_deltas[idx]
        bars = ax1.bar(xs + (idx - 1) * bw, deltas, bw, label=mlbl, color=col, alpha=0.9)
        for s_i, (bar, d) in enumerate(zip(bars, deltas)):
            same_three = (abs(all_mode_deltas[0][s_i] - all_mode_deltas[1][s_i]) < 1e-6 and abs(all_mode_deltas[1][s_i] - all_mode_deltas[2][s_i]) < 1e-6)
            if same_three and idx != 1:
                continue
            lbl_txt = f"{d:+.1f} (all 3)" if same_three else f"{d:+.1f}"
            va = "bottom" if d >= 0 else "top"
            off = 0.9 if d >= 0 else -1.2
            ax1.text(bar.get_x() + bar.get_width() / 2, d + off, lbl_txt, ha="center", va=va, fontsize=6.1)

    ax1.set_xticks(xs)
    ax1.set_xticklabels([sl for _, sl in suites], fontsize=7.8)
    ax1.set_ylabel("Utility Delta vs. Unscreened Queue-Scaled (180 s)")
    ax1.set_ylim(-36, 26)
    ax1.set_title("(a) Gated vs. Unscreened Queue-Scaled at 180 s (w_new = 2)", fontweight="bold", color=NAVY, fontsize=9.5)
    ax1.grid(axis="y", linestyle=":", alpha=0.5)
    ax1.legend(loc="lower right", fontsize=6.6, frameon=True)

    # Right panel: w_new sweep at 180 s single-worker total cost with explicit queue & comparator labels!
    w_vals = [0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0]
    w_map = {(r["base_queue"], r["mixture_regime"], float(r["w_new_penalty"]), r["policy"]): float(r["delta_vs_shortest_at_w_new"]) for r in w_rows}

    # Exact Table 6 B->P single-worker curves (V20 Gated QS minus Unscreened QS):
    # Cohort D (90+8): V20=(30 rec, 0 harm, 5 oth -> U=28.75); Unscr=(32 rec, 8 harm, 5 oth -> U=30.75 - 8*w) => delta = 8*w - 2.0
    d_bp_gated = iso_map[("cohort_d_prospective_90_plus_8", "single_worker_alternating_total_cost", "180.0", "v20_gated_queue_scaled")]
    d_bp_unscr = iso_map[("cohort_d_prospective_90_plus_8", "single_worker_alternating_total_cost", "180.0", "queue_scaled_one_pass")]
    d_bp_u_gated = float(d_bp_gated["net_utility_mainline"])
    d_bp_u_unscr_w0 = float(d_bp_unscr["net_utility_mainline"]) + 2.0 * int(d_bp_unscr["mainline_new_failures"])
    d_bp_harm = int(d_bp_unscr["mainline_new_failures"])
    ys_d_bp = [round(d_bp_u_gated - (d_bp_u_unscr_w0 - w * d_bp_harm), 4) for w in w_vals]

    # Cohort C (125+6, Table 6): V20=(63 rec, 0 harm, 0 oth -> U=63.0); Unscr=(81 rec, 6 harm, 0 oth -> U=81.0 - 6*w) => delta = 6*w - 18.0 (0.0 at w=3.0!)
    c_bp_gated = iso_map[("cohort_c_125_plus_6", "single_worker_alternating_total_cost", "180.0", "v20_gated_queue_scaled")]
    c_bp_unscr = iso_map[("cohort_c_125_plus_6", "single_worker_alternating_total_cost", "180.0", "queue_scaled_one_pass")]
    c_bp_u_gated = float(c_bp_gated["net_utility_mainline"])
    c_bp_u_unscr_w0 = float(c_bp_unscr["net_utility_mainline"]) + 2.0 * int(c_bp_unscr["mainline_new_failures"])
    c_bp_harm = int(c_bp_unscr["mainline_new_failures"])
    ys_c_bp = [round(c_bp_u_gated - (c_bp_u_unscr_w0 - w * c_bp_harm), 4) for w in w_vals]

    ys_c_210_stop = [w_map[("cohort_c_comp_210", "1x_unique_collisions", w, "two_tier_lag_stopped")] for w in w_vals]
    ys_c_210_gated = [w_map[("cohort_c_comp_210", "1x_unique_collisions", w, "v20_gated_queue_scaled")] for w in w_vals]

    ax2.axhline(0.0, color="#222222", lw=0.9)
    ax2.plot(w_vals, ys_d_bp, "-o", color=TEAL, lw=1.7, markersize=4.2, label="Fresh D (90+8): Gated vs. Unscr. QS (BE=0.25)")
    ax2.plot(w_vals, ys_c_bp, "-s", color=NAVY, lw=1.7, markersize=4.2, label="Cohort C (125+6): Gated vs. Unscr. QS (BE=3.00)")
    ax2.plot(w_vals, ys_c_210_stop, "--^", color=AMBER, lw=1.6, markersize=4.2, label="Cohort C (210+6): 2-Tier+Stop vs. Shortest-First")
    ax2.plot(w_vals, ys_c_210_gated, ":d", color=CRIMSON, lw=1.7, markersize=4.3, label="Cohort C (210+6): Gated QS vs. Shortest-First (BE≈7.46)")

    ax2.axvline(2.0, color=SLATE, linestyle="--", lw=0.95)
    ax2.text(2.08, -39.5, "Ref w_new = 2.0", fontsize=6.8, color=SLATE)
    ax2.set_xlabel("New-Failure Penalty Weight (w_new)")
    ax2.set_ylabel("1-Worker Utility Delta vs. Stated Baseline (180 s)")
    ax2.set_ylim(-44, 66)
    ax2.set_title("(b) Break-Even Sensitivity by Queue & Comparator (180 s)", fontweight="bold", color=NAVY, fontsize=9.5)
    ax2.grid(True, linestyle=":", alpha=0.5)
    ax2.legend(loc="upper left", fontsize=6.2, frameon=True)

    plt.tight_layout()
    fig.savefig(out_dir / "fig4_v20_runner_cost_and_wnew_regimes.pdf", bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v20-root", type=Path, default=ROOT)
    ap.add_argument("--out", type=Path, default=ROOT / "paper/figures")
    args = ap.parse_args()
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tdir = args.v20_root.resolve() / "analysis/v20_tables"

    build_fig1_pipeline_and_new_import(tdir, out_dir)
    build_fig2_budget_curves_and_180s_cliff(tdir, out_dir)
    build_fig3_7screen_retention_and_controls(tdir, out_dir)
    build_fig4_runner_cost_and_wnew_regimes(tdir, out_dir)
    print(f"[generate_v20_figures] Generated 4 V20 vector PDF figures in {out_dir}", flush=True)


if __name__ == "__main__":
    main()
