#!/usr/bin/env python3
"""
Complete, 100% deterministic V10 summary and table rebuild entry point (`code/v10_rebuild_summaries.py`).

Reconstructs `analysis/v10_audit_summary.json`, `results/cascade_episode_decisions_v9.csv`, and all 7 CSV
tables in `analysis/v10_tables/` purely from archived immutable ledgers in `results/` and `oss/`.
Running this command on a clean extraction produces ZERO `diff -ur` changes across the entire archive.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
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
V9_4REPOS = [
    "jmespath/jmespath.py",
    "astanin/python-tabulate",
    "keleshev/schema",
    "more-itertools/more-itertools",
]
V10_4REPOS = [
    "andialbrecht/sqlparse",
    "facelessuser/soupsieve",
    "jd/tenacity",
    "sdispater/tomlkit",
]


def paired_bootstrap_ci(
    rows: list[dict],
    target_col: str,
    comp_col: str,
    cluster_mode: str = "patch",
    seed: int = 61026,
    n_boot: int = 10000,
) -> dict:
    if not rows:
        return {"cluster_mode": cluster_mode, "clusters": 0, "n": 0, "target_admitted": 0, "comp_admitted": 0, "diff_pp": 0.0, "ci95": [0.0, 0.0]}
    by_cl: dict[str, list[int]] = defaultdict(list)
    t_sum = 0
    c_sum = 0
    for r in rows:
        key = f"{r['repo']}:{r['patch']}" if cluster_mode == "patch" else r["repo"]
        tv = int(fa10.yes(r[target_col]))
        cv = int(fa10.yes(r[comp_col]))
        t_sum += tv
        c_sum += cv
        by_cl[key].append(tv - cv)
    keys = sorted(by_cl.keys())
    gains = [sum(by_cl[k]) for k in keys]
    counts = [len(by_cl[k]) for k in keys]
    rng = random.Random(seed)
    ks = list(range(len(keys)))
    dist = []
    for _ in range(n_boot):
        picks = [rng.choice(ks) for _ in ks]
        g_tot = sum(gains[i] for i in picks)
        n_tot = sum(counts[i] for i in picks)
        dist.append(100.0 * g_tot / n_tot)
    dist.sort()
    return {
        "cluster_mode": cluster_mode,
        "clusters": len(keys),
        "n": len(rows),
        "target_admitted": t_sum,
        "comp_admitted": c_sum,
        "diff_pp": round(100.0 * (t_sum - c_sum) / len(rows), 2),
        "ci95": [round(dist[250], 2), round(dist[9749], 2)],
    }


def rebuild_table11_cascade(out_dir: Path) -> dict:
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
            "stage2_sym_hybrid": int(fa10.yes(r["stage2_sym_hybrid_admit"])),
            "abort_none": 0,
            "abort_skip_stale": int(k1 > 0),
            "abort_raw_stack": pre(stack),
            "abort_test_callees": pre(calls),
            "abort_oracle": pre({sym}),
        }
        assert ep["abort_oracle"] == int(fa10.yes(r["stage1_pre_ast_abort"]))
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
    t11_rows = []
    for name, ab_col, is_skip_mode in mode_map:
        ab = sum(x[ab_col] for x in ledger)
        st_ab = sum(x[ab_col] for x in ledger if x["lag"] > 0)
        kept = [x for x in ledger if not x[ab_col] and ((x["lag"] == 0) if is_skip_mode else bool(x["stage2_sym_hybrid"]))]
        greens = sum(1 for x in kept if x["outcome"] == "green")
        harms = len(kept) - greens
        u_by_c = {}
        for cost in (0.05, 0.15, 0.30, 0.50):
            u_by_c[f"{cost:.2f}"] = round(100.0 * (sum(util_w[x["outcome"]] for x in kept) - cost * (n_tot - ab)) / n_tot, 2)
        rec = {
            "all_saved_pct": round(100.0 * ab / n_tot, 1),
            "stale_saved_pct": round(100.0 * st_ab / n_stale, 1),
            "aborted_count": ab,
            "green_retained": greens,
            "retention_pct": round(100.0 * greens / avail_g, 1),
            "harms": harms,
            "utility_by_csynth": u_by_c,
        }
        cascade_modes[name] = rec
        t11_rows.append({"architecture": name, **rec, **{f"u_{k}": v for k, v in u_by_c.items()}})

    with (out_dir / "table11_cascade_v10.csv").open("w", encoding="utf-8", newline="") as f:
        cols = ["architecture", "all_saved_pct", "stale_saved_pct", "aborted_count", "green_retained", "retention_pct", "harms", "u_0.05", "u_0.15", "u_0.30", "u_0.50"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(t11_rows)
    return {"tasks_total": len(tb_rows), "total_episodes": n_tot, "stale_episodes_total": n_stale, "cascade_modes": cascade_modes}


def evaluate_mixed_tier45_stopping(comp_v10: list[dict], p2f_v10: list[dict], out_dir: Path) -> list[dict]:
    """
    Evaluate 1,000 randomized arrival/tie permutations across Low (9), Moderate (27=9x3), and Heavy (54=9x6)
    Tier 4-5 collisions mixed with the real V10 multi-module comparable queue.
    Balanced net utility = +1.0 * fixes - 2.0 * new_failures - 0.25 * other_nonrecoveries.
    """
    rng = random.Random(61026)
    out_rows = []
    for scen_name, mult in [("low_9_collisions", 1), ("moderate_27_collisions", 3), ("heavy_54_collisions", 6)]:
        coll_items = []
        for rep_i in range(mult):
            for idx, r in enumerate(p2f_v10):
                rc = dict(r)
                rc["row_id"] = f"coll_{rep_i}_{idx:02d}"
                rc["lag"] = 1 + ((idx + rep_i) % 3)
                rc["unified_outcome"] = "new_failure"
                coll_items.append(rc)
        pool = [dict(r) for r in comp_v10] + coll_items
        q_len = len(pool)
        cap_50 = round(q_len * 0.50)

        for slot_b in (cap_50, q_len):
            acc = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0])  # tests, fixes, new_fail, sec, stop
            rk_fixes_sum = 0.0
            n_perm = 1000
            for p_idx in range(n_perm):
                perm = list(pool)
                rng.shuffle(perm)
                for idx_p, it in enumerate(perm):
                    it["_tie"] = idx_p

                ord_v10 = sorted(perm, key=lambda x: (fa10.nested_structural_tier(x), int(x["lag"]), x["_tie"]))
                ord_sf = sorted(perm, key=lambda x: (0 if fa10.nested_structural_tier(x) == 1 else 1, int(x["lag"]), x["_tie"]))
                ord_line = [x for x in perm if fa10.nested_structural_tier(x) <= 5]

                m_stop = fa10.run_ordered_slot_schedule(ord_v10, slot_b, lambda x: x["unified_outcome"] == "recovery", lambda x: x["unified_outcome"] == "new_failure", stop_enabled=True)
                m_rank = fa10.run_ordered_slot_schedule(ord_v10, slot_b, lambda x: x["unified_outcome"] == "recovery", lambda x: x["unified_outcome"] == "new_failure", stop_enabled=False)
                m_sf = fa10.run_ordered_slot_schedule(ord_sf, slot_b, lambda x: x["unified_outcome"] == "recovery", lambda x: x["unified_outcome"] == "new_failure", stop_enabled=False)
                m_ln = fa10.run_ordered_slot_schedule(ord_line, slot_b, lambda x: x["unified_outcome"] == "recovery", lambda x: x["unified_outcome"] == "new_failure", stop_enabled=False)
                rk_fixes_sum += m_rank["expected_recoveries"]

                for pname, m in [
                    ("v10_adaptive_stopped", m_stop),
                    ("v10_ranking_only", m_rank),
                    ("strict_first_lag_noise", m_sf),
                    ("line_only_random", m_ln),
                ]:
                    v = acc[pname]
                    v[0] += m["retests_used"]
                    v[1] += m["expected_recoveries"]
                    v[2] += m["expected_new_failures"]
                    v[3] += m["expected_runner_sec"]
                    v[4] += m["stopped_t45"]

            rk_mean_fx = rk_fixes_sum / n_perm
            for pname in ["v10_adaptive_stopped", "v10_ranking_only", "strict_first_lag_noise", "line_only_random"]:
                v = acc[pname]
                mt, mf, mnf, msec, mstop = v[0] / n_perm, v[1] / n_perm, v[2] / n_perm, v[3] / n_perm, 100.0 * v[4] / n_perm
                other_nonrec = max(0.0, mt - mf - mnf)
                net_u = mf - 2.0 * mnf - 0.25 * other_nonrec
                out_rows.append({
                    "scenario": scen_name,
                    "queue_size": q_len,
                    "mode": "slot",
                    "budget": str(slot_b),
                    "policy": pname,
                    "mean_tests": round(mt, 2),
                    "mean_fixes": round(mf, 2),
                    "fixes_lost_vs_ranking": round(rk_mean_fx - mf, 2) if pname == "v10_adaptive_stopped" else 0.0,
                    "mean_new_failures": round(mnf, 2),
                    "mean_runner_sec": round(msec, 2),
                    "stop_frequency_pct": round(mstop, 1),
                    "balanced_net_utility": round(net_u, 2),
                })

        # Also evaluate 300s serial time budget on the same mixed pool
        tb_res = fa10.evaluate_serial_time_budget_suite(
            pool,
            [300.0],
            lambda x: x["unified_outcome"] == "recovery",
            lambda x: x["unified_outcome"] == "new_failure",
            n_perm=1000,
            seed=61026,
        )
        tb_map = {r["policy"]: r for r in tb_res}
        rk_300_fx = tb_map["v10_costrate_ranking"]["mean_fixes"]
        for pname in ["v10_costrate_stopped", "v10_costrate_ranking", "strict_first_lag_id", "line_only_random"]:
            r = tb_map[pname]
            mt, mf, mnf = r["mean_tests"], r["mean_fixes"], r["mean_new_failures"]
            other_nonrec = max(0.0, mt - mf - mnf)
            net_u = mf - 2.0 * mnf - 0.25 * other_nonrec
            out_rows.append({
                "scenario": scen_name,
                "queue_size": q_len,
                "mode": "time_sec",
                "budget": "300",
                "policy": pname,
                "mean_tests": round(mt, 2),
                "mean_fixes": round(mf, 2),
                "fixes_lost_vs_ranking": round(rk_300_fx - mf, 2) if pname == "v10_costrate_stopped" else 0.0,
                "mean_new_failures": round(mnf, 2),
                "mean_runner_sec": round(r["mean_elapsed_sec"], 2),
                "stop_frequency_pct": round(100.0 * r["stopped_rate"], 1),
                "balanced_net_utility": round(net_u, 2),
            })

    with (out_dir / "mixed_tier45_stopping_v10.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    return out_rows


def holdout_patch_bootstrap(rows: list[dict], qname: str, pcts: tuple[int, ...] = (10, 25, 50, 75)) -> list[dict]:
    by_pkg_cl: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    all_cl: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        ck = f"{r['repo']}:{r['patch']}"
        by_pkg_cl[r["repo"]][ck].append(r)
        all_cl[ck].append(r)

    out = []
    for scheme, pkg_mode in [("within_packages", True), ("pooled_patches", False)]:
        n_cl = len(all_cl)
        for pct in pcts:
            cap_ref = max(1, round(len(rows) * pct / 100))
            base_eval = {
                x["policy"]: x["expected_recoveries"]
                for x in fa10.evaluate_slot_budget_suite(rows, cap_ref, lambda z: z["unified_outcome"] == "recovery", lambda z: z["unified_outcome"] == "new_failure")
            }
            rng = random.Random(61026 + pct)
            comps = ["strict_first_lag_id", "line_only", "imports_first_then_line", "hybrid_hard"]
            dists = {c: [] for c in comps}
            for _ in range(2000):
                samp = []
                if pkg_mode:
                    for repo in sorted(by_pkg_cl):
                        cks = sorted(by_pkg_cl[repo].keys())
                        for _ in cks:
                            pick = rng.choice(cks)
                            for idx_item, item in enumerate(by_pkg_cl[repo][pick]):
                                cp = dict(item)
                                cp["row_id"] = f"{item['row_id']}_{len(samp):04d}_{idx_item}"
                                samp.append(cp)
                else:
                    cks = sorted(all_cl.keys())
                    for _ in cks:
                        pick = rng.choice(cks)
                        for idx_item, item in enumerate(all_cl[pick]):
                            cp = dict(item)
                            cp["row_id"] = f"{item['row_id']}_{len(samp):04d}_{idx_item}"
                            samp.append(cp)
                b_cap = max(1, round(len(samp) * pct / 100))
                ev = {
                    x["policy"]: x["expected_recoveries"]
                    for x in fa10.evaluate_slot_budget_suite(samp, b_cap, lambda z: z["unified_outcome"] == "recovery", lambda z: z["unified_outcome"] == "new_failure")
                }
                for c in comps:
                    dists[c].append(ev["v10_ranking_only"] - ev[c])
            for c in comps:
                d = sorted(dists[c])
                out.append({
                    "queue": qname,
                    "scheme": scheme,
                    "n_clusters": n_cl,
                    "pct": pct,
                    "slots": cap_ref,
                    "comparator": c,
                    "estimate_fixes": round(base_eval["v10_ranking_only"] - base_eval[c], 4),
                    "ci95_lo": round(d[50], 4),
                    "ci95_hi": round(d[1949], 4),
                })
    return out


def main() -> None:
    proto = json.loads((ROOT / "analysis/v10_frozen_protocol.json").read_text(encoding="utf-8"))
    for key, rel in [
        ("gate_py_sha256", "code/gate.py"),
        ("frozen_policies_v6_py_sha256", "code/frozen_policies_v6.py"),
        ("frozen_adaptive_v9_py_sha256", "code/frozen_adaptive_v9.py"),
        ("sha256", "code/frozen_adaptive_v10.py"),
    ]:
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == proto[key], rel

    out_dir = ROOT / "analysis/v10_tables"
    out_dir.mkdir(parents=True, exist_ok=True)
    host_prov = json.loads((ROOT / "results/runner_host_provenance.json").read_text(encoding="utf-8"))

    with gzip.open(ROOT / "results/pytest_tree_runs_v8.json.gz", "rt", encoding="utf-8") as gz:
        l8 = json.load(gz)["runs_by_repo_and_tree_sha"]
    with gzip.open(ROOT / "results/pytest_tree_runs_v9_additions.json.gz", "rt", encoding="utf-8") as gz:
        l9 = json.load(gz)["runs_by_repo_and_tree_sha"]
    with gzip.open(ROOT / "results/pytest_click_controlled_pager_v10.json.gz", "rt", encoding="utf-8") as gz:
        lc = json.load(gz)["runs_by_key"]
    with gzip.open(ROOT / "results/pytest_tree_runs_v10_multimodule.json.gz", "rt", encoding="utf-8") as gz:
        l10 = json.load(gz)["runs_by_repo_and_tree_sha"]

    # Verify ZERO unlinked orphan keys across all 4 ledgers
    linked_8 = set()
    for fn in ("results/oss_test_id_audit_v8.csv", "results/paired_edits_test_id_audit_v8.csv"):
        with (ROOT / fn).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for c in ("before_tree_sha", "after_tree_sha"):
                    if r.get(c):
                        linked_8.add(f"{r['repo']}@{r[c]}")
    linked_9 = set()
    for fn in ("results/v9_unseen_holdout_triples.csv", "results/paired_concrete_ast_rerun_v9.csv", "results/patch_induced_regressions_v9.csv"):
        with (ROOT / fn).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for c in ("before_tree_sha", "after_tree_sha"):
                    if r.get(c):
                        linked_9.add(f"{r['repo']}@{r[c]}")
    linked_c = set()
    with (ROOT / "results/click_all74_controlled_pager_v10.csv").open(encoding="utf-8") as f:
        click74_rows = list(csv.DictReader(f))
        for r in click74_rows:
            linked_c.add(r["before_ledger_key"])
            linked_c.add(r["after_ledger_key"])
    linked_10 = set()
    with (ROOT / "results/v10_multimodule_holdout_triples.csv").open(encoding="utf-8") as f:
        triples_v10 = list(csv.DictReader(f))
        for r in triples_v10:
            for c in ("base_tree_sha", "before_tree_sha", "after_tree_sha"):
                if r.get(c):
                    linked_10.add(f"{r['repo']}@{r[c]}")
    with (ROOT / "results/v10_multimodule_pass_to_fail.csv").open(encoding="utf-8") as f:
        p2f_v10 = list(csv.DictReader(f))
        for r in p2f_v10:
            for c in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                linked_10.add(f"{r['repo']}@{r[c]}")

    orphans = len(set(l8) - linked_8) + len(set(l9) - linked_9) + len(set(lc) - linked_c) + len(set(l10) - linked_10)
    assert orphans == 0, f"Found {orphans} orphan keys!"

    with (ROOT / "results/oss_test_id_audit_v8.csv").open(encoding="utf-8") as f:
        triples_12 = list(csv.DictReader(f))
    with (ROOT / "results/v9_unseen_holdout_triples.csv").open(encoding="utf-8") as f:
        triples_v9 = list(csv.DictReader(f))
    with (ROOT / "results/click_pager_controlled_rerun_v9.csv").open(encoding="utf-8") as f:
        click16_rows = list(csv.DictReader(f))
    with (ROOT / "results/paired_concrete_ast_rerun_v9.csv").open(encoding="utf-8") as f:
        paired_v9 = list(csv.DictReader(f))

    raw_timing_lookup = {}
    for fn in ("oss_live_pytest_v6.csv", "untouched_9repo_prospective_v7.csv"):
        with (ROOT / "results" / fn).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                raw_timing_lookup[r["row_id"]] = float(r.get("pytest_after_ms", 0.0) or 0.0)

    runs_89 = {**l8, **l9}
    unified_12 = []
    for r in triples_12:
        row = dict(r)
        row["pytest_after_ms"] = raw_timing_lookup.get(r["row_id"], 0.0)
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        if r["before_tree_sha"]:
            bi = runs_89[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = runs_89[f"{r['repo']}@{r['after_tree_sha']}"]
            row["base_pytest_ms"] = bi["elapsed_ms"]
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi)
            oc, _ = fa10.assess_section_3_1(bi, ai)
            row["unified_outcome"] = oc
        else:
            row["base_pytest_ms"] = 50.0
            row["pretest_ordinary_tip"] = False
            row["unified_outcome"] = f"stage1_{r['rebuild_stage']}"
        unified_12.append(row)

    unified_v9 = []
    for r in triples_v9:
        row = dict(r)
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        if r["before_tree_sha"]:
            bi = runs_89[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = runs_89[f"{r['repo']}@{r['after_tree_sha']}"]
            row["base_pytest_ms"] = bi["elapsed_ms"]
            row["pytest_after_ms"] = ai["elapsed_ms"]
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi)
            oc, _ = fa10.assess_section_3_1(bi, ai)
            row["unified_outcome"] = oc
        else:
            row["base_pytest_ms"] = 50.0
            row["pytest_after_ms"] = 0.0
            row["pretest_ordinary_tip"] = False
            row["unified_outcome"] = r["section_3_1_outcome"]
        unified_v9.append(row)

    unified_v10 = []
    for r in triples_v10:
        row = dict(r)
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        b_info = l10[f"{r['repo']}@{r['base_tree_sha']}"]
        row["base_pytest_ms"] = b_info["elapsed_ms"]
        if r["before_tree_sha"]:
            bi = l10[f"{r['repo']}@{r['before_tree_sha']}"]
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi)
            if r["after_tree_sha"]:
                ai = l10[f"{r['repo']}@{r['after_tree_sha']}"]
                row["pytest_after_ms"] = ai["elapsed_ms"]
                oc, _ = fa10.assess_section_3_1(bi, ai)
                row["unified_outcome"] = oc
            else:
                row["pytest_after_ms"] = 0.0
                row["unified_outcome"] = r["section_3_1_outcome"]
        else:
            row["pretest_ordinary_tip"] = False
            row["pytest_after_ms"] = 0.0
            row["unified_outcome"] = r["section_3_1_outcome"]
        unified_v10.append(row)

    click16_map = {r["row_id"]: r["pager_cat_outcome"] for r in click16_rows}
    click74_map = {r["row_id"]: r["v10_controlled_outcome"] for r in click74_rows}

    core_all_v8 = [r for r in unified_12 if r["panel"] == "core_3repo"]
    core_all_16 = [dict(r, unified_outcome=click16_map.get(r["row_id"], r["unified_outcome"])) for r in core_all_v8]
    core_all_74 = [dict(r, unified_outcome=click74_map.get(r["row_id"], r["unified_outcome"])) for r in core_all_v8]
    seen9_all = [r for r in unified_12 if r["panel"] == "holdout_9repo"]

    def make_tree_row(panel: str, label: str, sub: list[dict], has_method: bool) -> dict:
        blk = sum(1 for r in sub if r["rebuild_stage"] not in ("changed", "noop"))
        ex = [r for r in sub if r["exact_tree"]]
        return {
            "panel": panel,
            "repo": label,
            "triples": len(sub),
            "blocked": blk,
            "nonmatch": len(sub) - blk - len(ex),
            "exact_trees": len(ex),
            "tree_patches": len({(r["repo"], r["patch"]) for r in ex}),
            "trees_line": sum(fa10.yes(r["line_admit"]) for r in ex),
            "trees_file": sum(fa10.yes(r["file_admit"]) for r in ex),
            "trees_imports": sum(fa10.yes(r["line_imports_admit"]) for r in ex),
            "trees_hybrid": sum(fa10.yes(r["symmetric_hybrid_admit"]) for r in ex),
            "trees_strict": sum(fa10.yes(r["strict_admit"]) for r in ex),
            "trees_method": sum(fa10.yes(r.get("method_only_exploratory", False)) for r in ex) if has_method else -1,
        }

    def make_fix_row(panel: str, label: str, sub: list[dict], has_method: bool) -> dict:
        ex = [r for r in sub if r["exact_tree"]]
        comp = [r for r in ex if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
        fx = [r for r in ex if r["unified_outcome"] == "recovery"]
        return {
            "panel": panel,
            "repo": label,
            "exact_trees": len(ex),
            "comparable": len(comp),
            "excluded": len(ex) - len(comp),
            "pass_both": sum(1 for r in ex if r["unified_outcome"] == "pass_to_pass"),
            "unresolved": sum(1 for r in ex if r["unified_outcome"] == "unresolved"),
            "new_failure": sum(1 for r in ex if r["unified_outcome"] == "new_failure"),
            "verified_fixes": len(fx),
            "fix_patches": len({(r["repo"], r["patch"]) for r in fx}),
            "fixes_line": sum(fa10.yes(r["line_admit"]) for r in fx),
            "fixes_file": sum(fa10.yes(r["file_admit"]) for r in fx),
            "fixes_imports": sum(fa10.yes(r["line_imports_admit"]) for r in fx),
            "fixes_hybrid": sum(fa10.yes(r["symmetric_hybrid_admit"]) for r in fx),
            "fixes_strict": sum(fa10.yes(r["strict_admit"]) for r in fx),
            "fixes_method": sum(fa10.yes(r.get("method_only_exploratory", False)) for r in fx) if has_method else -1,
        }

    t7_rows, t8_rows = [], []
    for repo in CORE_REPOS:
        sub = [r for r in core_all_v8 if r["repo"] == repo]
        t7_rows.append(make_tree_row("core_3repo", repo, sub, False))
        t8_rows.append(make_fix_row("core_3repo", repo, sub, False))
    for p_tag, lbl, sub in [
        ("core_subtotal_v8", "Core-3 V8 Uncontrolled Subtotal", core_all_v8),
        ("core_subtotal_16sens", "Core-3 Selected-16 Pager Sensitivity", core_all_16),
        ("core_subtotal_74unif", "Core-3 Uniform-74 Controlled Pager", core_all_74),
    ]:
        t7_rows.append(make_tree_row(p_tag, lbl, sub, False))
        t8_rows.append(make_fix_row(p_tag, lbl, sub, False))

    for repo in SEEN9_REPOS:
        sub = [r for r in seen9_all if r["repo"] == repo]
        t7_rows.append(make_tree_row("seen_9repo", repo, sub, True))
        t8_rows.append(make_fix_row("seen_9repo", repo, sub, True))
    t7_rows.append(make_tree_row("seen9_subtotal", "Seen-9 Subtotal", seen9_all, True))
    t8_rows.append(make_fix_row("seen9_subtotal", "Seen-9 Subtotal", seen9_all, True))

    for repo in V9_4REPOS:
        sub = [r for r in unified_v9 if r["repo"] == repo]
        t7_rows.append(make_tree_row("v9_4repo", repo, sub, True))
        t8_rows.append(make_fix_row("v9_4repo", repo, sub, True))
    t7_rows.append(make_tree_row("v9_4repo_subtotal", "V9 4-Repo Subtotal", unified_v9, True))
    t8_rows.append(make_fix_row("v9_4repo_subtotal", "V9 4-Repo Subtotal", unified_v9, True))

    for repo in V10_4REPOS:
        sub = [r for r in unified_v10 if r["repo"] == repo]
        t7_rows.append(make_tree_row("v10_4repo_multimodule", repo, sub, True))
        t8_rows.append(make_fix_row("v10_4repo_multimodule", repo, sub, True))
    t7_rows.append(make_tree_row("v10_4repo_subtotal", "V10 Unseen 4-Repo Multi-Module Subtotal", unified_v10, True))
    t8_rows.append(make_fix_row("v10_4repo_subtotal", "V10 Unseen 4-Repo Multi-Module Subtotal", unified_v10, True))

    all20_v8 = core_all_v8 + seen9_all + unified_v9 + unified_v10
    all20_74 = core_all_74 + seen9_all + unified_v9 + unified_v10
    t7_rows.append(make_tree_row("all20_v8base", "All-20 Repos (V8 Core Baseline)", all20_v8, False))
    t8_rows.append(make_fix_row("all20_v8base", "All-20 Repos (V8 Core Baseline)", all20_v8, False))
    t7_rows.append(make_tree_row("all20_74unif", "All-20 Repos (Uniform-74 Controlled Click)", all20_74, False))
    t8_rows.append(make_fix_row("all20_74unif", "All-20 Repos (Uniform-74 Controlled Click)", all20_74, False))

    for fn, rows in [("table7_20repo_trees_v10.csv", t7_rows), ("table8_20repo_fixes_v10.csv", t8_rows)]:
        with (out_dir / fn).open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    # Queues for slot & serial time budgets
    v10_rebuilt = [r for r in unified_v10 if r["rebuild_stage"] == "changed"]
    v10_exact = [r for r in unified_v10 if r["exact_tree"]]
    v10_pretest = [r for r in v10_rebuilt if r["pretest_ordinary_tip"]]
    v10_comp = [r for r in v10_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]

    v9_rebuilt = [r for r in unified_v9 if r["rebuild_stage"] in ("changed", "noop") and r["before_tree_sha"]]
    v9_exact = [r for r in unified_v9 if r["exact_tree"]]
    v9_pretest = [r for r in v9_rebuilt if r["pretest_ordinary_tip"]]
    v9_comp = [r for r in v9_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]

    seen9_exact = [r for r in seen9_all if r["exact_tree"]]
    seen9_comp = [r for r in seen9_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    seen9_fail414 = [r for r in seen9_comp if r["unified_outcome"] in ("recovery", "unresolved", "new_failure")]

    with (ROOT / "results/agents.csv").open(encoding="utf-8") as f:
        all_ag = list(csv.DictReader(f))
    with (ROOT / "results/line_imports_decisions_v6.csv").open(encoding="utf-8") as f:
        li_map = {int(r["row_index"]): fa10.yes(r["line_imports"]) for r in csv.DictReader(f) if r["dataset"] == "agents"}
    seeded_stale = []
    for idx, r in enumerate(all_ag):
        if r["family"] == "agent" and int(r["k"]) > 0:
            seeded_stale.append({
                "row_id": f"seeded_{idx:04d}",
                "repo": r["repo"],
                "task": r["task"],
                "lag": int(r["k"]),
                "file_admit": fa10.yes(r["file"]),
                "line_admit": fa10.yes(r["line"]),
                "line_imports_admit": li_map[idx],
                "symmetric_hybrid_admit": fa10.yes(r["hybrid"]),
                "strict_admit": fa10.yes(r["strict"]),
                "method_only_exploratory": fa10.yes(r["hybrid"]),
                "unified_outcome": "recovery" if r["label"] == "green" else r["label"],
                "base_pytest_ms": 50.0,
                "pytest_after_ms": float(r["merge_ms"] or 0.0) + float(r["after_ms"] or 0.0),
            })

    slot_all = []
    for qname, qrows, extra in [
        ("v10_mm_retrospective_comparable", v10_comp, []),
        ("v10_mm_online_pretest_known", v10_pretest, []),
        ("v10_mm_online_all_reconstructed", v10_rebuilt, []),
        ("v9_134_retrospective_comparable", v9_comp, []),
        ("v9_135_online_pretest_known", v9_pretest, []),
        ("v9_259_online_all_reconstructed", v9_rebuilt, [34]),
        ("seen9_414_retrospective_failing_entry", seen9_fail414, [210]),
        ("seen9_600_retrospective_comparable", seen9_comp, [210]),
        ("seeded_3006_parallel_agents", seeded_stale, [1020]),
    ]:
        caps = sorted(set([max(1, round(len(qrows) * p / 100)) for p in (10, 25, 50, 75, 100)] + extra))
        for c in caps:
            for row in fa10.evaluate_slot_budget_suite(
                qrows,
                c,
                lambda x: x["unified_outcome"] == "recovery" and (x.get("exact_tree", True)),
                lambda x: x["unified_outcome"] == "new_failure",
            ):
                slot_all.append({"queue": qname, "queue_size": len(qrows), **row})

    with (out_dir / "slot_budget_curves_v10.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(slot_all[0].keys()))
        w.writeheader()
        w.writerows(slot_all)

    time_all = []
    for qname, qrows, b_list in [
        ("v10_mm_retrospective_comparable", v10_comp, [30.0, 60.0, 120.0, 180.0, 300.0, 480.0]),
        ("v10_mm_online_pretest_known", v10_pretest, [30.0, 60.0, 120.0, 180.0, 300.0, 480.0]),
        ("v10_mm_online_all_reconstructed", v10_rebuilt, [30.0, 60.0, 120.0, 180.0, 300.0, 480.0]),
        ("v9_134_retrospective_comparable", v9_comp, [30.0, 60.0, 120.0, 168.0, 180.0, 300.0, 480.0]),
    ]:
        for row in fa10.evaluate_serial_time_budget_suite(
            qrows,
            b_list,
            lambda x: x["unified_outcome"] == "recovery" and (x.get("exact_tree", True)),
            lambda x: x["unified_outcome"] == "new_failure",
            n_perm=5000,
            seed=61026,
        ):
            time_all.append({"queue": qname, "queue_size": len(qrows), **row})

    with (out_dir / "time_budget_curves_v10.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(time_all[0].keys()))
        w.writeheader()
        w.writerows(time_all)

    mixed_rows = evaluate_mixed_tier45_stopping(v10_comp, p2f_v10, out_dir)
    boot_rows = holdout_patch_bootstrap(v10_comp, "v10_mm_comp") + holdout_patch_bootstrap(v9_comp, "v9_134")
    with (out_dir / "holdout_patch_bootstrap_v10.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(boot_rows[0].keys()))
        w.writeheader()
        w.writerows(boot_rows)

    tb_cascade = rebuild_table11_cascade(out_dir)

    # Seeded 3,006 random-tie sensitivity
    t5_k1 = [r for r in seeded_stale if fa10.nested_structural_tier(r) == 5 and int(r["lag"]) == 1]
    t5_k1_nf = sum(1 for r in t5_k1 if r["unified_outcome"] == "new_failure")
    exact_prob = 1.0 - (math.comb(len(t5_k1) - t5_k1_nf, 4) / math.comb(len(t5_k1), 4))

    core_fx_v8 = [r for r in core_all_v8 if r["exact_tree"] and r["unified_outcome"] == "recovery"]
    core_fx_74 = [r for r in core_all_74 if r["exact_tree"] and r["unified_outcome"] == "recovery"]
    seen9_fx = [r for r in seen9_exact if r["unified_outcome"] == "recovery"]
    v9_fx = [r for r in v9_exact if r["unified_outcome"] == "recovery"]
    v10_fx = [r for r in v10_exact if r["unified_outcome"] == "recovery"]
    all20_trees = [r for r in all20_74 if r["exact_tree"]]
    all20_fx_74 = core_fx_74 + seen9_fx + v9_fx + v10_fx

    v10_tiers_comp = Counter(fa10.nested_structural_tier(r) for r in v10_comp)
    v10_tiers_fx = Counter(fa10.nested_structural_tier(r) for r in v10_fx)

    summary_v10 = {
        "frozen_protocol": proto,
        "runner_environment_audit": host_prov,
        "ledger_totals": {
            "v8_base_trees": len(l8),
            "v9_linked_trees": len(l9),
            "v10_click74_controlled_trees": len(lc),
            "v10_multimodule_trees": len(l10),
            "total_archived_junit_records": len(l8) + len(l9) + len(lc) + len(l10),
            "unlinked_orphan_keys": orphans,
        },
        "marshmallow_9_overload_repaired_ids": sorted(r["pair_row_id"] for r in paired_v9 if fa10.yes(r["had_overload_in_v7"])),
        "click_all74_uniform_controlled_pager": {
            "total_exact_click_rows": len(click74_rows),
            "unique_controlled_trees": len(lc),
            "v8_uncontrolled_outcomes": dict(Counter(r["v8_uncontrolled_outcome"] for r in click74_rows)),
            "v10_uniform_controlled_outcomes": dict(Counter(r["v10_controlled_outcome"] for r in click74_rows)),
        },
        "v10_nested_tier_distributions": {
            "v10_mm_comparable_n": len(v10_comp),
            "v10_mm_pretest_n": len(v10_pretest),
            "v10_mm_rebuilt_n": len(v10_rebuilt),
            "v10_mm_exact_n": len(v10_exact),
            "v10_mm_fixes_n": len(v10_fx),
            "v10_mm_tiers_comparable": {str(k): v10_tiers_comp.get(k, 0) for k in range(1, 6)},
            "v10_mm_tiers_fixes": {str(k): v10_tiers_fx.get(k, 0) for k in range(1, 6)},
        },
        "v10_multimodule_pass_to_fail": {
            "total_cases": len(p2f_v10),
            "by_repo": dict(Counter(r["repo"] for r in p2f_v10)),
            "by_tier": {str(k): v for k, v in sorted(Counter(int(r["v10_nested_tier"]) for r in p2f_v10).items())},
            "line_admits": sum(fa10.yes(r["line_admit"]) for r in p2f_v10),
            "file_admits": sum(fa10.yes(r["file_admit"]) for r in p2f_v10),
            "method_only_admits": sum(fa10.yes(r["method_only_exploratory"]) for r in p2f_v10),
            "symmetric_hybrid_admits": sum(fa10.yes(r["symmetric_hybrid_admit"]) for r in p2f_v10),
        },
        "seeded_random_tie_sensitivity": {
            "k1_tier5_total": len(t5_k1),
            "k1_tier5_new_failures": t5_k1_nf,
            "prob_at_least_1_new_failure": round(exact_prob, 6),
        },
        "paired_intervals": {
            "seen9_trees_vs_file": paired_bootstrap_ci(seen9_exact, "symmetric_hybrid_admit", "file_admit", "patch"),
            "seen9_trees_vs_imports": paired_bootstrap_ci(seen9_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "seen9_fixes_vs_file": paired_bootstrap_ci(seen9_fx, "symmetric_hybrid_admit", "file_admit", "patch"),
            "seen9_fixes_vs_imports": paired_bootstrap_ci(seen9_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "seen9_fixes_vs_line": paired_bootstrap_ci(seen9_fx, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled12_v8_fixes_vs_file": paired_bootstrap_ci(core_fx_v8 + seen9_fx, "symmetric_hybrid_admit", "file_admit", "patch"),
            "pooled12_v8_fixes_vs_imports": paired_bootstrap_ci(core_fx_v8 + seen9_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "pooled12_v8_fixes_vs_line": paired_bootstrap_ci(core_fx_v8 + seen9_fx, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled12_click74_fixes_vs_imports": paired_bootstrap_ci(core_fx_74 + seen9_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "v9_4repo_trees_vs_line": paired_bootstrap_ci(v9_exact, "symmetric_hybrid_admit", "line_admit", "patch"),
            "v9_4repo_trees_vs_file": paired_bootstrap_ci(v9_exact, "symmetric_hybrid_admit", "file_admit", "patch"),
            "v9_4repo_trees_vs_imports": paired_bootstrap_ci(v9_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "v9_4repo_fixes_vs_line": paired_bootstrap_ci(v9_fx, "symmetric_hybrid_admit", "line_admit", "patch"),
            "v9_4repo_fixes_vs_file": paired_bootstrap_ci(v9_fx, "symmetric_hybrid_admit", "file_admit", "patch"),
            "v9_4repo_fixes_vs_imports": paired_bootstrap_ci(v9_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "v10_4repo_trees_vs_line": paired_bootstrap_ci(v10_exact, "symmetric_hybrid_admit", "line_admit", "patch"),
            "v10_4repo_trees_vs_file": paired_bootstrap_ci(v10_exact, "symmetric_hybrid_admit", "file_admit", "patch"),
            "v10_4repo_trees_vs_imports": paired_bootstrap_ci(v10_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "v10_4repo_fixes_vs_line": paired_bootstrap_ci(v10_fx, "symmetric_hybrid_admit", "line_admit", "patch"),
            "v10_4repo_fixes_vs_file": paired_bootstrap_ci(v10_fx, "symmetric_hybrid_admit", "file_admit", "patch"),
            "v10_4repo_fixes_vs_imports": paired_bootstrap_ci(v10_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "all20_trees_vs_line": paired_bootstrap_ci(all20_trees, "symmetric_hybrid_admit", "line_admit", "patch"),
            "all20_trees_vs_file": paired_bootstrap_ci(all20_trees, "symmetric_hybrid_admit", "file_admit", "patch"),
            "all20_trees_vs_imports": paired_bootstrap_ci(all20_trees, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "all20_click74_fixes_vs_line": paired_bootstrap_ci(all20_fx_74, "symmetric_hybrid_admit", "line_admit", "patch"),
            "all20_click74_fixes_vs_file": paired_bootstrap_ci(all20_fx_74, "symmetric_hybrid_admit", "file_admit", "patch"),
            "all20_click74_fixes_vs_imports": paired_bootstrap_ci(all20_fx_74, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
        },
        "traceback_localization_audit": tb_cascade,
    }

    (ROOT / "analysis/v10_audit_summary.json").write_text(json.dumps(summary_v10, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Rebuilt analysis/v10_audit_summary.json and 7 v10_tables CSVs cleanly.")


if __name__ == "__main__":
    main()
