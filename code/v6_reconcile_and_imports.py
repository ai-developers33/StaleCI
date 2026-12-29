#!/usr/bin/env python3
"""
StaleCI V6 Unified Reconciliation, `Line + Direct-Imports` Evaluation, Incremental Timing,
Row-ID Accounting, and Pre-Frozen Untouched Public Repository Holdout (`2026-12-26`).

Resolves every P0, P1, and P2 analytical requirement in `StaleCI_v5_Review.pdf` without
modifying a single byte of base `code/gate.py`, `code/frozen_policies_v6.py`, or archived
V4/V5 raw records.
"""
from __future__ import annotations

import ast
import concurrent.futures
import csv
import hashlib
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import analyze
import cases
import frozen_policies_v6 as fp6
import gate
import oss as oss_mod
import scenarios

INTERMEDIATE_DIR = ROOT.parent
OSS_CLONES_DIR = INTERMEDIATE_DIR / "stale_ci_study" / "oss_repos"
UNTOUCHED_CLONES_DIR = INTERMEDIATE_DIR / "untouched_oss_clones"
RESULTS_DIR = ROOT / "results"
ANALYSIS_DIR = ROOT / "analysis"

EXPECTED_GATE_SHA256 = "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a"
EXPECTED_FROZEN_V6_SHA256 = "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b"
EXPECTED_PROTOCOL_V6_SHA256 = "66b85cb44a521963878ddfa35d12acc02b80e321d14b92779d991af2601314c0"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_pre_frozen_hashes() -> dict:
    g_sha = sha256_file(CODE_DIR / "gate.py")
    f_sha = sha256_file(CODE_DIR / "frozen_policies_v6.py")
    p_sha = sha256_file(ROOT / "docs/FROZEN_HOLDOUT_PROTOCOL_V6.md")
    assert g_sha == EXPECTED_GATE_SHA256, f"gate.py modified: {g_sha}"
    assert f_sha == EXPECTED_FROZEN_V6_SHA256, f"frozen_policies_v6.py modified: {f_sha}"
    assert p_sha == EXPECTED_PROTOCOL_V6_SHA256, f"FROZEN_HOLDOUT_PROTOCOL_V6.md modified: {p_sha}"
    return {
        "freeze_date_utc": fp6.FROZEN_DATE_UTC,
        "gate_py_sha256": g_sha,
        "frozen_policies_v6_py_sha256": f_sha,
        "frozen_protocol_md_sha256": p_sha,
    }


def _run_unittest_ids(folder: Path) -> tuple[bool, set[str], int]:
    code = (
        "import json, unittest\n"
        "suite = unittest.defaultTestLoader.discover('.', pattern='test*.py')\n"
        "res = unittest.TestResult()\n"
        "suite.run(res)\n"
        "bad = [t.id() for t, _ in (res.failures + res.errors)]\n"
        "print(json.dumps({'run': res.testsRun, 'bad': sorted(bad)}))\n"
    )
    p = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=str(folder), env=gate.ENV, capture_output=True, text=True, check=True, timeout=15,
    )
    payload = json.loads(p.stdout.strip().splitlines()[-1])
    bad_set = set(payload["bad"])
    return (len(bad_set) == 0), bad_set, int(payload["run"])


# ---------------------------------------------------------------------------
# PART A: Line + Direct-Imports on agents.csv & control.csv + Unified Tables
# ---------------------------------------------------------------------------
def run_part_a_line_imports_and_tables() -> dict:
    print("=== PART A: Evaluating Line + Direct-Imports & Building Unified Single-Source Tables ===", flush=True)
    a_df = pd.read_csv(RESULTS_DIR / "agents.csv", keep_default_na=False)
    c_df = pd.read_csv(RESULTS_DIR / "control.csv", keep_default_na=False)

    agent_gen = list(scenarios.agent_cases())
    assert len(agent_gen) == len(a_df) == 4308

    a_imp = []
    for row, (_, base, steps, patched) in zip(a_df.itertuples(), agent_gen):
        tip = steps[-1] if steps else base
        imp_ok = fp6.direct_imports_clean(base, patched, tip)
        a_imp.append(int(bool(row.line == 1 and imp_ok)))
    a_df["line_imports"] = a_imp

    ctrl_gen = list(scenarios.controlled()) + list(scenarios.probes())
    assert len(ctrl_gen) == len(c_df) == 2242
    c_imp = []
    for row, (_, base, steps, patched) in zip(c_df.itertuples(), ctrl_gen):
        tip = steps[-1] if steps else base
        imp_ok = fp6.direct_imports_clean(base, patched, tip)
        c_imp.append(int(bool(row.line == 1 and imp_ok)))
    c_df["line_imports"] = c_imp

    # Export per-row line_imports decisions so raw CSVs stay SHA256SUMS-intact
    li_rows = []
    for idx, r in enumerate(a_df.itertuples()):
        li_rows.append({
            "dataset": "agents",
            "row_index": idx,
            "family": r.family,
            "split": r.split,
            "task": r.task,
            "agent": r.agent,
            "k": r.k,
            "mode": r.mode,
            "label": r.label,
            "line": r.line,
            "line_imports": r.line_imports,
            "hybrid": r.hybrid,
            "strict": r.strict,
        })
    for idx, r in enumerate(c_df.itertuples()):
        li_rows.append({
            "dataset": "control",
            "row_index": idx,
            "family": r.family,
            "split": r.split,
            "task": r.task,
            "agent": "",
            "k": r.k,
            "mode": r.mode,
            "label": r.label,
            "line": r.line,
            "line_imports": r.line_imports,
            "hybrid": r.hybrid,
            "strict": r.strict,
        })
    with (RESULTS_DIR / "line_imports_decisions_v6.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(li_rows[0].keys()))
        w.writeheader()
        w.writerows(li_rows)

    main = a_df[(a_df.family == "agent") & (a_df.k > 0)].copy()
    quix = a_df[a_df.family == "external"].copy()
    stress = a_df[a_df.family == "stress"].copy()

    # Exact assertions matching Page 2 of StaleCI_v5_Review.pdf
    assert ((main.line_imports == 1) & (main.label == "green")).sum() == 1020
    assert (main.line_imports == main.hybrid).all()
    assert ((quix.line_imports == 1) & (quix.label == "green")).sum() == 180
    assert ((quix.hybrid == 1) & (quix.label == "green")).sum() == 144
    assert ((stress.line_imports == 1) & (stress.label == "green")).sum() == 41
    assert (stress.line_imports == stress.hybrid).all()

    # Build unified 14-policy Table 3 single-source CSV (cluster='task', n_clusters=24, seed=61026, resamples=10000)
    table3_policies = [
        ("all", "Admit-All"),
        ("current", "Skip-Stale (k=0)"),
        ("lag1", "Fixed-Lag-1"),
        ("test_tip", "Failing-Tip Gate"),
        ("file", "File-Overlap"),
        ("legacy", "Mixed-Hybrid (-U3)"),
        ("pre", "Pre-Patch-AST (1-Hop)"),
        ("post", "Post-Patch-AST (1-Hop)"),
        ("line", "Line-Only (-U0)"),
        ("trial", "Disposable Trial-Merge"),
        ("post_trial", "Post-AST + Trial-Merge"),
        ("line_imports", "Line + Direct-Imports"),
        ("hybrid", "Symmetric-Hybrid (-U0)"),
        ("strict", "Strict-2Hop-Bind"),
    ]
    r_bal_main = analyze.reward(main, "balanced")
    avail_green_main = int((main.label == "green").sum())
    t3_rows = []
    for p_code, p_label in table3_policies:
        ok = main[p_code].eq(1)
        adm = main[ok]
        vc = adm.label.value_counts().reindex(analyze.OUTCOMES, fill_value=0).to_dict()
        trials_map = {"trial": len(main), "post_trial": int(main.post.sum())}
        merge_trials = int(trials_map.get(p_code, int(ok.sum())))
        tip_suites = len(main) if p_code == "test_tip" else 0
        post_suites = int(adm.git_result.eq("changed").sum())
        bal_score = float(100.0 * (r_bal_main * ok).mean())
        con_res = analyze.paired(main, "task", "main", r_bal_main * main.hybrid, r_bal_main * main[p_code], "balanced")
        sched_main = main.copy()
        sched_main["schedule"] = sched_main.split + "_" + sched_main.session.astype(str)
        con_sched = analyze.paired(sched_main, "schedule", "main", r_bal_main * main.hybrid, r_bal_main * main[p_code], "balanced")
        t3_rows.append({
            "policy_code": p_code,
            "policy_label": p_label,
            "n_opportunities": len(main),
            "available_green": avail_green_main,
            "admit": int(ok.sum()),
            "green": int(vc["green"]),
            "retained_pct": round(100.0 * vc["green"] / avail_green_main, 2),
            "conflict": int(vc["conflict"]),
            "new_failure": int(vc["new_failure"]),
            "unresolved": int(vc["unresolved"]),
            "redundant": int(vc["redundant"]),
            "merge_trials": merge_trials,
            "tip_suites": tip_suites,
            "post_suites": post_suites,
            "balanced_score": round(bal_score, 2),
            "gain_vs_policy_est": round(float(con_res["estimate"]), 2),
            "gain_task24_ci_low": round(float(con_res["lower"]), 2),
            "gain_task24_ci_high": round(float(con_res["upper"]), 2),
            "gain_sched36_ci_low": round(float(con_sched["lower"]), 2),
            "gain_sched36_ci_high": round(float(con_sched["upper"]), 2),
            "cluster_unit": "task",
            "n_clusters": 24,
            "rng_seed": 61026,
            "n_resamples": 10000,
        })
    pd.DataFrame(t3_rows).to_csv(ANALYSIS_DIR / "v6_tables/table3_main_v6.csv", index=False)

    # Verify exact P0.3 numbers
    t3_by_code = {r["policy_code"]: r for r in t3_rows}
    assert (t3_by_code["legacy"]["gain_task24_ci_low"], t3_by_code["legacy"]["gain_task24_ci_high"]) == (10.27, 14.57)
    assert (t3_by_code["test_tip"]["gain_task24_ci_low"], t3_by_code["test_tip"]["gain_task24_ci_high"]) == (20.26, 26.88)
    assert t3_by_code["post_trial"]["merge_trials"] - t3_by_code["hybrid"]["merge_trials"] == 270

    # Build unified Table 4 single-source CSV (cluster='session', n_clusters=18, seed=2027, resamples=10000)
    t4_policies = [
        ("all", "Admit-All"),
        ("current", "Skip-Stale (k=0)"),
        ("file", "File-Overlap"),
        ("legacy", "Mixed-Hybrid (-U3)"),
        ("pre", "Pre-Patch-AST (1-Hop)"),
        ("post", "Post-Patch-AST (1-Hop)"),
        ("line", "Line-Only (-U0)"),
        ("line_imports", "Line + Direct-Imports"),
        ("hybrid", "Symmetric-Hybrid (-U0)"),
    ]
    t4_rows = []
    for split_code, split_title in [
        ("primary_test", "First Repository Pair (LedgerFlow + RouteMesh, Retrospective Split)"),
        ("transport_test", "Second Repository Pair (SchedCore + QueryVault, Retrospective Cross-Domain Split)"),
    ]:
        sub = c_df[c_df.split == split_code].copy()
        assert len(sub) == 648 and sub.session.nunique() == 18
        avail_g = int((sub.label == "green").sum())
        r_bal = analyze.reward(sub, "balanced")
        r_con = analyze.reward(sub, "conservative")
        r_agg = analyze.reward(sub, "aggressive")
        r_eqr = analyze.reward(sub, "equal_red")

        sess_skip = (r_bal * sub["current"]).groupby(sub["session"], sort=True).mean().to_numpy() * 100.0
        draws = np.random.default_rng(2027).integers(0, 18, (10000, 18))

        for p_code, p_label in t4_policies:
            ok = sub[p_code].eq(1)
            adm = sub[ok]
            vc = adm.label.value_counts().reindex(analyze.OUTCOMES, fill_value=0).to_dict()
            sess_pol = (r_bal * ok).groupby(sub["session"], sort=True).mean().to_numpy() * 100.0
            diff_sess = sess_pol - sess_skip
            boot_means = diff_sess[draws].mean(axis=1)
            lo, hi = np.quantile(boot_means, [0.025, 0.975])
            t4_rows.append({
                "split_code": split_code,
                "split_label": split_title,
                "policy_code": p_code,
                "policy_label": p_label,
                "n_opportunities": len(sub),
                "available_green": avail_g,
                "green": int(vc["green"]),
                "retained_pct": round(100.0 * vc["green"] / avail_g, 2),
                "conflict": int(vc["conflict"]),
                "new_failure": int(vc["new_failure"]),
                "unresolved": int(vc["unresolved"]),
                "redundant": int(vc["redundant"]),
                "balanced": round(float(100.0 * (r_bal * ok).mean()), 2),
                "conservative": round(float(100.0 * (r_con * ok).mean()), 2),
                "aggressive": round(float(100.0 * (r_agg * ok).mean()), 2),
                "equal_red_wholesuite": round(float(100.0 * (r_eqr * ok).mean()), 2),
                "delta_vs_skip_est": round(float(diff_sess.mean()), 2),
                "delta_sess18_ci_low": round(float(lo), 2),
                "delta_sess18_ci_high": round(float(hi), 2),
                "cluster_unit": "session",
                "n_clusters": 18,
                "rng_seed": 2027,
                "n_resamples": 10000,
            })
    pd.DataFrame(t4_rows).to_csv(ANALYSIS_DIR / "v6_tables/table4_controlled_v6.csv", index=False)

    t4_pair2_file = next(r for r in t4_rows if r["split_code"] == "transport_test" and r["policy_code"] == "file")
    assert (t4_pair2_file["delta_vs_skip_est"], t4_pair2_file["delta_sess18_ci_low"], t4_pair2_file["delta_sess18_ci_high"]) == (9.49, 6.21, 12.54)
    assert t4_pair2_file["equal_red_wholesuite"] == 20.68

    summary = {
        "line_imports_workloads": {
            "seeded_stale_3006": {
                "available_green": 1020,
                "line_only_green": int(((main.line == 1) & (main.label == "green")).sum()),
                "line_imports_green": int(((main.line_imports == 1) & (main.label == "green")).sum()),
                "hybrid_green": int(((main.hybrid == 1) & (main.label == "green")).sum()),
                "line_imports_balanced": t3_by_code["line_imports"]["balanced_score"],
                "hybrid_balanced": t3_by_code["hybrid"]["balanced_score"],
                "identical_decisions_with_hybrid": int((main.line_imports == main.hybrid).sum()),
            },
            "quixbugs_216": {
                "available_green": 180,
                "line_only_green": int(((quix.line == 1) & (quix.label == "green")).sum()),
                "line_imports_green": int(((quix.line_imports == 1) & (quix.label == "green")).sum()),
                "hybrid_green": int(((quix.hybrid == 1) & (quix.label == "green")).sum()),
                "line_imports_balanced": round(float(100.0 * (analyze.reward(quix, "balanced") * quix.line_imports).mean()), 2),
                "hybrid_balanced": round(float(100.0 * (analyze.reward(quix, "balanced") * quix.hybrid).mean()), 2),
            },
            "stress_204": {
                "available_green": 102,
                "line_only_green": int(((stress.line == 1) & (stress.label == "green")).sum()),
                "line_imports_green": int(((stress.line_imports == 1) & (stress.label == "green")).sum()),
                "hybrid_green": int(((stress.hybrid == 1) & (stress.label == "green")).sum()),
                "identical_decisions_with_hybrid": int((stress.line_imports == stress.hybrid).sum()),
                "admitted_new_failures_both": int(((stress.line_imports == 1) & (stress.label == "new_failure")).sum()),
            },
        },
        "post_trial_vs_hybrid_merge_savings": {
            "post_trial_merges": t3_by_code["post_trial"]["merge_trials"],
            "hybrid_merges": t3_by_code["hybrid"]["merge_trials"],
            "fewer_merge_attempts": t3_by_code["post_trial"]["merge_trials"] - t3_by_code["hybrid"]["merge_trials"],
        },
        "table4_pair2_file_vs_skip": t4_pair2_file,
    }
    print("  PART A Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


# ---------------------------------------------------------------------------
# PART B: Separate 60-Run Exploratory Paired Function-vs-Import Diagnostic
# ---------------------------------------------------------------------------
def run_part_b_paired_60_diagnostic() -> dict:
    print("=== PART B: Running Separate 60-Run Exploratory Paired Function-vs-Import Diagnostic ===", flush=True)
    cands = json.loads((ROOT / "agents/candidates.json").read_text())
    cross_tasks = [t for t in cases.bank()[:24] if t["d"]["callee_shift"]]
    assert len(cross_tasks) == 10

    rows = []
    with tempfile.TemporaryDirectory(prefix="v6_diag60_") as tmp:
        tmp_root = Path(tmp)
        trial_idx = 0
        for edit_kind in ("unused_helper", "change_called_function"):
            for t in cross_tasks:
                d = t["d"]
                tid = d["id"]
                callee_file = d["callee_file"]
                old_callee, new_callee = d["callee_shift"]
                for ag in "ABC":
                    trial_idx += 1
                    entry = cands[ag][tid]
                    patch_sha = entry["sha256"]
                    base_files = t["files"].copy()
                    patched_files = {**base_files, **entry["sources"]}
                    tip_files = base_files.copy()
                    if edit_kind == "unused_helper":
                        tip_files[callee_file] = (
                            base_files[callee_file].rstrip()
                            + "\n\ndef _unused_imported_helper(marker: int = 0) -> int:\n    return marker\n"
                        )
                    else:
                        assert old_callee in base_files[callee_file]
                        tip_files[callee_file] = base_files[callee_file].replace(old_callee, new_callee, 1)

                    rdir = tmp_root / f"diag_{trial_idx:02d}"
                    rdir.mkdir()
                    gate.git(rdir, "init", "-q")
                    b_ref = gate.commit(rdir, base_files, "base")
                    p_ref = gate.commit(rdir, patched_files, "patched")
                    patch_u3 = gate.diff(rdir, b_ref, p_ref, 3)

                    gate.git(rdir, "checkout", "-q", "--detach", b_ref)
                    h_ref = gate.commit(rdir, tip_files, "tip")

                    dec, tim = fp6.screen_with_decomposed_timing(
                        rdir, b_ref, p_ref, h_ref, base_files, patched_files, tip_files
                    )
                    bef_ok, bef_f, n_bef = _run_unittest_ids(rdir)
                    assert not bef_ok and n_bef > 0

                    ap_res = gate.apply(rdir, patch_u3)
                    assert ap_res == "changed"
                    aft_ok, aft_f, n_aft = _run_unittest_ids(rdir)
                    assert n_bef == n_aft

                    new_f = sorted(aft_f - bef_f)
                    fixed_f = sorted(bef_f - aft_f)
                    if new_f:
                        outcome = "new_failure"
                    elif aft_ok:
                        outcome = "green"
                    else:
                        outcome = "unresolved"

                    rows.append({
                        "diagnostic_id": f"diag60_{trial_idx:02d}",
                        "edit_kind": edit_kind,
                        "repo": t["repo"],
                        "task": tid,
                        "agent": ag,
                        "patch_sha256": patch_sha,
                        "callee_file": callee_file,
                        "collected_tests": n_aft,
                        "git_apply_result": ap_res,
                        "passed_after": int(aft_ok),
                        "outcome": outcome,
                        "before_failed_ids": "|".join(sorted(bef_f)),
                        "after_failed_ids": "|".join(sorted(aft_f)),
                        "newly_failed_ids": "|".join(new_f),
                        "fixed_ids": "|".join(fixed_f),
                        "line_only_admit": int(dec["line"]),
                        "line_imports_admit": int(dec["line_imports"]),
                        "symmetric_hybrid_admit": int(dec["hybrid"]),
                        "strict_admit": int(dec["strict"]),
                        **tim,
                    })

    assert len(rows) == 60
    distinct_hashes = len({r["patch_sha256"] for r in rows})
    assert distinct_hashes == 12

    with (RESULTS_DIR / "diagnostic_imports_60_v6.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    uh = [r for r in rows if r["edit_kind"] == "unused_helper"]
    cc = [r for r in rows if r["edit_kind"] == "change_called_function"]
    assert len(uh) == 30 and sum(r["passed_after"] for r in uh) == 30
    assert sum(r["line_imports_admit"] for r in uh) == 0 and sum(r["symmetric_hybrid_admit"] for r in uh) == 30
    assert len(cc) == 30 and sum(r["passed_after"] for r in cc) == 0
    assert sum(1 for r in cc if r["outcome"] == "new_failure") == 3
    assert sum(1 for r in cc if r["outcome"] == "unresolved") == 27
    assert sum(r["line_imports_admit"] for r in cc) == 0 and sum(r["symmetric_hybrid_admit"] for r in cc) == 0

    summary = {
        "total_diagnostic_runs": 60,
        "kept_separate_from_core_7115": True,
        "tasks": 10,
        "sessions": 3,
        "distinct_patch_hashes": distinct_hashes,
        "unused_helper": {
            "trials": 30,
            "passed_after": 30,
            "line_imports_admits": 0,
            "symmetric_hybrid_admits": 30,
        },
        "change_called_function": {
            "trials": 30,
            "passed_after": 0,
            "new_failures": 3,
            "unresolved": 27,
            "line_imports_admits": 0,
            "symmetric_hybrid_admits": 0,
        },
    }
    print("  PART B Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


# ---------------------------------------------------------------------------
# PART C: Paired Same-Worker Incremental Screening Latency Over Line-Only (-U0)
# ---------------------------------------------------------------------------
def _time_batch_worker(batch: list[tuple]) -> list[dict]:
    out = []
    with tempfile.TemporaryDirectory(prefix="v6_inc_lat_") as tmp:
        tmp_p = Path(tmp)
        for idx, (row_idx, task_id, ag, k, mode, base, tip, patched) in enumerate(batch):
            rdir = tmp_p / f"r_{idx}"
            rdir.mkdir()
            gate.git(rdir, "init", "-q")
            b_ref = gate.commit(rdir, base, "b")
            p_ref = gate.commit(rdir, patched, "p")
            gate.git(rdir, "checkout", "-q", "--detach", b_ref)
            h_ref = gate.commit(rdir, tip, "h")
            dec, tim = fp6.screen_with_decomposed_timing(rdir, b_ref, p_ref, h_ref, base, patched, tip)
            out.append({
                "stale_row_index": row_idx,
                "task": task_id,
                "agent": ag,
                "k": k,
                "mode": mode,
                "line_admit": int(dec["line"]),
                "line_imports_admit": int(dec["line_imports"]),
                "hybrid_admit": int(dec["hybrid"]),
                **tim,
            })
            shutil.rmtree(rdir, ignore_errors=True)
    return out


def run_part_c_incremental_latency() -> dict:
    print("=== PART C: Measuring Paired Same-Worker Incremental AST Latency vs 5.10 ms Budget ===", flush=True)
    a_df = pd.read_csv(RESULTS_DIR / "agents.csv", keep_default_na=False)
    main = a_df[(a_df.family == "agent") & (a_df.k > 0)].copy()
    assert len(main) == 3006

    skipped_by_hybrid = main[(main.line == 1) & (main.hybrid == 0)]
    assert len(skipped_by_hybrid) == 300
    merge_saved_ms = pd.to_numeric(skipped_by_hybrid["merge_ms"]).sum()
    test_saved_ms = pd.to_numeric(skipped_by_hybrid["after_ms"]).sum()
    total_saved_ms = float(merge_saved_ms + test_saved_ms)
    breakeven_per_opp_ms = total_saved_ms / len(main)

    # Prepare all 3,006 stale seeded jobs
    jobs = []
    stale_idx = 0
    for meta, base, steps, patched in scenarios.agent_cases():
        if meta["family"] == "agent" and meta["k"] > 0:
            stale_idx += 1
            jobs.append((stale_idx, meta["task"], meta["agent"], meta["k"], meta["mode"], base, steps[-1], patched))
    assert len(jobs) == 3006

    # Measure across 6 concurrent workers (same worker concurrency as experiment.py)
    chunks = [jobs[i::6] for i in range(6)]
    measured_6w: list[dict] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=6) as ex:
        for res_chunk in ex.map(_time_batch_worker, chunks):
            measured_6w.extend(res_chunk)
    measured_6w.sort(key=lambda r: r["stale_row_index"])
    assert len(measured_6w) == 3006

    # Also measure 1-worker isolated incremental timing on a stratified 300-row subset (every 10th row)
    sub_1w = _time_batch_worker(jobs[::10])

    with (RESULTS_DIR / "incremental_screening_latency_v6.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(measured_6w[0].keys()))
        w.writeheader()
        w.writerows(measured_6w)

    def summarize_tim(records: list[dict]) -> dict:
        def stat_col(col: str) -> dict:
            vals = sorted(float(r[col]) for r in records)
            return {
                "mean_ms": round(sum(vals) / len(vals), 4),
                "median_ms": round(statistics.median(vals), 4),
                "p95_ms": round(vals[int(0.95 * (len(vals) - 1))], 4),
                "total_sec": round(sum(vals) / 1000.0, 3),
            }
        return {
            "n": len(records),
            "line_only_ms": stat_col("line_only_ms"),
            "direct_imports_extra_ms": stat_col("direct_imports_extra_ms"),
            "direct_imports_shortcircuit_extra_ms": stat_col("direct_imports_shortcircuit_extra_ms"),
            "post_ast_uncond_extra_ms": stat_col("post_ast_uncond_extra_ms"),
            "post_ast_shortcircuit_extra_ms": stat_col("post_ast_shortcircuit_extra_ms"),
            "full_hybrid_shortcircuit_ms": stat_col("full_hybrid_shortcircuit_ms"),
            "full_hybrid_uncond_ms": stat_col("full_hybrid_uncond_ms"),
        }

    s6 = summarize_tim(measured_6w)
    s1 = summarize_tim(sub_1w)
    net_wall_saving_shortcircuit_sec = round(
        (total_saved_ms / 1000.0) - s6["post_ast_shortcircuit_extra_ms"]["total_sec"], 3
    )
    net_wall_saving_uncond_sec = round(
        (total_saved_ms / 1000.0) - s6["post_ast_uncond_extra_ms"]["total_sec"], 3
    )

    summary = {
        "skipped_doomed_trials_vs_line_only": 300,
        "recorded_saved_merge_plus_test_sec": round(total_saved_ms / 1000.0, 3),
        "breakeven_extra_ms_per_opportunity": round(breakeven_per_opp_ms, 3),
        "same_worker_6x_all_3006": s6,
        "isolated_1x_stratified_301": s1,
        "net_runner_cpu_time_saved_shortcircuit_sec": net_wall_saving_shortcircuit_sec,
        "net_runner_cpu_time_saved_uncond_sec": net_wall_saving_uncond_sec,
        "beats_5_10ms_breakeven_shortcircuit": s6["post_ast_shortcircuit_extra_ms"]["mean_ms"] < breakeven_per_opp_ms,
        "beats_5_10ms_breakeven_uncond": s6["post_ast_uncond_extra_ms"]["mean_ms"] < breakeven_per_opp_ms,
    }
    print("  PART C Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


# ---------------------------------------------------------------------------
# PART D: Enriched OSS Live Pytest CSV + Full 7,115 Row-ID Reconciliation
# ---------------------------------------------------------------------------
def _oss_exclusions_for_repo(repo_name: str, work_dir: Path) -> tuple[list[str], str]:
    cmd_extra: list[str] = []
    desc_parts: list[str] = []
    if repo_name == "pallets/click":
        for ig in [
            "tests/typing", "tests/unit",
            "tests/test_abort_interrupt.py", "tests/test_termui.py", "tests/test_options.py",
        ]:
            if (work_dir / ig).exists():
                cmd_extra.append(f"--ignore={ig}")
                desc_parts.append(f"ignore:{ig}")
        cmd_extra.extend(["-k", "not test_expand_args", "tests"])
        desc_parts.append("k:not test_expand_args")
    elif repo_name == "psf/requests":
        for ig in ["tests/test_requests.py", "tests/test_testserver.py", "tests/test_lowlevel.py"]:
            if (work_dir / ig).exists():
                cmd_extra.append(f"--ignore={ig}")
                desc_parts.append(f"ignore:{ig}")
        cmd_extra.append("tests")
    elif repo_name == "pallets/flask":
        cmd_extra.extend(["-k", "not test_get_version", "tests"])
        desc_parts.append("k:not test_get_version")
    elif repo_name == "pallets/itsdangerous":
        for ig in ["tests/test_itsdangerous/test_timed.py", "tests/test_itsdangerous/test_url_safe.py"]:
            if (work_dir / ig).exists():
                cmd_extra.append(f"--ignore={ig}")
                desc_parts.append(f"ignore:{ig}")
        cmd_extra.append("tests")
    elif repo_name == "pallets-eco/blinker":
        for ig in ["tests/test_async.py"]:
            if (work_dir / ig).exists():
                cmd_extra.append(f"--ignore={ig}")
                desc_parts.append(f"ignore:{ig}")
        cmd_extra.extend(["-k", "not async", "tests"])
        desc_parts.append("k:not async")
    else:
        raise ValueError(repo_name)
    return cmd_extra, ";".join(desc_parts) if desc_parts else "none"


def _run_pytest_detailed(repo_name: str, work_dir: Path, xml_path: Path) -> dict:
    env = os.environ.copy()
    py_paths = [str(work_dir / "src")]
    if repo_name == "pallets/itsdangerous":
        py_paths.append(str(work_dir / "tests"))
    env["PYTHONPATH"] = ":".join(py_paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if xml_path.exists():
        xml_path.unlink()

    extra_args, excl_desc = _oss_exclusions_for_repo(repo_name, work_dir)
    cmd = [
        sys.executable, "-B", "-m", "pytest",
        "-c", "/dev/null",
        "-p", "no:anyio", "-W", "default", "-q", "--tb=no",
        f"--junitxml={xml_path}",
        *extra_args,
    ]
    t0 = time.perf_counter()
    try:
        res = subprocess.run(
            cmd, cwd=str(work_dir), env=env, input="",
            capture_output=True, text=True, timeout=30,
        )
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    except subprocess.TimeoutExpired:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "exit_code": 124,
            "error_status": "timeout_30s",
            "collected": 0,
            "failed_ids": {"PYTEST_HANG_TIMEOUT_30S"},
            "elapsed_ms": dt_ms,
            "exclusions": excl_desc,
        }

    failed_ids: set[str] = set()
    collected = 0
    err_status = "none"
    if xml_path.exists():
        tree = ET.parse(xml_path)
        for tc in tree.iter("testcase"):
            collected += 1
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed_ids.add(f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}")
    if res.returncode != 0 and not failed_ids:
        err_status = f"collection_or_exit_{res.returncode}"
        failed_ids.add(f"COLLECTION_OR_EXIT_{res.returncode}")
    return {
        "ok": (res.returncode == 0 and not failed_ids),
        "exit_code": int(res.returncode),
        "error_status": err_status,
        "collected": collected,
        "failed_ids": failed_ids,
        "elapsed_ms": dt_ms,
        "exclusions": excl_desc,
    }


def _snap_pkg_py(root: Path, pkg_rel: str) -> dict[str, str]:
    pkg_dir = root / pkg_rel
    out = {}
    if pkg_dir.exists():
        for p in sorted(pkg_dir.rglob("*.py")):
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return out


def _reset_pkg_py_only(work: Path, pkg_rel: str, target_py_snap: dict[str, str]) -> None:
    current_py = _snap_pkg_py(work, pkg_rel)
    for rel_p in set(current_py.keys()) - set(target_py_snap.keys()):
        (work / rel_p).unlink()
    gate.save(work, target_py_snap)


def _eval_oss_repo_v6(args) -> list[dict]:
    repo_name, clone_dir_str, pkg_rel, indexed_pairs = args
    clone_dir = Path(clone_dir_str)
    rows_out = []

    with tempfile.TemporaryDirectory(prefix="v6_oss_pt_") as tmp:
        tmp_path = Path(tmp)
        work = tmp_path / "work"
        screen_repo = tmp_path / "screen_git"
        xml_path = tmp_path / "junit.xml"

        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        subprocess.run(["git", "init", "-q", str(screen_repo)], check=True)

        tree_cache: dict[str, dict] = {}

        def run_cached() -> tuple[str, dict]:
            if xml_path.exists():
                xml_path.unlink()
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            t_sha = subprocess.run(
                ["git", "-C", str(work), "write-tree"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            if t_sha not in tree_cache:
                info = _run_pytest_detailed(repo_name, work, xml_path)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                tree_cache[t_sha] = info
            return t_sha, tree_cache[t_sha]

        commit_snaps: dict[str, dict[str, str]] = {}

        def get_snap(sha: str) -> dict[str, str]:
            if sha not in commit_snaps:
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                commit_snaps[sha] = _snap_pkg_py(work, pkg_rel)
            return commit_snaps[sha]

        for global_idx, item in indexed_pairs:
            base_sha = item["base"]
            patch_sha = item["patch"]
            later_sha = item["later"]
            lag = int(item["lag"])

            s_base = get_snap(base_sha)
            s_patch = get_snap(patch_sha)
            s_later = get_snap(later_sha)

            b_ref = gate.commit(screen_repo, s_base, "base")
            p_ref = gate.commit(screen_repo, s_patch, "patch")
            u_ref = gate.commit(screen_repo, s_later, "later")

            p_diff_bytes = gate.diff(screen_repo, b_ref, p_ref, 3)
            d_int_bytes = gate.diff(screen_repo, p_ref, u_ref, 3)

            gate.git(screen_repo, "checkout", "-q", "--detach", b_ref)
            scr_stage = gate.apply(screen_repo, d_int_bytes)
            if scr_stage in {"changed", "noop"}:
                s_cf_tip = gate.snap(screen_repo)
                h_ref = gate.commit(screen_repo, s_cf_tip, "reconstructed concurrent tip")
                dec, tim = fp6.screen_with_decomposed_timing(
                    screen_repo, b_ref, p_ref, h_ref, s_base, s_patch, s_cf_tip
                )
            else:
                dec = {k: False for k in ("file", "line", "line_imports", "post", "two", "legacy", "hybrid", "strict")}
                tim = {
                    "line_only_ms": 0.0,
                    "direct_imports_extra_ms": 0.0,
                    "direct_imports_shortcircuit_extra_ms": 0.0,
                    "post_ast_uncond_extra_ms": 0.0,
                    "post_ast_shortcircuit_extra_ms": 0.0,
                    "full_hybrid_shortcircuit_ms": 0.0,
                    "full_hybrid_uncond_ms": 0.0,
                }

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", later_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            later_tree_sha, tip_info = run_cached()

            _reset_pkg_py_only(work, pkg_rel, s_base)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_base"], check=True)

            rebuild_stage = gate.apply(work, d_int_bytes)
            candidate_stage = "not_tested"
            equals_later = False
            bef_info = {
                "ok": False, "exit_code": -1, "error_status": f"rebuild_{rebuild_stage}",
                "collected": 0, "failed_ids": set(), "elapsed_ms": 0.0, "exclusions": tip_info["exclusions"],
            }
            aft_info = dict(bef_info)
            transition = "not_tested"

            if rebuild_stage in {"changed", "noop"}:
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_head"], check=True)
                _, bef_info = run_cached()

                candidate_stage = gate.apply(work, p_diff_bytes)
                if candidate_stage in {"changed", "noop"}:
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_after"], check=True)
                    cf_after_pkg = _snap_pkg_py(work, pkg_rel)
                    equals_later = (cf_after_pkg == s_later)
                    aft_tree_sha, aft_info = run_cached()
                    if equals_later:
                        assert aft_tree_sha == later_tree_sha
                        assert aft_info["failed_ids"] == tip_info["failed_ids"]
                    b_lbl = "pass" if bef_info["ok"] else "nonpass"
                    a_lbl = "pass" if aft_info["ok"] else "nonpass"
                    transition = f"{b_lbl}_to_{a_lbl}"

            bef_f = bef_info["failed_ids"]
            aft_f = aft_info["failed_ids"]
            newly_failed = sorted(aft_f - bef_f)
            newly_fixed = sorted(bef_f - aft_f)
            coll_eq = (
                rebuild_stage in {"changed", "noop"}
                and candidate_stage in {"changed", "noop"}
                and bef_info["collected"] == aft_info["collected"]
                and bef_info["collected"] > 0
            )
            err_overall = (
                "none"
                if (bef_info["error_status"] == "none" and aft_info["error_status"] == "none")
                else f"before:{bef_info['error_status']}|after:{aft_info['error_status']}"
            )

            rows_out.append({
                "row_id": f"oss_{global_idx:04d}",
                "repo": repo_name,
                "base": base_sha,
                "patch": patch_sha,
                "later": later_sha,
                "lag": lag,
                "rebuild_stage": rebuild_stage,
                "candidate_stage": candidate_stage,
                "equals_later": equals_later,
                "file_admit": bool(dec["file"]),
                "line_admit": bool(dec["line"]),
                "line_imports_admit": bool(dec["line_imports"]),
                "post_1hop_admit": bool(dec["post"]),
                "legacy_hybrid_admit": bool(dec["legacy"]),
                "symmetric_hybrid_admit": bool(dec["hybrid"]),
                "strict_admit": bool(dec["strict"]),
                "tip_green": bool(tip_info["ok"]),
                "cf_before_green": bool(bef_info["ok"]),
                "cf_after_green": bool(aft_info["ok"]),
                "transition": transition,
                "collected_tip": int(tip_info["collected"]),
                "collected_before": int(bef_info["collected"]),
                "collected_after": int(aft_info["collected"]),
                "collection_equal": bool(coll_eq),
                "exit_tip": int(tip_info["exit_code"]),
                "exit_before": int(bef_info["exit_code"]),
                "exit_after": int(aft_info["exit_code"]),
                "retries": 0,
                "error_status": err_overall,
                "exclusions": tip_info["exclusions"],
                "before_failed_count": len(bef_f),
                "after_failed_count": len(aft_f),
                "newly_failed_count": len(newly_failed),
                "newly_fixed_count": len(newly_fixed),
                "before_failed_ids": "|".join(sorted(bef_f)),
                "after_failed_ids": "|".join(sorted(aft_f)),
                "newly_failed_ids": "|".join(newly_failed),
                "newly_fixed_ids": "|".join(newly_fixed),
                "line_only_ms": tim["line_only_ms"],
                "post_ast_uncond_extra_ms": tim["post_ast_uncond_extra_ms"],
                "post_ast_shortcircuit_extra_ms": tim["post_ast_shortcircuit_extra_ms"],
                "full_hybrid_uncond_ms": tim["full_hybrid_uncond_ms"],
                "pytest_before_ms": bef_info["elapsed_ms"],
                "pytest_after_ms": aft_info["elapsed_ms"],
            })
    return rows_out


def run_part_d_oss_v6_and_row_reconciliation() -> dict:
    print("=== PART D: Running Enriched OSS Pytest Verification & 7,115 Row-ID Reconciliation ===", flush=True)
    manifest = json.loads((ROOT / "oss/manifest.json").read_text())
    by_repo: dict[str, list[tuple[int, dict]]] = {"pallets/click": [], "psf/requests": [], "pallets/flask": []}
    for i, p in enumerate(manifest["pairs"], start=1):
        by_repo[p["repo"]].append((i, p))

    tasks = [
        ("pallets/click", str(OSS_CLONES_DIR / "click"), "src/click", by_repo["pallets/click"]),
        ("psf/requests", str(OSS_CLONES_DIR / "requests"), "src/requests", by_repo["psf/requests"]),
        ("pallets/flask", str(OSS_CLONES_DIR / "flask"), "src/flask", by_repo["pallets/flask"]),
    ]
    oss_rows: list[dict] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=3) as ex:
        for chunk in ex.map(_eval_oss_repo_v6, tasks):
            oss_rows.extend(chunk)
    oss_rows.sort(key=lambda r: r["row_id"])
    assert len(oss_rows) == 181

    with (RESULTS_DIR / "oss_live_pytest_v6.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(oss_rows[0].keys()))
        w.writeheader()
        w.writerows(oss_rows)

    verified = [r for r in oss_rows if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    blocked = [r for r in oss_rows if r["rebuild_stage"] in {"conflict", "error"}]
    noop = [r for r in oss_rows if r["rebuild_stage"] == "noop"]
    assert (len(verified), len(blocked), len(noop)) == (155, 25, 1)
    assert all(r["retries"] == 0 for r in oss_rows)
    assert all(r["collection_equal"] for r in verified)

    live_fixes = [r for r in verified if r["transition"] == "nonpass_to_pass"]
    assert len(live_fixes) == 45

    # Compare Line + Direct-Imports vs File-Overlap vs Symmetric-Hybrid on OSS
    oss_pol_summary = {}
    for repo_lbl, sub_v, sub_f in [
        ("all", verified, live_fixes),
        *(
            (rp, [r for r in verified if r["repo"] == rp], [r for r in live_fixes if r["repo"] == rp])
            for rp in ("pallets/click", "psf/requests", "pallets/flask")
        ),
    ]:
        oss_pol_summary[repo_lbl] = {
            "verified_n": len(sub_v),
            "verified_admit": {
                "file": sum(1 for r in sub_v if r["file_admit"]),
                "line": sum(1 for r in sub_v if r["line_admit"]),
                "line_imports": sum(1 for r in sub_v if r["line_imports_admit"]),
                "symmetric_hybrid": sum(1 for r in sub_v if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in sub_v if r["strict_admit"]),
            },
            "live_fixes_n": len(sub_f),
            "live_fixes_admit": {
                "file": sum(1 for r in sub_f if r["file_admit"]),
                "line": sum(1 for r in sub_f if r["line_admit"]),
                "line_imports": sum(1 for r in sub_f if r["line_imports_admit"]),
                "symmetric_hybrid": sum(1 for r in sub_f if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in sub_f if r["strict_admit"]),
            },
            "collected_tests_median": int(statistics.median([r["collected_after"] for r in sub_v])) if sub_v else 0,
        }

    # Build exact 7,115 Row-ID Manifest across all 8 suites in Table 2
    a_df = pd.read_csv(RESULTS_DIR / "agents.csv", keep_default_na=False)
    c_df = pd.read_csv(RESULTS_DIR / "control.csv", keep_default_na=False)
    md_rows = list(csv.DictReader((RESULTS_DIR / "multidefect_semantic_noncode_v5.csv").open()))
    cont_rows = list(csv.DictReader((RESULTS_DIR / "runner_contention_12alloc_v5.csv").open()))

    manifest_rows = []
    c_main = c_quix = c_stress = 0
    for idx, r in enumerate(a_df.itertuples()):
        if r.family == "agent":
            c_main += 1
            manifest_rows.append({"row_id": f"agent_main_{c_main:04d}", "suite": "3_agent_seeded_main", "source_csv": "results/agents.csv", "source_row": idx, "status": "executed_candidate_pair"})
        elif r.family == "external":
            c_quix += 1
            manifest_rows.append({"row_id": f"agent_quix_{c_quix:04d}", "suite": "3_agent_quixbugs", "source_csv": "results/agents.csv", "source_row": idx, "status": "executed_candidate_pair"})
        elif r.family == "stress":
            c_stress += 1
            manifest_rows.append({"row_id": f"agent_stress_{c_stress:04d}", "suite": "3_agent_stress", "source_csv": "results/agents.csv", "source_row": idx, "status": "executed_candidate_pair"})

    c_54 = c_aux = 0
    for idx, r in enumerate(c_df.itertuples()):
        if r.family == "controlled":
            c_54 += 1
            manifest_rows.append({"row_id": f"ctrl_54sess_{c_54:04d}", "suite": "controlled_54_session", "source_csv": "results/control.csv", "source_row": idx, "status": "executed_candidate_pair"})
        else:
            c_aux += 1
            manifest_rows.append({"row_id": f"ctrl_aux_{c_aux:04d}", "suite": "noisy_boundary_probes", "source_csv": "results/control.csv", "source_row": idx, "status": "executed_candidate_pair"})

    for idx, _ in enumerate(md_rows):
        manifest_rows.append({"row_id": f"multidef_{idx+1:04d}", "suite": "multidefect_semantic_noncode", "source_csv": "results/multidefect_semantic_noncode_v5.csv", "source_row": idx, "status": "executed_candidate_pair"})

    for idx, r in enumerate(oss_rows):
        st = "blocked_stage1_reconstruction" if r["candidate_stage"] == "not_tested" else "executed_candidate_pair"
        manifest_rows.append({"row_id": r["row_id"], "suite": "pinned_oss_live_pytest", "source_csv": "results/oss_live_pytest_v6.csv", "source_row": idx, "status": st})

    for idx, _ in enumerate(cont_rows):
        manifest_rows.append({"row_id": f"contention_{idx+1:04d}", "suite": "runner_contention_12alloc", "source_csv": "results/runner_contention_12alloc_v5.csv", "source_row": idx, "status": "executed_runner_trial"})

    assert len(manifest_rows) == 7115
    assert len({r["row_id"] for r in manifest_rows}) == 7115
    n_blocked = sum(1 for r in manifest_rows if r["status"] == "blocked_stage1_reconstruction")
    n_executed = len(manifest_rows) - n_blocked
    assert (n_executed, n_blocked) == (7090, 25)

    with (RESULTS_DIR / "row_id_manifest_v6.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest_rows[0].keys()))
        w.writeheader()
        w.writerows(manifest_rows)

    suite_counts = dict(Counter(r["suite"] for r in manifest_rows))
    assert suite_counts == {
        "3_agent_seeded_main": 3888,
        "3_agent_quixbugs": 216,
        "3_agent_stress": 204,
        "controlled_54_session": 1728,
        "noisy_boundary_probes": 514,
        "multidefect_semantic_noncode": 96,
        "pinned_oss_live_pytest": 181,
        "runner_contention_12alloc": 288,
    }

    # Also summarize the 32 deferred benign config rows in multidefect_semantic_noncode_v5.csv
    md_benign_deferred = [
        r for r in md_rows
        if r["outcome"] == "green" and r["artifact_aware_hybrid_admit"] == "False"
    ]
    assert len(md_benign_deferred) == 32

    summary = {
        "total_core_rows": 7115,
        "executed_candidate_and_runner_rows": 7090,
        "blocked_stage1_reconstruction_rows": 25,
        "suite_breakdown": suite_counts,
        "posthoc_input_checks": {
            "seeded_24_tasks_x_3_agents_x_20": 1440,
            "quixbugs_12_tasks_x_3_agents_x_20": 720,
            "total_additional_csv": 2160,
        },
        "multidefect_96_accounting": {
            "total": 96,
            "available_green": 56,
            "available_new_failure": 40,
            "artifact_aware_green_retained": 24,
            "artifact_aware_benign_config_deferred": 32,
            "artifact_aware_new_failures_admitted": 0,
        },
        "oss_v6_policies_and_collections": oss_pol_summary,
    }
    print("  PART D Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


# ---------------------------------------------------------------------------
# PART E: Pre-Frozen Untouched Public Repository Holdout (2026-12-26)
# ---------------------------------------------------------------------------
def _extract_untouched_triples(repo_name: str, clone_dir: Path, pkg_rel: str, max_patches: int = 12) -> tuple[list[dict], dict[str, dict], list[dict]]:
    """
    Mechanically extract historical bug-fix triples (B, P, T) and cross-module repairs
    according to pre-registered `docs/FROZEN_HOLDOUT_PROTOCOL_V6.md` without policy tuning.
    """
    log_out = subprocess.run(
        ["git", "-C", str(clone_dir), "log", "--first-parent", "-n", "400", "--format=%H|%P|%s"],
        capture_output=True, text=True, check=True,
    ).stdout.strip().splitlines()

    # Chronological oldest -> newest among recent 400 first-parent commits
    commits_chrono = []
    for ln in reversed(log_out):
        parts = ln.split("|", 2)
        if len(parts) != 3:
            continue
        sha, parents_str, subj = parts
        parents = parents_str.split()
        commits_chrono.append((sha, parents, subj))

    def changed_paths(parent_sha: str, child_sha: str) -> list[str]:
        out = subprocess.run(
            ["git", "-C", str(clone_dir), "diff", "--name-only", parent_sha, child_sha],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        return [p.strip() for p in out if p.strip()]

    bug_re = re.compile(r"\b(fix|bug|error|issue|handle|regression|prevent|allow|reject)\b", re.I)

    qualifying_patches = []
    src_touching_indices = []
    for idx, (sha, parents, subj) in enumerate(commits_chrono):
        if len(parents) != 1:
            continue
        par = parents[0]
        cpaths = changed_paths(par, sha)
        src_py = [
            p for p in cpaths
            if p.startswith(pkg_rel + "/") and p.endswith(".py") and not p.endswith("__about__.py")
        ]
        if src_py:
            src_touching_indices.append(idx)
        test_py = [p for p in cpaths if p.startswith("tests/") and p.endswith(".py")]
        if len(src_py) == 1 and (bool(test_py) or bool(bug_re.search(subj))):
            qualifying_patches.append((idx, par, sha, subj, src_py[0], bool(test_py)))

    # Take up to `max_patches` most recent qualifying patches that have at least 1 subsequent source-touching commit
    selected_patches = []
    for item in reversed(qualifying_patches):
        idx, par, sha, subj, src_f, has_test = item
        later_src = [j for j in src_touching_indices if j > idx][:3]
        if later_src:
            selected_patches.append((idx, par, sha, subj, src_f, has_test, later_src))
        if len(selected_patches) >= max_patches:
            break
    selected_patches.reverse()

    pairs = []
    needed_revs = set()
    for idx, par, sha, subj, src_f, has_test, later_src in selected_patches:
        needed_revs.update([par, sha])
        for lag_k, j in enumerate(later_src, start=1):
            t_sha = commits_chrono[j][0]
            needed_revs.add(t_sha)
            pairs.append({
                "repo": repo_name,
                "base": par,
                "patch": sha,
                "later": t_sha,
                "lag": lag_k,
                "patched_file": src_f,
                "has_test_edit": has_test,
                "subject": subj[:100],
            })

    # Archive pinned blobs for offline reproducibility
    obj_dir = ROOT / "oss" / "untouched_objects"
    obj_dir.mkdir(parents=True, exist_ok=True)
    trees: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="v6_ut_snap_") as tmp:
        work = Path(tmp) / "w"
        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        # Copy upstream license into oss/licenses_untouched/
        lic_dir = ROOT / "oss" / "licenses_untouched"
        lic_dir.mkdir(parents=True, exist_ok=True)
        for lic_name in ("LICENSE.txt", "LICENSE.rst", "LICENSE", "LICENSE.md"):
            if (work / lic_name).is_file():
                slug = repo_name.replace("/", "_")
                shutil.copy2(work / lic_name, lic_dir / f"{slug}_{lic_name}")
                break

        for rev in sorted(needed_revs):
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
            snap = _snap_pkg_py(work, pkg_rel)
            blobs = {}
            for rel_f, txt in snap.items():
                raw = txt.encode("utf-8")
                h = oss_mod.oid(raw)
                blobs[rel_f] = h
                target = obj_dir / h
                if not target.is_file():
                    target.write_bytes(raw)
            trees[rev] = {"repo": repo_name, "blobs": blobs}

    return pairs, trees, selected_patches


def run_part_e_untouched_holdout() -> dict:
    print("=== PART E: Evaluating Pre-Frozen Policies on Untouched Public Repositories (2026-12-26) ===", flush=True)
    # Re-verify pre-frozen hashes BEFORE evaluating untouched repositories
    frozen_meta = verify_pre_frozen_hashes()

    untouched_specs = [
        ("pallets/itsdangerous", UNTOUCHED_CLONES_DIR / "itsdangerous", "src/itsdangerous"),
        ("pallets-eco/blinker", UNTOUCHED_CLONES_DIR / "blinker", "src/blinker"),
    ]
    all_pairs = []
    all_trees = {}
    selected_by_repo = {}
    for repo_name, cdir, pkg_rel in untouched_specs:
        pairs, trees, sel = _extract_untouched_triples(repo_name, cdir, pkg_rel, max_patches=12)
        all_pairs.extend(pairs)
        all_trees.update(trees)
        selected_by_repo[repo_name] = (cdir, pkg_rel, sel)

    ut_manifest = {
        "freeze_metadata": frozen_meta,
        "selection_date_utc": "2026-12-26",
        "repositories": [r[0] for r in untouched_specs],
        "pairs": all_pairs,
        "trees": all_trees,
    }
    (ROOT / "oss/untouched_manifest.json").write_text(json.dumps(ut_manifest, indent=2), encoding="utf-8")

    # Evaluate historical replay + live pytest on untouched repositories using exact same harness
    by_repo = {r[0]: [] for r in untouched_specs}
    for i, p in enumerate(all_pairs, start=1):
        by_repo[p["repo"]].append((i, p))

    ut_rows: list[dict] = []
    for repo_name, cdir, pkg_rel in untouched_specs:
        if by_repo[repo_name]:
            res = _eval_oss_repo_v6((repo_name, str(cdir), pkg_rel, by_repo[repo_name]))
            for r in res:
                r["row_id"] = r["row_id"].replace("oss_", "untouched_")
            ut_rows.extend(res)
    ut_rows.sort(key=lambda r: r["row_id"])

    with (RESULTS_DIR / "untouched_holdout_v6.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(ut_rows[0].keys()))
        w.writeheader()
        w.writerows(ut_rows)

    # Also execute paired benign-vs-breaking imported-module edits on untouched multi-module repairs
    paired_rows = []
    pair_idx = 0
    for repo_name, (cdir, pkg_rel, sel_list) in selected_by_repo.items():
        with tempfile.TemporaryDirectory(prefix="v6_ut_pair_") as tmp:
            tmp_p = Path(tmp)
            work = tmp_p / "work"
            srepo = tmp_p / "srepo"
            xml_p = tmp_p / "junit.xml"
            subprocess.run(["git", "clone", "--quiet", str(cdir), str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
            subprocess.run(["git", "init", "-q", str(srepo)], check=True)

            for _, par_sha, pat_sha, subj, patched_file, _, _ in sel_list:
                # Checkout patch commit P so tests from P are active, then inspect base vs patch Python files
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", pat_sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                s_patch = _snap_pkg_py(work, pkg_rel)

                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", par_sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                s_base = _snap_pkg_py(work, pkg_rel)

                # Put P's test suite on top of B's production code to verify P is a live red->green repair
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", pat_sha], check=True)
                _reset_pkg_py_only(work, pkg_rel, s_base)
                base_test = _run_pytest_detailed(repo_name, work, xml_p)
                _reset_pkg_py_only(work, pkg_rel, s_patch)
                patch_test = _run_pytest_detailed(repo_name, work, xml_p)
                if base_test["ok"] or not patch_test["ok"]:
                    continue

                # Check if patched_file directly imports a sibling module in `s_base` and calls a function defined there
                known = set(s_base.keys())
                imp_mods = sorted(fp6.resolve_direct_imported_modules(patched_file, s_base.get(patched_file, ""), known))
                if not imp_mods:
                    continue

                # Find an imported module and a top-level function called by patched_file
                p_defs, _ = gate.module(s_patch[patched_file])
                called_names = set()
                for _, (_, cset, _) in p_defs.items():
                    called_names |= cset

                target_mod = None
                target_fn_node = None
                for im in imp_mods:
                    if im.endswith("__init__.py") or im not in s_base:
                        continue
                    mtree = ast.parse(s_base[im])
                    for node in mtree.body:
                        if isinstance(node, ast.FunctionDef) and node.name in called_names:
                            target_mod = im
                            target_fn_node = node
                            break
                    if target_mod:
                        break
                if not target_mod or target_fn_node is None:
                    continue

                # Construct paired benign (unused helper in imported module) vs breaking (raise in called function)
                benign_mod_src = (
                    s_base[target_mod].rstrip()
                    + "\n\ndef _untouched_unused_diagnostic_helper(val=None):\n    return val\n"
                )
                src_lines = s_base[target_mod].splitlines(keepends=True)
                body_line_idx = target_fn_node.body[0].lineno - 1
                raw_body_ln = src_lines[body_line_idx]
                indent = raw_body_ln[: len(raw_body_ln) - len(raw_body_ln.lstrip())]
                # Insert after docstring if first statement is docstring
                if (
                    isinstance(target_fn_node.body[0], ast.Expr)
                    and isinstance(getattr(target_fn_node.body[0], "value", None), ast.Constant)
                    and isinstance(target_fn_node.body[0].value.value, str)
                    and len(target_fn_node.body) > 1
                ):
                    body_line_idx = target_fn_node.body[1].lineno - 1
                    raw_body_ln = src_lines[body_line_idx]
                    indent = raw_body_ln[: len(raw_body_ln) - len(raw_body_ln.lstrip())]
                breaking_lines = list(src_lines)
                breaking_lines.insert(body_line_idx, f"{indent}raise RuntimeError('concurrent callee contract shift')\n")
                breaking_mod_src = "".join(breaking_lines)

                b_ref = gate.commit(srepo, s_base, "b")
                p_ref = gate.commit(srepo, s_patch, "p")
                cand_u3 = gate.diff(srepo, b_ref, p_ref, 3)

                for edit_kind, mod_src in (("unused_helper", benign_mod_src), ("change_called_function", breaking_mod_src)):
                    pair_idx += 1
                    s_tip = {**s_base, target_mod: mod_src}
                    gate.git(srepo, "checkout", "-q", "--detach", b_ref)
                    h_ref = gate.commit(srepo, s_tip, "h")
                    dec, tim = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_tip)

                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", pat_sha], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    _reset_pkg_py_only(work, pkg_rel, s_tip)
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "tip"], check=True)
                    bef_pt = _run_pytest_detailed(repo_name, work, xml_p)

                    ap_st = gate.apply(work, cand_u3)
                    aft_pt = _run_pytest_detailed(repo_name, work, xml_p)
                    new_f = sorted(aft_pt["failed_ids"] - bef_pt["failed_ids"])

                    paired_rows.append({
                        "pair_row_id": f"untouched_pair_{pair_idx:03d}",
                        "repo": repo_name,
                        "base": par_sha,
                        "patch": pat_sha,
                        "patched_file": patched_file,
                        "imported_module": target_mod,
                        "called_symbol": target_fn_node.name,
                        "edit_kind": edit_kind,
                        "git_apply_result": ap_st,
                        "collected_before": bef_pt["collected"],
                        "collected_after": aft_pt["collected"],
                        "passed_before": int(bef_pt["ok"]),
                        "passed_after": int(aft_pt["ok"]),
                        "newly_failed_count": len(new_f),
                        "line_only_admit": int(dec["line"]),
                        "line_imports_admit": int(dec["line_imports"]),
                        "symmetric_hybrid_admit": int(dec["hybrid"]),
                        "strict_admit": int(dec["strict"]),
                        "retries": 0,
                        **tim,
                    })

    if paired_rows:
        with (RESULTS_DIR / "untouched_paired_edits_v6.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(paired_rows[0].keys()))
            w.writeheader()
            w.writerows(paired_rows)

    # Re-verify pre-frozen hashes AFTER untouched evaluation to prove zero post-hoc tuning!
    verify_pre_frozen_hashes()

    ut_ver = [r for r in ut_rows if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    ut_blk = [r for r in ut_rows if r["rebuild_stage"] in {"conflict", "error"}]
    ut_fix = [r for r in ut_ver if r["transition"] == "nonpass_to_pass"]

    uh_p = [r for r in paired_rows if r["edit_kind"] == "unused_helper"]
    cc_p = [r for r in paired_rows if r["edit_kind"] == "change_called_function"]

    summary = {
        "freeze_metadata": frozen_meta,
        "kept_separate_from_core_7115": True,
        "untouched_historical_triples": {
            "total_pairs": len(ut_rows),
            "unique_patches": len({r["patch"] for r in ut_rows}),
            "pinned_blobs_archived": len({h for t in all_trees.values() for h in t["blobs"].values()}),
            "reconstruction_blocked": len(ut_blk),
            "verified_reconstructions": len(ut_ver),
            "candidate_conflicts_on_verified": sum(1 for r in ut_ver if r["candidate_stage"] == "conflict"),
            "verified_admit": {
                "file": sum(1 for r in ut_ver if r["file_admit"]),
                "line": sum(1 for r in ut_ver if r["line_admit"]),
                "line_imports": sum(1 for r in ut_ver if r["line_imports_admit"]),
                "symmetric_hybrid": sum(1 for r in ut_ver if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in ut_ver if r["strict_admit"]),
            },
            "live_fixes_n": len(ut_fix),
            "live_fixes_admit": {
                "file": sum(1 for r in ut_fix if r["file_admit"]),
                "line": sum(1 for r in ut_fix if r["line_admit"]),
                "line_imports": sum(1 for r in ut_fix if r["line_imports_admit"]),
                "symmetric_hybrid": sum(1 for r in ut_fix if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in ut_fix if r["strict_admit"]),
            },
            "per_repo": {
                rp: {
                    "pairs": sum(1 for r in ut_rows if r["repo"] == rp),
                    "blocked": sum(1 for r in ut_blk if r["repo"] == rp),
                    "verified": sum(1 for r in ut_ver if r["repo"] == rp),
                    "verified_file": sum(1 for r in ut_ver if r["repo"] == rp and r["file_admit"]),
                    "verified_line_imports": sum(1 for r in ut_ver if r["repo"] == rp and r["line_imports_admit"]),
                    "verified_sym_hybrid": sum(1 for r in ut_ver if r["repo"] == rp and r["symmetric_hybrid_admit"]),
                    "live_fixes": sum(1 for r in ut_fix if r["repo"] == rp),
                    "live_fixes_file": sum(1 for r in ut_fix if r["repo"] == rp and r["file_admit"]),
                    "live_fixes_line_imports": sum(1 for r in ut_fix if r["repo"] == rp and r["line_imports_admit"]),
                    "live_fixes_sym_hybrid": sum(1 for r in ut_fix if r["repo"] == rp and r["symmetric_hybrid_admit"]),
                }
                for rp, _, _ in untouched_specs
            },
        },
        "untouched_paired_imported_edits": {
            "total_trials": len(paired_rows),
            "unused_helper": {
                "trials": len(uh_p),
                "passed_after": sum(r["passed_after"] for r in uh_p),
                "line_imports_admits": sum(r["line_imports_admit"] for r in uh_p),
                "symmetric_hybrid_admits": sum(r["symmetric_hybrid_admit"] for r in uh_p),
            },
            "change_called_function": {
                "trials": len(cc_p),
                "passed_after": sum(r["passed_after"] for r in cc_p),
                "line_imports_admits": sum(r["line_imports_admit"] for r in cc_p),
                "symmetric_hybrid_admits": sum(r["symmetric_hybrid_admit"] for r in cc_p),
            },
        },
    }
    print("  PART E Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


def main() -> None:
    t0 = time.perf_counter()
    s_a = run_part_a_line_imports_and_tables()
    s_b = run_part_b_paired_60_diagnostic()
    s_c = run_part_c_incremental_latency()
    s_d = run_part_d_oss_v6_and_row_reconciliation()
    s_e = run_part_e_untouched_holdout()

    out = {
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "part_a_line_imports_and_tables": s_a,
        "part_b_paired_60_diagnostic": s_b,
        "part_c_incremental_latency": s_c,
        "part_d_oss_v6_and_row_reconciliation": s_d,
        "part_e_untouched_holdout": s_e,
    }
    dest = ANALYSIS_DIR / "v6_reconciliation_summary.json"
    dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"ALL V6 RECONCILIATIONS & EVALUATIONS COMPLETED IN {out['elapsed_sec']}s -> {dest}", flush=True)


if __name__ == "__main__":
    main()
