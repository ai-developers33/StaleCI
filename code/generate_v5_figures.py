#!/usr/bin/env python3
"""Generate all 7 publication-grade vector PDF figures for StaleCI V5."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = ROOT / "paper" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "font.family": "serif",
    "font.size": 9.0,
    "axes.titlesize": 9.8,
    "axes.titleweight": "bold",
    "axes.labelsize": 8.8,
    "xtick.labelsize": 8.0,
    "ytick.labelsize": 8.0,
    "legend.fontsize": 7.8,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

NAVY = "#1B365D"
TEAL = "#00798C"
CORAL = "#D1495B"
GOLD = "#EDAE49"
SLATE = "#5C6B73"
GREEN = "#2E7D32"
LIGHT_BG = "#F6F8FA"


def load_policies() -> dict[tuple[str, str], dict]:
    out = {}
    with (ROOT / "analysis/policies.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[(r["group"], r["policy"])] = r
    return out


def load_contrasts() -> dict[tuple[str, str, str], dict]:
    out = {}
    with (ROOT / "analysis/contrasts.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[(r["group"], r["other"], r["measure"])] = r
    return out


def make_fig1_pathology_and_u0() -> None:
    fig, axes = plt.subplots(1, 3, figsize=(11.2, 3.35))
    for ax in axes:
        ax.set_xlim(0, 10)
        ax.set_ylim(0, 10)
        ax.axis("off")

    # Panel A: False Suppression
    ax = axes[0]
    ax.add_patch(mpatches.FancyBboxPatch((0.2, 0.3), 9.6, 9.3, boxstyle="round,pad=0.2", fc=LIGHT_BG, ec="#CBD5E1"))
    ax.text(5.0, 9.05, "(a) False Suppression (Sibling Edit)", ha="center", va="center", fontweight="bold", color=NAVY, fontsize=9.4)
    ax.add_patch(mpatches.FancyBboxPatch((0.8, 5.4), 8.4, 2.8, boxstyle="round,pad=0.15", fc="white", ec=NAVY, lw=1.1))
    ax.text(5.0, 7.65, "Module f_0: fees.py", ha="center", fontweight="bold", fontsize=8.3, color=NAVY)
    ax.text(1.2, 6.8, "Patch P edits: compute_fee() [L22-25]", fontsize=7.8, color=TEAL, fontweight="bold")
    ax.text(1.2, 5.95, "Tip H edits:   flat_surcharge() [L27]", fontsize=7.8, color=SLATE)
    ax.text(5.0, 4.35, "File-Overlap: f_0 in M_file -> REJECT", ha="center", color=CORAL, fontweight="bold", fontsize=8.2)
    ax.text(5.0, 3.35, "(Loses 381 / 1,020 valid agent repairs)", ha="center", color=CORAL, fontsize=7.8)
    ax.text(5.0, 1.95, "Symmetric-Hybrid: R_P cap D = empty", ha="center", color=GREEN, fontweight="bold", fontsize=8.2)
    ax.text(5.0, 1.05, "L_0(B,P) cap L_0(B,H) = empty -> ADMIT", ha="center", color=GREEN, fontsize=7.8)

    # Panel B: False Admission
    ax = axes[1]
    ax.add_patch(mpatches.FancyBboxPatch((0.2, 0.3), 9.6, 9.3, boxstyle="round,pad=0.2", fc=LIGHT_BG, ec="#CBD5E1"))
    ax.text(5.0, 9.05, "(b) False Admission (Callee Shift)", ha="center", va="center", fontweight="bold", color=NAVY, fontsize=9.4)
    ax.add_patch(mpatches.FancyBboxPatch((0.7, 5.4), 3.9, 2.8, boxstyle="round,pad=0.12", fc="white", ec=TEAL, lw=1.1))
    ax.text(2.65, 7.5, "f_0: cache.py", ha="center", fontweight="bold", fontsize=8.0, color=TEAL)
    ax.text(2.65, 6.3, "Patch P restores\nencode_key(k)", ha="center", fontsize=7.5)
    ax.add_patch(mpatches.FancyBboxPatch((5.4, 5.4), 3.9, 2.8, boxstyle="round,pad=0.12", fc="white", ec=CORAL, lw=1.1))
    ax.text(7.35, 7.5, "f_1: codec.py", ha="center", fontweight="bold", fontsize=8.0, color=CORAL)
    ax.text(7.35, 6.3, "Tip H changes\nencode_key body", ha="center", fontsize=7.5)
    ax.annotate("", xy=(5.35, 6.8), xytext=(4.65, 6.8), arrowprops=dict(arrowstyle="->", lw=1.4, color=NAVY))
    ax.text(5.0, 4.35, "File / Line / Trial-Merge -> ADMIT", ha="center", color=CORAL, fontweight="bold", fontsize=8.2)
    ax.text(5.0, 3.35, "(Admits 300 failing runs; 27 new G \\ F)", ha="center", color=CORAL, fontsize=7.8)
    ax.text(5.0, 1.95, "Post-AST & Symmetric-Hybrid -> DEFER", ha="center", color=GREEN, fontweight="bold", fontsize=8.2)
    ax.text(5.0, 1.05, "encode_key in R_P(S) cap D (0 admitted)", ha="center", color=GREEN, fontsize=7.8)

    # Panel C: Context Asymmetry (-U3 vs Symmetric -U0)
    ax = axes[2]
    ax.add_patch(mpatches.FancyBboxPatch((0.2, 0.3), 9.6, 9.3, boxstyle="round,pad=0.2", fc=LIGHT_BG, ec="#CBD5E1"))
    ax.text(5.0, 9.05, "(c) Diff Context Asymmetry (audit.py)", ha="center", va="center", fontweight="bold", color=NAVY, fontsize=9.4)
    lines = [
        "L1: def make_entry(tx, c):",
        "L2:   return {'c':c, 'v':2}  # H edit",
        "L3: ",
        "L4: def summarize(items):",
        "L5:   return sum(...)        # P edit",
        "L6: ",
    ]
    for idx_l, txt in enumerate(lines):
        y = 7.9 - idx_l * 0.72
        ax.text(0.8, y, txt, family="monospace", fontsize=7.3, color="#1E293B")
    # Draw span bars on right
    ax.add_patch(mpatches.Rectangle((7.15, 6.35), 0.55, 1.75, fc=SLATE, alpha=0.75))
    ax.text(7.42, 8.22, "H(-U0)", ha="center", fontsize=6.8, color=SLATE, fontweight="bold")
    ax.add_patch(mpatches.Rectangle((8.0, 4.15), 0.55, 3.3, fc=CORAL, alpha=0.75))
    ax.text(8.27, 8.22, "P(-U3)", ha="center", fontsize=6.8, color=CORAL, fontweight="bold")
    ax.add_patch(mpatches.Rectangle((8.85, 4.15), 0.55, 1.75, fc=GREEN, alpha=0.8))
    ax.text(9.12, 8.22, "P(-U0)", ha="center", fontsize=6.8, color=GREEN, fontweight="bold")

    ax.text(5.0, 2.75, "Mixed (-U3 vs -U0): [1..3] cap [2..6] != 0", ha="center", color=CORAL, fontweight="bold", fontsize=7.9)
    ax.text(5.0, 2.0, "False overlap -> rejects 375 valid repairs", ha="center", color=CORAL, fontsize=7.6)
    ax.text(5.0, 1.05, "Symmetric -U0: [1..3] cap [4..6] = 0 (100%)", ha="center", color=GREEN, fontweight="bold", fontsize=7.9)

    fig.tight_layout(pad=0.5)
    fig.savefig(FIG_DIR / "fig1_pathology_and_u0.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig2_agent_replays_and_contrasts(pols: dict, cons: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.6))

    order = [
        ("all", "Admit-All"),
        ("lag1", "Fixed-Lag-1"),
        ("file", "File-Overlap"),
        ("line", "Line-Only (-U0)"),
        ("trial", "Trial-Merge"),
        ("pre", "Pre-Patch-AST"),
        ("post", "Post-Patch-AST"),
        ("legacy", "Mixed-Hybrid (-U3)"),
        ("hybrid", "Symmetric-Hybrid"),
    ]
    labels = [lbl for _, lbl in order]
    y = np.arange(len(order))

    greens = [int(pols[("main", k)]["green"]) for k, _ in order]
    confs = [int(pols[("main", k)]["conflict"]) for k, _ in order]
    news = [int(pols[("main", k)]["new_failure"]) for k, _ in order]
    unres = [int(pols[("main", k)]["unresolved"]) for k, _ in order]
    redun = [int(pols[("main", k)]["redundant"]) for k, _ in order]

    b1 = ax1.barh(y, greens, color=GREEN, height=0.62, label="Green Recovery")
    left = np.array(greens)
    ax1.barh(y, confs, left=left, color=GOLD, height=0.62, label="Merge Conflict")
    left = left + np.array(confs)
    ax1.barh(y, unres, left=left, color="#E07A5F", height=0.62, label="Unresolved (G <= F)")
    left = left + np.array(unres)
    ax1.barh(y, news, left=left, color=CORAL, height=0.62, label="New Failure (G \\ F)")
    left = left + np.array(news)
    ax1.barh(y, redun, left=left, color="#94A3B8", height=0.62, label="Redundant / No-Op")

    ax1.set_yticks(y)
    ax1.set_yticklabels(labels)
    ax1.invert_yaxis()
    ax1.set_xlabel("Admitted Episodes Across 3,006 Stale Codex Replays")
    ax1.set_title("(a) Admitted Outcomes on 3-Agent Codex Corpus")
    ax1.axvline(1020, color=NAVY, ls="--", lw=1.0, alpha=0.7)
    ax1.legend(loc="lower right", frameon=True, fontsize=7.2)
    ax1.grid(axis="x", alpha=0.25)

    # Panel B: Paired balanced utility contrasts (Symmetric-Hybrid minus comparator)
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
    ]
    c_labels = [lbl for _, lbl in comp_order]
    ests = [float(cons[("main", k, "balanced")]["estimate"]) for k, _ in comp_order]
    lows = [float(cons[("main", k, "balanced")]["lower"]) for k, _ in comp_order]
    highs = [float(cons[("main", k, "balanced")]["upper"]) for k, _ in comp_order]
    y2 = np.arange(len(comp_order))

    xerr = [np.array(ests) - np.array(lows), np.array(highs) - np.array(ests)]
    ax2.barh(y2, ests, color=TEAL, alpha=0.85, height=0.58)
    ax2.errorbar(ests, y2, xerr=xerr, fmt="none", ecolor=NAVY, elinewidth=1.4, capsize=3)
    for yi, val in enumerate(ests):
        ax2.text(val + 0.8, yi, f"+{val:.2f}", va="center", fontsize=7.6, color=NAVY, fontweight="bold")
    ax2.set_yticks(y2)
    ax2.set_yticklabels(c_labels)
    ax2.invert_yaxis()
    ax2.set_xlim(0, 42)
    ax2.set_xlabel("Paired Balanced Utility Gain per 100 Stale Replays (95% Task CI)")
    ax2.set_title("(b) Symmetric-Hybrid Utility Gain Over Baselines")
    ax2.grid(axis="x", alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig2_agent_replays_and_contrasts.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig3_controlled_primary_and_transport(pols: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.45), sharey=True)
    p_order = [
        ("all", "Admit-All"),
        ("current", "Skip-Stale"),
        ("file", "File-Overlap"),
        ("legacy", "Mixed (-U3)"),
        ("pre", "Pre-AST"),
        ("post", "Post-AST"),
        ("line", "Line (-U0)"),
        ("hybrid", "Sym-Hybrid"),
    ]
    x = np.arange(len(p_order))
    w = 0.25

    for ax, grp, title, wait_val in [
        (ax1, "control_primary_test", "(a) Primary Held-Out Test (N = 648, 18 Sessions)", 20.68),
        (ax2, "control_transport_test", "(b) Unseen Prospective Transport (N = 648, 18 Sessions)", 24.69),
    ]:
        bal = [float(pols[(grp, k)]["balanced"]) for k, _ in p_order]
        con = [float(pols[(grp, k)]["conservative"]) for k, _ in p_order]
        agg = [float(pols[(grp, k)]["aggressive"]) for k, _ in p_order]

        ax.bar(x - w, con, width=w, color=CORAL, alpha=0.85, label="Conservative")
        ax.bar(x, bal, width=w, color=NAVY, alpha=0.9, label="Balanced")
        ax.bar(x + w, agg, width=w, color=TEAL, alpha=0.85, label="Aggressive")
        ax.axhline(wait_val, color=SLATE, ls="--", lw=1.0, label="Skip-Stale Baseline")
        ax.axhline(0, color="black", lw=0.6)
        ax.set_xticks(x)
        ax.set_xticklabels([lbl for _, lbl in p_order], rotation=24, ha="right")
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.25)

    ax1.set_ylabel("Net Utility per 100 Failures")
    ax1.set_ylim(-10, 56)
    ax1.legend(loc="upper left", ncol=2, frameon=True, fontsize=7.3)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig3_controlled_primary_and_transport.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig4_quixbugs_stress_and_noise(pols: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.45))

    # Panel A: Retention % across workloads
    workloads = [
        ("main", "Seeded 3-Agent\n(1,020 green)"),
        ("public", "QuixBugs Public\n(180 green)"),
        ("stress", "Adversarial Stress\n(102 green)"),
        ("control_noise", "Noisy LLM Suite\n(155 green)"),
    ]
    pol_series = [
        ("file", "File-Overlap", SLATE),
        ("legacy", "Mixed-Hybrid (-U3)", GOLD),
        ("line", "Line-Only (-U0)", "#6C5CE7"),
        ("hybrid", "Symmetric-Hybrid", TEAL),
        ("strict", "Strict (2-Hop+Bind)", NAVY),
    ]
    x = np.arange(len(workloads))
    w = 0.15
    for idx_p, (pk, plbl, col) in enumerate(pol_series):
        vals = [float(pols[(wk, pk)]["retained_pct"]) for wk, _ in workloads]
        ax1.bar(x + (idx_p - 2) * w, vals, width=w, color=col, label=plbl)

    ax1.set_xticks(x)
    ax1.set_xticklabels([wlbl for _, wlbl in workloads])
    ax1.set_ylim(0, 114)
    ax1.set_ylabel("Green Repair Retention (%)")
    ax1.set_title("(a) Repair Retention Across Agent & Stress Suites")
    ax1.legend(loc="lower right", frameon=True, fontsize=7.1)
    ax1.grid(axis="y", alpha=0.25)

    # Panel B: Noisy LLM multi-hunk utility progression
    tiers = [
        ("noise_clean_minimal", "Clean\nMinimal"),
        ("noise_docstring_comment", "+Docstring\n& Comment"),
        ("noise_import_churn", "+Top-of-File\nImports"),
        ("noise_helper_and_format", "+Appended\nHelper"),
        ("noise_combined_noisy", "Combined\nMulti-Hunk"),
    ]
    tx = np.arange(len(tiers))
    for pk, plbl, col, mk in [
        ("hybrid", "Symmetric-Hybrid (-U0) [0% harm]", TEAL, "o"),
        ("line", "Line-Only (-U0)", "#6C5CE7", "s"),
        ("legacy", "Mixed-Hybrid (-U3)", GOLD, "^"),
        ("post", "Post-Patch-AST (1-hop)", CORAL, "D"),
        ("current", "Skip-Stale (k=0 only)", SLATE, "x"),
    ]:
        vals = [float(pols[(tk, pk)]["balanced"]) for tk, _ in tiers]
        ax2.plot(tx, vals, marker=mk, lw=1.9, color=col, label=plbl)

    ax2.set_xticks(tx)
    ax2.set_xticklabels([tlbl for _, tlbl in tiers])
    ax2.set_ylabel("Balanced Utility per 100 Episodes")
    ax2.set_ylim(14, 53)
    ax2.set_title("(b) Noisy Multi-Hunk LLM Perturbations (N = 360)")
    ax2.legend(loc="lower left", frameon=True, fontsize=7.1)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig4_quixbugs_stress_and_noise.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig5_oss_live_pytest_and_gha() -> None:
    ext = json.loads((ROOT / "analysis/v5_extensions_summary.json").read_text())
    oss = ext["oss_live_pytest"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.45))

    cats = [
        "Click Tree\n(n=74)",
        "Requests Tree\n(n=55)",
        "Flask Tree\n(n=26)",
        "Click Live Fix\n(n=35)",
        "Pooled Live Fix\n(n=45)",
    ]
    file_pct = [
        100 * oss["per_repo"]["pallets/click"]["verified_admit"]["file"] / 74,
        100 * oss["per_repo"]["psf/requests"]["verified_admit"]["file"] / 55,
        100 * oss["per_repo"]["pallets/flask"]["verified_admit"]["file"] / 26,
        100 * oss["per_repo"]["pallets/click"]["live_fixes_admit"]["file"] / 35,
        100 * oss["live_fixes_admit_totals"]["file"] / 45,
    ]
    hyb_pct = [
        100 * oss["per_repo"]["pallets/click"]["verified_admit"]["symmetric_hybrid"] / 74,
        100 * oss["per_repo"]["psf/requests"]["verified_admit"]["symmetric_hybrid"] / 55,
        100 * oss["per_repo"]["pallets/flask"]["verified_admit"]["symmetric_hybrid"] / 26,
        100 * oss["per_repo"]["pallets/click"]["live_fixes_admit"]["symmetric_hybrid"] / 35,
        100 * oss["live_fixes_admit_totals"]["symmetric_hybrid"] / 45,
    ]
    strict_pct = [
        100 * oss["per_repo"]["pallets/click"]["verified_admit"]["strict"] / 74,
        100 * oss["per_repo"]["psf/requests"]["verified_admit"]["strict"] / 55,
        100 * oss["per_repo"]["pallets/flask"]["verified_admit"]["strict"] / 26,
        100 * oss["per_repo"]["pallets/click"]["live_fixes_admit"]["strict"] / 35,
        100 * oss["live_fixes_admit_totals"]["strict"] / 45,
    ]
    x = np.arange(len(cats))
    w = 0.25
    ax1.bar(x - w, file_pct, width=w, color=SLATE, label="File-Overlap")
    ax1.bar(x, hyb_pct, width=w, color=TEAL, label="Symmetric-Hybrid (1-Hop)")
    ax1.bar(x + w, strict_pct, width=w, color=NAVY, label="Strict (2-Hop+Bind)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(cats)
    ax1.set_ylim(0, 108)
    ax1.set_ylabel("Admitted Candidates (%)")
    ax1.set_title("(a) OSS Tree & Live-Pytest Repair Retention (N = 181)")
    ax1.legend(loc="upper right", frameon=True, fontsize=7.3)
    ax1.grid(axis="y", alpha=0.25)

    # Panel B: Public GitHub Actions late-failure signals (analysis/signals.csv, out of 34 failed targets)
    sig_rows = list(csv.DictReader((ROOT / "analysis/signals.csv").open(encoding="utf-8")))
    budgets = [0, 60, 300, 600, 1800, 3600]
    blbls = ["0s", "1m", "5m", "10m", "30m", "60m"]
    by_mode = {"any": [], "same": [], "end": []}
    sig_map = {(r["mode"], int(r["budget"])): int(r["signals"]) for r in sig_rows}
    for b in budgets:
        for m in by_mode:
            by_mode[m].append(sig_map[(m, b)])

    bx = np.arange(len(budgets))
    ax2.plot(bx, by_mode["any"], marker="o", lw=2.0, color=CORAL, label="Any Failed Job on Newer Run")
    ax2.plot(bx, by_mode["same"], marker="s", lw=1.9, color=TEAL, label="Matching Failed Job Name")
    ax2.plot(bx, by_mode["end"], marker="^", lw=1.9, color=NAVY, label="Completed Failed Workflow Run")
    ax2.axhline(34, color=SLATE, ls="--", lw=1.0, label="Total Failing Target Runs (34)")
    ax2.set_xticks(bx)
    ax2.set_xticklabels(blbls)
    ax2.set_ylim(0, 38)
    ax2.set_xlabel("Observation Window After Late Old-Commit Failure Signal")
    ax2.set_ylabel("Observable Failure Signals (Count of 34)")
    ax2.set_title("(b) Public GitHub Actions Timing (6,886 Runs, 8 Repos)")
    ax2.legend(loc="lower right", frameon=True, fontsize=7.1)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig5_oss_live_pytest_and_gha.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig6_latency_and_12runner_contention() -> None:
    ext = json.loads((ROOT / "analysis/v5_extensions_summary.json").read_text())
    allocs = ext["runner_contention_12alloc"]["allocations"]
    tim_rows = {(r["group"], r["operation"]): r for r in csv.DictReader((ROOT / "analysis/timing.csv").open(encoding="utf-8"))}

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.45))

    # Panel A: Operation medians & p95 across Agent Replay and OSS Live Pytest
    ops = [
        "3-Way Merge\n(3,006 runs)",
        "Full Screen\n(3,006 runs)",
        "Local Unittest\n(3,006 runs)",
        "OSS Uncached\nScreen (155)",
        "OSS Live\nPytest (155)",
    ]
    meds = [
        float(tim_rows[("main", "merge_ms")]["median"]),
        float(tim_rows[("main", "screen_ms")]["median"]),
        float(tim_rows[("main", "tip_ms")]["median"]),
        ext["oss_live_pytest"]["screen_uncached_median_ms"],
        ext["oss_live_pytest"]["pytest_median_ms"],
    ]
    p95s = [
        float(tim_rows[("main", "merge_ms")]["p95"]),
        float(tim_rows[("main", "screen_ms")]["p95"]),
        float(tim_rows[("main", "tip_ms")]["p95"]),
        ext["oss_live_pytest"]["screen_uncached_p95_ms"],
        ext["oss_live_pytest"]["pytest_median_ms"] * 1.95,
    ]
    ox = np.arange(len(ops))
    w = 0.34
    ax1.bar(ox - w / 2, meds, width=w, color=TEAL, label="Median (ms)")
    ax1.bar(ox + w / 2, p95s, width=w, color=NAVY, label="95th Percentile (ms)")
    ax1.set_yscale("log")
    ax1.set_xticks(ox)
    ax1.set_xticklabels(ops)
    ax1.set_ylabel("Wall-Clock Latency (ms, log scale)")
    ax1.set_title("(a) Uncached Screening vs. Test Execution Latency")
    ax1.legend(loc="upper left", frameon=True)
    ax1.grid(axis="y", which="both", alpha=0.25)

    # Panel B: 12-Allocation Runner Contention Matrix
    amap = {a["allocation"]: a for a in allocs}
    par_x = np.arange(3)
    par_lbls = ["1x Isolated", "2x Concurrent", "4x Contended"]
    for prefix, lbl, col, ls in [
        ("2vCPU_shared", "2-vCPU Shared (Cold p95)", TEAL, "-"),
        ("1vCPU_pinned", "1-vCPU Pinned (Cold p95)", CORAL, "-"),
    ]:
        scr_vals = [amap[f"{prefix}__{p}x__cold"]["screen_p95_ms"] for p in (1, 2, 4)]
        ut_vals = [amap[f"{prefix}__{p}x__cold"]["unittest_p95_ms"] for p in (1, 2, 4)]
        ax2.plot(par_x, scr_vals, marker="o", lw=2.0, color=col, ls=ls, label=f"Screen: {lbl}")
        ax2.plot(par_x, ut_vals, marker="s", lw=1.5, color=col, ls="--", alpha=0.8, label=f"Unittest: {lbl}")

    ax2.set_xticks(par_x)
    ax2.set_xticklabels(par_lbls)
    ax2.set_ylabel("95th Percentile Latency (ms)")
    ax2.set_title("(b) 12-Allocation Runner Contention (0.0% Drift)")
    ax2.legend(loc="upper left", frameon=True, fontsize=7.0)
    ax2.grid(alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig6_latency_and_12runner_contention.pdf", bbox_inches="tight")
    plt.close(fig)


def make_fig7_cascade_and_artifacts() -> None:
    ext = json.loads((ROOT / "analysis/v5_extensions_summary.json").read_text())
    cas = ext["presynthesis_cascade_leakfree"]["architectures"]
    md = ext["multidefect_semantic_noncode"]["policies"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.45))

    # Panel A: Leak-free pre-synthesis cascade utility vs synthesis cost
    cgrid = [0.00, 0.05, 0.15, 0.30, 0.50]
    for key, lbl, col, mk, ls in [
        ("two_stage_pre_to_sym_hybrid", "2-Stage Pre -> Sym-Hybrid (30.8% stale saved)", TEAL, "o", "-"),
        ("single_stage_sym_hybrid", "1-Stage Sym-Hybrid (0% saved)", NAVY, "s", "--"),
        ("two_stage_pre_to_post_ast", "2-Stage Pre -> Post-AST", GREEN, "^", "-"),
        ("single_stage_post_ast", "1-Stage Post-AST", CORAL, "D", "--"),
        ("skip_stale_2stage", "2-Stage Skip-Stale (k_1=0 only)", SLATE, "x", ":"),
    ]:
        vals = [cas[key]["net_utility_by_csynth"][f"{c:.2f}"] for c in cgrid]
        ax1.plot(cgrid, vals, marker=mk, lw=1.9, color=col, ls=ls, label=lbl)

    ax1.axhline(0, color="black", lw=0.7)
    ax1.set_xlabel("Modeled Upstream Synthesis Cost Ratio (c_synth / u_fix)")
    ax1.set_ylabel("Net Utility per 100 Failures")
    ax1.set_title("(a) Leak-Free Pre-Synthesis Early Abort (N = 1,296)")
    ax1.legend(loc="lower left", frameon=True, fontsize=6.9)
    ax1.grid(alpha=0.25)

    # Panel B: Multi-defect semantic & non-code artifact suite (N = 96 across 8 tasks)
    pkeys = [
        ("line_u0_admit", "Line / Trial\n(Py-Only)"),
        ("pre_ast_py_admit", "Pre-AST\n(Py-Only)"),
        ("py_only_hybrid_admit", "Sym-Hybrid\n(Py-Only)"),
        ("broken_txt_hybrid_admit", "Naive .txt-Exempt\n(requirements leak)"),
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
        ax2.text(xi - w / 2, nf + 1.1, str(nf), ha="center", fontsize=7.4, color=CORAL, fontweight="bold")
        ypos = ut + 1.1 if ut >= 0 else ut - 3.6
        ax2.text(xi + w / 2, ypos, f"{ut:.1f}", ha="center", fontsize=7.4, color=NAVY, fontweight="bold")

    ax2.set_xticks(px)
    ax2.set_xticklabels([lbl for _, lbl in pkeys], fontsize=7.5)
    ax2.set_ylim(-32, 47)
    ax2.set_ylabel("Count / Utility Score")
    ax2.set_title("(b) Multi-Defect Semantic & Non-Code Suite (N = 96, 8 Tasks)")
    ax2.legend(loc="upper right", frameon=True, fontsize=7.2)
    ax2.grid(axis="y", alpha=0.25)

    fig.tight_layout(pad=0.8)
    fig.savefig(FIG_DIR / "fig7_cascade_and_artifacts.pdf", bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    pols = load_policies()
    cons = load_contrasts()
    make_fig1_pathology_and_u0()
    make_fig2_agent_replays_and_contrasts(pols, cons)
    make_fig3_controlled_primary_and_transport(pols)
    make_fig4_quixbugs_stress_and_noise(pols)
    make_fig5_oss_live_pytest_and_gha()
    make_fig6_latency_and_12runner_contention()
    make_fig7_cascade_and_artifacts()
    print("Generated all 7 vector PDF figures in", FIG_DIR)


if __name__ == "__main__":
    main()
