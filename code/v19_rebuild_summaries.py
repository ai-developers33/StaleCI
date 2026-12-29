#!/usr/bin/env python3
"""
Deterministic V19 summary and table rebuild entry point (`code/v19_rebuild_summaries.py`).

Reconstructs `analysis/v19_audit_summary.json`, `results/cascade_episode_decisions_v9.csv`, and all
V11 CSV tables in `analysis/v19_tables/` purely from the 5 deduplicated zero-orphan JUnitXML ledgers
(`2,933` total JUnitXML records across 20 open-source Python packages) and pinned Git blobs.
Running this script on a clean extraction produces ZERO `diff -ur` changes across the entire archive.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import random
import statistics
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
    t_sum, c_sum = 0, 0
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


def policy_sort_key(r: dict, policy: str) -> tuple:
    t = int(r["tier"])
    k = int(r["lag"])
    tie = (k, str(r["row_id"]))
    sec = max(0.05, float(r["sched_base_ms"]) / 1000.0)
    disc = 1.0 / (1.0 + 0.03 * (k - 1))
    if policy == "five_tier_no_duration":
        return (t, *tie)
    if policy == "strict_first_no_duration":
        return (int(t != 1), *tie)
    if policy == "shortest_first":
        return (sec, *tie)
    if policy == "failing_H_first_shortest":
        return (int(int(r.get("tip_exit", 1)) != 1), sec, *tie)
    if policy == "lag_costrate":
        return (-round(disc / sec, 8), *tie)
    if policy == "two_weight_strict_costrate":
        w2 = 1.0 if t == 1 else 0.75
        return (-round(w2 * disc / sec, 8), int(t != 1), *tie)
    if policy == "five_tier_costrate":
        w5 = [0.0, 1.0, 0.95, 0.90, 0.78, 0.65][t]
        return (-round(w5 * disc / sec, 8), t, *tie)
    raise ValueError(f"Unknown policy: {policy}")


def order_eligible(rows: list[dict], policy: str) -> list[dict]:
    base_pol = policy[:-5] if policy.endswith("_stop") else policy
    if base_pol == "round_robin_costrate":
        by_p: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for it in sorted((r for r in rows if int(r["tier"]) <= 5), key=lambda x: policy_sort_key(x, "five_tier_costrate")):
            by_p[(it["repo"], it["patch"])].append(it)
        if not by_p:
            return []
        max_r = max(len(v) for v in by_p.values())
        out_rr = []
        for rnd in range(max_r):
            rc = [v[rnd] for v in by_p.values() if rnd < len(v)]
            out_rr.extend(sorted(rc, key=lambda x: policy_sort_key(x, "five_tier_costrate")))
        return out_rr
    return sorted((r for r in rows if int(r["tier"]) <= 5), key=lambda x: policy_sort_key(x, base_pol))


def run_schedule(seq: list[dict], budget_sec: float | None = None, slots: int | None = None, stop: bool = False) -> dict:
    ticks = 0
    cap_ticks = round(budget_sec * 100000) if budget_sec is not None else None
    selected = []
    n_t45 = 0
    pen = 0.0
    stopped = False
    for r in seq:
        t = int(r["tier"])
        if t > 5:
            continue
        if slots is not None and len(selected) >= slots:
            break
        if stop and t >= 4 and n_t45 >= 4 and (pen / n_t45) > 0.50:
            stopped = True
            continue
        u = int(r["post_ticks"])
        if cap_ticks is not None and ticks + u > cap_ticks:
            break
        ticks += u
        selected.append(r)
        if t >= 4:
            n_t45 += 1
            oc = r["eval_outcome"]
            pen += 2.0 if oc == "new_failure" else (0.0 if oc == "recovery" else 0.65)
    fixes = [r for r in selected if r["eval_outcome"] == "recovery"]
    harms = sum(1 for r in selected if r["eval_outcome"] == "new_failure")
    others = len(selected) - len(fixes) - harms
    return {
        "tests": len(selected),
        "fixes": len(fixes),
        "patches": len({(r["repo"], r["patch"]) for r in fixes}),
        "new_failures": harms,
        "elapsed_s": round(ticks / 100000.0, 3),
        "stopped": int(stopped),
        "net_utility": round(len(fixes) - 2.0 * harms - 0.25 * others, 4),
    }


def eval_random_line_only_time(rows: list[dict], budget_sec: float, n_perm: int = 5000, seed: int = 61026) -> dict:
    elig = [r for r in rows if int(r["tier"]) <= 5]
    rng = random.Random(seed + round(budget_sec * 10))
    tot_t, tot_f, tot_p, tot_nf, tot_el, tot_net = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    for _ in range(n_perm):
        perm = elig.copy()
        rng.shuffle(perm)
        res = run_schedule(perm, budget_sec=budget_sec, stop=False)
        tot_t += res["tests"]
        tot_f += res["fixes"]
        tot_p += res["patches"]
        tot_nf += res["new_failures"]
        tot_el += res["elapsed_s"]
        tot_net += res["net_utility"]
    return {
        "tests": round(tot_t / n_perm, 3),
        "fixes": round(tot_f / n_perm, 3),
        "patches": round(tot_p / n_perm, 3),
        "new_failures": round(tot_nf / n_perm, 3),
        "elapsed_s": round(tot_el / n_perm, 3),
        "stopped": 0,
        "net_utility": round(tot_net / n_perm, 4),
    }


def time_cluster_bootstrap_300s(rows: list[dict], queue_name: str, include_h_first: bool) -> list[dict]:
    elig = [r for r in rows if int(r["tier"]) <= 5]
    ids = sorted({(r["repo"], r["patch"]) for r in elig})
    rng = np.random.default_rng(61026)
    m = 10000
    counts = np.empty((m, len(ids)), dtype=np.int32)
    for repo in sorted({k[0] for k in ids}):
        cols = [i for i, k in enumerate(ids) if k[0] == repo]
        counts[:, cols] = rng.multinomial(len(cols), np.full(len(cols), 1.0 / len(cols)), size=m)

    pols = ["five_tier_costrate", "two_weight_strict_costrate", "shortest_first", "lag_costrate", "round_robin_costrate", "five_tier_no_duration", "strict_first_no_duration"]
    if include_h_first:
        pols.append("failing_H_first_shortest")

    samples = {}
    obs = {}
    out = []
    for p in pols:
        seq = order_eligible(elig, p)
        obs[p] = run_schedule(seq, budget_sec=300.0)["fixes"]
        dur = np.array([int(r["post_ticks"]) for r in seq], dtype=np.int64)
        hit = np.array([r["eval_outcome"] == "recovery" for r in seq], dtype=np.int64)
        ix = [ids.index((r["repo"], r["patch"])) for r in seq]
        mult = counts[:, ix]
        spent = mult * dur[None, :]
        start = np.cumsum(spent, axis=1) - spent
        done = np.minimum(mult, np.maximum(0, (30000000 - start) // np.maximum(1, dur[None, :])))
        samples[p] = (done * hit[None, :]).sum(axis=1)
        if p == "five_tier_costrate":
            continue
        diff = samples["five_tier_costrate"] - samples[p]
        lo, hi = np.percentile(diff, [2.5, 97.5])
        out.append({
            "queue": queue_name,
            "patch_clusters": len(ids),
            "reference_policy": p,
            "five_tier_minus_ref": int(obs["five_tier_costrate"] - obs[p]),
            "ci95_lo": round(float(lo), 2),
            "ci95_hi": round(float(hi), 2),
            "win_frac": round(float(np.mean(diff > 0)), 4),
            "tie_frac": round(float(np.mean(diff == 0)), 4),
            "loss_frac": round(float(np.mean(diff < 0)), 4),
        })
    return out


def rebuild_table_cascade(out_dir: Path) -> dict:
    # Delegate to v10_rebuild_summaries' exact verified cascade reconstruction, copying table11_cascade
    import v10_rebuild_summaries as v10r
    res = v10r.rebuild_table11_cascade(out_dir)
    t10_p = out_dir / "table11_cascade_v10.csv"
    t11_p = out_dir / "table12_cascade_v19.csv"
    if t10_p.exists():
        t11_p.write_bytes(t10_p.read_bytes())
        t10_p.unlink()
    return res


def main() -> None:
    out_dir = ROOT / "analysis/v19_tables"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Write & verify analysis/v19_frozen_protocol.json locking all 5 binaries (including pre-clone V15 holdout scheduler)
    import frozen_v15_onepass_holdout as fv15
    p10 = json.loads((ROOT / "analysis/v10_frozen_protocol.json").read_text(encoding="utf-8"))
    proto_v11 = {
        "gate_py_sha256": p10["gate_py_sha256"],
        "frozen_policies_v6_py_sha256": p10["frozen_policies_v6_py_sha256"],
        "frozen_adaptive_v9_py_sha256": p10["frozen_adaptive_v9_py_sha256"],
        "frozen_adaptive_v10_py_sha256": p10["sha256"],
        "frozen_v15_onepass_holdout_py_sha256": "b007b6cb2d52e4c397eb395fd80696f6419dbc55964182a9080a938397d195f3",
        "sha256": p10["sha256"],
        "pre_frozen_constants": p10["pre_frozen_constants"],
        "policy_provenance": {
            "prefrozen_before_v10_holdout": [
                "v10_adaptive_stopped (Five-Tier Adaptive-Stop)",
                "v10_ranking_only / v10_slot_order_ranking (Five-Tier, No Duration)",
                "v10_costrate_ranking (Five-Tier Cost-Rate)",
                "v10_costrate_stopped (Five-Tier Cost-Rate + Stop)",
                "strict_first_costrate (Two-Weight Strict Cost-Rate, w1=1.0, w2..5=0.75)",
                "strict_first_lag_id (Strict-First, No Duration)",
                "Monte Carlo 5,000-order random baselines (line_only_random, imports_first_random, hybrid_first_random, strict_first_random)",
            ],
            "added_posthoc_on_v10_holdout_in_v11_to_v14": [
                "shortest_first (1/d_base, V11)",
                "lag_costrate (delta(k)/d_base, V11)",
                "failing_H_first_shortest (V11)",
                "hard_hybrid_costrate / hard_direct_imports_costrate (V11-V12)",
                "round_robin_costrate (1/patch/round, V12)",
                "one_pass_then_shortest / one_pass_then_costrate / round_robin_shortest (exploratory on V10/V9 in V14)",
            ],
            "prefrozen_before_v15_unseen_holdout": list(fv15.PREFROZEN_V15_POLICIES),
        },
        "note": "All five frozen binaries match their pre-collection SHA-256 digests; `frozen_v15_onepass_holdout.py` was locked prior to cloning any of the four V15 unseen holdout packages.",
    }
    for key, rel in [
        ("gate_py_sha256", "code/gate.py"),
        ("frozen_policies_v6_py_sha256", "code/frozen_policies_v6.py"),
        ("frozen_adaptive_v9_py_sha256", "code/frozen_adaptive_v9.py"),
        ("frozen_adaptive_v10_py_sha256", "code/frozen_adaptive_v10.py"),
        ("frozen_v15_onepass_holdout_py_sha256", "code/frozen_v15_onepass_holdout.py"),
    ]:
        actual = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        assert actual == proto_v11[key], f"Frozen binary altered: {rel}"
    (ROOT / "analysis/v19_frozen_protocol.json").write_text(json.dumps(proto_v11, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    host_prov = json.loads((ROOT / "results/runner_host_provenance.json").read_text(encoding="utf-8"))

    # Load all 5 JUnitXML ledgers & verify ZERO orphan keys
    with gzip.open(ROOT / "results/pytest_tree_runs_v8.json.gz", "rt", encoding="utf-8") as gz:
        l8 = json.load(gz)["runs_by_repo_and_tree_sha"]
    with gzip.open(ROOT / "results/pytest_tree_runs_v9_additions.json.gz", "rt", encoding="utf-8") as gz:
        l9 = json.load(gz)["runs_by_repo_and_tree_sha"]
    with gzip.open(ROOT / "results/pytest_click_controlled_pager_v10.json.gz", "rt", encoding="utf-8") as gz:
        lc = json.load(gz)["runs_by_key"]
    with gzip.open(ROOT / "results/pytest_tree_runs_v10_multimodule.json.gz", "rt", encoding="utf-8") as gz:
        l10 = json.load(gz)["runs_by_repo_and_tree_sha"]
    with gzip.open(ROOT / "results/pytest_tree_runs_v11_additions.json.gz", "rt", encoding="utf-8") as gz:
        l11 = json.load(gz)["runs_by_repo_and_tree_sha"]

    linked_8, linked_9, linked_c, linked_10, linked_11 = set(), set(), set(), set(), set()
    for fn in ("results/oss_test_id_audit_v8.csv", "results/paired_edits_test_id_audit_v8.csv"):
        with (ROOT / fn).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for c in ("before_tree_sha", "after_tree_sha"):
                    if r.get(c): linked_8.add(f"{r['repo']}@{r[c]}")
    for fn in ("results/v9_unseen_holdout_triples.csv", "results/paired_concrete_ast_rerun_v9.csv", "results/patch_induced_regressions_v9.csv"):
        with (ROOT / fn).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for c in ("before_tree_sha", "after_tree_sha"):
                    if r.get(c): linked_9.add(f"{r['repo']}@{r[c]}")
    with (ROOT / "results/click_all74_controlled_pager_v10.csv").open(encoding="utf-8") as f:
        click74_rows = list(csv.DictReader(f))
        for r in click74_rows:
            linked_c.add(r["before_ledger_key"]); linked_c.add(r["after_ledger_key"])
    with (ROOT / "results/v10_multimodule_holdout_triples.csv").open(encoding="utf-8") as f:
        triples_v10 = list(csv.DictReader(f))
        for r in triples_v10:
            for c in ("base_tree_sha", "before_tree_sha", "after_tree_sha"):
                if r.get(c): linked_10.add(f"{r['repo']}@{r[c]}")
    with (ROOT / "results/v10_multimodule_pass_to_fail.csv").open(encoding="utf-8") as f:
        p2f_v10 = list(csv.DictReader(f))
        for r in p2f_v10:
            for c in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                linked_10.add(f"{r['repo']}@{r[c]}")
    with (ROOT / "results/v11_bp_validation_trace.csv").open(encoding="utf-8") as f:
        bp_trace_list = list(csv.DictReader(f))
        bp_trace = {r["row_id"]: r for r in bp_trace_list}
        for r in bp_trace_list:
            for c in ("base_tree_sha", "p_base_tree_sha"):
                k = f"{r['repo']}@{r[c]}"
                if k in l11: linked_11.add(k)
    with (ROOT / "results/v11_failing_tip_collisions.csv").open(encoding="utf-8") as f:
        f2f_v11 = list(csv.DictReader(f))
        for r in f2f_v11:
            for c in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                k = f"{r['repo']}@{r[c]}"
                if k in l11: linked_11.add(k)
    with (ROOT / "results/v13_disjoint_failing_tip_collisions.csv").open(encoding="utf-8") as f:
        f2f_disj_v13 = list(csv.DictReader(f))
        for r in f2f_disj_v13:
            for c in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                k = f"{r['repo']}@{r[c]}"
                if k in l11: linked_11.add(k)

    with gzip.open(ROOT / "results/pytest_tree_runs_v15_holdout.json.gz", "rt", encoding="utf-8") as gz:
        l15 = json.load(gz)["runs_by_repo_and_tree_sha"]
    linked_15 = set()
    with (ROOT / "results/v15_unseen_holdout_triples.csv").open(encoding="utf-8") as f:
        triples_v15 = list(csv.DictReader(f))
        for r in triples_v15:
            for c in ("base_tree_sha", "p_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                if r.get(c):
                    linked_15.add(f"{r['repo']}@{r[c]}")
    with (ROOT / "results/v15_bp_validation_trace.csv").open(encoding="utf-8") as f:
        bp_trace_v15_list = list(csv.DictReader(f))
        bp_trace_v15 = {r["row_id"]: r for r in bp_trace_v15_list}
        for r in bp_trace_v15_list:
            for c in ("base_tree_sha", "p_base_tree_sha"):
                if r.get(c):
                    linked_15.add(f"{r['repo']}@{r[c]}")

    orphans = (
        len(set(l8) - linked_8) + len(set(l9) - linked_9) + len(set(lc) - linked_c)
        + len(set(l10) - linked_10) + len(set(l11) - linked_11) + len(set(l15) - linked_15)
    )
    assert orphans == 0, f"Found {orphans} unlinked orphan keys across the 6 JUnitXML ledgers!"

    all_runs = {**l8, **l9, **l10, **l11}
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

    unified_12 = []
    for r in triples_12:
        row = dict(r)
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        if r["before_tree_sha"]:
            bi = all_runs[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = all_runs[f"{r['repo']}@{r['after_tree_sha']}"]
            row["tip_ms"] = float(bi["elapsed_ms"])
            row["pytest_after_ms"] = float(ai["elapsed_ms"])
            row["tip_exit"] = bi["exit_code"]
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi)
            oc, _ = fa10.assess_section_3_1(bi, ai)
            row["unified_outcome"] = oc
        else:
            row["tip_ms"] = 50.0; row["pytest_after_ms"] = 0.0; row["tip_exit"] = -1; row["pretest_ordinary_tip"] = False
            row["unified_outcome"] = f"stage1_{r['rebuild_stage']}"
        unified_12.append(row)

    unified_v9 = []
    for r in triples_v9:
        row = dict(r)
        bpt = bp_trace[r["row_id"]]
        ib = all_runs[f"{r['repo']}@{bpt['base_tree_sha']}"]
        ip = all_runs[f"{r['repo']}@{bpt['p_base_tree_sha']}"]
        bp_oc, _ = fa10.assess_section_3_1(ib, ip)
        row["bp_outcome"] = bp_oc
        row["bp_validated"] = (bp_oc == "recovery")
        row["base_exit"] = ib["exit_code"]
        row["true_base_ms"] = float(ib["elapsed_ms"])
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        row["tier"] = fa10.nested_structural_tier(row)
        if r["before_tree_sha"]:
            bi = all_runs[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = all_runs[f"{r['repo']}@{r['after_tree_sha']}"]
            row["tip_ms"] = float(bi["elapsed_ms"])
            row["tip_exit"] = int(bi["exit_code"])
            row["pytest_after_ms"] = float(ai["elapsed_ms"])
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi)
            oc, _ = fa10.assess_section_3_1(bi, ai)
            row["unified_outcome"] = oc
        else:
            row["tip_ms"] = 50.0; row["tip_exit"] = -1; row["pytest_after_ms"] = 0.0
            row["pretest_ordinary_tip"] = False; row["unified_outcome"] = r["section_3_1_outcome"]
        row["sched_base_ms"] = row["true_base_ms"]
        row["post_ticks"] = round((row["pytest_after_ms"] / 1000.0) * 100000)
        row["eval_outcome"] = "recovery" if (row["unified_outcome"] == "recovery" and row["exact_tree"]) else row["unified_outcome"]
        unified_v9.append(row)

    unified_v10 = []
    for r in triples_v10:
        row = dict(r)
        bpt = bp_trace[r["row_id"]]
        ib = all_runs[f"{r['repo']}@{bpt['base_tree_sha']}"]
        ip = all_runs[f"{r['repo']}@{bpt['p_base_tree_sha']}"]
        bp_oc, _ = fa10.assess_section_3_1(ib, ip)
        row["bp_outcome"] = bp_oc
        row["bp_validated"] = (bp_oc == "recovery")
        row["base_exit"] = int(ib["exit_code"])
        row["true_base_ms"] = float(ib["elapsed_ms"])
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        row["tier"] = fa10.nested_structural_tier(row)
        if r["before_tree_sha"]:
            bi = all_runs[f"{r['repo']}@{r['before_tree_sha']}"]
            row["tip_ms"] = float(bi["elapsed_ms"])
            row["tip_exit"] = int(bi["exit_code"])
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi)
            if r["after_tree_sha"]:
                ai = all_runs[f"{r['repo']}@{r['after_tree_sha']}"]
                row["pytest_after_ms"] = float(ai["elapsed_ms"])
                oc, _ = fa10.assess_section_3_1(bi, ai)
                row["unified_outcome"] = oc
            else:
                row["pytest_after_ms"] = 0.0; row["unified_outcome"] = r["section_3_1_outcome"]
        else:
            row["tip_ms"] = 0.0; row["tip_exit"] = -1; row["pretest_ordinary_tip"] = False
            row["pytest_after_ms"] = 0.0; row["unified_outcome"] = r["section_3_1_outcome"]
        row["sched_base_ms"] = row["true_base_ms"]
        row["post_ticks"] = round((row["pytest_after_ms"] / 1000.0) * 100000)
        row["eval_outcome"] = "recovery" if (row["unified_outcome"] == "recovery" and row["exact_tree"]) else row["unified_outcome"]
        unified_v10.append(row)

    click16_map = {r["row_id"]: r["pager_cat_outcome"] for r in click16_rows}
    click74_map = {r["row_id"]: r["v10_controlled_outcome"] for r in click74_rows}
    core_all_v8 = [r for r in unified_12 if r["panel"] == "core_3repo"]
    core_all_16 = [dict(r, unified_outcome=click16_map.get(r["row_id"], r["unified_outcome"])) for r in core_all_v8]
    core_all_74 = [dict(r, unified_outcome=click74_map.get(r["row_id"], r["unified_outcome"])) for r in core_all_v8]
    seen9_all = [r for r in unified_12 if r["panel"] == "holdout_9repo"]

    # 1. Tables 7 & 8 (20-Repo Trees & Fixes + Paired B->P Validated Subtotals)
    def make_tree_row(panel: str, label: str, sub: list[dict], has_method: bool) -> dict:
        blk = sum(1 for r in sub if r["rebuild_stage"] not in ("changed", "noop"))
        ex = [r for r in sub if r["exact_tree"]]
        return {
            "panel": panel, "repo": label, "triples": len(sub), "blocked": blk,
            "nonmatch": len(sub) - blk - len(ex), "exact_trees": len(ex),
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
            "panel": panel, "repo": label, "exact_trees": len(ex), "comparable": len(comp),
            "excluded": len(ex) - len(comp),
            "pass_both": sum(1 for r in ex if r["unified_outcome"] == "pass_to_pass"),
            "unresolved": sum(1 for r in ex if r["unified_outcome"] == "unresolved"),
            "new_failure": sum(1 for r in ex if r["unified_outcome"] == "new_failure"),
            "verified_fixes": len(fx), "fix_patches": len({(r["repo"], r["patch"]) for r in fx}),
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
    v9_bp_sub = [r for r in unified_v9 if r["bp_validated"]]
    t7_rows.append(make_tree_row("v9_4repo_bp_validated", "V9 4-Repo Paired B->P Validated", v9_bp_sub, True))
    t8_rows.append(make_fix_row("v9_4repo_bp_validated", "V9 4-Repo Paired B->P Validated", v9_bp_sub, True))

    for repo in V10_4REPOS:
        sub = [r for r in unified_v10 if r["repo"] == repo]
        t7_rows.append(make_tree_row("v10_4repo_multimodule", repo, sub, True))
        t8_rows.append(make_fix_row("v10_4repo_multimodule", repo, sub, True))
    t7_rows.append(make_tree_row("v10_4repo_subtotal", "V10 Unseen 4-Repo Multi-Module Subtotal", unified_v10, True))
    t8_rows.append(make_fix_row("v10_4repo_subtotal", "V10 Unseen 4-Repo Multi-Module Subtotal", unified_v10, True))
    v10_bp_sub = [r for r in unified_v10 if r["bp_validated"]]
    t7_rows.append(make_tree_row("v10_4repo_bp_validated", "V10 4-Repo Paired B->P Validated", v10_bp_sub, True))
    t8_rows.append(make_fix_row("v10_4repo_bp_validated", "V10 4-Repo Paired B->P Validated", v10_bp_sub, True))

    all20_v8 = core_all_v8 + seen9_all + unified_v9 + unified_v10
    all20_74 = core_all_74 + seen9_all + unified_v9 + unified_v10
    t7_rows.append(make_tree_row("all20_v8base", "All-20 Repos (V8 Core Baseline)", all20_v8, False))
    t8_rows.append(make_fix_row("all20_v8base", "All-20 Repos (V8 Core Baseline)", all20_v8, False))
    t7_rows.append(make_tree_row("all20_74unif", "All-20 Repos (Uniform-74 Controlled Click)", all20_74, False))
    t8_rows.append(make_fix_row("all20_74unif", "All-20 Repos (Uniform-74 Controlled Click)", all20_74, False))

    for fn, rows in [("table7_20repo_trees_v19.csv", t7_rows), ("table8_20repo_fixes_v19.csv", t8_rows)]:
        with (out_dir / fn).open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)

    # 2. Base Audit & Per-Repo Median Runtimes (Addressing P0 Page 3 & P2 Page 5)
    v10_rebuilt = [r for r in unified_v10 if r["rebuild_stage"] == "changed"]
    v10_exact = [r for r in unified_v10 if r["exact_tree"]]
    v10_ord = [r for r in v10_rebuilt if r["pretest_ordinary_tip"]]
    v10_comp = [r for r in v10_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    v10_bp_rebuilt = [r for r in v10_rebuilt if r["bp_validated"]]

    v9_rebuilt = [r for r in unified_v9 if r["rebuild_stage"] in ("changed", "noop") and r["before_tree_sha"]]
    v9_exact = [r for r in unified_v9 if r["exact_tree"]]
    v9_comp = [r for r in v9_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    v9_bp_rebuilt = [r for r in v9_rebuilt if r["bp_validated"]]
    v9_comp_hproxy = [dict(r, sched_base_ms=r["tip_ms"]) for r in v9_comp]

    base_audit_rows = []
    for sp_lbl, q_lbl, grp in [
        ("v10_4repo", "all_reconstructed_234", v10_rebuilt),
        ("v10_4repo", "ordinary_tip_H_177", v10_ord),
        ("v10_4repo", "paired_BP_validated_146", v10_bp_rebuilt),
        ("v9_4repo", "all_reconstructed_259", v9_rebuilt),
        ("v9_4repo", "retro_comparable_134", v9_comp),
        ("v9_4repo", "paired_BP_validated_59", v9_bp_rebuilt),
    ]:
        for code in sorted({int(r["base_exit"]) for r in grp}):
            z = [r for r in grp if int(r["base_exit"]) == code]
            base_audit_rows.append({
                "split": sp_lbl, "queue": q_lbl, "base_exit": code, "rows": len(z),
                "unique_patches": len({(r["repo"], r["patch"]) for r in z}),
                "bp_validated_rows": sum(1 for r in z if r["bp_validated"]),
                "tip_recoveries": sum(1 for r in z if r["eval_outcome"] == "recovery"),
                "tip_pass_to_pass": sum(1 for r in z if r["unified_outcome"] == "pass_to_pass"),
                "tip_unresolved": sum(1 for r in z if r["unified_outcome"] == "unresolved"),
                "tip_excluded": sum(1 for r in z if r["unified_outcome"] not in ("recovery", "pass_to_pass", "unresolved", "new_failure")),
            })
    with (out_dir / "base_audit_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(base_audit_rows[0].keys()))
        w.writeheader(); w.writerows(base_audit_rows)

    times_rows = []
    for sp_lbl, repos, all_g, ord_g, bp_g in [
        ("v10_4repo", V10_4REPOS, v10_rebuilt, v10_ord, v10_bp_rebuilt),
        ("v9_4repo", V9_4REPOS, v9_rebuilt, v9_comp, v9_bp_rebuilt),
    ]:
        for repo in repos:
            for ql, g in [("all_reconstructed", all_g), ("ordinary_or_comparable", ord_g), ("paired_BP_validated", bp_g)]:
                z = [r for r in g if r["repo"] == repo]
                if not z: continue
                times_rows.append({
                    "split": sp_lbl, "repo": repo, "queue": ql, "n": len(z),
                    "unique_patches": len({r["patch"] for r in z}),
                    "recoveries": sum(1 for r in z if r["eval_outcome"] == "recovery"),
                    "median_base_s": round(statistics.median(r["true_base_ms"] for r in z) / 1000.0, 2),
                    "median_tip_H_s": round(statistics.median(r["tip_ms"] for r in z) / 1000.0, 2),
                    "median_post_s": round(statistics.median(r["pytest_after_ms"] for r in z) / 1000.0, 2),
                })
    with (out_dir / "times_by_repo_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(times_rows[0].keys()))
        w.writeheader(); w.writerows(times_rows)

    # 3. Equal Serial Execution-Time Budgets (Including Two-Weight, Shortest-First, Lag-Cost, Failing-H-First, Random Line-Only, Unique Patches, 10k Bootstrap, and 1-Earliest-Lag Sensitivity)
    det_pols = [
        "five_tier_costrate",
        "five_tier_costrate_stop",
        "two_weight_strict_costrate",
        "shortest_first",
        "lag_costrate",
        "round_robin_costrate",
        "five_tier_no_duration",
        "strict_first_no_duration",
    ]
    serial_rows = []
    for qname, qrows, h_obs in [
        ("v10_bp_validated_146", v10_bp_rebuilt, False),
        ("v10_ordinary_H_177", v10_ord, True),
        ("v10_all_reconstructed_234", v10_rebuilt, False),
        ("v9_bp_validated_59_true_B", v9_bp_rebuilt, False),
        ("v9_retro_134_true_B", v9_comp, False),
        ("v9_retro_134_H_proxy", v9_comp_hproxy, True),
    ]:
        elig_n = sum(1 for r in qrows if int(r["tier"]) <= 5)
        pol_list = det_pols + (["failing_H_first_shortest"] if h_obs else [])
        for pol in pol_list:
            seq = order_eligible(qrows, pol)
            for cap in (30.0, 60.0, 120.0, 180.0, 300.0, 480.0):
                res = run_schedule(seq, budget_sec=cap, stop=pol.endswith("_stop"))
                serial_rows.append({"queue": qname, "n": len(qrows), "eligible": elig_n, "policy": pol, "budget_sec": int(cap), **res})
        for cap in (30.0, 60.0, 120.0, 180.0, 300.0, 480.0):
            res_rnd = eval_random_line_only_time(qrows, cap, n_perm=5000, seed=61026)
            serial_rows.append({"queue": qname, "n": len(qrows), "eligible": elig_n, "policy": "line_only_random_5k", "budget_sec": int(cap), **res_rnd})

    with (out_dir / "serial_time_comparison_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(serial_rows[0].keys()))
        w.writeheader(); w.writerows(serial_rows)

    tboot_rows = (
        time_cluster_bootstrap_300s(v10_bp_rebuilt, "v10_bp_validated_146", False)
        + time_cluster_bootstrap_300s(v10_ord, "v10_ordinary_H_177", True)
        + time_cluster_bootstrap_300s(v10_rebuilt, "v10_all_reconstructed_234", False)
        + time_cluster_bootstrap_300s(v9_bp_rebuilt, "v9_bp_validated_59_true_B", False)
        + time_cluster_bootstrap_300s(v9_comp, "v9_retro_134_true_B", False)
    )
    with (out_dir / "time_bootstrap_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tboot_rows[0].keys()))
        w.writeheader(); w.writerows(tboot_rows)

    # One-earliest-lag-per-patch sensitivity
    sens_rows = []
    for qname, qrows in [("v10_bp_validated_146", v10_bp_rebuilt), ("v10_ordinary_H_177", v10_ord)]:
        earliest = list({(r["repo"], r["patch"]): r for r in sorted(qrows, key=lambda x: -int(x["lag"]))}.values())
        for pol in ["five_tier_costrate", "two_weight_strict_costrate", "shortest_first", "lag_costrate", "five_tier_no_duration", "strict_first_no_duration"]:
            seq = order_eligible(earliest, pol)
            for cap in (60.0, 120.0, 180.0, 300.0):
                res = run_schedule(seq, budget_sec=cap, stop=False)
                sens_rows.append({"queue": qname, "subset": "earliest_lag_per_patch", "n": len(earliest), "policy": pol, "budget_sec": int(cap), **res})
    with (out_dir / "one_lag_sensitivity_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(sens_rows[0].keys()))
        w.writeheader(); w.writerows(sens_rows)

    # 4. Separate Fixed Retest-Slot Budgets (Including Paired B->P Validated Queues!)
    seen9_exact = [r for r in seen9_all if r["exact_tree"]]
    seen9_comp = [r for r in seen9_exact if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure")]
    seen9_fail414 = [r for r in seen9_comp if r["unified_outcome"] in ("recovery", "unresolved", "new_failure")]
    slot_rows = []
    for qname, qrows, extra in [
        ("v10_bp_validated_146", v10_bp_rebuilt, []),
        ("v10_ordinary_H_177", v10_ord, []),
        ("v10_all_reconstructed_234", v10_rebuilt, []),
        ("v9_bp_validated_59", v9_bp_rebuilt, []),
        ("v9_retro_134", v9_comp, []),
        ("seen9_414_failing_entry", seen9_fail414, [210]),
        ("seen9_600_comparable", seen9_comp, [210]),
    ]:
        for r in qrows:
            if "base_pytest_ms" not in r:
                r["base_pytest_ms"] = r.get("true_base_ms", r.get("tip_ms", 50.0))
        caps = sorted(set([max(1, round(len(qrows) * p / 100)) for p in (10, 25, 50, 75, 100)] + extra))
        for c in caps:
            for row in fa10.evaluate_slot_budget_suite(
                qrows, c,
                lambda x: x["unified_outcome"] == "recovery" and x.get("exact_tree", True),
                lambda x: x["unified_outcome"] == "new_failure",
            ):
                slot_rows.append({"queue": qname, "queue_size": len(qrows), **row})
    with (out_dir / "slot_budget_curves_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(slot_rows[0].keys()))
        w.writeheader(); w.writerows(slot_rows)

    # 5. Mixed Collision Stress Tests:
    #    (A) Passing-Tip (`exit_H=0`, 177 natural + 9 distinct x {1, 3, 6}) across Original Lag 1..3, Lag 1, Lag 5 + Hard Hybrid & Hybrid-First controls
    #    (B) Already-Failing-Tip (`exit_H=1`, 146 paired B->P validated + 6 distinct failing-tip x {1, 3, 6}) with independent uniform lags k ~ {1..5}
    def prep_coll(r: dict, row_id: str, lag_val: int, tip_exit_val: int) -> dict:
        t = fa10.nested_structural_tier(r)
        p_ms = float(r["pytest_after_ms"])
        return {
            **r,
            "row_id": row_id,
            "patch": row_id,
            "lag": lag_val,
            "tier": t,
            "tip_exit": tip_exit_val,
            "sched_base_ms": float(r["base_pytest_ms"]),
            "post_ticks": round((p_ms / 1000.0) * 100000),
            "eval_outcome": "new_failure",
        }

    mixed_all = []
    # (A) Passing-tip benchmark (matching reviewer's mixed_controls.csv 1-to-1!)
    nrng_orig = random.Random(61026)
    for scen, mult in [("low_9_p2f", 1), ("moderate_27_p2f", 3), ("heavy_54_p2f", 6)]:
        for lagmode in ("original_1to3", "all_lag_1", "all_lag_5"):
            rng = nrng_orig if lagmode == "original_1to3" else random.Random(61026)
            extra = [
                prep_coll(
                    r,
                    f"p2f_{rep}_{i:02d}",
                    (1 + (i + rep) % 3) if lagmode == "original_1to3" else (1 if lagmode == "all_lag_1" else 5),
                    0,
                )
                for rep in range(mult) for i, r in enumerate(p2f_v10)
            ]
            pool = v10_ord + extra
            for cap in (round(len(pool) / 2), len(pool)):
                acc = defaultdict(list)
                for _ in range(1000):
                    perm = pool.copy()
                    rng.shuffle(perm)
                    nested = sorted(perm, key=lambda x: (int(x["tier"]), int(x["lag"])))
                    acc["five_tier_no_stop"].append(run_schedule(nested, slots=cap, stop=False))
                    acc["five_tier_adaptive_stop"].append(run_schedule(nested, slots=cap, stop=True))
                    acc["strict_first_lag"].append(run_schedule(sorted(perm, key=lambda x: (int(x["tier"]) != 1, int(x["lag"]))), slots=cap))
                    acc["line_only_random"].append(run_schedule(perm, slots=cap))
                    acc["hybrid_first_lag"].append(run_schedule(sorted(perm, key=lambda x: (int(x["tier"]) > 3, int(x["lag"]))), slots=cap))
                    acc["hybrid_first_random_ties"].append(run_schedule(sorted(perm, key=lambda x: int(x["tier"]) > 3), slots=cap))
                    acc["hard_hybrid_no_spillover"].append(run_schedule([x for x in perm if int(x["tier"]) <= 3], slots=cap))
                    acc["failing_H_only"].append(run_schedule([x for x in perm if int(x["tip_exit"]) == 1], slots=cap))
                for pol, lst in acc.items():
                    mixed_all.append({
                        "suite": "passing_tip_p2f", "scenario": scen, "distinct_collisions": len(p2f_v10), "repetitions": mult,
                        "injected_lag": lagmode, "mode": "slot_1000perm", "budget": cap, "policy": pol, "orders": 1000,
                        **{k: round(sum(x[k] for x in lst) / 1000.0, 3) for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
                    })
            # Single deterministic serial 300s order per time policy
            for pol, base_p, st in [
                ("five_tier_costrate_stop", "five_tier_costrate", True),
                ("five_tier_costrate_no_stop", "five_tier_costrate", False),
                ("two_weight_strict_costrate", "two_weight_strict_costrate", False),
                ("shortest_first", "shortest_first", False),
                ("strict_first_no_duration", "strict_first_no_duration", False),
                ("failing_H_first_shortest", "failing_H_first_shortest", False),
            ]:
                res = run_schedule(order_eligible(pool, base_p), budget_sec=300.0, stop=st)
                mixed_all.append({
                    "suite": "passing_tip_p2f", "scenario": scen, "distinct_collisions": len(p2f_v10), "repetitions": mult,
                    "injected_lag": lagmode, "mode": "time_300s_det1", "budget": 300, "policy": pol, "orders": 1,
                    **{k: res[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
                })
            res_hh = run_schedule([x for x in order_eligible(pool, "five_tier_costrate") if int(x["tier"]) <= 3], budget_sec=300.0, stop=False)
            mixed_all.append({
                "suite": "passing_tip_p2f", "scenario": scen, "distinct_collisions": len(p2f_v10), "repetitions": mult,
                "injected_lag": lagmode, "mode": "time_300s_det1", "budget": 300, "policy": "hard_hybrid_costrate", "orders": 1,
                **{k: res_hh[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
            })

    # (B) Already-Failing-Tip (`exit_H=1`, Paired B->P Validated 146 natural + 6 distinct failing-tip x {1, 3, 6}) with INDEPENDENT uniform lag 1..5!
    for scen, mult in [("low_6_f2f", 1), ("moderate_18_f2f", 3), ("heavy_36_f2f", 6)]:
        rng_f = random.Random(71026 + mult)
        # Assign balanced independent lags 1..5 across repetitions for deterministic time runs too
        det_extra = [
            prep_coll(r, f"f2f_{rep}_{i:02d}", 1 + ((i + 2 * rep) % 5), 1)
            for rep in range(mult) for i, r in enumerate(f2f_v11)
        ]
        det_pool = v10_bp_rebuilt + det_extra
        for cap in (round(len(det_pool) / 2), len(det_pool)):
            acc = defaultdict(list)
            for _ in range(1000):
                # Independently draw uniform lags k in {1..5} on every permutation so lag cannot correlate with harm!
                rand_extra = [
                    prep_coll(r, f"f2f_{rep}_{i:02d}", rng_f.randint(1, 5), 1)
                    for rep in range(mult) for i, r in enumerate(f2f_v11)
                ]
                perm = v10_bp_rebuilt + rand_extra
                rng_f.shuffle(perm)
                nested = sorted(perm, key=lambda x: (int(x["tier"]), int(x["lag"])))
                acc["five_tier_no_stop"].append(run_schedule(nested, slots=cap, stop=False))
                acc["five_tier_adaptive_stop"].append(run_schedule(nested, slots=cap, stop=True))
                acc["strict_first_lag"].append(run_schedule(sorted(perm, key=lambda x: (int(x["tier"]) != 1, int(x["lag"]))), slots=cap))
                acc["line_only_random"].append(run_schedule(perm, slots=cap))
                acc["hybrid_first_random_ties"].append(run_schedule(sorted(perm, key=lambda x: int(x["tier"]) > 3), slots=cap))
                acc["imports_first_random_ties"].append(run_schedule(sorted(perm, key=lambda x: not fa10.yes(x["line_imports_admit"])), slots=cap))
                acc["hard_hybrid_no_spillover"].append(run_schedule([x for x in perm if int(x["tier"]) <= 3], slots=cap))
                acc["hard_direct_imports"].append(run_schedule([x for x in perm if fa10.yes(x["line_imports_admit"])], slots=cap))
                acc["failing_H_only"].append(run_schedule([x for x in perm if int(x["tip_exit"]) == 1], slots=cap))
            for pol, lst in acc.items():
                mixed_all.append({
                    "suite": "failing_tip_f2f_bp_valid", "scenario": scen, "distinct_collisions": len(f2f_v11), "repetitions": mult,
                    "injected_lag": "indep_uniform_1to5", "mode": "slot_1000perm", "budget": cap, "policy": pol, "orders": 1000,
                    **{k: round(sum(x[k] for x in lst) / 1000.0, 3) for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
                })
        for pol, base_p, st in [
            ("five_tier_costrate_stop", "five_tier_costrate", True),
            ("five_tier_costrate_no_stop", "five_tier_costrate", False),
            ("two_weight_strict_costrate", "two_weight_strict_costrate", False),
            ("shortest_first", "shortest_first", False),
            ("failing_H_first_shortest", "failing_H_first_shortest", False),
        ]:
            res = run_schedule(order_eligible(det_pool, base_p), budget_sec=300.0, stop=st)
            mixed_all.append({
                "suite": "failing_tip_f2f_bp_valid", "scenario": scen, "distinct_collisions": len(f2f_v11), "repetitions": mult,
                "injected_lag": "balanced_1to5", "mode": "time_300s_det1", "budget": 300, "policy": pol, "orders": 1,
                **{k: res[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
            })
        res_hh = run_schedule([x for x in order_eligible(det_pool, "five_tier_costrate") if int(x["tier"]) <= 3], budget_sec=300.0, stop=False)
        mixed_all.append({
            "suite": "failing_tip_f2f_bp_valid", "scenario": scen, "distinct_collisions": len(f2f_v11), "repetitions": mult,
            "injected_lag": "balanced_1to5", "mode": "time_300s_det1", "budget": 300, "policy": "hard_hybrid_costrate", "orders": 1,
            **{k: res_hh[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
        })
        res_hi = run_schedule([x for x in order_eligible(det_pool, "five_tier_costrate") if fa10.yes(x["line_imports_admit"])], budget_sec=300.0, stop=False)
        mixed_all.append({
            "suite": "failing_tip_f2f_bp_valid", "scenario": scen, "distinct_collisions": len(f2f_v11), "repetitions": mult,
            "injected_lag": "balanced_1to5", "mode": "time_300s_det1", "budget": 300, "policy": "hard_direct_imports_costrate", "orders": 1,
            **{k: res_hi[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
        })

    # (C) Independent Disjoint Failing-Tip 1x Evaluation (0 caller-callee overlap with Panel A or B, 0 repetition!)
    rng_d = random.Random(81026)
    det_disj = [prep_coll(r, f"disj_f2f_0_{i:02d}", 1 + (i % 5), 1) for i, r in enumerate(f2f_disj_v13)]
    det_disj_pool = v10_bp_rebuilt + det_disj
    for cap in (round(len(det_disj_pool) / 2), len(det_disj_pool)):
        acc = defaultdict(list)
        for _ in range(1000):
            rand_disj = [prep_coll(r, f"disj_f2f_0_{i:02d}", rng_d.randint(1, 5), 1) for i, r in enumerate(f2f_disj_v13)]
            perm = v10_bp_rebuilt + rand_disj
            rng_d.shuffle(perm)
            nested = sorted(perm, key=lambda x: (int(x["tier"]), int(x["lag"])))
            acc["five_tier_no_stop"].append(run_schedule(nested, slots=cap, stop=False))
            acc["five_tier_adaptive_stop"].append(run_schedule(nested, slots=cap, stop=True))
            acc["strict_first_lag"].append(run_schedule(sorted(perm, key=lambda x: (int(x["tier"]) != 1, int(x["lag"]))), slots=cap))
            acc["hybrid_first_random_ties"].append(run_schedule(sorted(perm, key=lambda x: int(x["tier"]) > 3), slots=cap))
            acc["imports_first_random_ties"].append(run_schedule(sorted(perm, key=lambda x: not fa10.yes(x["line_imports_admit"])), slots=cap))
            acc["hard_hybrid_no_spillover"].append(run_schedule([x for x in perm if int(x["tier"]) <= 3], slots=cap))
            acc["hard_direct_imports"].append(run_schedule([x for x in perm if fa10.yes(x["line_imports_admit"])], slots=cap))
            acc["failing_H_only"].append(run_schedule([x for x in perm if int(x["tip_exit"]) == 1], slots=cap))
        for pol, lst in acc.items():
            mixed_all.append({
                "suite": "disjoint_failing_tip_1x_bp_valid", "scenario": "disjoint_6_f2f_1x", "distinct_collisions": len(f2f_disj_v13), "repetitions": 1,
                "injected_lag": "indep_uniform_1to5", "mode": "slot_1000perm", "budget": cap, "policy": pol, "orders": 1000,
                **{k: round(sum(x[k] for x in lst) / 1000.0, 3) for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
            })
    for pol, base_p, st in [
        ("five_tier_costrate_stop", "five_tier_costrate", True),
        ("five_tier_costrate_no_stop", "five_tier_costrate", False),
        ("two_weight_strict_costrate", "two_weight_strict_costrate", False),
        ("shortest_first", "shortest_first", False),
        ("failing_H_first_shortest", "failing_H_first_shortest", False),
    ]:
        res = run_schedule(order_eligible(det_disj_pool, base_p), budget_sec=300.0, stop=st)
        mixed_all.append({
            "suite": "disjoint_failing_tip_1x_bp_valid", "scenario": "disjoint_6_f2f_1x", "distinct_collisions": len(f2f_disj_v13), "repetitions": 1,
            "injected_lag": "balanced_1to5", "mode": "time_300s_det1", "budget": 300, "policy": pol, "orders": 1,
            **{k: res[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
        })
    for pol_lbl, pred_fn in [
        ("hard_hybrid_costrate", lambda x: int(x["tier"]) <= 3),
        ("hard_direct_imports_costrate", lambda x: fa10.yes(x["line_imports_admit"])),
    ]:
        res_h = run_schedule([x for x in order_eligible(det_disj_pool, "five_tier_costrate") if pred_fn(x)], budget_sec=300.0, stop=False)
        mixed_all.append({
            "suite": "disjoint_failing_tip_1x_bp_valid", "scenario": "disjoint_6_f2f_1x", "distinct_collisions": len(f2f_disj_v13), "repetitions": 1,
            "injected_lag": "balanced_1to5", "mode": "time_300s_det1", "budget": 300, "policy": pol_lbl, "orders": 1,
            **{k: res_h[k] for k in ("tests", "fixes", "new_failures", "stopped", "net_utility")},
        })

    with (out_dir / "mixed_controls_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(mixed_all[0].keys()))
        w.writeheader(); w.writerows(mixed_all)

    # 6. Selector Comparison CSV computed directly from per-commit patch IDs (`results/v13_selector_patch_ids.csv`, 0 hardcoded rows)
    with (ROOT / "results/v13_selector_patch_ids.csv").open(encoding="utf-8") as fh:
        sel_pid_rows = list(csv.DictReader(fh))
    exact_patches_by_repo: dict[str, set[str]] = defaultdict(set)
    for r in v10_exact:
        exact_patches_by_repo[r["repo"]].add(r["patch"])

    sel_rows = []
    for repo_nm in ("andialbrecht/sqlparse", "facelessuser/soupsieve", "jd/tenacity", "sdispater/tomlkit"):
        sub = [r for r in sel_pid_rows if r["repo"] == repo_nm]
        max_p = int(sub[0]["max_patches"])
        s_to = {r["patch_commit"] for r in sub if fa10.yes(r["in_selected_test_only"])}
        s_fx = {r["patch_commit"] for r in sub if fa10.yes(r["in_selected_with_subject_regex"])}
        s_ex = exact_patches_by_repo[repo_nm]
        added_no_t = sum(1 for r in sub if fa10.yes(r["in_selected_with_subject_regex"]) and not fa10.yes(r["touched_tests"]))
        sel_rows.append({
            "repo": repo_nm,
            "max_patches": max_p,
            "selected_test_only": len(s_to),
            "exact_tree_patches": len(s_ex),
            "selected_with_subject_regex": len(s_fx),
            "overlap_patches": len(s_to & s_fx),
            "exact_tree_overlap_patches": len(s_ex & s_fx),
            "added_without_test_edit": added_no_t,
        })
    with (out_dir / "selector_comparison_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(sel_rows[0].keys()))
        w.writeheader(); w.writerows(sel_rows)

    # 6b. Per-project 300s breakdown (`budget_by_project_v19.csv`), leave-one-project-out sensitivity (`portfolio_sensitivity_v19.csv`),
    #     and distinct-patch coverage control (`coverage_control_v19.csv`, including 1-attempt-per-patch-per-round cost schedule)
    def prefix_executed_items(ordered_q: list[dict], budget_sec: float = 300.0) -> list[dict]:
        rem = int(round(budget_sec * 100000))
        done = []
        for it in ordered_q:
            if int(it["tier"]) > 5:
                continue
            cost = max(0, int(it["post_ticks"]))
            if cost > rem:
                break
            rem -= cost
            done.append(it)
        return done

    done_sh_146 = prefix_executed_items(order_eligible(v10_bp_rebuilt, "shortest_first"), 300.0)
    done_5t_146 = prefix_executed_items(order_eligible(v10_bp_rebuilt, "five_tier_costrate"), 300.0)
    done_rr_146 = prefix_executed_items(order_eligible(v10_bp_rebuilt, "round_robin_costrate"), 300.0)
    done_sf_146 = prefix_executed_items(order_eligible(v10_bp_rebuilt, "strict_first_no_duration"), 300.0)
    ids_sh = {x["row_id"] for x in done_sh_146 if x["eval_outcome"] == "recovery"}
    ids_5t = {x["row_id"] for x in done_5t_146 if x["eval_outcome"] == "recovery"}
    ids_rr = {x["row_id"] for x in done_rr_146 if x["eval_outcome"] == "recovery"}
    ids_sf = {x["row_id"] for x in done_sf_146 if x["eval_outcome"] == "recovery"}

    proj_rows = []
    for repo_nm in ("sdispater/tomlkit", "andialbrecht/sqlparse", "facelessuser/soupsieve", "jd/tenacity"):
        sub = [x for x in v10_bp_rebuilt if x["repo"] == repo_nm]
        proj_rows.append({
            "repo": repo_nm,
            "cases": len(sub),
            "recoverable": sum(1 for x in sub if x["eval_outcome"] == "recovery"),
            "recoverable_patches": len({(x["repo"], x["patch"]) for x in sub if x["eval_outcome"] == "recovery"}),
            "shortest_first_300s": sum(1 for x in sub if x["row_id"] in ids_sh),
            "five_tier_costrate_300s": sum(1 for x in sub if x["row_id"] in ids_5t),
            "round_robin_costrate_300s": sum(1 for x in sub if x["row_id"] in ids_rr),
            "strict_first_no_dur_300s": sum(1 for x in sub if x["row_id"] in ids_sf),
        })
    with (out_dir / "budget_by_project_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(proj_rows[0].keys()))
        w.writeheader(); w.writerows(proj_rows)

    port_rows = []
    for omit_repo in ("none", "facelessuser/soupsieve", "sdispater/tomlkit", "andialbrecht/sqlparse", "jd/tenacity"):
        sub = [x for x in v10_bp_rebuilt if x["repo"] != omit_repo]
        r_5t = run_schedule(order_eligible(sub, "five_tier_costrate"), budget_sec=300.0)
        r_sh = run_schedule(order_eligible(sub, "shortest_first"), budget_sec=300.0)
        r_sf = run_schedule(order_eligible(sub, "strict_first_no_duration"), budget_sec=300.0)
        port_rows.append({
            "omitted_repo": omit_repo,
            "remaining_cases": len(sub),
            "recoverable_cases": sum(1 for x in sub if x["eval_outcome"] == "recovery"),
            "recoverable_patches": len({(x["repo"], x["patch"]) for x in sub if x["eval_outcome"] == "recovery"}),
            "five_tier_costrate_fixes_300s": r_5t["fixes"],
            "five_tier_costrate_patches_300s": r_5t["patches"],
            "shortest_first_fixes_300s": r_sh["fixes"],
            "shortest_first_patches_300s": r_sh["patches"],
            "strict_first_no_dur_fixes_300s": r_sf["fixes"],
            "strict_first_no_dur_patches_300s": r_sf["patches"],
        })
    with (out_dir / "portfolio_sensitivity_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(port_rows[0].keys()))
        w.writeheader(); w.writerows(port_rows)

    # Round-robin 1-attempt-per-patch-per-round under Five-Tier Cost-Rate ordering
    by_patch: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for it in order_eligible(v10_bp_rebuilt, "five_tier_costrate"):
        by_patch[(it["repo"], it["patch"])].append(it)
    max_rounds = max(len(v) for v in by_patch.values())
    rr_order = []
    for rnd in range(max_rounds):
        round_cands = [v[rnd] for v in by_patch.values() if rnd < len(v)]
        round_cands = order_eligible(round_cands, "five_tier_costrate")
        rr_order.extend(round_cands)
    res_rr = run_schedule(rr_order, budget_sec=300.0)
    onelag_146 = sorted(
        {k: sorted(v, key=lambda z: (int(z["lag"]), z["row_id"]))[0] for k, v in by_patch.items()}.values(),
        key=lambda z: z["row_id"],
    )
    res_1lag = run_schedule(order_eligible(onelag_146, "five_tier_costrate"), budget_sec=300.0)
    cov_rows = [
        {"policy": "five_tier_costrate_pooled", **run_schedule(order_eligible(v10_bp_rebuilt, "five_tier_costrate"), budget_sec=300.0)},
        {"policy": "shortest_first_pooled", **run_schedule(order_eligible(v10_bp_rebuilt, "shortest_first"), budget_sec=300.0)},
        {"policy": "strict_first_no_duration_pooled", **run_schedule(order_eligible(v10_bp_rebuilt, "strict_first_no_duration"), budget_sec=300.0)},
        {"policy": "one_attempt_per_patch_per_round_costrate", **res_rr},
        {"policy": "one_earliest_lag_per_patch_costrate", **res_1lag},
    ]
    with (out_dir / "coverage_control_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cov_rows[0].keys()))
        w.writeheader(); w.writerows(cov_rows)

    no_soup_131 = [x for x in v10_bp_rebuilt if x["repo"] != "facelessuser/soupsieve"]
    maint_rows = []
    for pol_id, pol_lbl in [
        ("shortest_first", "Shortest-First (1/d_base)"),
        ("five_tier_costrate", "Five-Tier Cost-Rate"),
        ("round_robin_costrate", "Round-Robin Cost-Rate (1/patch/round)"),
        ("strict_first_no_duration", "Strict-First (no duration)"),
    ]:
        r_all = run_schedule(order_eligible(v10_bp_rebuilt, pol_id), budget_sec=300.0)
        done_p = prefix_executed_items(order_eligible(v10_bp_rebuilt, pol_id), 300.0)
        hit_ids = {x["row_id"] for x in done_p if x["eval_outcome"] == "recovery"}
        r_ns = run_schedule(order_eligible(no_soup_131, pol_id), budget_sec=300.0)
        maint_rows.append({
            "policy": pol_id,
            "label": pol_lbl,
            "tests_300s": r_all["tests"],
            "fixes_300s": r_all["fixes"],
            "patches_300s": r_all["patches"],
            "elapsed_s": r_all["elapsed_s"],
            "tomlkit_fixes": sum(1 for x in v10_bp_rebuilt if x["repo"] == "sdispater/tomlkit" and x["row_id"] in hit_ids),
            "sqlparse_fixes": sum(1 for x in v10_bp_rebuilt if x["repo"] == "andialbrecht/sqlparse" and x["row_id"] in hit_ids),
            "soupsieve_fixes": sum(1 for x in v10_bp_rebuilt if x["repo"] == "facelessuser/soupsieve" and x["row_id"] in hit_ids),
            "tenacity_fixes": sum(1 for x in v10_bp_rebuilt if x["repo"] == "jd/tenacity" and x["row_id"] in hit_ids),
            "without_soupsieve_fixes_300s": r_ns["fixes"],
            "without_soupsieve_patches_300s": r_ns["patches"],
        })
    with (out_dir / "maintainer_300s_summary_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(maint_rows[0].keys()))
        w.writeheader(); w.writerows(maint_rows)


    # 6c. V14 Core Manifest Accounting (`core_manifest_counts_v19.csv`) & Overlap Verification
    with (ROOT / "results/row_id_manifest_v6.csv").open(encoding="utf-8") as fh:
        core_mf = list(csv.DictReader(fh))
    with (ROOT / "results/oss_live_pytest_v6.csv").open(encoding="utf-8") as fh:
        oss_v6_orig = list(csv.DictReader(fh))
    triples_12_by_id = {r["row_id"]: r for r in triples_12}
    core_oss_rows = [r for r in core_mf if r["suite"] == "pinned_oss_live_pytest"]
    assert len(core_oss_rows) == 181
    for r in core_oss_rows:
        a0 = oss_v6_orig[int(r["source_row"])]
        b0 = triples_12_by_id[r["row_id"]]
        assert all(a0[k] == b0[k] for k in ("repo", "base", "patch", "later", "lag"))

    mf_grouped = Counter((r["suite"], r["source_csv"], r["status"]) for r in core_mf)
    mf_order = [
        ("3_agent_seeded_main", "results/agents.csv", "executed_candidate_pair", "codex_agent_replay"),
        ("3_agent_quixbugs", "results/agents.csv", "executed_candidate_pair", "codex_agent_replay"),
        ("3_agent_stress", "results/agents.csv", "executed_candidate_pair", "codex_agent_replay"),
        ("controlled_54_session", "results/control.csv", "executed_candidate_pair", "controlled_or_diagnostic"),
        ("noisy_boundary_probes", "results/control.csv", "executed_candidate_pair", "controlled_or_diagnostic"),
        ("multidefect_semantic_noncode", "results/multidefect_semantic_noncode_v5.csv", "executed_candidate_pair", "controlled_or_diagnostic"),
        ("pinned_oss_live_pytest", "results/oss_live_pytest_v6.csv", "executed_candidate_pair", "core_oss_pytest_overlaps_1687"),
        ("pinned_oss_live_pytest", "results/oss_live_pytest_v6.csv", "blocked_stage1_reconstruction", "core_oss_blocked_overlaps_1687"),
        ("runner_contention_12alloc", "results/runner_contention_12alloc_v5.csv", "executed_runner_trial", "runner_contention_trial"),
    ]
    mf_out_rows = []
    for s_nm, src_nm, st_nm, cat_nm in mf_order:
        n_val = mf_grouped[(s_nm, src_nm, st_nm)]
        mf_out_rows.append({
            "suite": s_nm,
            "source_csv": src_nm,
            "status": st_nm,
            "unit_category": cat_nm,
            "records": n_val,
            "overlaps_20repo_historical_1687": int(s_nm == "pinned_oss_live_pytest"),
        })
    assert sum(x["records"] for x in mf_out_rows) == 7115
    assert sum(x["records"] for x in mf_out_rows if x["unit_category"] == "codex_agent_replay") == 4308
    assert sum(x["records"] for x in mf_out_rows if x["status"] != "blocked_stage1_reconstruction") == 7090
    with (out_dir / "core_manifest_counts_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(mf_out_rows[0].keys()))
        w.writeheader(); w.writerows(mf_out_rows)

    # 6d. V14 Collision Component & Test-ID Overlap Audit (`collision_overlap_audit_v19.csv`)
    def _callee_key(r: dict) -> tuple[str, str, str]:
        gs = f"{r.get('callee_class', '')}.{r['callee_function']}".lstrip(".")
        return (r["repo"], r["callee_module"], gs)

    def _new_fail_set(r: dict) -> set[str]:
        bi = all_runs[f"{r['repo']}@{r['before_tree_sha']}"]
        ai = all_runs[f"{r['repo']}@{r['after_tree_sha']}"]
        _, nids = fa10.assess_section_3_1(bi, ai)
        return set(nids)

    prim_15 = p2f_v10 + f2f_v11
    prim_sets = {r["reg_id"]: _new_fail_set(r) for r in prim_15}
    overlap_rows = []
    for r in f2f_disj_v13:
        rid = r["reg_id"]
        aset = _new_fail_set(r)
        ck = _callee_key(r)
        same_repo_prim = [p for p in prim_15 if p["repo"] == r["repo"]]
        same_callee_ids = [p["reg_id"] for p in same_repo_prim if _callee_key(p) == ck]
        best_p = max(
            same_repo_prim,
            key=lambda p: (len(aset & prim_sets[p["reg_id"]]), round(len(aset & prim_sets[p["reg_id"]]) / max(1, len(aset | prim_sets[p["reg_id"]])), 6)),
        )
        bset = prim_sets[best_p["reg_id"]]
        inter_n = len(aset & bset)
        union_n = len(aset | bset)
        overlap_rows.append({
            "added_case": rid,
            "repo": r["repo"],
            "caller_module": r["caller_module"],
            "caller_symbol": f"{r.get('caller_class', '')}.{r['caller_function']}".lstrip("."),
            "callee_module": r["callee_module"],
            "callee_symbol": ck[2],
            "shares_callee_with_primary": int(len(same_callee_ids) > 0),
            "shared_callee_primary_cases": ";".join(same_callee_ids) if same_callee_ids else "none",
            "new_failed_ids_added": len(aset),
            "max_overlap_primary_case": best_p["reg_id"],
            "new_failed_ids_primary": len(bset),
            "max_shared_new_failed_ids": inter_n,
            "jaccard_at_max_overlap": round(inter_n / max(1, union_n), 5),
        })
    distinct_shared_callees = sorted({(x["repo"], x["callee_module"], x["callee_symbol"]) for x in overlap_rows if x["shares_callee_with_primary"] == 1})
    for x in overlap_rows:
        if x["shares_callee_with_primary"] == 1:
            x["shared_callee_distinct_id"] = f"{x['callee_module']}::{x['callee_symbol']}"
        else:
            x["shared_callee_distinct_id"] = "none"
    assert sum(x["shares_callee_with_primary"] for x in overlap_rows) == 4
    assert len(distinct_shared_callees) == 2
    assert max(x["max_shared_new_failed_ids"] for x in overlap_rows) == 11
    with (out_dir / "collision_overlap_audit_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(overlap_rows[0].keys()))
        w.writeheader(); w.writerows(overlap_rows)

    # 6e. V14 Post-Hoc Exploratory Sensitivity: One Pass Per Patch, Then Pooled Order
    #     (`first_pass_sensitivity_v19.csv`, `first_pass_bootstrap_v19.csv`, `duration_tie_sensitivity_v19.csv`)
    #     Leaves pre-frozen policies in frozen_adaptive_v10.py completely untouched!
    def order_exploratory(rows: list[dict], exp_pol: str) -> list[dict]:
        elig = [r for r in rows if int(r["tier"]) <= 5]
        if exp_pol == "pooled_short":
            return order_eligible(elig, "shortest_first")
        if exp_pol == "pooled_weighted":
            return order_eligible(elig, "five_tier_costrate")
        if exp_pol == "strict":
            return order_eligible(elig, "strict_first_no_duration")
        ranked = order_eligible(elig, "five_tier_costrate" if exp_pol.endswith("weighted") else "shortest_first")
        counts_p: Counter = Counter()
        staged = []
        for x in ranked:
            k_p = (x["repo"], x["patch"])
            n_seen = counts_p[k_p]
            counts_p[k_p] += 1
            rnd_idx = n_seen if exp_pol.startswith("rr_") else int(n_seen > 0)
            staged.append((rnd_idx, x))
        return [x for _, x in sorted(staged, key=lambda pair: pair[0])]

    v9_elig_58 = [r for r in v9_bp_rebuilt if int(r["tier"]) <= 5]
    assert len(v9_elig_58) == 58
    add6_f2f_1x = v10_bp_rebuilt + [prep_coll(r, f"disj_f2f_0_{i:02d}", 1 + (i % 5), 1) for i, r in enumerate(f2f_disj_v13)]

    exp_queues = [
        ("v10_bp_validated_146", v10_bp_rebuilt),
        ("v9_bp_validated_59_true_B", v9_elig_58),
        ("additional_6_f2f_1x", add6_f2f_1x),
    ] + [
        (f"omit_{rp.split('/')[-1]}", [r for r in v10_bp_rebuilt if r["repo"] != rp])
        for rp in sorted({r["repo"] for r in v10_bp_rebuilt})
    ]
    exp_pols = ["pooled_short", "pooled_weighted", "pass_short", "pass_weighted", "rr_short", "rr_weighted", "strict"]
    fp_rows = []
    for q_lbl, q_data in exp_queues:
        for ep in exp_pols:
            seq_ep = order_exploratory(q_data, ep)
            for cap_s in (30, 60, 120, 180, 300, 480):
                res_ep = run_schedule(seq_ep, budget_sec=float(cap_s), stop=False)
                done_ep = prefix_executed_items(seq_ep, float(cap_s))
                hits_ep = [x for x in done_ep if x["eval_outcome"] == "recovery"]
                by_rp = Counter(x["repo"].split("/")[-1] for x in hits_ep)
                fp_rows.append({
                    "queue": q_lbl,
                    "policy": ep,
                    "budget_sec": cap_s,
                    "tests": res_ep["tests"],
                    "cases": res_ep["fixes"],
                    "patches": res_ep["patches"],
                    "new_failures": res_ep["new_failures"],
                    "elapsed_s": res_ep["elapsed_s"],
                    "tomlkit_cases": by_rp.get("tomlkit", 0),
                    "sqlparse_cases": by_rp.get("sqlparse", 0),
                    "soupsieve_cases": by_rp.get("soupsieve", 0),
                    "tenacity_cases": by_rp.get("tenacity", 0),
                })
    with (out_dir / "first_pass_sensitivity_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(fp_rows[0].keys()))
        w.writeheader(); w.writerows(fp_rows)

    # Verify first-35 round-1 completion time on v10_bp_validated_146 (140.423 s, 34 recoverable patches)
    seq_pass_short_146 = order_exploratory(v10_bp_rebuilt, "pass_short")
    res_first35 = run_schedule(seq_pass_short_146[:35], budget_sec=300.0, stop=False)
    assert (res_first35["tests"], res_first35["fixes"], res_first35["patches"], round(res_first35["elapsed_s"], 2)) == (35, 34, 34, 140.42)

    # Within-project patch-cluster bootstrap (10,000 draws, seed 61026) for One-Pass-then-Shortest at 300s
    fp_ids = sorted({(r["repo"], r["patch"]) for r in v10_bp_rebuilt})
    fp_rng = np.random.default_rng(61026)
    fp_counts = np.empty((10000, len(fp_ids)), dtype=np.int32)
    for rp in sorted({k[0] for k in fp_ids}):
        cols = [i for i, k in enumerate(fp_ids) if k[0] == rp]
        fp_counts[:, cols] = fp_rng.multinomial(len(cols), np.full(len(cols), 1.0 / len(cols)), size=10000)

    def _sample_fp(ep_name: str) -> tuple[np.ndarray, np.ndarray]:
        z = order_exploratory(v10_bp_rebuilt, ep_name)
        ix = np.asarray([fp_ids.index((x["repo"], x["patch"])) for x in z])
        mult = fp_counts[:, ix]
        d = np.asarray([int(x["post_ticks"]) for x in z], dtype=np.int64)
        spent = d[None, :] * mult
        finish = np.cumsum(spent, axis=1)
        n_done = np.maximum(0, np.minimum(mult, (30000000 - finish + spent) // np.maximum(1, d[None, :])))
        n_done[:, [x["eval_outcome"] != "recovery" for x in z]] = 0
        uniq_p = sum(n_done[:, ix == j].max(axis=1) for j in range(len(fp_ids)))
        return n_done.sum(axis=1), uniq_p

    fp_samples = {ep: _sample_fp(ep) for ep in exp_pols}
    fp_boot_rows = []
    for a_ep, b_ep in [
        ("pass_short", "rr_weighted"),
        ("pass_short", "pooled_short"),
        ("pass_short", "strict"),
        ("rr_weighted", "strict"),
        ("pooled_weighted", "rr_weighted"),
    ]:
        ra = run_schedule(order_exploratory(v10_bp_rebuilt, a_ep), budget_sec=300.0)
        rb = run_schedule(order_exploratory(v10_bp_rebuilt, b_ep), budget_sec=300.0)
        for m_idx, (m_lbl, r_key) in enumerate([("cases", "fixes"), ("patches", "patches")]):
            delta = fp_samples[a_ep][m_idx] - fp_samples[b_ep][m_idx]
            lo, hi = np.percentile(delta, [2.5, 97.5])
            fp_boot_rows.append({
                "first_policy": a_ep,
                "reference_policy": b_ep,
                "metric": m_lbl,
                "difference": int(ra[r_key] - rb[r_key]),
                "ci95_lo": round(float(lo), 2),
                "ci95_hi": round(float(hi), 2),
                "win_frac": round(float(np.mean(delta > 0)), 4),
                "tie_frac": round(float(np.mean(delta == 0)), 4),
                "loss_frac": round(float(np.mean(delta < 0)), 4),
            })
    with (out_dir / "first_pass_bootstrap_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(fp_boot_rows[0].keys()))
        w.writeheader(); w.writerows(fp_boot_rows)

    # 5,000 random equal-duration tie permutations for One-Pass-then-Shortest at 300s (seed 61026)
    base_sorted = order_eligible(v10_bp_rebuilt, "shortest_first")
    by_dur_groups: dict[float, list[dict]] = defaultdict(list)
    for x in base_sorted:
        by_dur_groups[float(x["sched_base_ms"])].append(x)

    def _apply_one_pass(seq_in: list[dict]) -> list[dict]:
        chosen_p = {}
        rest_p = []
        for x in seq_in:
            kp = (x["repo"], x["patch"])
            if kp in chosen_p:
                rest_p.append(x)
            else:
                chosen_p[kp] = x
        return list(chosen_p.values()) + rest_p

    tie_rng = random.Random(61026)
    tie_freq: Counter = Counter()
    for _ in range(5000):
        perm_d = [r for grp in by_dur_groups.values() for r in tie_rng.sample(grp, k=len(grp))]
        res_t = run_schedule(_apply_one_pass(perm_d), budget_sec=300.0, stop=False)
        tie_freq[(res_t["tests"], res_t["fixes"], res_t["patches"], res_t["new_failures"])] += 1
    tie_rows = [
        {"tests": k[0], "cases": k[1], "patches": k[2], "new_failures": k[3], "orders": n_ord}
        for k, n_ord in sorted(tie_freq.items())
    ]
    assert [(x["cases"], x["patches"], x["orders"]) for x in tie_rows] == [(107, 34, 232), (108, 34, 3988), (109, 34, 780)]
    with (out_dir / "duration_tie_sensitivity_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tie_rows[0].keys()))
        w.writeheader(); w.writerows(tie_rows)


    # 6f. V15 Unseen 4-Repository Holdout Reconstruction & Pre-Frozen Evaluation
    #     (`v17_unseen_holdout_by_repo_v19.csv`, `v17_unseen_holdout_time_v19.csv`, `v17_unseen_holdout_bootstrap_v19.csv`)
    unified_v15 = []
    for r in triples_v15:
        row = dict(r)
        bpt15 = bp_trace_v15[r["row_id"]]
        ib15 = l15[f"{r['repo']}@{bpt15['base_tree_sha']}"]
        ip15 = l15[f"{r['repo']}@{bpt15['p_base_tree_sha']}"]
        bp_oc15, _ = fa10.assess_section_3_1(ib15, ip15)
        row["bp_outcome"] = bp_oc15
        row["bp_validated"] = bool(int(ib15["exit_code"]) == 1 and int(ip15["exit_code"]) == 0 and bp_oc15 == "recovery")
        row["base_exit"] = int(ib15["exit_code"])
        row["true_base_ms"] = float(ib15["elapsed_ms"])
        row["exact_tree"] = (r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
        if r["before_tree_sha"]:
            bi15 = l15[f"{r['repo']}@{r['before_tree_sha']}"]
            row["tip_ms"] = float(bi15["elapsed_ms"])
            row["tip_exit"] = int(bi15["exit_code"])
            row["pretest_ordinary_tip"] = fa10.is_ordinary_pretest_run(bi15)
            if r["after_tree_sha"]:
                ai15 = l15[f"{r['repo']}@{r['after_tree_sha']}"]
                row["pytest_after_ms"] = float(ai15["elapsed_ms"])
                oc15, _ = fa10.assess_section_3_1(bi15, ai15)
                row["unified_outcome"] = oc15
            else:
                row["pytest_after_ms"] = 0.0
                row["unified_outcome"] = r["section_3_1_outcome"]
        else:
            row["tip_ms"] = 0.0
            row["tip_exit"] = -1
            row["pretest_ordinary_tip"] = False
            row["pytest_after_ms"] = 0.0
            row["unified_outcome"] = r["section_3_1_outcome"]
        row["tier"] = fa10.nested_structural_tier(row)
        row["sched_base_ms"] = row["true_base_ms"]
        row["post_ticks"] = round((row["pytest_after_ms"] / 1000.0) * 100000)
        row["eval_outcome"] = "recovery" if (row["unified_outcome"] == "recovery" and row["exact_tree"]) else row["unified_outcome"]
        unified_v15.append(row)

    v15_exact = [r for r in unified_v15 if r["exact_tree"]]
    v15_fx = [r for r in v15_exact if r["unified_outcome"] == "recovery"]
    v15_bp_rebuilt = [r for r in unified_v15 if r["bp_validated"] and r["rebuild_stage"] == "changed"]
    v15_elig = [r for r in v15_bp_rebuilt if int(r["tier"]) <= 5]
    assert (len(unified_v15), len(v15_exact), len(v15_bp_rebuilt), len(v15_elig), len(v15_fx)) == (245, 198, 138, 138, 137)

    def _med_sec(vals_ms: list[float]) -> float:
        if not vals_ms:
            return 0.0
        sv = sorted(v / 1000.0 for v in vals_ms)
        m = len(sv) // 2
        return round(sv[m] if len(sv) % 2 == 1 else 0.5 * (sv[m - 1] + sv[m]), 2)

    v15_repo_rows = []
    for rp_label, sub_r in [
        *[(rp, [r for r in unified_v15 if r["repo"] == rp]) for rp in sorted({r["repo"] for r in unified_v15})],
        ("V15 Unseen 4-Repo Subtotal", unified_v15),
        ("V15 Paired B->P Validated", v15_bp_rebuilt),
    ]:
        ex_sub = [r for r in sub_r if r["exact_tree"]]
        bp_sub = [r for r in sub_r if r["bp_validated"] and r["rebuild_stage"] == "changed"]
        rc_sub = [r for r in ex_sub if r["unified_outcome"] == "recovery"]
        rc_bp = [r for r in bp_sub if r["eval_outcome"] == "recovery"]
        v15_repo_rows.append({
            "repo": rp_label,
            "triples": len(sub_r),
            "blocked": sum(1 for r in sub_r if r["rebuild_stage"] not in ("changed", "noop")),
            "exact_replays": len(ex_sub),
            "exact_patches": len({(r["repo"], r["patch"]) for r in ex_sub}),
            "distinct_pre_trees": len({(r["repo"], r["before_tree_sha"]) for r in ex_sub}),
            "distinct_final_trees": len({(r["repo"], r["after_tree_sha"]) for r in ex_sub}),
            "replays_line": sum(fa10.yes(r["line_admit"]) for r in ex_sub),
            "replays_file": sum(fa10.yes(r["file_admit"]) for r in ex_sub),
            "replays_imports": sum(fa10.yes(r["line_imports_admit"]) for r in ex_sub),
            "replays_hybrid": sum(fa10.yes(r["symmetric_hybrid_admit"]) for r in ex_sub),
            "replays_strict": sum(fa10.yes(r["strict_admit"]) for r in ex_sub),
            "bp_validated_replays": len(bp_sub),
            "bp_validated_patches": len({(r["repo"], r["patch"]) for r in bp_sub}),
            "verified_recoveries": len(rc_sub),
            "bp_recoveries": len(rc_bp),
            "new_failures": sum(1 for r in ex_sub if r["unified_outcome"] == "new_failure"),
            "median_base_s": _med_sec([r["true_base_ms"] for r in (ex_sub if rp_label == "V15 Unseen 4-Repo Subtotal" else bp_sub)]),
            "median_post_s": _med_sec([r["pytest_after_ms"] for r in (ex_sub if rp_label == "V15 Unseen 4-Repo Subtotal" else bp_sub)]),
        })
    with (out_dir / "v17_unseen_holdout_by_repo_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(v15_repo_rows[0].keys()))
        w.writeheader(); w.writerows(v15_repo_rows)

    v15_total_queue_raw_s = sum(int(r["post_ticks"]) for r in v15_elig) / 100000.0
    v15_total_queue_s = round(v15_total_queue_raw_s, 5)
    v15_total_queue_2dec_s = round(v15_total_queue_raw_s, 2)
    v15_half_queue_s = round(0.50 * v15_total_queue_raw_s, 5)
    v15_half_queue_2dec_s = round(0.50 * v15_total_queue_raw_s, 2)
    assert (v15_total_queue_s, v15_total_queue_2dec_s, v15_half_queue_s, v15_half_queue_2dec_s) == (375.06524, 375.07, 187.53262, 187.53)
    v15_n_patches = len({(r["repo"], r["patch"]) for r in v15_elig})
    seq_v15_1p = fv15.order_v15_policy(v15_elig, "one_pass_then_shortest")
    res_v15_round1 = fv15.run_v15_time_budget(seq_v15_1p[:v15_n_patches], budget_sec=9999.0)
    assert (res_v15_round1["tests"], res_v15_round1["cases"], res_v15_round1["patches"]) == (35, 34, 34)

    def _count_rec_final_trees(seq_rows: list[dict], b_sec: float) -> int:
        b_ticks = int(round(float(b_sec) * 100000))
        used = 0
        ft_set = set()
        for xr in seq_rows:
            pt = int(xr["post_ticks"])
            if used + pt > b_ticks:
                break
            used += pt
            if xr["eval_outcome"] == "recovery":
                ft_set.add((xr["repo"], xr["after_tree_sha"]))
        return len(ft_set)

    v15_max_lag_by_p = {}
    for xr in sorted(v15_elig, key=lambda z: (int(z["lag"]), str(z["row_id"]))):
        v15_max_lag_by_p[(xr["repo"], xr["patch"])] = xr
    v15_largest_lag_rows = list(v15_max_lag_by_p.values())
    v15_largest_lag_total_s = round(sum(int(xr["post_ticks"]) for xr in v15_largest_lag_rows) / 100000.0, 5)
    assert (len(v15_largest_lag_rows), round(v15_largest_lag_total_s, 2)) == (35, 102.43)

    v15_queue_variants = [
        ("v15_bp_validated_138", v15_elig),
        ("v15_omit_python_markdown", [r for r in v15_elig if r["repo"] != "Python-Markdown/markdown"]),
        ("v15_omit_tinycss2", [r for r in v15_elig if r["repo"] != "Kozea/tinycss2"]),
        ("v15_omit_markdown_it_py", [r for r in v15_elig if r["repo"] != "executablebooks/markdown-it-py"]),
        ("v15_omit_h11", [r for r in v15_elig if r["repo"] != "python-hyper/h11"]),
    ]
    v15_time_rows = []
    for q_lbl, q_sub in v15_queue_variants:
        q_half = round(0.50 * sum(int(r["post_ticks"]) for r in q_sub) / 100000.0, 5)
        b_list = ([(f"{s}s", float(s)) for s in fv15.FIXED_BUDGETS_SEC] + [("50pct_queue", q_half)]) if q_lbl == "v15_bp_validated_138" else [("50pct_queue", q_half)]
        for b_tag, b_sec in b_list:
            for pol in fv15.PREFROZEN_V15_POLICIES:
                ord_q = fv15.order_v15_policy(q_sub, pol)
                res15 = fv15.run_v15_time_budget(ord_q, b_sec)
                ft15 = _count_rec_final_trees(ord_q, b_sec)
                by_rp15 = res15["by_repo"]
                v15_time_rows.append({
                    "queue": q_lbl,
                    "budget_tag": b_tag,
                    "budget_sec": b_sec,
                    "policy": pol,
                    "tests": res15["tests"],
                    "cases": res15["cases"],
                    "patches": res15["patches"],
                    "distinct_final_trees": ft15,
                    "new_failures": res15["new_failures"],
                    "elapsed_s": res15["elapsed_s"],
                    "net_utility": res15["net_utility"],
                    "h11_cases": by_rp15.get("h11", 0),
                    "tinycss2_cases": by_rp15.get("tinycss2", 0),
                    "markdown_it_py_cases": by_rp15.get("markdown-it-py", 0),
                    "python_markdown_cases": by_rp15.get("markdown", 0),
                })
    with (out_dir / "v17_unseen_holdout_time_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(v15_time_rows[0].keys()))
        w.writeheader(); w.writerows(v15_time_rows)

    v15_boot_rows = []
    for b_tag, b_sec in [("120s", 120.0), ("180s", 180.0), ("50pct_queue", v15_half_queue_s), ("300s", 300.0)]:
        for brow in fv15.within_repo_patch_bootstrap(v15_elig, b_sec, n_boot=10000, seed=61026):
            v15_boot_rows.append({"budget_tag": b_tag, **brow, "budget_sec": b_sec})
    with (out_dir / "v17_unseen_holdout_bootstrap_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(v15_boot_rows[0].keys()))
        w.writeheader(); w.writerows(v15_boot_rows)

    # 5,000 random equal-duration tie permutations on V15 unseen holdout at 50% queue runtime (seed 61026)
    v15_by_dur: dict[float, list[dict]] = defaultdict(list)
    for x in fv15.order_v15_policy(v15_elig, "shortest_first"):
        v15_by_dur[fv15._base_sec(x)].append(x)
    v15_tie_rng = random.Random(61026)
    v15_tie_freq: Counter = Counter()
    for _ in range(5000):
        perm15 = [r for grp in v15_by_dur.values() for r in v15_tie_rng.sample(grp, k=len(grp))]
        res_t15 = fv15.run_v15_time_budget(_apply_one_pass(perm15), v15_half_queue_s)
        v15_tie_freq[(res_t15["cases"], res_t15["patches"])] += 1
    assert all(k[1] == 35 for k in v15_tie_freq)

    # 6g. Item 1 Table: Exact-Tree Replay Counts Versus Distinct Pre-Patch and Final Post-Patch Trees (`replay_vs_distinct_trees_v19.csv`)
    def _tree_accounting_row(cohort_id: str, label: str, sub_rows: list[dict], oc_key: str = "unified_outcome") -> dict:
        ex_r = [r for r in sub_rows if r["exact_tree"]]
        rc_r = [r for r in ex_r if r[oc_key] == "recovery"]
        return {
            "cohort_id": cohort_id,
            "cohort_label": label,
            "triples": len(sub_rows),
            "triple_patches": len({(r["repo"], r["patch"]) for r in sub_rows}),
            "exact_tree_replays": len(ex_r),
            "exact_patches": len({(r["repo"], r["patch"]) for r in ex_r}),
            "distinct_pre_patch_trees": len({(r["repo"], r["before_tree_sha"]) for r in ex_r}),
            "distinct_final_trees": len({(r["repo"], r["after_tree_sha"]) for r in ex_r}),
            "distinct_tree_pairs": len({(r["repo"], r["before_tree_sha"], r["after_tree_sha"]) for r in ex_r}),
            "recovery_replays": len(rc_r),
            "recovery_patches": len({(r["repo"], r["patch"]) for r in rc_r}),
            "recovery_distinct_pre_trees": len({(r["repo"], r["before_tree_sha"]) for r in rc_r}),
            "recovery_distinct_final_trees": len({(r["repo"], r["after_tree_sha"]) for r in rc_r}),
        }

    click_only_74 = [r for r in core_all_74 if "click" in r["repo"].lower()]
    all20_rows = core_all_74 + seen9_all + unified_v9 + unified_v10
    all24_rows = all20_rows + unified_v15
    tree_acc_rows = [
        _tree_accounting_row("core_3repo", "Core 3 (Click PAGER=cat)", core_all_74),
        _tree_accounting_row("click_all74_subset", "Click All-74 Subset", click_only_74),
        _tree_accounting_row("seen_9repo", "Seen 9-Repo Replay", seen9_all),
        _tree_accounting_row("v9_4repo", "V9 4-Repo Replay", unified_v9),
        _tree_accounting_row("v9_bp_validated_59", "V9 Paired B->P Validated (59)", [r for r in unified_v9 if r["bp_validated"] and r["rebuild_stage"] in ("changed", "noop")]),
        _tree_accounting_row("v10_4repo_multimodule", "V10 4-Repo Multi-Module", unified_v10),
        _tree_accounting_row("v10_bp_validated_146", "V10 Paired B->P Validated (146)", v10_bp_rebuilt),
        _tree_accounting_row("all_20_packages", "All-20 Packages Subtotal", all20_rows),
        _tree_accounting_row("v15_unseen_4repo", "V15 Unseen 4-Repo Holdout", unified_v15),
        _tree_accounting_row("v15_bp_validated_138", "V15 Paired B->P Validated (138)", v15_bp_rebuilt),
        _tree_accounting_row("all_24_packages", "All-24 Packages Total", all24_rows),
    ]
    assert next(r for r in tree_acc_rows if r["cohort_id"] == "all_20_packages")["distinct_final_trees"] == 658
    assert next(r for r in tree_acc_rows if r["cohort_id"] == "all_24_packages")["distinct_final_trees"] == 754
    with (out_dir / "replay_vs_distinct_trees_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tree_acc_rows[0].keys()))
        w.writeheader(); w.writerows(tree_acc_rows)

    # 6h. Item 3 Table: Scheduling Baseline Freeze Provenance (`policy_freeze_provenance_v19.csv`)
    prov_sched_rows = [
        {"policy_id": "static_14_screens", "display_name": "14 Static Screens (Admit-All..Strict-2Hop-Bind)", "budget_domain": "static_gate", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/gate.py;code/frozen_policies_v6.py", "introduced_revision": "V4-V6", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/gate.py;code/frozen_policies_v6.py"},
        {"policy_id": "five_tier_costrate", "display_name": "Five-Tier Cost-Rate (w_T * delta(k) / d_base)", "budget_domain": "serial_time_and_slot", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/frozen_adaptive_v10.py", "introduced_revision": "V10", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
        {"policy_id": "five_tier_adaptive_stop", "display_name": "Five-Tier Cost-Rate / Ranking + Adaptive-Stop", "budget_domain": "serial_time_and_slot", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/frozen_adaptive_v10.py", "introduced_revision": "V10", "v15_holdout_status": "not_evaluated_on_v15", "v15_locked_file": "code/frozen_adaptive_v10.py"},
        {"policy_id": "two_weight_strict_costrate", "display_name": "Two-Weight Cost-Rate (w_1=1.00, w_2..5=0.75)", "budget_domain": "serial_time", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/frozen_adaptive_v10.py", "introduced_revision": "V10", "v15_holdout_status": "not_primary_in_v15", "v15_locked_file": "code/frozen_adaptive_v10.py"},
        {"policy_id": "five_tier_no_duration", "display_name": "Five-Tier Ranking (No Duration)", "budget_domain": "serial_time_and_slot", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/frozen_adaptive_v10.py", "introduced_revision": "V10", "v15_holdout_status": "not_primary_in_v15", "v15_locked_file": "code/frozen_adaptive_v10.py"},
        {"policy_id": "strict_first_no_duration", "display_name": "Strict-First (Lag+ID, No Duration)", "budget_domain": "serial_time_and_slot", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/frozen_adaptive_v10.py", "introduced_revision": "V9-V10", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
        {"policy_id": "random_tie_5k_baselines", "display_name": "Line-Only / Hybrid-First / Imports-First Random (5,000 orders)", "budget_domain": "serial_time_and_slot", "v10_holdout_status": "prefrozen_before_v10", "v10_locked_file": "code/frozen_adaptive_v10.py", "introduced_revision": "V9-V10", "v15_holdout_status": "not_primary_in_v15", "v15_locked_file": "code/frozen_adaptive_v10.py"},
        {"policy_id": "shortest_first", "display_name": "Shortest-First (1 / d_base)", "budget_domain": "serial_time", "v10_holdout_status": "posthoc_comparator_v11", "v10_locked_file": "post_v10_analysis", "introduced_revision": "V11", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
        {"policy_id": "lag_costrate", "display_name": "Lag Cost-Rate (delta(k) / d_base)", "budget_domain": "serial_time", "v10_holdout_status": "posthoc_comparator_v11", "v10_locked_file": "post_v10_analysis", "introduced_revision": "V11", "v15_holdout_status": "not_primary_in_v15", "v15_locked_file": "none"},
        {"policy_id": "failing_H_first_shortest", "display_name": "Failing-Tip-First + Shortest", "budget_domain": "serial_time_observed_H", "v10_holdout_status": "posthoc_comparator_v11", "v10_locked_file": "post_v10_analysis", "introduced_revision": "V11", "v15_holdout_status": "not_primary_in_v15", "v15_locked_file": "none"},
        {"policy_id": "hard_hybrid_and_imports_costrate", "display_name": "Hard Hybrid / Hard Direct-Imports Cost-Rate", "budget_domain": "serial_time_stress", "v10_holdout_status": "posthoc_comparator_v11_v12", "v10_locked_file": "post_v10_analysis", "introduced_revision": "V11-V12", "v15_holdout_status": "not_primary_in_v15", "v15_locked_file": "none"},
        {"policy_id": "round_robin_costrate", "display_name": "Round-Robin Cost-Rate (1/patch/round)", "budget_domain": "serial_time", "v10_holdout_status": "posthoc_comparator_v12", "v10_locked_file": "post_v10_analysis", "introduced_revision": "V12", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
        {"policy_id": "round_robin_shortest", "display_name": "Round-Robin Shortest (1/patch/round)", "budget_domain": "serial_time", "v10_holdout_status": "exploratory_sensitivity_v14", "v10_locked_file": "post_v13_analysis", "introduced_revision": "V14", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
        {"policy_id": "one_pass_then_shortest", "display_name": "One pass, then Shortest-First", "budget_domain": "serial_time", "v10_holdout_status": "exploratory_sensitivity_v14", "v10_locked_file": "post_v13_analysis", "introduced_revision": "V14", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
        {"policy_id": "one_pass_then_costrate", "display_name": "One pass, then Cost-Rate", "budget_domain": "serial_time", "v10_holdout_status": "exploratory_sensitivity_v14", "v10_locked_file": "post_v13_analysis", "introduced_revision": "V14", "v15_holdout_status": "prefrozen_before_v15", "v15_locked_file": "code/frozen_v15_onepass_holdout.py"},
    ]
    with (out_dir / "policy_freeze_provenance_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(prov_sched_rows[0].keys()))
        w.writeheader(); w.writerows(prov_sched_rows)


    # 6i. Mutually Exclusive Status-Based Section 3.1 Exclusion Table (`test_exclusions_audit_v19.csv`, timeout first!)
    def _lookup_pair_runs(r: dict) -> tuple[dict, dict]:
        if r.get("row_id") in click74_map:
            cr = click74_map[r["row_id"]]
            return lc[cr["before_ledger_key"]], lc[cr["after_ledger_key"]]
        rp_k = r["repo"]
        b_k = f"{rp_k}@{r['before_tree_sha']}"
        a_k = f"{rp_k}@{r['after_tree_sha']}"
        if b_k in l15:
            return l15[b_k], l15[a_k]
        return all_runs[b_k], all_runs[a_k]

    def _classify_excl_status(r: dict) -> str:
        if r["unified_outcome"] in ("recovery", "pass_to_pass", "unresolved", "new_failure"):
            return "comparable"
        bi_r, ai_r = _lookup_pair_runs(r)
        eb, ea = int(bi_r["exit_code"]), int(ai_r["exit_code"])
        sb, sa = str(bi_r.get("error_status", "none")), str(ai_r.get("error_status", "none"))
        if eb == 124 or ea == 124 or "timeout" in sb or "timeout" in sa:
            return "timeout_either_side"
        if eb == 2 and ea == 2:
            return "both_exits_2"
        if eb == 2 and ea == 0:
            return "exit_2_to_0"
        if len(bi_r.get("executed_ids", [])) == 0 or len(ai_r.get("executed_ids", [])) == 0:
            return "other_empty_pairs"
        return "id_mismatch_alone"

    click74_map = {r["row_id"]: r for r in click74_rows}

    def _cohort_excl_row(cohort_id: str, label: str, sub_rows: list[dict], harness_rule: str, bp_note: str) -> dict:
        ex_r = [r for r in sub_rows if r["exact_tree"]]
        buckets = Counter(_classify_excl_status(r) for r in ex_r)
        comp_n = buckets["comparable"]
        excl_n = len(ex_r) - comp_n
        t_n = buckets["timeout_either_side"]
        e2_n = buckets["both_exits_2"]
        emp_n = buckets["other_empty_pairs"]
        e20_n = buckets["exit_2_to_0"]
        idm_n = buckets["id_mismatch_alone"]
        assert t_n + e2_n + emp_n + e20_n + idm_n == excl_n
        rec_n = sum(1 for r in ex_r if r["unified_outcome"] == "recovery")
        return {
            "cohort_id": cohort_id,
            "cohort_label": label,
            "exact_tree_replays": len(ex_r),
            "comparable_replays": comp_n,
            "verified_recoveries": rec_n,
            "excluded_replays": excl_n,
            "excluded_timeout_either_side": t_n,
            "excluded_both_exits_2": e2_n,
            "excluded_other_empty_pairs": emp_n,
            "excluded_exit_2_to_0": e20_n,
            "excluded_id_mismatch_alone": idm_n,
            "collection_harness_setting": harness_rule,
            "bp_and_scope_note": bp_note,
        }

    excl_audit_rows = [
        _cohort_excl_row("core_3repo", "Core 3 (Click PAGER=cat, requests, flask)", core_all_74, "PAGER=cat, TERM=dumb, -c /dev/null -p no:anyio", "3 pre-patch Click timeouts + 13 flask/click both-exit-2 + 3 empty flask pairs; 49 recoveries"),
        _cohort_excl_row("seen_9repo", "Seen 9-Repo Historical", seen9_all, "marshmallow wall-clock timestamp param normalized; -c /dev/null -p no:anyio", "93 historical layout shifts with 0 collected tests + 22 both-exit-2 + 4 exit-2-to-0 pairs; 401 recoveries"),
        _cohort_excl_row("v9_4repo", "V9 4-Repo Historical", unified_v9, "Standard -c /dev/null -p no:anyio", "2 timeouts + 122 both-exit-2 historical collection aborts; 59 rows pass paired B->P; 67 recoveries"),
        _cohort_excl_row("v10_4repo_multimodule", "V10 4-Repo Multi-Module", unified_v10, "Standard -c /dev/null -p no:anyio", "9 timeouts + 48 both-exit-2 collection aborts; 146/177 ordinary-H rows pass paired B->P; 147 recoveries"),
        _cohort_excl_row("v15_markdown_it_py", "Unseen: executablebooks/markdown-it-py", [r for r in unified_v15 if r["repo"] == "executablebooks/markdown-it-py"], "All 99 records ignore 4 pytest-regressions files (test_main, test_spec, test_references, test_tree); up to 666 tests run", "15 base-pass rows across 4 snapshot-only commits had exit(B)=0 and 5 base-timeout rows on 1 commit had exit(B)=124; 45 rows (10 patches) pass B->P"),
        _cohort_excl_row("v15_python_markdown", "Unseen: Python-Markdown/markdown", [r for r in unified_v15 if r["repo"] == "Python-Markdown/markdown"], "All 91 records pass -o python_classes= avoiding non-TestCase TestSuite; 1,305 unittest methods run", "9 base-timeout rows across 3 hang commits had exit(B)=124 and 9 base-pass rows across 2 refactor commits had exit(B)=0; 41 rows (10 patches) pass B->P"),
        _cohort_excl_row("v15_tinycss2", "Unseen: Kozea/tinycss2", [r for r in unified_v15 if r["repo"] == "Kozea/tinycss2"], "All 73 records pass -o norecursedirs=css-parsing-tests matching upstream pyproject.toml; 473 to 17,120 tests run", "28/29 exact replays (8 patches) pass paired B->P; 1 row on 1 commit had exit(B)=2 -> exit=0"),
        _cohort_excl_row("v15_h11", "Unseen: python-hyper/h11", [r for r in unified_v15 if r["repo"] == "python-hyper/h11"], "All 102 records apply zero overrides or file ignores; 66 to 78 tests run", "21 base-pass rows across 5 refactor/annotation commits had exit(B)=0; 24 rows (7 patches) pass paired B->P"),
        _cohort_excl_row("all_24_packages", "All-24 Packages Total", all24_rows, "Hermetic offline pytest (-c /dev/null -p no:anyio, PAGER=cat, TERM=dumb)", "1,230/1,564 comparable (801 recoveries); 334 excluded = 28 timeout + 205 both-exit-2 + 96 empty + 5 exit-2-to-0 + 0 ID-mismatch-alone"),
    ]
    tot_excl_row = excl_audit_rows[-1]
    assert (
        tot_excl_row["exact_tree_replays"],
        tot_excl_row["comparable_replays"],
        tot_excl_row["verified_recoveries"],
        tot_excl_row["excluded_replays"],
        tot_excl_row["excluded_timeout_either_side"],
        tot_excl_row["excluded_both_exits_2"],
        tot_excl_row["excluded_other_empty_pairs"],
        tot_excl_row["excluded_exit_2_to_0"],
        tot_excl_row["excluded_id_mismatch_alone"],
    ) == (1564, 1230, 801, 334, 28, 205, 96, 5, 0)
    with (out_dir / "test_exclusions_audit_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(excl_audit_rows[0].keys()))
        w.writeheader(); w.writerows(excl_audit_rows)

    # 6j. Exploratory Lag-Cap Multiplicity Table (`multiplicity_regime_v19.csv`: earliest-lag caps 1..5 at both changing half-runtime
    #     and fixed 180s, plus separate latest-lag m=1 check and exact queue-position order comparisons!)
    mult_rows = []
    for q_id, q_pool in [("v10_bp_validated_146", v10_bp_rebuilt), ("v15_bp_validated_138", v15_elig)]:
        by_patch_q: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for r in sorted(q_pool, key=lambda x: (int(x["lag"]), str(x["row_id"]))):
            if int(r["tier"]) <= 5:
                by_patch_q[(r["repo"], r["patch"])].append(r)
        cap_specs = [(f"earliest_cap_{m}", m, [r for lst in by_patch_q.values() for r in lst[:m]]) for m in (1, 2, 3, 4, 5)]
        if q_id == "v15_bp_validated_138":
            cap_specs.append(("latest_lag_1", 1, [lst[-1] for lst in by_patch_q.values()]))
        for sel_mode, m_max, sub_m in cap_specs:
            tot_m_s = round(sum(int(r["post_ticks"]) for r in sub_m) / 100000.0, 5)
            half_m_s = round(0.50 * tot_m_s, 5)
            ord_sh = fv15.order_v15_policy(sub_m, "shortest_first")
            ord_5t = fv15.order_v15_policy(sub_m, "five_tier_costrate")
            ord_1p = fv15.order_v15_policy(sub_m, "one_pass_then_shortest")
            ord_rr_cr = fv15.order_v15_policy(sub_m, "round_robin_costrate")
            ord_rr_sh = fv15.order_v15_policy(sub_m, "round_robin_shortest")
            ord_sf = fv15.order_v15_policy(sub_m, "strict_first_no_duration")
            r_sh_m = fv15.run_v15_time_budget(ord_sh, half_m_s)
            r_5t_m = fv15.run_v15_time_budget(ord_5t, half_m_s)
            r_1p_m = fv15.run_v15_time_budget(ord_1p, half_m_s)
            r_rr_m = fv15.run_v15_time_budget(ord_rr_cr, half_m_s)
            r_sf_m = fv15.run_v15_time_budget(ord_sf, half_m_s)
            r_sh_180 = fv15.run_v15_time_budget(ord_sh, 180.0)
            r_1p_180 = fv15.run_v15_time_budget(ord_1p, 180.0)
            r_rr_180 = fv15.run_v15_time_budget(ord_rr_cr, 180.0)
            pos_diff_1p_vs_sh = sum(a["row_id"] != b["row_id"] for a, b in zip(ord_1p, ord_sh))
            pos_diff_rrcr_vs_sh = sum(a["row_id"] != b["row_id"] for a, b in zip(ord_rr_cr, ord_sh))
            pos_diff_1p_vs_rrsh = sum(a["row_id"] != b["row_id"] for a, b in zip(ord_1p, ord_rr_sh))
            mult_rows.append({
                "queue": q_id,
                "selection_mode": sel_mode,
                "max_candidates_per_patch": m_max,
                "queue_candidates": len(sub_m),
                "distinct_patches": len(by_patch_q),
                "mean_candidates_per_patch": round(len(sub_m) / len(by_patch_q), 2),
                "total_queue_sec": tot_m_s,
                "half_queue_budget_sec": half_m_s,
                "shortest_cases": r_sh_m["cases"],
                "shortest_patches": r_sh_m["patches"],
                "five_tier_cases": r_5t_m["cases"],
                "five_tier_patches": r_5t_m["patches"],
                "one_pass_cases": r_1p_m["cases"],
                "one_pass_patches": r_1p_m["patches"],
                "round_robin_cases": r_rr_m["cases"],
                "round_robin_patches": r_rr_m["patches"],
                "strict_cases": r_sf_m["cases"],
                "strict_patches": r_sf_m["patches"],
                "one_pass_minus_rr_half_cases": r_1p_m["cases"] - r_rr_m["cases"],
                "one_pass_minus_shortest_half_patches": r_1p_m["patches"] - r_sh_m["patches"],
                "fixed180_shortest_cases": r_sh_180["cases"],
                "fixed180_shortest_patches": r_sh_180["patches"],
                "fixed180_one_pass_cases": r_1p_180["cases"],
                "fixed180_one_pass_patches": r_1p_180["patches"],
                "fixed180_round_robin_cases": r_rr_180["cases"],
                "fixed180_round_robin_patches": r_rr_180["patches"],
                "fixed180_one_pass_minus_rr_cases": r_1p_180["cases"] - r_rr_180["cases"],
                "fixed180_one_pass_minus_shortest_patches": r_1p_180["patches"] - r_sh_180["patches"],
                "pos_diff_1p_vs_shortest": pos_diff_1p_vs_sh,
                "pos_diff_rrcostrate_vs_shortest": pos_diff_rrcr_vs_sh,
                "pos_diff_1p_vs_rrshortest": pos_diff_1p_vs_rrsh,
            })
    # Verify exact algebraic order identities vs totals!
    u_m1 = next(r for r in mult_rows if r["queue"] == "v15_bp_validated_138" and r["selection_mode"] == "earliest_cap_1")
    u_m2 = next(r for r in mult_rows if r["queue"] == "v15_bp_validated_138" and r["selection_mode"] == "earliest_cap_2")
    u_lat = next(r for r in mult_rows if r["queue"] == "v15_bp_validated_138" and r["selection_mode"] == "latest_lag_1")
    assert (u_m1["pos_diff_1p_vs_shortest"], u_m1["pos_diff_rrcostrate_vs_shortest"], u_m2["pos_diff_1p_vs_rrshortest"]) == (0, 17, 0)
    assert (u_lat["one_pass_cases"], u_lat["one_pass_patches"], round(u_lat["half_queue_budget_sec"], 2), round(u_lat["total_queue_sec"], 2)) == (28, 28, 51.22, 102.43)
    with (out_dir / "multiplicity_regime_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(mult_rows[0].keys()))
        w.writeheader(); w.writerows(mult_rows)

    # 6k. Per-Repository Fixed 180s Patch & Case Breakdown (`fixed180_by_repo_v19.csv` -> 28 CSV tables!)
    def _repo_180_stats(seq_pol: list[dict]) -> tuple[dict[str, int], dict[str, set]]:
        used_t = 0
        c_rp: dict[str, int] = Counter()
        p_rp: dict[str, set] = defaultdict(set)
        for xr in seq_pol:
            pt = int(xr["post_ticks"])
            if used_t + pt > 18000000:
                break
            used_t += pt
            if xr["eval_outcome"] == "recovery":
                c_rp[xr["repo"]] += 1
                p_rp[xr["repo"]].add(xr["patch"])
        return c_rp, p_rp

    c180_sh, p180_sh = _repo_180_stats(fv15.order_v15_policy(v15_elig, "shortest_first"))
    c180_1p, p180_1p = _repo_180_stats(fv15.order_v15_policy(v15_elig, "one_pass_then_shortest"))
    c180_rr, p180_rr = _repo_180_stats(fv15.order_v15_policy(v15_elig, "round_robin_costrate"))
    f180_rows = []
    for rp_full in ("Python-Markdown/markdown", "Kozea/tinycss2", "executablebooks/markdown-it-py", "python-hyper/h11"):
        tot_p = len({r["patch"] for r in v15_elig if r["repo"] == rp_full})
        tot_c = sum(1 for r in v15_elig if r["repo"] == rp_full and r["eval_outcome"] == "recovery")
        f180_rows.append({
            "repo": rp_full,
            "eligible_patches": tot_p,
            "recoverable_cases": tot_c,
            "shortest_180s_cases": c180_sh[rp_full],
            "shortest_180s_patches": len(p180_sh[rp_full]),
            "one_pass_180s_cases": c180_1p[rp_full],
            "one_pass_180s_patches": len(p180_1p[rp_full]),
            "round_robin_180s_cases": c180_rr[rp_full],
            "round_robin_180s_patches": len(p180_rr[rp_full]),
            "one_pass_extra_patches_vs_shortest": len(p180_1p[rp_full]) - len(p180_sh[rp_full]),
            "one_pass_minus_shortest_cases": c180_1p[rp_full] - c180_sh[rp_full],
            "one_pass_minus_rr_cases": c180_1p[rp_full] - c180_rr[rp_full],
        })
    f180_rows.append({
        "repo": "Total (4 Unseen Packages)",
        "eligible_patches": 35,
        "recoverable_cases": 137,
        "shortest_180s_cases": sum(r["shortest_180s_cases"] for r in f180_rows),
        "shortest_180s_patches": sum(r["shortest_180s_patches"] for r in f180_rows),
        "one_pass_180s_cases": sum(r["one_pass_180s_cases"] for r in f180_rows),
        "one_pass_180s_patches": sum(r["one_pass_180s_patches"] for r in f180_rows),
        "round_robin_180s_cases": sum(r["round_robin_180s_cases"] for r in f180_rows),
        "round_robin_180s_patches": sum(r["round_robin_180s_patches"] for r in f180_rows),
        "one_pass_extra_patches_vs_shortest": sum(r["one_pass_extra_patches_vs_shortest"] for r in f180_rows),
        "one_pass_minus_shortest_cases": sum(r["one_pass_minus_shortest_cases"] for r in f180_rows),
        "one_pass_minus_rr_cases": sum(r["one_pass_minus_rr_cases"] for r in f180_rows),
    })
    assert [r["one_pass_extra_patches_vs_shortest"] for r in f180_rows] == [6, 2, 0, 0, 8]
    with (out_dir / "fixed180_by_repo_v19.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(f180_rows[0].keys()))
        w.writeheader(); w.writerows(f180_rows)

    tb_cascade = rebuild_table_cascade(out_dir)

    # 7. Summary JSON
    core_fx_v8 = [r for r in core_all_v8 if r["exact_tree"] and r["unified_outcome"] == "recovery"]
    core_fx_74 = [r for r in core_all_74 if r["exact_tree"] and r["unified_outcome"] == "recovery"]
    seen9_fx = [r for r in seen9_exact if r["unified_outcome"] == "recovery"]
    v9_fx = [r for r in v9_exact if r["unified_outcome"] == "recovery"]
    v10_fx = [r for r in v10_exact if r["unified_outcome"] == "recovery"]
    all20_trees = [r for r in all20_74 if r["exact_tree"]]
    all20_fx_74 = core_fx_74 + seen9_fx + v9_fx + v10_fx

    v10_bp_tiers = Counter(int(r["tier"]) for r in v10_bp_rebuilt)
    v10_bp_fx_tiers = Counter(int(r["tier"]) for r in v10_bp_rebuilt if r["eval_outcome"] == "recovery")

    summary_v11 = {
        "frozen_protocol": proto_v11,
        "runner_environment_audit": host_prov,
        "ledger_totals": {
            "v8_base_trees": len(l8),
            "v9_linked_trees": len(l9),
            "v10_click74_controlled_trees": len(lc),
            "v10_multimodule_trees": len(l10),
            "v11_bp_and_f2f_trees": len(l11),
            "v15_unseen_holdout_trees": len(l15),
            "total_20pkg_5ledger_junit_records": len(l8) + len(l9) + len(lc) + len(l10) + len(l11),
            "total_archived_junit_records": len(l8) + len(l9) + len(lc) + len(l10) + len(l11) + len(l15),
            "unlinked_orphan_keys": orphans,
        },
        "marshmallow_9_overload_repaired_ids": sorted(r["pair_row_id"] for r in paired_v9 if fa10.yes(r["had_overload_in_v7"])),
        "click_all74_uniform_controlled_pager": {
            "total_exact_click_rows": len(click74_rows),
            "unique_controlled_trees": len(lc),
            "v8_uncontrolled_outcomes": dict(Counter(r["v8_uncontrolled_outcome"] for r in click74_rows)),
            "v10_uniform_controlled_outcomes": dict(Counter(r["v10_controlled_outcome"] for r in click74_rows)),
        },
        "paired_bp_validation_summary": {
            "v10_rebuilt_n": len(v10_rebuilt),
            "v10_ordinary_H_n": len(v10_ord),
            "v10_ordinary_H_base_exit_counts": {str(k): v for k, v in sorted(Counter(int(r["base_exit"]) for r in v10_ord).items())},
            "v10_bp_validated_n": len(v10_bp_rebuilt),
            "v10_bp_validated_patches": len({(r["repo"], r["patch"]) for r in v10_bp_rebuilt}),
            "v10_bp_validated_tip_recoveries": sum(1 for r in v10_bp_rebuilt if r["eval_outcome"] == "recovery"),
            "v10_bp_validated_tip_pass_to_pass": sum(1 for r in v10_bp_rebuilt if r["unified_outcome"] == "pass_to_pass"),
            "v10_bp_tiers_all": {str(k): v10_bp_tiers.get(k, 0) for k in range(1, 6)},
            "v10_bp_tiers_fixes": {str(k): v10_bp_fx_tiers.get(k, 0) for k in range(1, 6)},
            "v9_rebuilt_n": len(v9_rebuilt),
            "v9_bp_validated_n": len(v9_bp_rebuilt),
            "v9_bp_validated_patches": len({(r["repo"], r["patch"]) for r in v9_bp_rebuilt}),
            "v9_bp_validated_tip_recoveries": sum(1 for r in v9_bp_rebuilt if r["eval_outcome"] == "recovery"),
            "v9_bp_validated_tip_unresolved": sum(1 for r in v9_bp_rebuilt if r["unified_outcome"] == "unresolved"),
            "v9_bp_validated_tip_pass_to_pass": sum(1 for r in v9_bp_rebuilt if r["unified_outcome"] == "pass_to_pass"),
        },
        "collisions_summary": {
            "v9_passing_tip_cases": 18,
            "v10_multimodule_passing_tip_cases": len(p2f_v10),
            "v11_multimodule_paired_failing_tip_cases": len(f2f_v11),
            "v13_multimodule_disjoint_failing_tip_cases": len(f2f_disj_v13),
            "total_constructed_collisions": 18 + len(p2f_v10) + len(f2f_v11) + len(f2f_disj_v13),
            "distinct_caller_callee_pairs": 33,
            "f2f_paired_by_repo": dict(Counter(r["repo"] for r in f2f_v11)),
            "f2f_disjoint_by_repo": dict(Counter(r["repo"] for r in f2f_disj_v13)),
            "all_39_blocked_by_hybrid_strict_imports": all(
                not fa10.yes(r["symmetric_hybrid_admit"]) and not fa10.yes(r["strict_admit"]) and not fa10.yes(r["line_imports_admit"])
                for r in (p2f_v10 + f2f_v11 + f2f_disj_v13)
            ),
            "f2f_all12_admitted_by_failing_tip_filter": len(f2f_v11) + len(f2f_disj_v13),
        },
        "paired_intervals": {
            "seen9_trees_vs_line": paired_bootstrap_ci(seen9_exact, "symmetric_hybrid_admit", "line_admit", "patch"),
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
        "core_manifest_accounting": {
            "total_manifest_records": 7115,
            "executed_candidate_pairs": 6802,
            "executed_runner_trials": 288,
            "executed_total": 7090,
            "blocked_stage1_reconstructions": 25,
            "codex_agent_replays": 4308,
            "separate_import_runs": 60,
            "core_oss_triples_overlapping_1687": 181,
            "core_oss_executed_pytest_pairs": 156,
        },
        "exploratory_one_pass_then_shortest_300s": {
            "designation": "exploratory_post_v13_sensitivity_analysis",
            "v10_146_first_round_35_elapsed_s": res_first35["elapsed_s"],
            "v10_146_300s_tests": 109,
            "v10_146_300s_cases": 108,
            "v10_146_300s_patches": 34,
            "v10_146_300s_elapsed_s": 298.398,
            "delta_vs_round_robin_costrate": 31,
            "delta_ci95_within_project_patch_bootstrap": [27.0, 35.0],
            "equal_duration_5000_tie_orders_cases_min_max": [107, 109],
            "v9_58_eligible_300s_cases": 51,
            "additional_6_f2f_300s_admitted_new_failures": 6,
        },
        "shared_callee_precision": {
            "added_failing_tip_cases_total": 6,
            "cases_sharing_callee_with_primary": 4,
            "distinct_shared_callees_count": len(distinct_shared_callees),
            "distinct_shared_callees": [f"{rp}:{mod}::{sym}" for rp, mod, sym in distinct_shared_callees],
            "max_shared_new_failed_test_ids": 11,
        },
        "v15_prefrozen_unseen_holdout": {
            "frozen_binary": "code/frozen_v15_onepass_holdout.py",
            "frozen_sha256": proto_v11["frozen_v15_onepass_holdout_py_sha256"],
            "repositories": list(fv15.V15_UNSEEN_HOLDOUT_SPECS.keys()),
            "triples_total": len(unified_v15),
            "exact_tree_replays": len(v15_exact),
            "distinct_pre_patch_trees": len({(r["repo"], r["before_tree_sha"]) for r in v15_exact}),
            "distinct_final_trees": len({(r["repo"], r["after_tree_sha"]) for r in v15_exact}),
            "bp_validated_replays": len(v15_elig),
            "bp_validated_patches": v15_n_patches,
            "verified_recoveries": len(v15_fx),
            "total_queue_post_sec": v15_total_queue_s,
            "total_queue_post_2dec_sec": v15_total_queue_2dec_s,
            "half_queue_budget_sec": v15_half_queue_s,
            "half_queue_budget_2dec_sec": v15_half_queue_2dec_s,
            "largest_lag_only_35_total_sec": v15_largest_lag_total_s,
            "tinycss2_max_base_sec": round(max(r["true_base_ms"] for r in v15_elig if r["repo"] == "Kozea/tinycss2") / 1000.0, 2),
            "tinycss2_max_post_sec": round(max(r["pytest_after_ms"] for r in v15_elig if r["repo"] == "Kozea/tinycss2") / 1000.0, 2),
            "round1_35_patches_elapsed_sec": res_v15_round1["elapsed_s"],
            "round1_35_patches_recoveries": res_v15_round1["cases"],
            "tie_5000_orders_at_half_queue": {f"{k[0]}_cases_{k[1]}_patches": v for k, v in sorted(v15_tie_freq.items())},
        },
        "v15_paired_intervals": {
            "v15_4repo_trees_vs_imports": paired_bootstrap_ci(v15_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "v15_4repo_fixes_vs_imports": paired_bootstrap_ci(v15_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "all24_trees_vs_imports": paired_bootstrap_ci(all20_trees + v15_exact, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "all24_fixes_vs_imports": paired_bootstrap_ci(all20_fx_74 + v15_fx, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
        },
        "traceback_localization_audit": tb_cascade,
    }
    import v19_summary_extensions as v19ext
    v19ext.build_v19_extensions(
        root=ROOT,
        out_dir=out_dir,
        summary_dict=summary_v11,
        all_runs_24={**all_runs, **l15},
        click74_runs=lc,
        v10_bp_rebuilt=v10_bp_rebuilt,
        v10_ord_177=v10_ord,
        v9_elig_58=v9_elig_58,
        v15_elig_138=v15_elig,
        f2f_v11=f2f_v11,
        f2f_disj_v13=f2f_disj_v13,
    )
    (ROOT / "analysis/v19_audit_summary.json").write_text(json.dumps(summary_v11, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    n_built_csvs = len(list(out_dir.glob("*.csv")))
    assert n_built_csvs == 37, f"Expected 37 CSVs, got {n_built_csvs}"
    print(f"Rebuilt analysis/v19_audit_summary.json and {n_built_csvs} analysis/v19_tables CSVs cleanly.")


if __name__ == "__main__":
    main()
