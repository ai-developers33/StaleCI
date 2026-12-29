#!/usr/bin/env python3
"""
Complete, 100% deterministic V9 summary and table rebuild entry point (`code/v9_rebuild_summaries.py`).

Rebuilds EVERY field of `analysis/v9_audit_summary.json`, `results/cascade_episode_decisions_v9.csv`,
and `analysis/v9_tables/*.csv` purely from the archived ledgers and CSVs in `results/` and `oss/`.
Running this command on a clean extraction produces ZERO `diff -u` changes across the archive.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v9 as fa9
import gate
import scenarios

CORE_REPOS = ["pallets/click", "psf/requests", "pallets/flask"]
SEEN9_REPOS = [
    "pallets/jinja",
    "marshmallow-code/marshmallow",
    "pytest-dev/pluggy",
    "jpadilla/pyjwt",
    "kjd/idna",
    "jawah/charset_normalizer",
    "hukkin/tomli",
    "pallets-eco/blinker",
    "pallets/itsdangerous",
]
UNSEEN4_REPOS = [
    "jmespath/jmespath.py",
    "astanin/python-tabulate",
    "keleshev/schema",
    "more-itertools/more-itertools",
]


def paired_bootstrap_ci(rows: list[dict], target_col: str, comp_col: str, cluster_mode: str = "patch", seed: int = 61026, n_boot: int = 10000) -> dict:
    if not rows:
        return {"cluster_mode": cluster_mode, "clusters": 0, "n": 0, "target_admitted": 0, "comp_admitted": 0, "diff_pp": 0.0, "ci95": [0.0, 0.0]}
    by_cl: dict[str, list[int]] = defaultdict(list)
    t_sum = 0
    c_sum = 0
    for r in rows:
        key = f"{r['repo']}:{r['patch']}" if cluster_mode == "patch" else r["repo"]
        tv = int(fa9.yes(r[target_col]))
        cv = int(fa9.yes(r[comp_col]))
        t_sum += tv
        c_sum += cv
        by_cl[key].append(tv - cv)
    keys = sorted(by_cl.keys())
    gains = [sum(by_cl[k]) for k in keys]
    counts = [len(by_cl[k]) for k in keys]
    k_len = len(keys)
    rng = random.Random(seed)
    ks = list(range(k_len))
    dist = []
    for _ in range(n_boot):
        picks = [rng.choice(ks) for _ in ks]
        g_tot = sum(gains[i] for i in picks)
        n_tot = sum(counts[i] for i in picks)
        dist.append(100.0 * g_tot / n_tot)
    dist.sort()
    diff_pp = round(100.0 * (t_sum - c_sum) / len(rows), 2)
    return {
        "cluster_mode": cluster_mode,
        "clusters": k_len,
        "n": len(rows),
        "target_admitted": t_sum,
        "comp_admitted": c_sum,
        "diff_pp": diff_pp,
        "ci95": [round(dist[250], 2), round(dist[9749], 2)],
    }


def rebuild_table9_cascade() -> dict:
    """Deterministically reconstruct per-episode Stage-1/Stage-2 decisions and Table 9 utilities."""
    with (ROOT / "results/traceback_localization_audit_v8.csv").open(encoding="utf-8", newline="") as f:
        tb_rows = list(csv.DictReader(f))
    trace = {r["task_id"]: r for r in tb_rows}
    with (ROOT / "results/presynthesis_cascade_leakfree_v5.csv").open(encoding="utf-8", newline="") as f:
        runs = list(csv.DictReader(f))

    sched = {
        (s, str(i), str(j)): (task, ev, seed)
        for s, i, j, task, style, ch, k, ev, seed in scenarios.schedule()
    }

    def defs(snapshot: dict[str, str]) -> dict:
        return {
            (fn, n): meta
            for fn, src in snapshot.items()
            if fn.endswith(".py")
            for n, meta in gate.cached_module(src)[0].items()
        }

    ledger = []
    for r in runs:
        task, event, seed = sched[(r["split"], r["session"], r["index"])]
        assert r["task"] == task["d"]["id"] and event == r["mode"]
        t = trace[r["task"]]
        sym = (t["oracle_file"], t["oracle_symbol"])
        stack = {sym} if t["raw_stack_resolution"] == "exact" else set()
        calls = {tuple(q.split(":")) for q in t["failing_test_prod_callees"].split(";") if q}
        k1 = int(r["k1"])
        ss = int(r["s_star"])
        B = defs(task["files"])
        change = set()
        if 0 < ss <= k1:
            _, steps, _ = scenarios.shifted(task, event, ss, seed)
            E = defs(steps[-1])
            change = {symb for symb in set(E) | set(B) if E.get(symb) != B.get(symb)}

        def pre(seeds: set[tuple[str, str]]) -> int:
            dep = {name for s in seeds if s in B for name in B[s][1]}
            reach = seeds | {v for v in B if v[1].split(".")[-1] in dep}
            return int(bool(reach & change))

        ep = {
            "split": r["split"],
            "session": r["session"],
            "index": r["index"],
            "task": r["task"],
            "lag": int(r["k"]),
            "k1": k1,
            "s_star": ss,
            "outcome": r["outcome"],
            "stage2_sym_hybrid": int(fa9.yes(r["stage2_sym_hybrid_admit"])),
            "abort_none": 0,
            "abort_skip_stale": int(k1 > 0),
            "abort_raw_stack": pre(stack),
            "abort_test_callees": pre(calls),
            "abort_oracle": pre({sym}),
        }
        assert ep["abort_oracle"] == int(fa9.yes(r["stage1_pre_ast_abort"]))
        ledger.append(ep)

    with (ROOT / "results/cascade_episode_decisions_v9.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(ledger[0].keys()))
        w.writeheader()
        w.writerows(ledger)

    util_w = {"green": 1.0, "conflict": -0.75, "new_failure": -2.0, "unresolved": -0.25, "redundant": -0.25}
    mode_map = [
        ("skip_stale_2stage", "abort_skip_stale", True),
        ("single_stage_sym_hybrid", "abort_none", False),
        ("raw_traceback_prod_frames_to_sym_hybrid", "abort_raw_stack", False),
        ("failing_test_log_ast_callees_to_sym_hybrid", "abort_test_callees", False),
        ("simulated_oracle_symbol_to_sym_hybrid", "abort_oracle", False),
    ]
    n_tot = len(ledger)
    n_stale = sum(1 for x in ledger if x["lag"] > 0)
    avail_g = sum(1 for x in ledger if x["outcome"] == "green")

    cascade_modes = {}
    table9_rows = []
    for name, ab_col, is_skip_mode in mode_map:
        ab = sum(x[ab_col] for x in ledger)
        st_ab = sum(x[ab_col] for x in ledger if x["lag"] > 0)
        kept = [
            x for x in ledger
            if not x[ab_col] and ((x["lag"] == 0) if is_skip_mode else bool(x["stage2_sym_hybrid"]))
        ]
        greens = sum(1 for x in kept if x["outcome"] == "green")
        harms = len(kept) - greens
        u_by_c = {}
        for cost in (0.05, 0.15, 0.30, 0.50):
            u_val = round(100.0 * (sum(util_w[x["outcome"]] for x in kept) - cost * (n_tot - ab)) / n_tot, 2)
            u_by_c[f"{cost:.2f}"] = u_val
        rec = {
            "all_saved_pct": round(100.0 * ab / n_tot, 1),
            "stale_saved_pct": round(100.0 * st_ab / n_stale, 1),
            "aborted_count": ab,
            "stale_aborted_count": st_ab,
            "green_retained": greens,
            "retention_pct": round(100.0 * greens / avail_g, 1),
            "harms": harms,
            "utility_by_csynth": u_by_c,
        }
        cascade_modes[name] = rec
        table9_rows.append({"architecture": name, **rec, **{f"u_{k}": v for k, v in u_by_c.items()}})

    with (ROOT / "analysis/v9_tables/table9_cascade_v9.csv").open("w", encoding="utf-8", newline="") as f:
        cols = ["architecture", "all_saved_pct", "stale_saved_pct", "aborted_count", "green_retained", "retention_pct", "harms", "u_0.05", "u_0.15", "u_0.30", "u_0.50"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(table9_rows)

    return {
        "tasks_total": len(tb_rows),
        "raw_stack_resolution": dict(Counter(r["raw_stack_resolution"] for r in tb_rows)),
        "test_ast_callee_resolution": dict(Counter(r["test_ast_callee_resolution"] for r in tb_rows)),
        "total_episodes": n_tot,
        "stale_episodes_total": n_stale,
        "cascade_modes": cascade_modes,
    }


def main() -> None:
    proto = json.loads((ROOT / "analysis/v9_frozen_protocol.json").read_text(encoding="utf-8"))
    assert hashlib.sha256((ROOT / "code/gate.py").read_bytes()).hexdigest() == proto["gate_py_sha256"]
    assert hashlib.sha256((ROOT / "code/frozen_policies_v6.py").read_bytes()).hexdigest() == proto["frozen_policies_v6_py_sha256"]
    assert hashlib.sha256((ROOT / "code/frozen_adaptive_v9.py").read_bytes()).hexdigest() == proto["sha256"]

    host_prov = json.loads((ROOT / "results/runner_host_provenance.json").read_text(encoding="utf-8"))

    with gzip.open(ROOT / "results/pytest_tree_runs_v8.json.gz", "rt", encoding="utf-8") as gz:
        l8 = json.load(gz)
    with gzip.open(ROOT / "results/pytest_tree_runs_v9_additions.json.gz", "rt", encoding="utf-8") as gz:
        l9 = json.load(gz)
    runs_map = {**l8["runs_by_repo_and_tree_sha"], **l9["runs_by_repo_and_tree_sha"]}

    with (ROOT / "results/oss_test_id_audit_v8.csv").open(encoding="utf-8", newline="") as f:
        triples_12 = list(csv.DictReader(f))
    with (ROOT / "results/v9_unseen_holdout_triples.csv").open(encoding="utf-8", newline="") as f:
        triples_v9 = list(csv.DictReader(f))
    with (ROOT / "results/paired_edits_test_id_audit_v8.csv").open(encoding="utf-8", newline="") as f:
        paired_v8 = list(csv.DictReader(f))
    with (ROOT / "results/paired_concrete_ast_rerun_v9.csv").open(encoding="utf-8", newline="") as f:
        paired_v9 = list(csv.DictReader(f))
    with (ROOT / "results/click_pager_controlled_rerun_v9.csv").open(encoding="utf-8", newline="") as f:
        click_pager = list(csv.DictReader(f))
    with (ROOT / "results/patch_induced_regressions_v9.csv").open(encoding="utf-8", newline="") as f:
        p2f_rows = list(csv.DictReader(f))

    # Apply unified `fa9.assess_section_3_1` identically across ALL 12-repo triples, V9 4-repo triples, and 182 paired rows!
    raw_timing_lookup = {}
    for fn in ("oss_live_pytest_v6.csv", "untouched_9repo_prospective_v7.csv"):
        with (ROOT / "results" / fn).open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                raw_timing_lookup[r["row_id"]] = float(r.get("pytest_after_ms", 0.0) or 0.0)

    unified_12 = []
    for r in triples_12:
        row = dict(r)
        row["pytest_after_ms"] = raw_timing_lookup.get(r["row_id"], 0.0)
        exact = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa9.yes(r["equals_later"]))
        row["exact_tree"] = exact
        if r["before_tree_sha"]:
            bi = runs_map[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = runs_map[f"{r['repo']}@{r['after_tree_sha']}"]
            oc, added = fa9.assess_section_3_1(bi, ai)
            row["unified_outcome"] = oc
            row["unified_new_fail_count"] = len(added)
        else:
            row["unified_outcome"] = f"stage1_{r['rebuild_stage']}"
            row["unified_new_fail_count"] = 0
        unified_12.append(row)

    unified_v9 = []
    for r in triples_v9:
        row = dict(r)
        exact = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa9.yes(r["equals_later"]))
        row["exact_tree"] = exact
        if r["before_tree_sha"]:
            bi = runs_map[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = runs_map[f"{r['repo']}@{r['after_tree_sha']}"]
            oc, added = fa9.assess_section_3_1(bi, ai)
            assert oc == r["section_3_1_outcome"]
            row["unified_outcome"] = oc
            row["unified_new_fail_count"] = len(added)
        else:
            row["unified_outcome"] = r["section_3_1_outcome"]
            row["unified_new_fail_count"] = 0
        unified_v9.append(row)

    # 1) Unified V8 paired-edit Table 4b classification (`59` comparable unresolved, `14` double collection aborts, `17` zero-case, `1` count mismatch; `90` helper recoveries + `1` mismatch)
    v8_paired_summary = []
    for ek in ("unused_helper", "change_called_function"):
        sub = [r for r in paired_v8 if r["edit_kind"] == ek]
        by_cat = defaultdict(list)
        for r in sub:
            bi = runs_map[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = runs_map[f"{r['repo']}@{r['after_tree_sha']}"]
            oc, _ = fa9.assess_section_3_1(bi, ai)
            by_cat[oc].append(r)
        for cat, items in sorted(by_cat.items()):
            v8_paired_summary.append({
                "dataset": "v8_archived_paired",
                "edit_kind": ek,
                "section_3_1_outcome": cat,
                "cases": len(items),
                "line_admits": sum(fa9.yes(x["line_only_admit"]) for x in items),
                "imports_admits": sum(fa9.yes(x["line_imports_admit"]) for x in items),
                "hybrid_admits": sum(fa9.yes(x["symmetric_hybrid_admit"]) for x in items),
                "method_only_admits": sum(fa9.yes(x["method_only_exploratory"]) for x in items),
            })

    v9_concrete_summary = []
    by_cat_v9p = defaultdict(list)
    for r in paired_v9:
        bi = runs_map[f"{r['repo']}@{r['before_tree_sha']}"]
        ai = runs_map[f"{r['repo']}@{r['after_tree_sha']}"]
        oc, _ = fa9.assess_section_3_1(bi, ai)
        assert oc == r["section_3_1_outcome"]
        by_cat_v9p[oc].append(r)
    for cat, items in sorted(by_cat_v9p.items()):
        v9_concrete_summary.append({
            "dataset": "v9_concrete_ast_rerun",
            "edit_kind": "change_called_function_concrete_ast",
            "section_3_1_outcome": cat,
            "cases": len(items),
            "probe_executed_after": sum(fa9.yes(x["probe_executed_after"]) for x in items),
            "line_admits": sum(fa9.yes(x["line_only_admit"]) for x in items),
            "imports_admits": sum(fa9.yes(x["line_imports_admit"]) for x in items),
            "hybrid_admits": sum(fa9.yes(x["symmetric_hybrid_admit"]) for x in items),
            "method_only_admits": sum(fa9.yes(x["method_only_exploratory"]) for x in items),
        })

    # 2) Exact-tree outcome partitions across Core-3 (`155`), Seen-9 (`719`), and Unseen-4 V9 (`258`)
    core_exact = [r for r in unified_12 if r["panel"] == "core_3repo" and r["exact_tree"]]
    seen9_exact = [r for r in unified_12 if r["panel"] == "holdout_9repo" and r["exact_tree"]]
    unseen4_exact = [r for r in unified_v9 if r["exact_tree"]]

    def partition_exact(rows: list[dict]) -> dict:
        ord_cats = ("recovery", "pass_to_pass", "unresolved", "new_failure")
        out = {c: sum(1 for r in rows if r["unified_outcome"] == c) for c in ord_cats}
        out["excluded"] = sum(1 for r in rows if r["unified_outcome"] not in ord_cats)
        out["comparable_total"] = sum(out[c] for c in ord_cats)
        out["exact_trees_total"] = len(rows)
        return out

    # Controlled pager sensitivity on Core-3
    click_pager_map = {r["row_id"]: r["pager_cat_outcome"] for r in click_pager}
    core_exact_pager_ctrl = []
    for r in core_exact:
        rc = dict(r)
        if r["row_id"] in click_pager_map:
            rc["unified_outcome"] = click_pager_map[r["row_id"]]
            rc["unified_new_fail_count"] = 0
        core_exact_pager_ctrl.append(rc)

    # 3) Equal-budget queue evaluations across:
    #    (A) Seeded 3,006 parallel-agent stale workload (10%, 25%, 33.9%=1020, 50%, 75%, 100%)
    #    (B) Seen-9 414 failing-entry retrospective sensitivity & 600 online comparable histories (10%, 25%, 50%, 75%, 100%, + 210 slots)
    #    (C) Brand-New Unseen-4 V9 Holdout (134 online comparable & 77 failing-entry histories at 10%, 25%, 50%, 75%, 100%)
    with (ROOT / "results/agents.csv").open(encoding="utf-8", newline="") as f:
        all_ag = list(csv.DictReader(f))
    with (ROOT / "results/line_imports_decisions_v6.csv").open(encoding="utf-8", newline="") as f:
        li_map = {int(r["row_index"]): fa9.yes(r["line_imports"]) for r in csv.DictReader(f) if r["dataset"] == "agents"}

    seeded_stale = []
    for idx, r in enumerate(all_ag):
        if r["family"] == "agent" and int(r["k"]) > 0:
            seeded_stale.append({
                "row_id": f"seeded_{idx:04d}",
                "repo": r["repo"],
                "task": r["task"],
                "lag": int(r["k"]),
                "file_admit": fa9.yes(r["file"]),
                "line_admit": fa9.yes(r["line"]),
                "line_imports_admit": li_map[idx],
                "symmetric_hybrid_admit": fa9.yes(r["hybrid"]),
                "strict_admit": fa9.yes(r["strict"]),
                "method_only_exploratory": fa9.yes(r["hybrid"]),
                "label": r["label"],
                "after_ms": float(r["merge_ms"] or 0.0) + float(r["after_ms"] or 0.0),
            })

    seen9_comp600 = [r for r in seen9_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    seen9_fail414 = [r for r in seen9_comp600 if r["unified_outcome"] in ("recovery", "unresolved", "new_failure")]
    unseen4_comp134 = [r for r in unseen4_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    unseen4_fail77 = [r for r in unseen4_comp134 if r["unified_outcome"] in ("recovery", "unresolved", "new_failure")]

    equal_budget_all = []
    for qname, qrows, is_rec, is_nf, extra_caps in [
        ("seeded_3006_parallel_agents", seeded_stale, lambda r: r["label"] == "green", lambda r: r["label"] == "new_failure", [1020]),
        ("seen9_414_failing_entry", seen9_fail414, lambda r: r["unified_outcome"] == "recovery", lambda r: r["unified_outcome"] == "new_failure", [210]),
        ("seen9_600_all_comparable", seen9_comp600, lambda r: r["unified_outcome"] == "recovery", lambda r: r["unified_outcome"] == "new_failure", [210]),
        ("unseen4_v9_134_all_comparable", unseen4_comp134, lambda r: r["unified_outcome"] == "recovery", lambda r: r["unified_outcome"] == "new_failure", []),
        ("unseen4_v9_77_failing_entry", unseen4_fail77, lambda r: r["unified_outcome"] == "recovery", lambda r: r["unified_outcome"] == "new_failure", []),
    ]:
        caps = sorted(set([max(1, round(len(qrows) * p / 100)) for p in (10, 25, 50, 75, 100)] + extra_caps))
        for c in caps:
            for row in fa9.evaluate_equal_budget_expected(qrows, c, is_rec, is_nf):
                equal_budget_all.append({"queue": qname, "queue_size": len(qrows), **row})

    with (ROOT / "analysis/v9_tables/equal_budget_curves_v9.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(equal_budget_all[0].keys()))
        w.writeheader()
        w.writerows(equal_budget_all)

    # Per-repo V9 table across all 16 repositories (3 Core + 9 Seen + 4 Brand-New Unseen V9)
    per_repo_16 = []
    for panel_lbl, repo_list, src_rows in [
        ("core_3repo", CORE_REPOS, unified_12),
        ("seen_9repo", SEEN9_REPOS, unified_12),
        ("unseen_4repo_v9", UNSEEN4_REPOS, unified_v9),
    ]:
        for repo in repo_list:
            r_all = [r for r in src_rows if r["repo"] == repo]
            r_ex = [r for r in r_all if r["exact_tree"]]
            r_comp = [r for r in r_ex if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
            r_fx = [r for r in r_ex if r["unified_outcome"] == "recovery"]
            per_repo_16.append({
                "panel": panel_lbl,
                "repo": repo,
                "triples": len(r_all),
                "blocked_or_empty": sum(1 for r in r_all if r["rebuild_stage"] not in ("changed", "noop")),
                "nonmatching_or_noop": len(r_all) - sum(1 for r in r_all if r["rebuild_stage"] not in ("changed", "noop")) - len(r_ex),
                "exact_trees": len(r_ex),
                "trees_patches": len({r["patch"] for r in r_ex}),
                "trees_line": sum(fa9.yes(r["line_admit"]) for r in r_ex),
                "trees_file": sum(fa9.yes(r["file_admit"]) for r in r_ex),
                "trees_imports": sum(fa9.yes(r["line_imports_admit"]) for r in r_ex),
                "trees_hybrid": sum(fa9.yes(r["symmetric_hybrid_admit"]) for r in r_ex),
                "trees_strict": sum(fa9.yes(r["strict_admit"]) for r in r_ex),
                "trees_method_exp": sum(fa9.yes(r.get("method_only_exploratory", False)) for r in r_ex),
                "comparable_tests": len(r_comp),
                "excluded_tests": len(r_ex) - len(r_comp),
                "pass_both": sum(1 for r in r_ex if r["unified_outcome"] == "pass_to_pass"),
                "unresolved": sum(1 for r in r_ex if r["unified_outcome"] == "unresolved"),
                "new_failure": sum(1 for r in r_ex if r["unified_outcome"] == "new_failure"),
                "verified_fixes": len(r_fx),
                "fixes_patches": len({r["patch"] for r in r_fx}),
                "fixes_line": sum(fa9.yes(r["line_admit"]) for r in r_fx),
                "fixes_file": sum(fa9.yes(r["file_admit"]) for r in r_fx),
                "fixes_imports": sum(fa9.yes(r["line_imports_admit"]) for r in r_fx),
                "fixes_hybrid": sum(fa9.yes(r["symmetric_hybrid_admit"]) for r in r_fx),
                "fixes_strict": sum(fa9.yes(r["strict_admit"]) for r in r_fx),
                "fixes_method_exp": sum(fa9.yes(r.get("method_only_exploratory", False)) for r in r_fx),
            })

    with (ROOT / "analysis/v9_tables/table7_16repo_oss_v9.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(per_repo_16[0].keys()))
        w.writeheader()
        w.writerows(per_repo_16)

    core_fixes = [r for r in core_exact if r["unified_outcome"] == "recovery"]
    core_fixes_pctrl = [r for r in core_exact_pager_ctrl if r["unified_outcome"] == "recovery"]
    seen9_fixes = [r for r in seen9_exact if r["unified_outcome"] == "recovery"]
    unseen4_fixes = [r for r in unseen4_exact if r["unified_outcome"] == "recovery"]
    pooled12_fixes = core_fixes + seen9_fixes
    pooled12_fixes_pctrl = core_fixes_pctrl + seen9_fixes
    pooled16_fixes = pooled12_fixes + unseen4_fixes

    tb_cascade = rebuild_table9_cascade()

    summary_v9 = {
        "frozen_protocol": proto,
        "runner_environment_audit": host_prov,
        "ledger_totals": {
            "v8_base_trees": l8["unique_evaluated_trees"],
            "v9_additional_trees": l9["unique_evaluated_trees"],
            "combined_unique_trees": len(runs_map),
        },
        "exact_tree_partitions": {
            "core_3repo_v8_ledger": partition_exact(core_exact),
            "core_3repo_controlled_pager": partition_exact(core_exact_pager_ctrl),
            "seen_9repo": partition_exact(seen9_exact),
            "pooled_12repo_v8_ledger": partition_exact(core_exact + seen9_exact),
            "pooled_12repo_controlled_pager": partition_exact(core_exact_pager_ctrl + seen9_exact),
            "unseen_4repo_v9_holdout": partition_exact(unseen4_exact),
            "all_16repo_total": partition_exact(core_exact + seen9_exact + unseen4_exact),
        },
        "click_16_pager_investigation": {
            "v8_new_failure_rows": len(click_pager),
            "controlled_pager_cat_outcomes": dict(Counter(r["pager_cat_outcome"] for r in click_pager)),
            "controlled_pager_new_failures": sum(int(r["pager_cat_new_count"]) for r in click_pager),
            "excluded_pager_outcomes": dict(Counter(r["excl_pager_outcome"] for r in click_pager)),
        },
        "paired_targeted_edits_unified": {
            "v8_archived_182": v8_paired_summary,
            "v9_concrete_ast_91": v9_concrete_summary,
        },
        "patch_induced_regressions_pass_to_fail": {
            "total_cases": len(p2f_rows),
            "distinct_repositories": len({r["repo"] for r in p2f_rows}),
            "repositories": sorted({r["repo"] for r in p2f_rows}),
            "file_overlap_admits": sum(fa9.yes(r["file_admit"]) for r in p2f_rows),
            "line_only_admits": sum(fa9.yes(r["line_only_admit"]) for r in p2f_rows),
            "trial_merge_admits": sum(fa9.yes(r["trial_merge_admit"]) for r in p2f_rows),
            "line_imports_admits": sum(fa9.yes(r["line_imports_admit"]) for r in p2f_rows),
            "symmetric_hybrid_admits": sum(fa9.yes(r["symmetric_hybrid_admit"]) for r in p2f_rows),
            "strict_admits": sum(fa9.yes(r["strict_admit"]) for r in p2f_rows),
            "method_only_admits": sum(fa9.yes(r["method_only_exploratory"]) for r in p2f_rows),
        },
        "paired_intervals": {
            "seen9_trees_vs_file": paired_bootstrap_ci(seen9_exact, "symmetric_hybrid_admit", "file_admit", "patch"),
            "seen9_trees_vs_imports": paired_bootstrap_ci(seen9_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "seen9_fixes_vs_file": paired_bootstrap_ci(seen9_fixes, "symmetric_hybrid_admit", "file_admit", "patch"),
            "seen9_fixes_vs_imports": paired_bootstrap_ci(seen9_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "seen9_fixes_vs_line": paired_bootstrap_ci(seen9_fixes, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled12_fixes_vs_imports_v8_ledger": paired_bootstrap_ci(pooled12_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "pooled12_fixes_vs_imports_pager_ctrl": paired_bootstrap_ci(pooled12_fixes_pctrl, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "pooled12_fixes_vs_imports_repo_exploratory": paired_bootstrap_ci(pooled12_fixes, "symmetric_hybrid_admit", "line_imports_admit", "repo"),
            "unseen4_v9_trees_vs_file": paired_bootstrap_ci(unseen4_exact, "symmetric_hybrid_admit", "file_admit", "patch"),
            "unseen4_v9_trees_vs_imports": paired_bootstrap_ci(unseen4_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "unseen4_v9_fixes_vs_file": paired_bootstrap_ci(unseen4_fixes, "symmetric_hybrid_admit", "file_admit", "patch"),
            "unseen4_v9_fixes_vs_imports": paired_bootstrap_ci(unseen4_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "unseen4_v9_fixes_vs_line": paired_bootstrap_ci(unseen4_fixes, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled16_fixes_vs_imports": paired_bootstrap_ci(pooled16_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
        },
        "hypergeom_seen9_at_210": fa9.hypergeom_central_95(405, 392, 210, 202),
        "equal_budget_highlights": {
            "seeded_3006_at_1020": [r for r in equal_budget_all if r["queue"] == "seeded_3006_parallel_agents" and r["budget_slots"] == 1020],
            "seen9_414_at_210": [r for r in equal_budget_all if r["queue"] == "seen9_414_failing_entry" and r["budget_slots"] == 210],
            "seen9_600_at_210": [r for r in equal_budget_all if r["queue"] == "seen9_600_all_comparable" and r["budget_slots"] == 210],
            "unseen4_v9_134_curves": [r for r in equal_budget_all if r["queue"] == "unseen4_v9_134_all_comparable"],
            "unseen4_v9_77_curves": [r for r in equal_budget_all if r["queue"] == "unseen4_v9_77_failing_entry"],
        },
        "traceback_localization_audit": tb_cascade,
    }

    (ROOT / "analysis/v9_audit_summary.json").write_text(json.dumps(summary_v9, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary_v9, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
