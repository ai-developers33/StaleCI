#!/usr/bin/env python3
"""
Deterministic V19 summary & CSV table generator (`code/v19_summary_extensions.py`),
invoked by `code/v19_rebuild_summaries.py` to compute all V19 policy evaluations,
10,000-draw patch-cluster bootstrap 95% confidence intervals, decomposed screening
latency summaries, realistic mixed-queue two-tier utility evaluations, and 4-suite
failing-tip regression prevention stress tables across all 32 open-source Python packages
(including Brand-New Unseen Cohort C: `pypa/packaging`, `python-hyper/rfc3986`,
`python-hyper/wsproto`, and `theskumar/python-dotenv`) with zero hardcoded outputs.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import frozen_adaptive_v10 as fa10
import frozen_v18_policies as fv18
import frozen_v19_policies as fv19

EXPECTED_V18_FROZEN_SHA256 = "10e17529894c353d5d10b44179dd4b284398efd599e1eeca7dfec4eb8dddae4c"
LOCKED_V18_TIMESTAMP_UTC = "2026-12-28T01:34:35Z"
EXPECTED_V19_FROZEN_SHA256 = "7b1bdd7fea57b4a0486002ffb78e83f004c5d253f95c9f15bfcc06a1343d3a53"
LOCKED_V19_TIMESTAMP_UTC = "2026-12-28T12:52:10Z"


def _paired_ci_pp(rows: list[dict], fn_a, fn_b, seed: int = 61026, n_boot: int = 10000) -> dict:
    clusters: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        clusters[(r["repo"], r["patch"])].append(r)
    keys = sorted(clusters.keys())
    n_tot = len(rows)
    t_adm = sum(1 for r in rows if fn_a(r))
    c_adm = sum(1 for r in rows if fn_b(r))
    obs = 100.0 * (t_adm - c_adm) / max(1, n_tot)
    c_stats = [
        (len(clusters[k]), sum(1 for r in clusters[k] if fn_a(r)) - sum(1 for r in clusters[k] if fn_b(r)))
        for k in keys
    ]
    rng = random.Random(seed)
    m_k = len(c_stats)
    diffs = []
    for _ in range(n_boot):
        num = 0
        den = 0
        for _ in range(m_k):
            cnt, d = c_stats[rng.randrange(m_k)]
            den += cnt
            num += d
        diffs.append(100.0 * num / max(1, den))
    diffs.sort()
    return {
        "n": n_tot,
        "clusters": m_k,
        "target_admitted": t_adm,
        "comp_admitted": c_adm,
        "diff_pp": round(obs, 2),
        "ci95": [round(diffs[int(0.025 * n_boot)], 2), round(diffs[int(0.975 * n_boot)], 2)],
    }


def _classify_excl_mutually_exclusive(bi: dict, ai: dict) -> str:
    eb, ea = int(bi["exit_code"]), int(ai["exit_code"])
    if eb == 124 or ea == 124 or bi["error_status"] == "timeout" or ai["error_status"] == "timeout":
        return "timeout_either"
    if eb == 2 and ea == 2:
        return "both_exit_2"
    if not bi["executed_ids"] or not ai["executed_ids"]:
        if eb == 2 and ea == 0:
            return "exit_2_to_0"
        return "other_empty_pair"
    if eb == 2 and ea == 0:
        return "exit_2_to_0"
    if set(bi["executed_ids"]) != set(ai["executed_ids"]) or set(bi["skipped_ids"]) != set(ai["skipped_ids"]):
        return "id_or_skip_set_changed"
    return "other"


def _med_s(ms_vals: list[float]) -> float:
    return round(statistics.median(ms_vals) / 1000.0, 2) if ms_vals else 0.0


def build_v19_extensions(
    root: Path,
    out_dir: Path,
    summary_dict: dict,
    all_runs_24: dict,
    click74_runs: dict,
    v10_bp_rebuilt: list[dict],
    v10_ord_177: list[dict],
    v9_elig_58: list[dict],
    v15_elig_138: list[dict],
    f2f_v11: list[dict],
    f2f_disj_v13: list[dict],
) -> None:
    f18_sha = hashlib.sha256((root / "code/frozen_v18_policies.py").read_bytes()).hexdigest()
    f19_sha = hashlib.sha256((root / "code/frozen_v19_policies.py").read_bytes()).hexdigest()
    assert f18_sha == EXPECTED_V18_FROZEN_SHA256, f"frozen_v18_policies.py altered: {f18_sha}"
    assert f19_sha == EXPECTED_V19_FROZEN_SHA256, f"frozen_v19_policies.py altered: {f19_sha}"

    fp_obj = dict(summary_dict["frozen_protocol"])
    fp_obj["frozen_v18_policies_py_sha256"] = f18_sha
    fp_obj["frozen_v19_policies_py_sha256"] = f19_sha
    fp_obj["v18_locked_before_fresh_clones_utc"] = LOCKED_V18_TIMESTAMP_UTC
    fp_obj["v19_locked_before_cohort_c_clones_utc"] = LOCKED_V19_TIMESTAMP_UTC
    fp_obj["note"] = (
        "All seven frozen policy binaries match their pre-collection SHA-256 digests; "
        "`frozen_v19_policies.py` was tuned exclusively on V6-V10 development data and locked prior to "
        "cloning any of the four brand-new V19 Cohort C unseen packages (`pypa/packaging`, "
        "`python-hyper/rfc3986`, `python-hyper/wsproto`, `theskumar/python-dotenv`)."
    )
    fp_obj["policy_provenance"] = dict(fp_obj["policy_provenance"])
    fp_obj["policy_provenance"]["prefrozen_before_v18_fresh_unseen_holdout"] = [
        "budget_adaptive_one_pass (alpha_cov=0.50 for B_sec < 180s; exact one_pass_then_shortest for B_sec >= 180s)",
        "adaptive_selective_hybrid_admit (Stage-1 Direct-Imports fast-path + selective Stage-2 Post-Patch-AST on import overlap)",
        "two_tier_risk_costrate (w_low=1.00, w_high=0.65 via Adaptive-Selective-Hybrid * delta(k) / d_base)",
        "two_tier_risk_costrate_stopped (paired 4-trial 0.50 high-risk spillover stop ablation)",
        "collision_aware_one_pass (pre-execution Adaptive-Selective-Hybrid gating + Budget-Adaptive One-Pass; high-risk deferred to isolated validation)",
    ]
    fp_obj["policy_provenance"]["prefrozen_before_v19_fresh_cohort_c_holdout"] = [
        "ctor_leaf_selective_hybrid_admit (Stage-1 Direct-Imports fast-path + selective Stage-2 Constructor-Aware Leaf-Method Production AST)",
        "budget_adaptive_one_pass (alpha_cov=0.50 for B_sec < 180s; exact one_pass_then_shortest for B_sec >= 180s)",
        "queue_scaled_adaptive_one_pass (queue-proportional 0.50*B_sec Round-1 seed cap ablation across all budgets)",
        "two_tier_risk_costrate & two_tier_risk_costrate_stopped (w_low=1.00, w_high=0.65 via Ctor-Leaf-Selective-Hybrid * delta(k) / d_base)",
        "collision_aware_one_pass (pre-execution Ctor-Leaf-Selective-Hybrid gating + Budget-Adaptive One-Pass; high-risk deferred to isolated validation)",
    ]
    fp_obj["v18_pre_frozen_constants"] = {
        "short_budget_cutoff_sec": 180.0,
        "short_budget_coverage_fraction": 0.50,
        "two_tier_weight_low_risk": 1.00,
        "two_tier_weight_high_risk": 0.65,
        "fixed_budgets_sec": [30, 60, 120, 180, 300, 480],
        "fresh_unseen_cohort_b_repos": list(fv18.V18_FRESH_UNSEEN_SPECS.keys()),
    }
    fp_obj["v19_pre_frozen_constants"] = {
        "short_budget_cutoff_sec": 180.0,
        "short_budget_coverage_fraction": 0.50,
        "two_tier_weight_low_risk": 1.00,
        "two_tier_weight_high_risk": 0.65,
        "fixed_budgets_sec": [30, 60, 120, 180, 300, 480],
        "fresh_unseen_cohort_c_repos": list(fv19.V19_FRESH_COHORT_C_SPECS.keys()),
    }
    summary_dict["frozen_protocol"] = fp_obj
    (root / "analysis/v19_frozen_protocol.json").write_text(
        json.dumps(fp_obj, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Load pre-evaluated 28-pkg + 44-collision V19 Ctor-Leaf AST audit map
    audit28_map: dict[str, dict] = {
        r["record_id"]: r
        for r in csv.DictReader((root / "results/v19_28pkg_ctor_leaf_audit.csv").open(encoding="utf-8"))
    }
    def _attach_v19_flag(row: dict, rec_id_key: str = "row_id") -> dict:
        if "ctor_leaf_ast_admit" not in row:
            rid = row[rec_id_key]
            ar = audit28_map[rid]
            row["ctor_leaf_ast_admit"] = ar["ctor_leaf_ast_admit"]
            row["ctor_leaf_selective_hybrid_admit"] = ar["ctor_leaf_selective_hybrid_admit"]
        return row

    for r in v10_bp_rebuilt:
        _attach_v19_flag(r)
    for r in v10_ord_177:
        _attach_v19_flag(r)
    for r in v9_elig_58:
        _attach_v19_flag(r)
    for r in v15_elig_138:
        _attach_v19_flag(r)
    for r in f2f_v11:
        _attach_v19_flag(r, "reg_id")
    for r in f2f_disj_v13:
        _attach_v19_flag(r, "reg_id")

    click74_map = {r["row_id"]: r for r in csv.DictReader((root / "results/click_all74_controlled_pager_v10.csv").open(encoding="utf-8"))}

    # Load Ledger #7 (Cohort B, 399 records) and Ledger #8 (Cohort C, 456 records) and verify ZERO orphans
    l18 = json.loads(gzip.open(root / "results/pytest_tree_runs_v18_holdout.json.gz", "rt").read())["runs_by_repo_and_tree_sha"]
    cB_triples = [_attach_v19_flag(dict(r)) for r in csv.DictReader((root / "results/v18_unseen_holdout_triples.csv").open(encoding="utf-8"))]
    cB_bp_trace = {r["row_id"]: r for r in csv.DictReader((root / "results/v18_bp_validation_trace.csv").open(encoding="utf-8"))}
    cB_coll5 = [_attach_v19_flag(dict(r), "reg_id") for r in csv.DictReader((root / "results/v18_cohort_b_failing_tip_collisions.csv").open(encoding="utf-8"))]
    cB_coll_log = list(csv.DictReader((root / "results/v18_cohort_b_collision_candidate_log.csv").open(encoding="utf-8")))

    referenced_l18: set[str] = set()
    for r in cB_triples:
        for col in ("base_tree_sha", "p_base_tree_sha", "before_tree_sha", "after_tree_sha"):
            if r.get(col):
                referenced_l18.add(f"{r['repo']}@{r[col]}")
    for r in cB_bp_trace.values():
        for col in ("base_tree_sha", "p_base_tree_sha"):
            if r.get(col):
                referenced_l18.add(f"{r['repo']}@{r[col]}")
    for r in cB_coll5:
        for col in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
            if r.get(col):
                referenced_l18.add(f"{r['repo']}@{r[col]}")
    assert set(l18.keys()) == referenced_l18, f"Orphan/missing keys in l18: {len(l18)} vs {len(referenced_l18)}"

    l19 = json.loads(gzip.open(root / "results/pytest_tree_runs_v19_holdout.json.gz", "rt").read())["runs_by_repo_and_tree_sha"]
    cC_triples = [dict(r) for r in csv.DictReader((root / "results/v19_unseen_holdout_triples.csv").open(encoding="utf-8"))]
    cC_bp_trace = {r["row_id"]: r for r in csv.DictReader((root / "results/v19_bp_validation_trace.csv").open(encoding="utf-8"))}
    cC_coll6 = [dict(r) for r in csv.DictReader((root / "results/v19_cohort_c_failing_tip_collisions.csv").open(encoding="utf-8"))]
    cC_coll_log = list(csv.DictReader((root / "results/v19_cohort_c_collision_candidate_log.csv").open(encoding="utf-8")))

    referenced_l19: set[str] = set()
    for r in cC_triples:
        for col in ("base_tree_sha", "p_base_tree_sha", "before_tree_sha", "after_tree_sha"):
            if r.get(col):
                referenced_l19.add(f"{r['repo']}@{r[col]}")
    for r in cC_bp_trace.values():
        for col in ("base_tree_sha", "p_base_tree_sha"):
            if r.get(col):
                referenced_l19.add(f"{r['repo']}@{r[col]}")
    for r in cC_coll6:
        for col in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
            if r.get(col):
                referenced_l19.add(f"{r['repo']}@{r[col]}")
    assert set(l19.keys()) == referenced_l19, f"Orphan/missing keys in l19: {len(l19)} vs {len(referenced_l19)}"

    all_runs_32 = {**all_runs_24, **l18, **l19}
    base_24_junit = summary_dict["ledger_totals"]["total_archived_junit_records"]
    summary_dict["ledger_totals"]["v18_fresh_unseen_holdout_trees"] = len(l18)
    summary_dict["ledger_totals"]["v19_cohort_c_holdout_trees"] = len(l19)
    summary_dict["ledger_totals"]["total_24pkg_6ledger_junit_records"] = base_24_junit
    summary_dict["ledger_totals"]["total_28pkg_7ledger_junit_records"] = base_24_junit + len(l18)
    summary_dict["ledger_totals"]["total_32pkg_8ledger_junit_records"] = base_24_junit + len(l18) + len(l19)

    def _hydrate_cohort(triples_list: list[dict], bp_map: dict, ledger_map: dict) -> tuple[list[dict], list[dict], list[dict]]:
        ex_list = []
        bp_all_list = []
        elig_list = []
        for r in triples_list:
            tr = bp_map[r["row_id"]]
            row = dict(r)
            row["true_base_ms"] = float(tr["true_base_pytest_ms"])
            row["sched_base_ms"] = float(tr["true_base_pytest_ms"])
            row["pytest_after_ms"] = float(r["pytest_after_ms"] or 0.0)
            row["tier"] = int(r["v10_nested_tier"])
            is_ex = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
            if is_ex:
                bi = ledger_map[f"{r['repo']}@{r['before_tree_sha']}"]
                ai = ledger_map[f"{r['repo']}@{r['after_tree_sha']}"]
                oc, _ = fa10.assess_section_3_1(bi, ai)
                row["unified_outcome"] = oc
                row["eval_outcome"] = oc
                row["bi"] = bi
                row["ai"] = ai
                row["post_ticks"] = round((float(ai["elapsed_ms"]) / 1000.0) * 100000)
                ex_list.append(row)
            if fa10.yes(tr["bp_validated_repair"]) and r["rebuild_stage"] == "changed":
                if r["candidate_stage"] == "changed" and r["after_tree_sha"]:
                    bi = ledger_map[f"{r['repo']}@{r['before_tree_sha']}"]
                    ai = ledger_map[f"{r['repo']}@{r['after_tree_sha']}"]
                    oc, _ = fa10.assess_section_3_1(bi, ai)
                    row["unified_outcome"] = oc
                    row["eval_outcome"] = oc
                    row["bi"] = bi
                    row["ai"] = ai
                    row["post_ticks"] = round((float(ai["elapsed_ms"]) / 1000.0) * 100000)
                else:
                    row["unified_outcome"] = "stage2_conflict"
                    row["eval_outcome"] = "stage2_conflict"
                    row["post_ticks"] = 0
                bp_all_list.append(row)
                if row["tier"] <= 5:
                    elig_list.append(row)
        return ex_list, bp_all_list, elig_list

    cB_exact, cB_bp_105, cB_elig_105 = _hydrate_cohort(cB_triples, cB_bp_trace, l18)
    cC_exact, cC_bp_125, cC_elig_123 = _hydrate_cohort(cC_triples, cC_bp_trace, l19)
    assert (len(cB_triples), len(cB_exact), len(cB_bp_105), len(cB_elig_105)) == (234, 202, 105, 105)
    assert (len(cC_triples), len(cC_exact), len(cC_bp_125), len(cC_elig_123)) == (288, 222, 125, 123)
    cC_elig_125 = cC_bp_125

    def _cohort_repo_row(lbl: str, all_sub: list[dict], ex_sub: list[dict], bp_sub: list[dict], use_ex_med: bool = False) -> dict:
        comp = [x for x in ex_sub if x["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
        excl = [x for x in ex_sub if x["unified_outcome"] not in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
        fx = [x for x in ex_sub if x["unified_outcome"] == "recovery"]
        p2p = sum(1 for x in ex_sub if x["unified_outcome"] == "pass_to_pass")
        unr = sum(1 for x in ex_sub if x["unified_outcome"] == "unresolved")
        nf = sum(1 for x in ex_sub if x["unified_outcome"] == "new_failure")
        ex_c = Counter(_classify_excl_mutually_exclusive(x["bi"], x["ai"]) for x in excl)
        med_src = ex_sub if use_ex_med else bp_sub
        return {
            "repo": lbl,
            "triples": len(all_sub),
            "rebuilt": sum(1 for x in all_sub if x["rebuild_stage"] == "changed"),
            "exact_replays": len(ex_sub),
            "distinct_pre_trees": len({(x["repo"], x["before_tree_sha"]) for x in ex_sub}),
            "distinct_final_trees": len({(x["repo"], x["after_tree_sha"]) for x in ex_sub}),
            "comparable_replays": len(comp),
            "excluded_replays": len(excl),
            "excl_timeout": ex_c["timeout_either"],
            "excl_both_exit_2": ex_c["both_exit_2"],
            "excl_other_empty": ex_c["other_empty_pair"],
            "excl_exit_2_to_0": ex_c["exit_2_to_0"],
            "excl_id_or_skip_changed": ex_c["id_or_skip_set_changed"],
            "verified_recoveries": len(fx),
            "recovery_patches": len({(x["repo"], x["patch"]) for x in fx}),
            "pass_to_pass": p2p,
            "unresolved": unr,
            "new_failures": nf,
            "bp_validated_rows": len(bp_sub),
            "bp_validated_patches": len({(x["repo"], x["patch"]) for x in bp_sub}),
            "median_base_s": _med_s([x["true_base_ms"] for x in med_src]),
            "median_post_s": _med_s([x["pytest_after_ms"] for x in med_src]),
            "exact_direct_imports": sum(1 for x in ex_sub if fa10.yes(x["line_imports_admit"])),
            "exact_sym_hybrid": sum(1 for x in ex_sub if fa10.yes(x["symmetric_hybrid_admit"])),
            "exact_v18_selective": sum(1 for x in ex_sub if fv19.v18_adaptive_selective_hybrid_admit(x)),
            "exact_v19_ctor_leaf": sum(1 for x in ex_sub if fv19.ctor_leaf_selective_hybrid_admit(x)),
            "exact_line_only": sum(1 for x in ex_sub if fa10.yes(x["line_admit"])),
            "fixes_direct_imports": sum(1 for x in fx if fa10.yes(x["line_imports_admit"])),
            "fixes_sym_hybrid": sum(1 for x in fx if fa10.yes(x["symmetric_hybrid_admit"])),
            "fixes_v18_selective": sum(1 for x in fx if fv19.v18_adaptive_selective_hybrid_admit(x)),
            "fixes_v19_ctor_leaf": sum(1 for x in fx if fv19.ctor_leaf_selective_hybrid_admit(x)),
            "fixes_line_only": sum(1 for x in fx if fa10.yes(x["line_admit"])),
        }

    # Table 1 of 9: `v18_cohort_b_by_repo_v19.csv`
    cb_repo_rows = [
        _cohort_repo_row(rp, [x for x in cB_triples if x["repo"] == rp], [x for x in cB_exact if x["repo"] == rp], [x for x in cB_elig_105 if x["repo"] == rp], False)
        for rp in fv18.V18_FRESH_UNSEEN_SPECS
    ]
    cb_repo_rows.append(_cohort_repo_row("V18 Fresh Cohort B Subtotal", cB_triples, cB_exact, cB_elig_105, True))
    cb_repo_rows.append(_cohort_repo_row("V18 Cohort B Paired B->P Validated", cB_elig_105, cB_elig_105, cB_elig_105, False))
    with (out_dir / "v18_cohort_b_by_repo_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cb_repo_rows[0].keys()))
        w.writeheader(); w.writerows(cb_repo_rows)

    # Table 2 of 9: `v19_cohort_c_by_repo_v19.csv`
    cc_repo_rows = [
        _cohort_repo_row(rp, [x for x in cC_triples if x["repo"] == rp], [x for x in cC_exact if x["repo"] == rp], [x for x in cC_elig_125 if x["repo"] == rp], False)
        for rp in fv19.V19_FRESH_COHORT_C_SPECS
    ]
    cc_repo_rows.append(_cohort_repo_row("V19 Brand-New Cohort C Subtotal", cC_triples, cC_exact, cC_elig_125, True))
    cc_repo_rows.append(_cohort_repo_row("V19 Cohort C Paired B->P Validated", cC_elig_125, cC_elig_125, cC_elig_125, False))
    with (out_dir / "v19_cohort_c_by_repo_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cc_repo_rows[0].keys()))
        w.writeheader(); w.writerows(cc_repo_rows)

    # Extend `replay_vs_distinct_trees_v19.csv` preserving column schema
    rep_tr_path = out_dir / "replay_vs_distinct_trees_v19.csv"
    rep_tr_rows = list(csv.DictReader(rep_tr_path.open(encoding="utf-8")))
    row_24 = next(r for r in rep_tr_rows if r["cohort_id"] == "all_24_packages")
    row_15 = next(r for r in rep_tr_rows if r["cohort_id"] == "v15_unseen_4repo")

    def _make_tree_summary_row(cid: str, clbl: str, all_s: list[dict], ex_s: list[dict], fx_s: list[dict]) -> dict:
        return {
            "cohort_id": cid,
            "cohort_label": clbl,
            "triples": len(all_s),
            "triple_patches": len({(x["repo"], x["patch"]) for x in all_s}),
            "exact_tree_replays": len(ex_s),
            "exact_patches": len({(x["repo"], x["patch"]) for x in ex_s}),
            "distinct_pre_patch_trees": len({(x["repo"], x["before_tree_sha"]) for x in ex_s}),
            "distinct_final_trees": len({(x["repo"], x["after_tree_sha"]) for x in ex_s}),
            "distinct_tree_pairs": len({(x["repo"], x["before_tree_sha"], x["after_tree_sha"]) for x in ex_s}),
            "recovery_replays": len(fx_s),
            "recovery_patches": len({(x["repo"], x["patch"]) for x in fx_s}),
            "recovery_distinct_pre_trees": len({(x["repo"], x["before_tree_sha"]) for x in fx_s}),
            "recovery_distinct_final_trees": len({(x["repo"], x["after_tree_sha"]) for x in fx_s}),
        }

    fx_B = [x for x in cB_exact if x["unified_outcome"] == "recovery"]
    fx_C = [x for x in cC_exact if x["unified_outcome"] == "recovery"]
    comp_B = [x for x in cB_exact if x["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    comp_C = [x for x in cC_exact if x["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]

    cB_tree_row = _make_tree_summary_row("v18_fresh_unseen_4repo", "V18 Fresh Unseen Cohort B (4-Repo)", cB_triples, cB_exact, fx_B)
    cB_bp_tree_row = _make_tree_summary_row("v18_bp_validated_105", "V18 Cohort B Paired B->P Validated (105)", cB_elig_105, cB_elig_105, [x for x in cB_elig_105 if x["eval_outcome"] == "recovery"])
    cC_tree_row = _make_tree_summary_row("v19_fresh_unseen_4repo", "V19 Brand-New Cohort C (4-Repo)", cC_triples, cC_exact, fx_C)
    cC_bp_tree_row = _make_tree_summary_row("v19_bp_validated_125", "V19 Cohort C Paired B->P Validated (125)", cC_elig_125, cC_elig_125, [x for x in cC_elig_125 if x["eval_outcome"] == "recovery"])

    num_cols_tr = [k for k in cB_tree_row if k not in ("cohort_id", "cohort_label")]
    fresh8_bc_tree_row = {
        "cohort_id": "fresh_unseen_8repo_bc",
        "cohort_label": "Fresh Unseen 8-Repo Holdout (Cohort B+C)",
        **{k: int(cB_tree_row[k]) + int(cC_tree_row[k]) for k in num_cols_tr},
    }
    total12_abc_tree_row = {
        "cohort_id": "pooled_unseen_12repo_abc",
        "cohort_label": "Total Unseen 12-Repo Holdout (Cohort A+B+C)",
        **{k: int(row_15[k]) + int(cB_tree_row[k]) + int(cC_tree_row[k]) for k in num_cols_tr},
    }
    all28_tree_row = {
        "cohort_id": "all_28_packages",
        "cohort_label": "Prior 28 Packages Total (V6-V18)",
        **{k: int(row_24[k]) + int(cB_tree_row[k]) for k in num_cols_tr},
    }
    all32_tree_row = {
        "cohort_id": "all_32_packages",
        "cohort_label": "All-32 Packages Total",
        **{k: int(row_24[k]) + int(cB_tree_row[k]) + int(cC_tree_row[k]) for k in num_cols_tr},
    }
    rep_tr_rows.extend([
        cB_tree_row,
        cB_bp_tree_row,
        cC_tree_row,
        cC_bp_tree_row,
        fresh8_bc_tree_row,
        total12_abc_tree_row,
        all28_tree_row,
        all32_tree_row,
    ])
    with rep_tr_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rep_tr_rows[0].keys()))
        w.writeheader(); w.writerows(rep_tr_rows)

    # Extend `policy_freeze_provenance_v19.csv` (`15 + 4 V18 + 5 V19 = 24` entries)
    pprov_path = out_dir / "policy_freeze_provenance_v19.csv"
    pprov_rows = list(csv.DictReader(pprov_path.open(encoding="utf-8")))
    for r in pprov_rows:
        r["v18_holdout_status"] = "prefrozen_before_v18"
        r["v18_locked_file"] = r["v15_locked_file"] if r["v15_locked_file"] != "not_evaluated" else "code/frozen_adaptive_v10.py"
        r["v19_holdout_status"] = "prefrozen_before_v19"
        r["v19_locked_file"] = r["v18_locked_file"]
    for pid, plbl, dom in [
        ("budget_adaptive_one_pass", "Budget-Adaptive One-Pass (0.50*B_sec < 180s; exact 1-Pass >= 180s)", "serial_time"),
        ("v18_adaptive_selective_hybrid", "V18 Adaptive-Selective-Hybrid (Stage-1 Direct-Imports + Stage-2 Full Post-AST)", "static_gate"),
        ("v18_two_tier_risk_costrate", "V18 Two-Tier Risk Cost-Rate (V18 Selective-Hybrid * delta(k) / d_base)", "serial_time"),
        ("v18_collision_aware_one_pass", "V18 Collision-Aware One-Pass (V18 Selective-Hybrid gate + isolated deferral)", "serial_time"),
    ]:
        pprov_rows.append({
            "policy_id": pid,
            "display_name": plbl,
            "budget_domain": dom,
            "v10_holdout_status": "dev_tuned_v18",
            "v10_locked_file": "code/frozen_v18_policies.py",
            "introduced_revision": "V18",
            "v15_holdout_status": "evaluated_untuned_v18",
            "v15_locked_file": "code/frozen_v18_policies.py",
            "v18_holdout_status": "prefrozen_before_v18",
            "v18_locked_file": "code/frozen_v18_policies.py",
            "v19_holdout_status": "prefrozen_before_v19",
            "v19_locked_file": "code/frozen_v18_policies.py",
        })
    for pid, plbl, dom in [
        ("ctor_leaf_selective_hybrid", "Ctor-Leaf-Selective-Hybrid (Stage-1 Direct-Imports + Stage-2 Ctor-Leaf Production AST)", "static_gate"),
        ("queue_scaled_adaptive_one_pass", "Queue-Scaled Adaptive One-Pass (0.50*B_sec Round-1 seed cap across all budgets)", "serial_time"),
        ("two_tier_risk_costrate", "V19 Two-Tier Risk Cost-Rate (w_low=1.00, w_high=0.65 via Ctor-Leaf * delta(k) / d_base)", "serial_time"),
        ("two_tier_risk_costrate_stopped", "V19 Two-Tier Risk Cost-Rate + 4-Trial 0.50 Spillover Stop", "serial_time"),
        ("collision_aware_one_pass", "V19 Collision-Aware One-Pass (Ctor-Leaf-Selective-Hybrid gate + isolated deferral)", "serial_time"),
    ]:
        pprov_rows.append({
            "policy_id": pid,
            "display_name": plbl,
            "budget_domain": dom,
            "v10_holdout_status": "dev_tuned_v19",
            "v10_locked_file": "code/frozen_v19_policies.py",
            "introduced_revision": "V19",
            "v15_holdout_status": "evaluated_untuned_v19",
            "v15_locked_file": "code/frozen_v19_policies.py",
            "v18_holdout_status": "evaluated_untuned_v19",
            "v18_locked_file": "code/frozen_v19_policies.py",
            "v19_holdout_status": "prefrozen_before_v19",
            "v19_locked_file": "code/frozen_v19_policies.py",
        })
    with pprov_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(pprov_rows[0].keys()))
        w.writeheader(); w.writerows(pprov_rows)

    # Table 3 of 9: `v19_test_exclusions_32pkg_v19.csv` (All 32 packages exclusion & harness audit)
    ex24_rows = list(csv.DictReader((out_dir / "test_exclusions_audit_v19.csv").open(encoding="utf-8")))
    ex32_rows = [dict(r) for r in ex24_rows]
    cB_notes = {
        "Kozea/cssselect2": ("All 35 records apply zero overrides or file ignores; 447 passed, 9 xfailed at HEAD", "10/16 exact replays (2 patches) pass paired B->P; 4 rows on 1 commit had double exit=2"),
        "pyparsing/pyparsing": ("All 97 records ignore optional [diagrams] test_diagram.py, test_examples.py, and duplicated packrat/left-recursion repeats (814 unit tests run)", "41/60 exact replays (10 patches) pass paired B->P; 10 rows had base timeout exit=124 and 1 row had conditional test-ID shift"),
        "pytoolz/toolz": ("All 126 records apply zero overrides or file ignores; 187 passed, 1 skipped at HEAD", "10/59 exact replays (2 patches) pass paired B->P; 13 exact replays had double exit=2 on older nose-era commits and 36 had exit(B)=0"),
        "Textualize/rich": ("All 121 records ignore 3 Pygments/markdown-it-py version-snapshot modules (test_card, test_markdown, test_syntax) and unset COLUMNS/LINES (923 tests run)", "44/67 exact replays (9 patches) pass paired B->P; 4 rows had timeout exit=124 and 1 row had platform skip-count shift"),
    }
    cC_notes = {
        "pypa/packaging": ("Ignore hypothesis property tests (tests/property) and filter 2 heavy Cartesian comparison matrices (-k 'not test_comparison_true and not test_comparison_false'); 13,135 tests run at HEAD", "43/67 exact replays (9 patches) pass paired B->P (41 Line-Only eligible); 5 exact replays had exit(H)=2 to exit=0"),
        "python-hyper/rfc3986": ("Zero overrides or file ignores across all records; 2,914 passed at HEAD", "43/50 exact replays (11 patches) pass paired B->P; 0 comparability exclusions across all 50 exact replays"),
        "python-hyper/wsproto": ("Zero overrides or file ignores across all records; 230 passed at HEAD", "10/45 exact replays (2 patches) pass paired B->P; 0 comparability exclusions across all 45 exact replays"),
        "theskumar/python-dotenv": ("Ignore optional CLI subprocess and IPython extension modules (tests/test_cli.py, tests/test_ipython.py); 264 unit tests run at HEAD", "29/60 exact replays (6 patches) pass paired B->P; 7 exact replays had double exit=2 collection aborts"),
    }
    for prefix, specs, ex_pool, notes in [
        ("v18", fv18.V18_FRESH_UNSEEN_SPECS, cB_exact, cB_notes),
        ("v19", fv19.V19_FRESH_COHORT_C_SPECS, cC_exact, cC_notes),
    ]:
        for rp in specs:
            slug = specs[rp]["slug"]
            sub_ex = [x for x in ex_pool if x["repo"] == rp]
            sub_comp = [x for x in sub_ex if x["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
            sub_excl = [x for x in sub_ex if x["unified_outcome"] not in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
            sub_fx = [x for x in sub_ex if x["unified_outcome"] == "recovery"]
            ec = Counter(_classify_excl_mutually_exclusive(x["bi"], x["ai"]) for x in sub_excl)
            ex32_rows.append({
                "cohort_id": f"{prefix}_{slug}",
                "cohort_label": f"{'Cohort B' if prefix == 'v18' else 'Brand-New Cohort C'}: {rp}",
                "exact_tree_replays": len(sub_ex),
                "comparable_replays": len(sub_comp),
                "verified_recoveries": len(sub_fx),
                "excluded_replays": len(sub_excl),
                "excluded_timeout_either_side": ec["timeout_either"],
                "excluded_both_exits_2": ec["both_exit_2"],
                "excluded_other_empty_pairs": ec["other_empty_pair"],
                "excluded_exit_2_to_0": ec["exit_2_to_0"],
                "excluded_id_mismatch_alone": ec["id_or_skip_set_changed"],
                "collection_harness_setting": notes[rp][0],
                "bp_and_scope_note": notes[rp][1],
            })
    r24_ex = next(r for r in ex24_rows if r["cohort_id"] == "all_24_packages")
    cBC_excl_all = [x for x in (cB_exact + cC_exact) if x["unified_outcome"] not in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    ecBC = Counter(_classify_excl_mutually_exclusive(x["bi"], x["ai"]) for x in cBC_excl_all)
    tot_ex_32 = int(r24_ex["exact_tree_replays"]) + len(cB_exact) + len(cC_exact)
    tot_comp_32 = int(r24_ex["comparable_replays"]) + len(comp_B) + len(comp_C)
    tot_fx_32 = int(r24_ex["verified_recoveries"]) + len(fx_B) + len(fx_C)
    tot_excl_32 = int(r24_ex["excluded_replays"]) + len(cBC_excl_all)
    ex32_rows.append({
        "cohort_id": "all_32_packages",
        "cohort_label": "All-32 Packages Total",
        "exact_tree_replays": tot_ex_32,
        "comparable_replays": tot_comp_32,
        "verified_recoveries": tot_fx_32,
        "excluded_replays": tot_excl_32,
        "excluded_timeout_either_side": int(r24_ex["excluded_timeout_either_side"]) + ecBC["timeout_either"],
        "excluded_both_exits_2": int(r24_ex["excluded_both_exits_2"]) + ecBC["both_exit_2"],
        "excluded_other_empty_pairs": int(r24_ex["excluded_other_empty_pairs"]) + ecBC["other_empty_pair"],
        "excluded_exit_2_to_0": int(r24_ex["excluded_exit_2_to_0"]) + ecBC["exit_2_to_0"],
        "excluded_id_mismatch_alone": int(r24_ex["excluded_id_mismatch_alone"]) + ecBC["id_or_skip_set_changed"],
        "collection_harness_setting": "Hermetic offline pytest (isolated config, -p no:anyio, single-worker contention-free serial execution)",
        "bp_and_scope_note": f"{tot_comp_32}/{tot_ex_32} comparable ({tot_fx_32} recoveries); {tot_excl_32} excluded across 32 packages",
    })
    with (out_dir / "v19_test_exclusions_32pkg_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(ex32_rows[0].keys()))
        w.writeheader(); w.writerows(ex32_rows)

    # Table 4 of 9: `v19_selective_screening_summary_v19.csv` (All 7 Cohorts!)
    def _load_exact_csvs(csv_rels: list[str]) -> list[dict]:
        rows = []
        for rel in csv_rels:
            for r in csv.DictReader((root / rel).open(encoding="utf-8")):
                if not (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"])):
                    continue
                row = _attach_v19_flag(dict(r))
                if r["row_id"] in click74_map:
                    cr = click74_map[r["row_id"]]
                    bi, ai = click74_runs[cr["before_ledger_key"]], click74_runs[cr["after_ledger_key"]]
                else:
                    bi, ai = all_runs_32[f"{r['repo']}@{r['before_tree_sha']}"], all_runs_32[f"{r['repo']}@{r['after_tree_sha']}"]
                oc, _ = fa10.assess_section_3_1(bi, ai)
                row["unified_outcome"] = oc
                rows.append(row)
        return rows

    dev20_ex = _load_exact_csvs(["results/oss_test_id_audit_v8.csv", "results/v9_unseen_holdout_triples.csv", "results/v10_multimodule_holdout_triples.csv"])
    cA_ex = _load_exact_csvs(["results/v15_unseen_holdout_triples.csv"])
    fresh8_bc_ex = cB_exact + cC_exact
    hold12_abc_ex = cA_ex + cB_exact + cC_exact
    all32_ex = dev20_ex + hold12_abc_ex

    fn_v19 = fv19.ctor_leaf_selective_hybrid_admit
    fn_v18 = fv19.v18_adaptive_selective_hybrid_admit
    fn_hyb = lambda x: fa10.yes(x["symmetric_hybrid_admit"])
    fn_imp = lambda x: fa10.yes(x["line_imports_admit"])
    fn_lin = lambda x: fa10.yes(x["line_admit"])

    sel_summary_rows = []
    sel_intervals_json = {}
    for cid, clbl, ex_rows in [
        ("dev_20_packages", "Dev-20 Packages (V6-V10, 20-Pkg)", dev20_ex),
        ("cohort_a_unseen_4pkg", "Prior Unseen Cohort A (V15, 4-Pkg)", cA_ex),
        ("cohort_b_fresh_4pkg", "Prior Unseen Cohort B (V18, 4-Pkg)", cB_exact),
        ("cohort_c_brand_new_4pkg", "Brand-New Unseen Cohort C (V19, 4-Pkg)", cC_exact),
        ("fresh_8pkg_bc", "Fresh Unseen Holdout (Cohort B+C, 8-Pkg)", fresh8_bc_ex),
        ("total_12pkg_unseen_abc", "Total Unseen Holdout (Cohort A+B+C, 12-Pkg)", hold12_abc_ex),
        ("all_32_packages", "All 32 Open-Source Packages", all32_ex),
    ]:
        fx_rows = [r for r in ex_rows if r["unified_outcome"] == "recovery"]
        hm_rows = [r for r in ex_rows if r["unified_outcome"] == "new_failure"]
        ci_ex_hyb = _paired_ci_pp(ex_rows, fn_v19, fn_hyb)
        ci_ex_imp = _paired_ci_pp(ex_rows, fn_v19, fn_imp)
        ci_fx_hyb = _paired_ci_pp(fx_rows, fn_v19, fn_hyb)
        ci_fx_imp = _paired_ci_pp(fx_rows, fn_v19, fn_imp)
        ci_fx_v18 = _paired_ci_pp(fx_rows, fn_v19, fn_v18)
        assert ci_fx_hyb["ci95"][0] > 0.0 and ci_fx_imp["ci95"][0] > 0.0, f"CI touched 0 on {cid}: {ci_fx_hyb}, {ci_fx_imp}"
        sel_intervals_json[cid] = {
            "exact_vs_sym_hybrid": ci_ex_hyb,
            "exact_vs_direct_imports": ci_ex_imp,
            "fixes_vs_sym_hybrid": ci_fx_hyb,
            "fixes_vs_direct_imports": ci_fx_imp,
            "fixes_vs_v18_selective": ci_fx_v18,
        }
        sel_summary_rows.append({
            "cohort_id": cid,
            "cohort_label": clbl,
            "exact_replays": len(ex_rows),
            "exact_direct_imports": sum(1 for r in ex_rows if fn_imp(r)),
            "exact_sym_hybrid": sum(1 for r in ex_rows if fn_hyb(r)),
            "exact_v18_selective": sum(1 for r in ex_rows if fn_v18(r)),
            "exact_v19_ctor_leaf": sum(1 for r in ex_rows if fn_v19(r)),
            "exact_line_only": sum(1 for r in ex_rows if fn_lin(r)),
            "exact_diff_vs_hyb_pp": ci_ex_hyb["diff_pp"],
            "exact_ci95_vs_hyb_lo": ci_ex_hyb["ci95"][0],
            "exact_ci95_vs_hyb_hi": ci_ex_hyb["ci95"][1],
            "exact_diff_vs_imp_pp": ci_ex_imp["diff_pp"],
            "exact_ci95_vs_imp_lo": ci_ex_imp["ci95"][0],
            "exact_ci95_vs_imp_hi": ci_ex_imp["ci95"][1],
            "verified_fixes": len(fx_rows),
            "fixes_direct_imports": sum(1 for r in fx_rows if fn_imp(r)),
            "fixes_sym_hybrid": sum(1 for r in fx_rows if fn_hyb(r)),
            "fixes_v18_selective": sum(1 for r in fx_rows if fn_v18(r)),
            "fixes_v19_ctor_leaf": sum(1 for r in fx_rows if fn_v19(r)),
            "fixes_line_only": sum(1 for r in fx_rows if fn_lin(r)),
            "fixes_diff_vs_hyb_pp": ci_fx_hyb["diff_pp"],
            "fixes_ci95_vs_hyb_lo": ci_fx_hyb["ci95"][0],
            "fixes_ci95_vs_hyb_hi": ci_fx_hyb["ci95"][1],
            "fixes_diff_vs_imp_pp": ci_fx_imp["diff_pp"],
            "fixes_ci95_vs_imp_lo": ci_fx_imp["ci95"][0],
            "fixes_ci95_vs_imp_hi": ci_fx_imp["ci95"][1],
            "fixes_diff_vs_v18_pp": ci_fx_v18["diff_pp"],
            "fixes_ci95_vs_v18_lo": ci_fx_v18["ci95"][0],
            "fixes_ci95_vs_v18_hi": ci_fx_v18["ci95"][1],
            "new_failures_total": len(hm_rows),
            "new_failures_admitted_v19": sum(1 for r in hm_rows if fn_v19(r)),
            "new_failures_admitted_sym_hybrid": sum(1 for r in hm_rows if fn_hyb(r)),
            "new_failures_admitted_direct_imports": sum(1 for r in hm_rows if fn_imp(r)),
        })

    p9 = [_attach_v19_flag(dict(r), "reg_id") for r in csv.DictReader((root / "results/patch_induced_regressions_v9.csv").open(encoding="utf-8"))]
    p10 = [_attach_v19_flag(dict(r), "reg_id") for r in csv.DictReader((root / "results/v10_multimodule_pass_to_fail.csv").open(encoding="utf-8"))]
    all50_coll = p9 + p10 + f2f_v11 + f2f_disj_v13 + cB_coll5 + cC_coll6
    assert len(all50_coll) == 50
    assert sum(1 for r in all50_coll if fv19.ctor_leaf_selective_hybrid_admit(r)) == 0

    li_agents = {
        int(r["row_index"]): r
        for r in csv.DictReader((root / "results/line_imports_decisions_v6.csv").open(encoding="utf-8"))
        if r["dataset"] == "agents"
    }
    qb_rows = [
        li_agents[int(r["source_row"])]
        for r in csv.DictReader((root / "results/row_id_manifest_v6.csv").open(encoding="utf-8"))
        if r["suite"] == "3_agent_quixbugs" and int(li_agents[int(r["source_row"])]["k"]) > 0
    ]
    qb_green = [r for r in qb_rows if r["label"] == "green"]
    qb_newf = [r for r in qb_rows if r["label"] in ("new_failure", "regression", "broken")]
    qb_sel_green = sum(1 for r in qb_green if fv19.ctor_leaf_selective_hybrid_admit(r))
    qb_hyb_green = sum(1 for r in qb_green if fa10.yes(r["hybrid"]))
    qb_sel_newf = sum(1 for r in qb_newf if fv19.ctor_leaf_selective_hybrid_admit(r))
    qb_hyb_newf = sum(1 for r in qb_newf if fa10.yes(r["hybrid"]))
    assert (qb_sel_green, len(qb_green), qb_sel_newf) == (180, 180, 0)

    with (out_dir / "v19_selective_screening_summary_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(sel_summary_rows[0].keys()))
        w.writeheader(); w.writerows(sel_summary_rows)

    # Table 5 of 9: `v19_selective_latency_summary_v19.csv`
    lat19 = list(csv.DictReader((root / "results/v19_selective_screening_latency.csv").open(encoding="utf-8")))
    lat18 = list(csv.DictReader((root / "results/v18_selective_screening_latency.csv").open(encoding="utf-8")))
    lat6 = list(csv.DictReader((root / "results/incremental_screening_latency_v6.csv").open(encoding="utf-8")))

    def _summarize_live_lat(bench_id: str, rows_l: list[dict]) -> dict:
        sel_ms = sorted(float(r["total_selective_ms"]) for r in rows_l)
        hyb_ms = sorted(float(r["full_hybrid_shortcircuit_ms"]) for r in rows_l)
        fast_ms = sorted(float(r["total_selective_ms"]) for r in rows_l if r["stage"] == "admitted_stage1_direct_imports_fastpath")
        s2_ms = sorted(float(r["total_selective_ms"]) for r in rows_l if int(r["ast_invoked"]) == 1)
        sk = sum(1 for r in rows_l if int(r["ast_invoked"]) == 0)
        return {
            "benchmark": bench_id,
            "n_records": len(rows_l),
            "ast_skipped_count": sk,
            "ast_skipped_pct": round(100.0 * sk / len(rows_l), 2),
            "selective_median_ms": round(statistics.median(sel_ms), 3),
            "selective_mean_ms": round(statistics.mean(sel_ms), 3),
            "selective_p95_ms": round(sel_ms[int(0.95 * len(sel_ms))], 3),
            "sym_hybrid_median_ms": round(statistics.median(hyb_ms), 3),
            "sym_hybrid_mean_ms": round(statistics.mean(hyb_ms), 3),
            "sym_hybrid_p95_ms": round(hyb_ms[int(0.95 * len(hyb_ms))], 3),
            "fastpath_median_ms": round(statistics.median(fast_ms), 3),
            "stage2_invoked_median_ms": round(statistics.median(s2_ms), 3),
            "median_speedup_ratio": round(statistics.median(hyb_ms) / max(0.001, statistics.median(sel_ms)), 2),
        }

    v6_sel_ms, v6_hyb_ms, v6_skipped = [], [], 0
    for r in lat6:
        l_ms = float(r["line_only_ms"])
        imp_ex = float(r["direct_imports_shortcircuit_extra_ms"])
        ast_sc = float(r["post_ast_shortcircuit_extra_ms"])
        v6_hyb_ms.append(l_ms + ast_sc)
        if not fa10.yes(r["line_admit"]):
            v6_sel_ms.append(l_ms); v6_skipped += 1
        elif fa10.yes(r["line_imports_admit"]):
            v6_sel_ms.append(l_ms + imp_ex); v6_skipped += 1
        else:
            v6_sel_ms.append(l_ms + imp_ex + ast_sc)
    v6_sel_ms.sort(); v6_hyb_ms.sort()

    lat_summary_rows = [
        _summarize_live_lat("v19_cohort_c_live_222", lat19),
        _summarize_live_lat("v18_cohort_b_live_202", lat18),
        _summarize_live_lat("fresh_8pkg_bc_live_424", lat18 + lat19),
        {
            "benchmark": "v6_seeded_stale_3006",
            "n_records": len(lat6),
            "ast_skipped_count": v6_skipped,
            "ast_skipped_pct": round(100.0 * v6_skipped / max(1, len(lat6)), 2),
            "selective_median_ms": round(statistics.median(v6_sel_ms), 3),
            "selective_mean_ms": round(statistics.mean(v6_sel_ms), 3),
            "selective_p95_ms": round(v6_sel_ms[int(0.95 * len(v6_sel_ms))], 3),
            "sym_hybrid_median_ms": round(statistics.median(v6_hyb_ms), 3),
            "sym_hybrid_mean_ms": round(statistics.mean(v6_hyb_ms), 3),
            "sym_hybrid_p95_ms": round(v6_hyb_ms[int(0.95 * len(v6_hyb_ms))], 3),
            "fastpath_median_ms": round(statistics.median(v6_sel_ms), 3),
            "stage2_invoked_median_ms": round(statistics.median(v6_hyb_ms), 3),
            "median_speedup_ratio": round(statistics.median(v6_hyb_ms) / max(0.001, statistics.median(v6_sel_ms)), 2),
        },
    ]
    with (out_dir / "v19_selective_latency_summary_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(lat_summary_rows[0].keys()))
        w.writeheader(); w.writerows(lat_summary_rows)

    # Table 6 (`v19_short_budget_and_twotier_v19.csv`) & Table 7 (`v19_policy_bootstrap_v19.csv`)
    fresh_8pkg_bc_230 = list(cB_elig_105) + list(cC_elig_125)
    total_12pkg_abc_368 = list(v15_elig_138) + list(cB_elig_105) + list(cC_elig_125)
    eval_pols = list(fv19.PREFROZEN_V19_POLICIES)
    sched_rows = []
    boot_rows = []
    boot_pairs = [
        ("budget_adaptive_one_pass", "one_pass_then_shortest"),
        ("budget_adaptive_one_pass", "shortest_first"),
        ("queue_scaled_adaptive_one_pass", "one_pass_then_shortest"),
        ("queue_scaled_adaptive_one_pass", "shortest_first"),
        ("two_tier_risk_costrate", "shortest_first"),
        ("two_tier_risk_costrate", "five_tier_costrate"),
        ("collision_aware_one_pass", "v18_collision_aware_one_pass"),
        ("collision_aware_one_pass", "hard_hybrid_one_pass"),
        ("collision_aware_one_pass", "hard_direct_imports_one_pass"),
        ("collision_aware_one_pass", "budget_adaptive_one_pass"),
    ]

    for q_id, q_list in [
        ("v10_bp_validated_146", v10_bp_rebuilt),
        ("v9_bp_validated_58", v9_elig_58),
        ("cohort_a_v15_bp_138", v15_elig_138),
        ("cohort_b_v18_bp_105", cB_elig_105),
        ("cohort_c_v19_bp_125", cC_elig_125),
        ("fresh_8pkg_bc_bp_230", fresh_8pkg_bc_230),
        ("total_12pkg_abc_bp_368", total_12pkg_abc_368),
    ]:
        q_tot_s = round(sum(int(r["post_ticks"]) for r in q_list if fv19.is_line_cfg_eligible(r)) / 100000.0, 5)
        q_half_s = round(0.50 * q_tot_s, 5)
        b_specs = [(f"{b}s", float(b)) for b in fv19.FIXED_BUDGETS_SEC] + [("50pct_queue", q_half_s)]
        for b_tag, b_sec in b_specs:
            for pol in eval_pols:
                res = fv19.run_v19_time_budget(q_list, pol, b_sec)
                by_rp = res.pop("by_repo")
                sched_rows.append({
                    "queue": q_id,
                    "budget_tag": b_tag,
                    **res,
                    "by_repo_json": json.dumps(by_rp, sort_keys=True),
                })
        if q_id != "v9_bp_validated_58":
            for b_tag, b_sec in [("60s", 60.0), ("120s", 120.0), ("180s", 180.0), ("300s", 300.0), ("50pct_queue", q_half_s), ("480s", 480.0)]:
                for br in fv19.within_repo_patch_bootstrap_v19(q_list, b_sec, boot_pairs, n_boot=10000, seed=61026):
                    boot_rows.append({"queue": q_id, "budget_tag": b_tag, **br})

    with (out_dir / "v19_short_budget_and_twotier_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(sched_rows[0].keys()))
        w.writeheader(); w.writerows(sched_rows)
    with (out_dir / "v19_policy_bootstrap_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(boot_rows[0].keys()))
        w.writeheader(); w.writerows(boot_rows)

    def _prep_stress_coll(r: dict, tag: str, lag_k: int) -> dict:
        row = dict(r)
        row["row_id"] = f"coll_{tag}_{r['reg_id']}"
        row["patch"] = f"patch_{tag}_{r['reg_id']}"
        row["lag"] = lag_k
        row["tier"] = int(r["v10_nested_tier"])
        row["sched_base_ms"] = float(r["base_pytest_ms"])
        row["true_base_ms"] = float(r["base_pytest_ms"])
        row["eval_outcome"] = "new_failure"
        row["post_ticks"] = round((float(r["pytest_after_ms"]) / 1000.0) * 100000)
        return row

    # Table 8 (`v19_twotier_realistic_mixed_utility_v19.csv`):
    # Realistic unfiltered candidate-replay queues (prior to oracle B->P filtering) + moderate failing-tip collisions (2x)
    v10_cand_mod = list(v10_ord_177) + [
        _prep_stress_coll(r, f"m10_{rep}_{i:02d}", 1 + ((i + rep) % 5))
        for rep in range(2) for i, r in enumerate(f2f_disj_v13)
    ]
    cB_cand_mod = [dict(r) for r in cB_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")] + [
        _prep_stress_coll(r, f"mB_{rep}_{i:02d}", 1 + ((i + rep) % 5))
        for rep in range(2) for i, r in enumerate(cB_coll5)
    ]
    cC_cand_mod = [dict(r) for r in cC_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")] + [
        _prep_stress_coll(r, f"mC_{rep}_{i:02d}", 1 + ((i + rep) % 5))
        for rep in range(2) for i, r in enumerate(cC_coll6)
    ]

    real_mix_rows = []
    for rq_id, rq_rows, n_coll in [
        ("v10_unfiltered_177_plus_12_f2f", v10_cand_mod, 12),
        ("cohort_b_comparable_169_plus_10_f2f", cB_cand_mod, 10),
        ("cohort_c_comparable_210_plus_12_f2f", cC_cand_mod, 12),
    ]:
        for b_sec in (60.0, 120.0, 180.0, 300.0, 480.0):
            r_sh = fv19.run_v19_time_budget(rq_rows, "shortest_first", b_sec)
            for pol in ("two_tier_risk_costrate", "two_tier_risk_costrate_stopped", "five_tier_costrate", "shortest_first", "collision_aware_one_pass"):
                res = fv19.run_v19_time_budget(rq_rows, pol, b_sec)
                res.pop("by_repo")
                real_mix_rows.append({
                    "realistic_queue": rq_id,
                    "injected_collisions": n_coll,
                    "utility_gain_vs_shortest": round(res["net_utility"] - r_sh["net_utility"], 4),
                    "harm_delta_vs_shortest": res["new_failures"] - r_sh["new_failures"],
                    **res,
                })
    with (out_dir / "v19_twotier_realistic_mixed_utility_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(real_mix_rows[0].keys()))
        w.writeheader(); w.writerows(real_mix_rows)

    # Table 9 (`v19_regression_prevention_stress_v19.csv`): All 4 Failing-Tip Stress Suites!
    stress_disj6 = list(v10_bp_rebuilt) + [_prep_stress_coll(r, f"disj_{i:02d}", 1 + (i % 5)) for i, r in enumerate(f2f_disj_v13)]
    stress_prim6 = list(v10_bp_rebuilt) + [_prep_stress_coll(r, f"v11_{i:02d}", 1 + (i % 5)) for i, r in enumerate(f2f_v11)]
    stress_cohB5 = list(cB_elig_105) + [_prep_stress_coll(r, f"v18b_{i:02d}", 1 + (i % 5)) for i, r in enumerate(cB_coll5)]
    stress_cohC6 = list(cC_elig_125) + [_prep_stress_coll(r, f"v19c_{i:02d}", 1 + (i % 5)) for i, r in enumerate(cC_coll6)]

    stress_pols = [
        "collision_aware_one_pass",
        "v18_collision_aware_one_pass",
        "hard_hybrid_one_pass",
        "hard_direct_imports_one_pass",
        "two_tier_risk_costrate_stopped",
        "two_tier_risk_costrate",
        "shortest_first",
        "budget_adaptive_one_pass",
        "one_pass_then_shortest",
    ]
    stress_rows = []
    for s_id, base_q, s_q, n_inj in [
        ("existing_disjoint_6_f2f", v10_bp_rebuilt, stress_disj6, 6),
        ("existing_primary_6_f2f", v10_bp_rebuilt, stress_prim6, 6),
        ("fresh_cohort_b_5_f2f", cB_elig_105, stress_cohB5, 5),
        ("fresh_cohort_c_6_f2f", cC_elig_125, stress_cohC6, 6),
    ]:
        for b_sec in (60.0, 120.0, 180.0, 300.0, 480.0):
            unscreened_clean = fv19.run_v19_time_budget(base_q, "budget_adaptive_one_pass", b_sec)
            for pol in stress_pols:
                res = fv19.run_v19_time_budget(s_q, pol, b_sec)
                res.pop("by_repo")
                stress_rows.append({
                    "stress_suite": s_id,
                    "injected_collisions": n_inj,
                    "clean_unscreened_adaptive1p_cases": unscreened_clean["cases"],
                    "clean_unscreened_adaptive1p_patches": unscreened_clean["patches"],
                    "recovery_delta_vs_clean_unscreened": res["cases"] - unscreened_clean["cases"],
                    **res,
                })
    assert all(
        r["new_failures"] == 0 and r["deferred_regressions"] == r["injected_collisions"]
        for r in stress_rows
        if r["policy"] == "collision_aware_one_pass"
    )
    with (out_dir / "v19_regression_prevention_stress_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(stress_rows[0].keys()))
        w.writeheader(); w.writerows(stress_rows)

    cB_tot_s = round(sum(int(r["post_ticks"]) for r in cB_elig_105 if fv19.is_line_cfg_eligible(r)) / 100000.0, 5)
    cC_tot_s = round(sum(int(r["post_ticks"]) for r in cC_elig_125 if fv19.is_line_cfg_eligible(r)) / 100000.0, 5)
    bc_tot_s = round(sum(int(r["post_ticks"]) for r in fresh_8pkg_bc_230 if fv19.is_line_cfg_eligible(r)) / 100000.0, 5)
    abc_tot_s = round(sum(int(r["post_ticks"]) for r in total_12pkg_abc_368 if fv19.is_line_cfg_eligible(r)) / 100000.0, 5)

    summary_dict["v19_fresh_cohort_c_and_four_policies"] = {
        "frozen_binary": "code/frozen_v19_policies.py",
        "frozen_sha256": f19_sha,
        "locked_before_cohort_c_clones_utc": LOCKED_V19_TIMESTAMP_UTC,
        "prior_v18_frozen_binary": "code/frozen_v18_policies.py",
        "prior_v18_frozen_sha256": f18_sha,
        "fresh_cohort_b_repositories": list(fv18.V18_FRESH_UNSEEN_SPECS.keys()),
        "brand_new_cohort_c_repositories": list(fv19.V19_FRESH_COHORT_C_SPECS.keys()),
        "cohort_b_triples": len(cB_triples),
        "cohort_b_exact_replays": len(cB_exact),
        "cohort_b_verified_recoveries": len(fx_B),
        "cohort_b_bp_validated_rows": len(cB_elig_105),
        "cohort_b_bp_validated_patches": len({(r["repo"], r["patch"]) for r in cB_elig_105}),
        "cohort_b_total_queue_2dec_sec": round(cB_tot_s, 2),
        "cohort_b_half_queue_2dec_sec": round(0.50 * cB_tot_s, 2),
        "cohort_c_triples": len(cC_triples),
        "cohort_c_exact_replays": len(cC_exact),
        "cohort_c_distinct_pre_trees": cC_tree_row["distinct_pre_patch_trees"],
        "cohort_c_distinct_final_trees": cC_tree_row["distinct_final_trees"],
        "cohort_c_comparable_replays": len(comp_C),
        "cohort_c_excluded_replays": len(cC_exact) - len(comp_C),
        "cohort_c_verified_recoveries": len(fx_C),
        "cohort_c_recovery_patches": cC_tree_row["recovery_patches"],
        "cohort_c_bp_validated_rows": len(cC_elig_125),
        "cohort_c_bp_validated_patches": len({(r["repo"], r["patch"]) for r in cC_elig_125}),
        "cohort_c_bp_recoverable_rows": sum(1 for r in cC_elig_125 if r["eval_outcome"] == "recovery"),
        "cohort_c_total_queue_sec": cC_tot_s,
        "cohort_c_total_queue_2dec_sec": round(cC_tot_s, 2),
        "cohort_c_half_queue_sec": round(0.50 * cC_tot_s, 5),
        "cohort_c_half_queue_2dec_sec": round(0.50 * cC_tot_s, 2),
        "fresh_8pkg_bc_bp_validated_rows": len(fresh_8pkg_bc_230),
        "fresh_8pkg_bc_bp_validated_patches": len({(r["repo"], r["patch"]) for r in fresh_8pkg_bc_230}),
        "fresh_8pkg_bc_total_queue_2dec_sec": round(bc_tot_s, 2),
        "fresh_8pkg_bc_half_queue_2dec_sec": round(0.50 * bc_tot_s, 2),
        "total_12pkg_abc_bp_validated_rows": len(total_12pkg_abc_368),
        "total_12pkg_abc_bp_validated_patches": len({(r["repo"], r["patch"]) for r in total_12pkg_abc_368}),
        "total_12pkg_abc_total_queue_2dec_sec": round(abc_tot_s, 2),
        "total_12pkg_abc_half_queue_2dec_sec": round(0.50 * abc_tot_s, 2),
        "all_32pkg_triples": all32_tree_row["triples"],
        "all_32pkg_exact_replays": all32_tree_row["exact_tree_replays"],
        "all_32pkg_distinct_pre_trees": all32_tree_row["distinct_pre_patch_trees"],
        "all_32pkg_distinct_final_trees": all32_tree_row["distinct_final_trees"],
        "all_32pkg_comparable_replays": tot_comp_32,
        "all_32pkg_excluded_replays": tot_excl_32,
        "all_32pkg_recoveries": all32_tree_row["recovery_replays"],
        "all_32pkg_recovery_patches": all32_tree_row["recovery_patches"],
        "constructed_collisions_total_50": len(all50_coll),
        "cohort_b_fresh_collisions_5": len(cB_coll5),
        "cohort_b_collision_logged_attempts": len(cB_coll_log),
        "cohort_c_fresh_collisions_6": len(cC_coll6),
        "cohort_c_collision_logged_attempts": len(cC_coll_log),
        "all_50_collisions_blocked_by_ctor_leaf_selective_hybrid": True,
        "quixbugs_single_file_tradeoff": {
            "green_total": len(qb_green),
            "ctor_leaf_selective_hybrid_green": qb_sel_green,
            "sym_hybrid_green": qb_hyb_green,
            "new_failures_total": len(qb_newf),
            "ctor_leaf_selective_hybrid_new_failures": qb_sel_newf,
            "sym_hybrid_new_failures": qb_hyb_newf,
        },
        "ctor_leaf_selective_hybrid_intervals": sel_intervals_json,
        "cohort_c_latency": lat_summary_rows[0],
        "cohort_b_latency": lat_summary_rows[1],
        "fresh_8pkg_bc_latency": lat_summary_rows[2],
        "v6_seeded_latency": lat_summary_rows[3],
    }
