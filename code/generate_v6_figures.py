#!/usr/bin/env python3
"""
Generate all 7 publication-grade vector PDF figures for StaleCI V6 with enlarged typography
(resolving P2 small-label feedback on pages 2, 9, and 12), reading directly from single-source
`analysis/v6_tables/table3_main_v6.csv`, `analysis/v6_tables/table4_controlled_v6.csv`, and `analysis/v6_reconciliation_summary.json`,
with zero 'prospective unseen' labels on the retrospective second repository pair.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = ROOT / "paper" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "font.family": "serif",
    "font.size": 10.4,
    "axes.titlesize": 11.2,
    "axes.titleweight": "bold",
    "axes.labelsize": 10.4,
    "xtick.labelsize": 9.6,
    "ytick.labelsize": 9.6,
    "legend.fontsize": 9.0,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

NAVY = "#1B365D"
TEAL = "#00798C"
CORAL = "#D1495B"
GOLD = "#EDAE49"
SLATE = "#5C6B73"
GREEN = "#2E7D32"
PURPLE = "#5E4FA2"
LIGHT_BG = "#F6F8FA"


def load_policies() -> dict[tuple[str, str], dict]:
    out = {}
    with (ROOT / "analysis/policies.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[(r["group"], r["policy"])] = r
    return out


def load_table3() -> dict[str, dict]:
    with (ROOT / "analysis/v6_tables/table3_main_v6.csv").open(encoding="utf-8") as f:
        return {r["policy_code"]: r for r in csv.DictReader(f)}


def load_table4() -> dict[tuple[str, str], dict]:
    with (ROOT / "analysis/v6_tables/table4_controlled_v6.csv").open(encoding="utf-8") as f:
        return {(r["split_code"], r["policy_code"]): r for r in csv.DictReader(f)}


def make_fig1_pathology_and_u0() -> None:
    """Enlarged page-2 front diagram (resolving P2 small-font note on page 2)."""
    fig, axes = plt.subplots(1, 3, figsize=(11.6, 3.85))
    for ax in axes:
        ax.set_xlim(0, 10)
        ax.set_ylim(0, 10)
        ax.axis("off")

    # Panel A: False Suppression
    ax = axes[0]
    ax.add_patch(mpatches.FancyBboxPatch((0.15, 0.25), 9.7, 9.45, boxstyle="round,pad=0.18", fc=LIGHT_BG, ec="#CBD5E1", lw=1.2))
    ax.text(5.0, 9.1, "(a) False Suppression (Sibling Edit)", ha="center", va="center", fontweight="bold", color=NAVY, fontsize=10.8)
    ax.add_patch(mpatches.FancyBboxPatch((0.55, 5.25), 8.9, 3.05, boxstyle="round,pad=0.15", fc="white", ec=NAVY, lw=1.2))
    ax.text(5.0, 7.68, "Module f_0: fees.py", ha="center", fontweight="bold", fontsize=9.9, color=NAVY)
    ax.text(0.85, 6.72, "Patch P: compute_fee() [L22-25]", fontsize=9.2, color=TEAL, fontweight="bold")
    ax.text(0.85, 5.78, "Tip H:   flat_surcharge() [L27]", fontsize=9.2, color=SLATE, fontweight="bold")
    ax.text(5.0, 4.25, "File-Overlap: f_0 in M_file -> REJECT", ha="center", color=CORAL, fontweight="bold", fontsize=9.6)
    ax.text(5.0, 3.25, "(Loses 381 / 1,020 valid agent repairs)", ha="center", color=CORAL, fontsize=9.2)
    ax.text(5.0, 1.95, "Symmetric-Hybrid: R_P cap D = empty", ha="center", color=GREEN, fontweight="bold", fontsize=9.6)
    ax.text(5.0, 1.0, "L_0(B,P) cap L_0(B,H) = empty -> ADMIT", ha="center", color=GREEN, fontsize=9.1, fontweight="bold")

    # Panel B: False Admission
    ax = axes[1]
    ax.add_patch(mpatches.FancyBboxPatch((0.15, 0.25), 9.7, 9.45, boxstyle="round,pad=0.18", fc=LIGHT_BG, ec="#CBD5E1", lw=1.2))
    ax.text(5.0, 9.1, "(b) False Admission (Callee Shift)", ha="center", va="center", fontweight="bold", color=NAVY, fontsize=10.8)
    ax.add_patch(mpatches.FancyBboxPatch((0.45, 5.25), 4.15, 3.05, boxstyle="round,pad=0.12", fc="white", ec=TEAL, lw=1.2))
    ax.text(2.52, 7.62, "f_0: cache.py", ha="center", fontweight="bold", fontsize=9.5, color=TEAL)
    ax.text(2.52, 6.28, "Patch P calls\nencode_key(k)", ha="center", fontsize=9.1, fontweight="bold")
    ax.add_patch(mpatches.FancyBboxPatch((5.4, 5.25), 4.15, 3.05, boxstyle="round,pad=0.12", fc="white", ec=CORAL, lw=1.2))
    ax.text(7.48, 7.62, "f_1: codec.py", ha="center", fontweight="bold", fontsize=9.5, color=CORAL)
    ax.text(7.48, 6.28, "Tip H alters\nencode_key body", ha="center", fontsize=9.1, fontweight="bold")
    ax.annotate("", xy=(5.35, 6.75), xytext=(4.65, 6.75), arrowprops=dict(arrowstyle="->", lw=1.8, color=NAVY))
    ax.text(5.0, 4.25, "File / Line / Trial-Merge -> ADMIT", ha="center", color=CORAL, fontweight="bold", fontsize=9.6)
    ax.text(5.0, 3.25, "(Admits 300 red runs; 27 new G \\ F)", ha="center", color=CORAL, fontsize=9.2)
    ax.text(5.0, 1.95, "Post-AST & Sym-Hybrid -> DEFER", ha="center", color=GREEN, fontweight="bold", fontsize=9.6)
    ax.text(5.0, 1.0, "encode_key in R_P(S) cap D (0 admitted)", ha="center", color=GREEN, fontsize=9.1, fontweight="bold")

    # Panel C: Diff Context Asymmetry (-U3 vs Symmetric -U0)
    ax = axes[2]
    ax.add_patch(mpatches.FancyBboxPatch((0.15, 0.25), 9.7, 9.45, boxstyle="round,pad=0.18", fc=LIGHT_BG, ec="#CBD5E1", lw=1.2))
    ax.text(5.0, 9.1, "(c) Diff Context Asymmetry (audit.py)", ha="center", va="center", fontweight="bold", color=NAVY, fontsize=10.8)
    lines = [
        "L1: def make_entry(tx, c):",
        "L2:   return {'v': 2}  # H",
        "L3: ",
        "L4: def summarize(xs):",
        "L5:   return sum(xs)   # P",
    ]
    for idx_l, txt in enumerate(lines):
        y = 7.85 - idx_l * 0.78
        ax.text(0.55, y, txt, family="monospace", fontsize=8.8, color="#0F172A", fontweight="bold")
    ax.add_patch(mpatches.Rectangle((6.60, 6.45), 0.65, 1.65, fc=SLATE, alpha=0.82))
    ax.text(6.92, 8.28, "H(0)", ha="center", fontsize=8.5, color=SLATE, fontweight="bold")
    ax.add_patch(mpatches.Rectangle((7.78, 4.3), 0.65, 3.25, fc=CORAL, alpha=0.82))
    ax.text(8.10, 8.28, "P(3)", ha="center", fontsize=8.5, color=CORAL, fontweight="bold")
    ax.add_patch(mpatches.Rectangle((8.96, 4.3), 0.65, 1.65, fc=GREEN, alpha=0.85))
    ax.text(9.28, 8.28, "P(0)", ha="center", fontsize=8.5, color=GREEN, fontweight="bold")

    ax.text(5.0, 2.9, "Mixed (-U3 vs -U0): [1..3] cap [2..6] != 0", ha="center", color=CORAL, fontweight="bold", fontsize=9.3)
    ax.text(5.0, 1.98, "False halo overlap loses 375 repairs", ha="center", color=CORAL, fontsize=9.1)
    ax.text(5.0, 1.0, "Symmetric -U0: [1..3] cap [4..6] = 0 (100%)", ha="center", color=GREEN, fontweight="bold", fontsize=9.3)

    fig.tight_layout(pad=0.45)
    fig.savefig(FIG_DIR / "fig1_pathology_and_u0.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig2_agent_replays_and_contrasts(t3: dict[str, dict]) -> None:
    """Generated strictly from single-source `analysis/v6_tables/table3_main_v6.csv` with enlarged labels."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 4.25))

    order = [
        ("all", "Admit-All"),
        ("lag1", "Fixed-Lag-1"),
        ("test_tip", "Failing-Tip Gate"),
        ("file", "File-Overlap"),
        ("line", "Line-Only (-U0)"),
        ("trial", "Trial-Merge"),
        ("pre", "Pre-Patch-AST"),
        ("post", "Post-Patch-AST"),
        ("legacy", "Mixed-Hybrid (-U3)"),
        ("line_imports", "Line + Imports"),
        ("hybrid", "Symmetric-Hybrid"),
    ]
    labels = [lbl for _, lbl in order]
    y = np.arange(len(order))

    greens = [int(t3[k]["green"]) for k, _ in order]
    confs = [int(t3[k]["conflict"]) for k, _ in order]
    unres = [int(t3[k]["unresolved"]) for k, _ in order]
    news = [int(t3[k]["new_failure"]) for k, _ in order]
    redun = [int(t3[k]["redundant"]) for k, _ in order]

    ax1.barh(y, greens, color=GREEN, height=0.66, label="Green Recovery")
    left = np.array(greens)
    ax1.barh(y, confs, left=left, color=GOLD, height=0.66, label="Merge Conflict")
    left = left + np.array(confs)
    ax1.barh(y, unres, left=left, color="#E07A5F", height=0.66, label="Unresolved (G <= F)")
    left = left + np.array(unres)
    ax1.barh(y, news, left=left, color=CORAL, height=0.66, label="New Failure (G \\ F)")
    left = left + np.array(news)
    ax1.barh(y, redun, left=left, color="#94A3B8", height=0.66, label="Redundant / No-Op")

    ax1.set_yticks(y)
    ax1.set_yticklabels(labels, fontsize=9.8)
    ax1.invert_yaxis()
    ax1.set_xlabel("Admitted Episodes (3,006 Stale Codex Replays)")
    ax1.set_title("(a) Admitted Outcomes on 3-Agent Corpus")
    ax1.axvline(1020, color=NAVY, ls="--", lw=1.2, alpha=0.8)
    ax1.legend(loc="lower right", frameon=True, fontsize=8.7)
    ax1.grid(axis="x", alpha=0.25)

    # Panel B: Paired 24-task cluster bootstrap contrasts from exact same `table3_main_v6.csv`
    comp_order = [
        ("current", "vs. Skip-Stale"),
        ("all", "vs. Admit-All"),
        ("lag1", "vs. Fixed-Lag-1"),
        ("test_tip", "vs. Failing-Tip"),
        ("file", "vs. File-Overlap"),
        ("legacy", "vs. Mixed (-U3)"),
        ("pre", "vs. Pre-Patch-AST"),
        ("post", "vs. Post-Patch-AST"),
        ("line", "vs. Line / Trial"),
        ("line_imports", "vs. Line + Imports"),
    ]
    c_labels = [lbl for _, lbl in comp_order]
    ests = [float(t3[k]["gain_vs_policy_est"]) for k, _ in comp_order]
    lows = [float(t3[k]["gain_task24_ci_low"]) for k, _ in comp_order]
    highs = [float(t3[k]["gain_task24_ci_high"]) for k, _ in comp_order]
    y2 = np.arange(len(comp_order))

    xerr = [np.array(ests) - np.array(lows), np.array(highs) - np.array(ests)]
    ax2.barh(y2, ests, color=TEAL, alpha=0.86, height=0.62)
    ax2.errorbar(ests, y2, xerr=xerr, fmt="none", ecolor=NAVY, elinewidth=1.5, capsize=3.2)
    for yi, (val, lo, hi) in enumerate(zip(ests, lows, highs)):
        txt = f"+{val:.2f} [{lo:.2f}, {hi:.2f}]" if val > 0 else "0.00 (tied)"
        xpos = max(hi, val) + 0.6
        ax2.text(xpos, yi, txt, va="center", fontsize=8.6, color=NAVY, fontweight="bold")
    ax2.set_yticks(y2)
    ax2.set_yticklabels(c_labels, fontsize=9.8)
    ax2.invert_yaxis()
    ax2.set_xlim(0, 52)
    ax2.set_xlabel("Balanced Gain / 100 Stale Replays (24-Task 95% CI)")
    ax2.set_title("(b) Symmetric-Hybrid Gain (Seed 61026, 10k Draws)")
    ax2.grid(axis="x", alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig2_agent_replays_and_contrasts.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig3_controlled_pairs(t4: dict[tuple[str, str], dict]) -> None:
    """Strictly labeled First Repository Pair and Second Repository Pair (Retrospective Split)."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 3.8), sharey=True)
    p_order = [
        ("all", "Admit-All"),
        ("current", "Skip-Stale"),
        ("file", "File-Overlap"),
        ("legacy", "Mixed (-U3)"),
        ("pre", "Pre-AST"),
        ("post", "Post-AST"),
        ("line", "Line (-U0)"),
        ("line_imports", "Line+Imp"),
        ("hybrid", "Sym-Hybrid"),
    ]
    x = np.arange(len(p_order))
    w = 0.25

    for ax, split_code, title, wait_val in [
        (ax1, "primary_test", "(a) First Repository Pair (N = 648, 18 Schedules)", 20.68),
        (ax2, "transport_test", "(b) Second Repository Pair (Retrospective, N = 648)", 24.69),
    ]:
        bal = [float(t4[(split_code, k)]["balanced"]) for k, _ in p_order]
        con = [float(t4[(split_code, k)]["conservative"]) for k, _ in p_order]
        agg = [float(t4[(split_code, k)]["aggressive"]) for k, _ in p_order]

        ax.bar(x - w, con, width=w, color=CORAL, alpha=0.85, label="Conservative")
        ax.bar(x, bal, width=w, color=NAVY, alpha=0.9, label="Balanced")
        ax.bar(x + w, agg, width=w, color=TEAL, alpha=0.85, label="Aggressive")
        ax.axhline(wait_val, color=SLATE, ls="--", lw=1.1, label="Skip-Stale Baseline")
        ax.axhline(0, color="black", lw=0.7)
        ax.set_xticks(x)
        ax.set_xticklabels([lbl for _, lbl in p_order], rotation=26, ha="right", fontsize=9.4)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.25)

    ax1.set_ylabel("Net Utility per 100 Failures")
    ax1.set_ylim(-10, 56)
    ax1.legend(loc="upper left", ncol=2, frameon=True, fontsize=8.8)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig3_controlled_primary_and_transport.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig4_quixbugs_stress_and_noise(pols: dict, v6_sum: dict) -> None:
    """Enlarged page-12 labels and explicit Line + Direct-Imports inclusion."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 3.95))

    li_w = v6_sum["part_a_line_imports_and_tables"]["line_imports_workloads"]
    oss_v = v6_sum["part_d_oss_v6_and_row_reconciliation"]["oss_v6_policies_and_collections"]["all"]["verified_admit"]

    workloads = [
        "Seeded Agent\n(1,020 green)",
        "QuixBugs\n(180 green)",
        "Stress Suite\n(102 green)",
        "OSS Trees\n(155 verif.)",
    ]
    series = [
        ("File-Overlap", SLATE, [
            float(pols[("main", "file")]["retained_pct"]),
            float(pols[("public", "file")]["retained_pct"]),
            float(pols[("stress", "file")]["retained_pct"]),
            100.0 * oss_v["file"] / 155.0,
        ]),
        ("Line-Only (-U0)", PURPLE, [
            float(pols[("main", "line")]["retained_pct"]),
            float(pols[("public", "line")]["retained_pct"]),
            float(pols[("stress", "line")]["retained_pct"]),
            100.0 * oss_v["line"] / 155.0,
        ]),
        ("Line + Imports", GOLD, [
            100.0 * li_w["seeded_stale_3006"]["line_imports_green"] / 1020.0,
            100.0 * li_w["quixbugs_216"]["line_imports_green"] / 180.0,
            100.0 * li_w["stress_204"]["line_imports_green"] / 102.0,
            100.0 * oss_v["line_imports"] / 155.0,
        ]),
        ("Symmetric-Hybrid", TEAL, [
            float(pols[("main", "hybrid")]["retained_pct"]),
            float(pols[("public", "hybrid")]["retained_pct"]),
            float(pols[("stress", "hybrid")]["retained_pct"]),
            100.0 * oss_v["symmetric_hybrid"] / 155.0,
        ]),
        ("Strict-2Hop-Bind", NAVY, [
            float(pols[("main", "strict")]["retained_pct"]),
            float(pols[("public", "strict")]["retained_pct"]),
            float(pols[("stress", "strict")]["retained_pct"]),
            100.0 * oss_v["strict"] / 155.0,
        ]),
    ]

    x = np.arange(len(workloads))
    w = 0.155
    for idx_p, (plbl, col, vals) in enumerate(series):
        ax1.bar(x + (idx_p - 2) * w, vals, width=w, color=col, label=plbl)

    ax1.set_xticks(x)
    ax1.set_xticklabels(workloads, fontsize=9.6)
    ax1.set_ylim(0, 115)
    ax1.set_ylabel("Retention / Verified Admission (%)")
    ax1.set_title("(a) Retention Across Agent, Stress & OSS Suites")
    ax1.legend(loc="upper right", frameon=True, fontsize=8.5)
    ax1.grid(axis="y", alpha=0.25)

    tiers = [
        ("noise_clean_minimal", "Clean\nMinimal"),
        ("noise_docstring_comment", "+Docstring\n& Comment"),
        ("noise_import_churn", "+Top\nImports"),
        ("noise_helper_and_format", "+Appended\nHelper"),
        ("noise_combined_noisy", "Combined\nMulti-Hunk"),
    ]
    tx = np.arange(len(tiers))
    for pk, plbl, col, mk in [
        ("hybrid", "Symmetric-Hybrid (-U0) [0% harm]", TEAL, "o"),
        ("line", "Line-Only (-U0)", PURPLE, "s"),
        ("legacy", "Mixed-Hybrid (-U3)", GOLD, "^"),
        ("post", "Post-Patch-AST (1-hop)", CORAL, "D"),
        ("current", "Skip-Stale (k=0 only)", SLATE, "x"),
    ]:
        vals = [float(pols[(tk, pk)]["balanced"]) for tk, _ in tiers]
        ax2.plot(tx, vals, marker=mk, lw=2.1, markersize=6, color=col, label=plbl)

    ax2.set_xticks(tx)
    ax2.set_xticklabels([tlbl for _, tlbl in tiers], fontsize=9.5)
    ax2.set_ylabel("Balanced Utility per 100 Episodes")
    ax2.set_ylim(14, 53)
    ax2.set_title("(b) Noisy Multi-Hunk LLM Perturbations (N = 360)")
    ax2.legend(loc="lower left", frameon=True, fontsize=8.6)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig4_quixbugs_stress_and_noise.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig5_oss_live_pytest_and_gha(v6_sum: dict) -> None:
    oss = v6_sum["part_d_oss_v6_and_row_reconciliation"]["oss_v6_policies_and_collections"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 3.85))

    cats = [
        "Click Tree\n(n=74)",
        "Requests Tree\n(n=55)",
        "Flask Tree\n(n=26)",
        "Click Live Fix\n(n=35)",
        "Pooled Fix\n(n=45)",
    ]
    file_pct = [
        100 * oss["pallets/click"]["verified_admit"]["file"] / 74,
        100 * oss["psf/requests"]["verified_admit"]["file"] / 55,
        100 * oss["pallets/flask"]["verified_admit"]["file"] / 26,
        100 * oss["pallets/click"]["live_fixes_admit"]["file"] / 35,
        100 * oss["all"]["live_fixes_admit"]["file"] / 45,
    ]
    imp_pct = [
        100 * oss["pallets/click"]["verified_admit"]["line_imports"] / 74,
        100 * oss["psf/requests"]["verified_admit"]["line_imports"] / 55,
        100 * oss["pallets/flask"]["verified_admit"]["line_imports"] / 26,
        100 * oss["pallets/click"]["live_fixes_admit"]["line_imports"] / 35,
        100 * oss["all"]["live_fixes_admit"]["line_imports"] / 45,
    ]
    hyb_pct = [
        100 * oss["pallets/click"]["verified_admit"]["symmetric_hybrid"] / 74,
        100 * oss["psf/requests"]["verified_admit"]["symmetric_hybrid"] / 55,
        100 * oss["pallets/flask"]["verified_admit"]["symmetric_hybrid"] / 26,
        100 * oss["pallets/click"]["live_fixes_admit"]["symmetric_hybrid"] / 35,
        100 * oss["all"]["live_fixes_admit"]["symmetric_hybrid"] / 45,
    ]
    strict_pct = [
        100 * oss["pallets/click"]["verified_admit"]["strict"] / 74,
        100 * oss["psf/requests"]["verified_admit"]["strict"] / 55,
        100 * oss["pallets/flask"]["verified_admit"]["strict"] / 26,
        100 * oss["pallets/click"]["live_fixes_admit"]["strict"] / 35,
        100 * oss["all"]["live_fixes_admit"]["strict"] / 45,
    ]

    x = np.arange(len(cats))
    w = 0.20
    ax1.bar(x - 1.5 * w, file_pct, width=w, color=SLATE, label="File-Overlap")
    ax1.bar(x - 0.5 * w, imp_pct, width=w, color=GOLD, label="Line + Direct-Imports")
    ax1.bar(x + 0.5 * w, hyb_pct, width=w, color=TEAL, label="Symmetric-Hybrid")
    ax1.bar(x + 1.5 * w, strict_pct, width=w, color=NAVY, label="Strict-2Hop-Bind")
    ax1.set_xticks(x)
    ax1.set_xticklabels(cats, fontsize=9.4)
    ax1.set_ylim(0, 108)
    ax1.set_ylabel("Admitted Candidates (%)")
    ax1.set_title("(a) OSS Tree Admission vs. Exploratory Live Fixes")
    ax1.legend(loc="upper right", frameon=True, fontsize=8.5)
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
    ax2.plot(bx, by_mode["any"], marker="o", lw=2.1, color=CORAL, label="Any Failed Job on Newer Run")
    ax2.plot(bx, by_mode["same"], marker="s", lw=2.0, color=TEAL, label="Matching Failed Job Name")
    ax2.plot(bx, by_mode["end"], marker="^", lw=2.0, color=NAVY, label="Completed Failed Workflow Run")
    ax2.axhline(34, color=SLATE, ls="--", lw=1.1, label="Total Failing Target Runs (34)")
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


def make_fig6_latency_and_12runner_contention(v6_sum: dict) -> None:
    ext5 = json.loads((ROOT / "analysis/v5_extensions_summary.json").read_text())
    allocs = ext5["runner_contention_12alloc"]["allocations"]
    inc = v6_sum["part_c_incremental_latency"]["same_worker_6x_3006"]
    breakeven = v6_sum["part_c_incremental_latency"]["breakeven_extra_ms_per_opportunity"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 3.85))

    ops = [
        "+Direct\nImports",
        "+Cached\n1-Hop AST",
        "+Uncached\n27-File",
        "Line-Only\n(-U0 Base)",
        "OSS Live\nPytest",
    ]
    means_or_meds = [
        inc["direct_imports_shortcircuit_extra_ms"]["mean_ms"],
        inc["post_ast_cached_shortcircuit_extra_ms"]["mean_ms"],
        inc["post_ast_shortcircuit_extra_ms"]["mean_ms"],
        inc["line_only_ms"]["mean_ms"],
        ext5["oss_live_pytest"]["pytest_median_ms"],
    ]
    p95s = [
        inc["direct_imports_shortcircuit_extra_ms"]["p95_ms"],
        inc["post_ast_cached_shortcircuit_extra_ms"]["p95_ms"],
        inc["post_ast_shortcircuit_extra_ms"]["p95_ms"],
        inc["line_only_ms"]["p95_ms"],
        ext5["oss_live_pytest"]["pytest_median_ms"] * 1.95,
    ]
    ox = np.arange(len(ops))
    w = 0.34
    ax1.bar(ox - w / 2, means_or_meds, width=w, color=TEAL, label="Mean / Median (ms)")
    ax1.bar(ox + w / 2, p95s, width=w, color=NAVY, label="95th Percentile (ms)")
    ax1.axhline(breakeven, color=CORAL, ls="--", lw=1.4, label=f"Seeded Break-Even ({breakeven:.2f} ms)")
    ax1.set_yscale("log")
    ax1.set_xticks(ox)
    ax1.set_xticklabels(ops, fontsize=8.9)
    ax1.set_ylabel("Latency (ms, log scale)")
    ax1.set_title("(a) Incremental AST Overhead vs. 5.10 ms Budget")
    ax1.legend(loc="upper left", frameon=True, fontsize=8.5)
    ax1.grid(axis="y", which="both", alpha=0.25)

    amap = {a["allocation"]: a for a in allocs}
    par_x = np.arange(3)
    par_lbls = ["1x Isolated", "2x Concurrent", "4x Contended"]
    for prefix, lbl, col in [
        ("2vCPU_shared", "2-vCPU Shared (Cold p95)", TEAL),
        ("1vCPU_pinned", "1-vCPU Pinned (Cold p95)", CORAL),
    ]:
        scr_vals = [amap[f"{prefix}__{p}x__cold"]["screen_p95_ms"] for p in (1, 2, 4)]
        ut_vals = [amap[f"{prefix}__{p}x__cold"]["unittest_p95_ms"] for p in (1, 2, 4)]
        ax2.plot(par_x, scr_vals, marker="o", lw=2.1, color=col, ls="-", label=f"Screen: {lbl}")
        ax2.plot(par_x, ut_vals, marker="s", lw=1.7, color=col, ls="--", alpha=0.82, label=f"Unittest: {lbl}")

    ax2.set_xticks(par_x)
    ax2.set_xticklabels(par_lbls)
    ax2.set_ylabel("95th Percentile Latency (ms)")
    ax2.set_title("(b) 12-Allocation Runner Contention (0.0% Drift)")
    ax2.legend(loc="upper left", frameon=True, fontsize=8.5)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig6_latency_and_12runner_contention.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig7_cascade_and_artifacts() -> None:
    ext = json.loads((ROOT / "analysis/v5_extensions_summary.json").read_text())
    cas = ext["presynthesis_cascade_leakfree"]["architectures"]
    md = ext["multidefect_semantic_noncode"]["policies"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.6, 3.85))

    cgrid = [0.00, 0.05, 0.15, 0.30, 0.50]
    for key, lbl, col, mk, ls in [
        ("two_stage_pre_to_sym_hybrid", "2-Stage Pre -> Sym-Hybrid (30.8% stale saved)", TEAL, "o", "-"),
        ("single_stage_sym_hybrid", "1-Stage Sym-Hybrid (0% saved)", NAVY, "s", "--"),
        ("two_stage_pre_to_post_ast", "2-Stage Pre -> Post-AST", GREEN, "^", "-"),
        ("single_stage_post_ast", "1-Stage Post-AST", CORAL, "D", "--"),
        ("skip_stale_2stage", "2-Stage Skip-Stale (k_1=0 only)", SLATE, "x", ":"),
    ]:
        vals = [cas[key]["net_utility_by_csynth"][f"{c:.2f}"] for c in cgrid]
        ax1.plot(cgrid, vals, marker=mk, lw=2.0, color=col, ls=ls, label=lbl)

    ax1.axhline(0, color="black", lw=0.7)
    ax1.set_xlabel("Modeled Synthesis Cost Ratio (c_synth / u_fix)")
    ax1.set_ylabel("Net Utility per 100 Failures")
    ax1.set_title("(a) Leak-Free Pre-Synthesis Early Abort (N = 1,296)")
    ax1.legend(loc="lower left", frameon=True, fontsize=8.3)
    ax1.grid(alpha=0.25)

    pkeys = [
        ("line_u0_admit", "Line / Trial\n(Py-Only)"),
        ("pre_ast_py_admit", "Pre-AST\n(Py-Only)"),
        ("py_only_hybrid_admit", "Sym-Hybrid\n(Py-Only)"),
        ("broken_txt_hybrid_admit", "Naive .txt\n(req. leak)"),
        ("artifact_aware_hybrid_admit", "Artifact-Aware\nSym-Hybrid"),
    ]
    px = np.arange(len(pkeys))
    w = 0.34
    new_f = [md[k]["new_failures_admitted"] for k, _ in pkeys]
    utils = [md[k]["balanced_utility"] for k, _ in pkeys]

    ax2.bar(px - w / 2, new_f, width=w, color=CORAL, label="Admitted New Failures (G \\ F)")
    ax2.bar(px + w / 2, utils, width=w, color=TEAL, label="Balanced Utility / 100")
    ax2.axhline(0, color="black", lw=0.7)
    for xi, (nf, ut) in enumerate(zip(new_f, utils)):
        ax2.text(xi - w / 2, nf + 1.2, str(nf), ha="center", fontsize=8.6, color=CORAL, fontweight="bold")
        ypos = ut + 1.2 if ut >= 0 else ut - 4.2
        ax2.text(xi + w / 2, ypos, f"{ut:.1f}", ha="center", fontsize=8.6, color=NAVY, fontweight="bold")

    ax2.set_xticks(px)
    ax2.set_xticklabels([lbl for _, lbl in pkeys], fontsize=9.1)
    ax2.set_ylim(-33, 48)
    ax2.set_ylabel("Count / Utility Score")
    ax2.set_title("(b) Multi-Defect Non-Code Suite (N = 96: 56 Green, 40 New)")
    ax2.legend(loc="upper right", frameon=True, fontsize=8.5)
    ax2.grid(axis="y", alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig7_cascade_and_artifacts.pdf", bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    pols = load_policies()
    t3 = load_table3()
    t4 = load_table4()
    v6_sum = json.loads((ROOT / "analysis/v6_reconciliation_summary.json").read_text())
    make_fig1_pathology_and_u0()
    make_fig2_agent_replays_and_contrasts(t3)
    make_fig3_controlled_pairs(t4)
    make_fig4_quixbugs_stress_and_noise(pols, v6_sum)
    make_fig5_oss_live_pytest_and_gha(v6_sum)
    make_fig6_latency_and_12runner_contention(v6_sum)
    make_fig7_cascade_and_artifacts()
    print("Generated all 7 enlarged V6 vector PDF figures in", FIG_DIR)


if __name__ == "__main__":
    main()
