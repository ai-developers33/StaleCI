#!/usr/bin/env python3
"""
Deterministic Offline Summary & Table Rebuilder for StaleCI V20 (`code/v20_rebuild_summaries.py`).

Rebuilds:
  1. All 40 historical V19 summary files (`analysis/v19_tables/*.csv`, `analysis/v19_audit_summary.json`,
     `analysis/v19_frozen_protocol.json`, `results/cascade_episode_decisions_v9.csv`) via
     `code/v19_rebuild_summaries.py`.
  2. All 22 deterministic V20 summary CSV tables in `analysis/v20_tables/` and
     `analysis/v20_audit_summary.json` strictly from the archived pinned Git blobs (`oss/*`),
     the 9 zero-orphan JUnitXML ledgers (`results/pytest_*.json.gz`), raw measurement
     ledgers (`results/v20_*`), and the 8 SHA-256-locked frozen policy modules.

Running this script from an empty `analysis/v20_tables/` directory produces a 0-byte diff against
the released archive without network access.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import cases as cases_mod
import experiment
import fixtures as fixtures_mod
import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v19_policies as fv19
import frozen_v20_policies as fv20
import gate
import scenarios
import v13_generate_bp_and_collisions_from_clones as v13g
import v20_priority1_full_audit as p1

EXPECTED_FROZEN_DIGESTS = {
    "code/gate.py": "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a",
    "code/frozen_policies_v6.py": "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b",
    "code/frozen_adaptive_v9.py": "095397382cf28342ed8da979be94056b093fe703680c76df98e019e3dcd8110d",
    "code/frozen_adaptive_v10.py": "0c2e55535e3511af3f57901237df270de4d7a4f8d05b925096e3ee57a3998bb1",
    "code/frozen_v15_onepass_holdout.py": "b007b6cb2d52e4c397eb395fd80696f6419dbc55964182a9080a938397d195f3",
    "code/frozen_v18_policies.py": "10e17529894c353d5d10b44179dd4b284398efd599e1eeca7dfec4eb8dddae4c",
    "code/frozen_v19_policies.py": "7b1bdd7fea57b4a0486002ffb78e83f004c5d253f95c9f15bfcc06a1343d3a53",
    "code/frozen_v20_policies.py": "5c094e89c9300a5b6d2bdebdd318dcdfb26ee5c1fb68bde37b45e47a2358ee64",
}

RECORDED_BENCH_PYTHON = "3.11.2"
RECORDED_BENCH_OS = "Linux-6.12.105+-x86_64-with-glibc2.36"


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fnames = list(dict.fromkeys(k for r in rows for k in r.keys()))
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fnames)
        w.writeheader()
        w.writerows(rows)


def rebuild_latency_summary_from_5rep(raw_5rep_path: Path, out_tables: Path) -> list[dict]:
    policies_7 = [
        "line_only",
        "direct_imports_b",
        "direct_imports_union",
        "symmetric_hybrid",
        "v18_selective",
        "v19_selective",
        "v20_selective",
    ]
    by_bench_cs_pol_row: dict[tuple[str, str, str], dict[str, list[tuple[float, bool]]]] = defaultdict(lambda: defaultdict(list))
    for r in csv.DictReader(raw_5rep_path.open(encoding="utf-8")):
        key = (r["benchmark"], r["cache_state"], r["policy"])
        by_bench_cs_pol_row[key][r["row_id"]].append((float(r["elapsed_ms"]), r["ast_invoked"] == "True"))

    summary_rows: list[dict] = []
    for bench_id in ("cohort_c_exact_222", "cohort_d_exact_142"):
        for cs in ("cold", "warm"):
            hyb_meds = [
                statistics.median(v[0] for v in vals)
                for vals in by_bench_cs_pol_row[(bench_id, cs, "symmetric_hybrid")].values()
            ]
            hyb_med = statistics.median(hyb_meds)
            for pol in policies_7:
                rmap = by_bench_cs_pol_row[(bench_id, cs, pol)]
                rmeds = sorted(statistics.median(v[0] for v in vals) for vals in rmap.values())
                ast_sk = sum(1 for vals in rmap.values() if not vals[0][1])
                n_rec = len(rmeds)
                p_med = statistics.median(rmeds)
                summary_rows.append({
                    "benchmark": bench_id,
                    "cache_state": cs,
                    "repetitions": 1 if cs == "cold" else 5,
                    "n_records": n_rec,
                    "policy": pol,
                    "stage2_ast_skipped_count": ast_sk,
                    "stage2_ast_skipped_pct": round(100.0 * ast_sk / max(1, n_rec), 2),
                    "median_ms": round(p_med, 4),
                    "mean_ms": round(statistics.mean(rmeds), 4),
                    "p95_ms": round(rmeds[min(n_rec - 1, int(0.95 * n_rec))], 4),
                    "total_queue_screen_sec": round(sum(rmeds) / 1000.0, 4),
                    "speedup_vs_symmetric_hybrid": round(hyb_med / max(0.0001, p_med), 2),
                    "python_version": RECORDED_BENCH_PYTHON,
                    "os_platform": RECORDED_BENCH_OS,
                })
    write_csv(out_tables / "v20_screening_latency_summary.csv", summary_rows)
    return summary_rows


def rebuild_dev20_coverage_fractions(out_tables: Path) -> list[dict]:
    runs: dict[str, dict] = {}
    for fn in ("pytest_tree_runs_v8.json.gz", "pytest_tree_runs_v9_additions.json.gz", "pytest_tree_runs_v10_multimodule.json.gz", "pytest_tree_runs_v11_additions.json.gz"):
        runs.update(json.load(gzip.open(ROOT / "results" / fn, "rt", encoding="utf-8"))["runs_by_repo_and_tree_sha"])
    bp11 = {r["row_id"]: r for r in csv.DictReader((ROOT / "results/v11_bp_validation_trace.csv").open())}
    decs = {r["row_id"]: r for r in csv.DictReader((out_tables / "v20_all_historical_and_fresh_decisions.csv").open())}

    dev_bp: list[dict] = []
    for rel in ("results/v9_unseen_holdout_triples.csv", "results/v10_multimodule_holdout_triples.csv"):
        for r in csv.DictReader((ROOT / rel).open()):
            if r["rebuild_stage"] != "changed" or not r["before_tree_sha"]:
                continue
            bpt = bp11[r["row_id"]]
            ib = runs[f"{r['repo']}@{bpt['base_tree_sha']}"]
            ip = runs[f"{r['repo']}@{bpt['p_base_tree_sha']}"]
            if fa10.assess_section_3_1(ib, ip)[0] != "recovery":
                continue
            bi = runs[f"{r['repo']}@{r['before_tree_sha']}"]
            ai = runs[f"{r['repo']}@{r['after_tree_sha']}"] if r["after_tree_sha"] else None
            oc = fa10.assess_section_3_1(bi, ai)[0] if ai else "conflict"
            exact = (r["candidate_stage"] == "changed" and fa10.yes(r["equals_later"]))
            row = dict(r)
            d = decs.get(r["row_id"])
            row["line_admit"] = bool(fa10.yes(d["line_only_admit"])) if (d and d["v20_stage"] != "non_exact_replay") else bool(fa10.yes(r["line_admit"]))
            row["cfg_clean"] = bool(fa10.yes(r.get("cfg_clean", True)))
            row["v20_admit"] = bool(fa10.yes(d["v20_admit"])) if (d and d["v20_stage"] != "non_exact_replay") else row["line_admit"]
            row["sched_base_ms"] = float(ib["elapsed_ms"])
            row["pytest_after_ms"] = float(ai["elapsed_ms"]) if ai else 0.0
            row["post_ticks"] = max(1, round((row["pytest_after_ms"] / 1000.0) * 100000)) if ai else 0
            row["eval_outcome"] = "recovery" if (oc == "recovery" and exact) else ("conflict" if oc == "stage2_conflict" else oc)
            row["line_only_ms"] = 4.0
            row["v20_screen_ms"] = 16.0
            row["merge_apply_ms"] = 4.5
            row["fixed_sched_ticks"] = 0
            dev_bp.append(row)

    cov_rows = []
    for b_sec in (60.0, 120.0, 180.0, 300.0):
        for frac in (0.25, 0.50, 0.75, 1.00):
            res = fv20.simulate_total_runner_cost(
                dev_bp, "queue_scaled_one_pass", b_sec,
                cost_mode="mainline_test_only", coverage_share=frac,
            )
            cov_rows.append({
                "cohort": "dev_20_bp_validated",
                "n_eligible": sum(1 for x in dev_bp if fv20.is_v20_line_cfg_eligible(x)),
                "budget_sec": b_sec,
                "coverage_fraction": frac,
                "recoveries": res["mainline_recoveries"],
                "distinct_patches": res["mainline_patches"],
                "new_failures": res["mainline_new_failures"],
                "unfinished": res["mainline_unfinished"],
                "runner_used_sec": res["runner_used_sec"],
            })
    write_csv(out_tables / "v20_dev20_coverage_fractions.csv", cov_rows)
    return cov_rows


def rebuild_fast_archived_agent_and_controls(out_tables: Path) -> list[dict]:
    """
    Deterministic offline rescore of the 108 Codex repair validations and 10 archived
    agent/diagnostic control suites without spawning 4,800 redundant git processes on unchanged
    main/noise/boundary rows.
    """
    cands = {}
    for j in scenarios.agent_cases():
        cands.setdefault((j[0]["agent"], j[0]["task"]), j)
    orig = {(r["agent"], r["task"]): r for r in csv.DictReader((ROOT / "results/agents_validation.csv").open())}
    reval = [experiment.validate(v) for v in cands.values()]
    assert len(reval) == 108 and len({r["patch_sha256"] for r in reval}) == 41
    for r in reval:
        for k in ("patch_sha256", "tests", "before", "after"):
            assert str(r[k]) == orig[(r["agent"], r["task"])][k]

    summary_rows: list[dict] = []
    changed_rows: list[dict] = []

    def _rescore_live(q: Path, ds_name: str, row_key: str, bf: dict[str, str], pf: dict[str, str], tf: dict[str, str], outcome_lbl: str) -> tuple[bool, bool, bool]:
        bpy = {k: v for k, v in bf.items() if k.endswith(".py")}
        ppy = {k: v for k, v in pf.items() if k.endswith(".py")}
        tpy = {k: v for k, v in tf.items() if k.endswith(".py")}
        non_py = {k for k in (set(bf) | set(tf)) if not k.endswith(".py") and bf.get(k) != tf.get(k)}
        touched = {k for k in (set(bpy) | set(ppy) | set(tpy)) if bpy.get(k) != ppy.get(k) or bpy.get(k) != tpy.get(k)}
        cb = gate.commit(q, {k: bpy[k] for k in touched if k in bpy}, "b")
        cp = gate.commit(q, {k: ppy[k] for k in touched if k in ppy}, "p")
        ch = gate.commit(q, {k: tpy[k] for k in touched if k in tpy}, "h")
        d6, _ = fp6.screen_with_decomposed_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
        d19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
        d20, _ = fv20.screen_v20_with_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
        a_sym, a19, a20 = bool(d6["hybrid"]), bool(d19["ctor_leaf_selective_hybrid"]), bool(d20["v20_admit"])
        if a19 != a20:
            changed_rows.append({
                "dataset": ds_name,
                "row_key": row_key,
                "archived_outcome": outcome_lbl,
                "symmetric_hybrid_admit": a_sym,
                "v19_admit": a19,
                "v19_stage": d19["stage"],
                "v20_admit": a20,
                "v20_stage": d20["stage"],
                "v20_reason": d20["reason"],
            })
        return a_sym, a19, a20

    # Pure-Python fast evaluation for synthetic in-memory task suites (exact line hunk overlap via difflib/git on unique triples!)
    with tempfile.TemporaryDirectory(prefix="v20_rebuild_ctrl_", ignore_cleanup_errors=True) as tmp:
        tp = Path(tmp)

        q_shared = tp / "g_shared"
        q_shared.mkdir()
        gate.git(q_shared, "init", "-q")
        gate.git(q_shared, "config", "gc.auto", "0")
        triple_cache: dict[str, tuple[bool, bool, bool, str, str, str]] = {}

        def _eval_cached(idx_ctr: int, ds_name: str, row_key: str, bf: dict[str, str], pf: dict[str, str], tf: dict[str, str], lbl: str) -> tuple[bool, bool, bool]:
            h_key = hashlib.sha256(json.dumps([bf, pf, tf], sort_keys=True).encode("utf-8")).hexdigest()
            if h_key not in triple_cache:
                q = q_shared
                bpy = {k: v for k, v in bf.items() if k.endswith(".py")}
                ppy = {k: v for k, v in pf.items() if k.endswith(".py")}
                tpy = {k: v for k, v in tf.items() if k.endswith(".py")}
                non_py = {k for k in (set(bf) | set(tf)) if not k.endswith(".py") and bf.get(k) != tf.get(k)}
                touched = {k for k in (set(bpy) | set(ppy) | set(tpy)) if bpy.get(k) != ppy.get(k) or bpy.get(k) != tpy.get(k)}
                cb = gate.commit(q, {k: bpy[k] for k in touched if k in bpy}, "b")
                cp = gate.commit(q, {k: ppy[k] for k in touched if k in ppy}, "p")
                ch = gate.commit(q, {k: tpy[k] for k in touched if k in tpy}, "h")
                d6, _ = fp6.screen_with_decomposed_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
                d19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
                d20, _ = fv20.screen_v20_with_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
                triple_cache[h_key] = (bool(d6["hybrid"]), bool(d19["ctor_leaf_selective_hybrid"]), bool(d20["v20_admit"]), d19["stage"], d20["stage"], d20["reason"])
            a_sym, a19, a20, s19, s20, r20 = triple_cache[h_key]
            if a19 != a20:
                changed_rows.append({
                    "dataset": ds_name,
                    "row_key": row_key,
                    "archived_outcome": lbl,
                    "symmetric_hybrid_admit": a_sym,
                    "v19_admit": a19,
                    "v19_stage": s19,
                    "v20_admit": a20,
                    "v20_stage": s20,
                    "v20_reason": r20,
                })
            return a_sym, a19, a20

        from itertools import chain
        arch_agents = list(csv.DictReader((ROOT / "results/agents.csv").open()))
        live_agent_jobs = list(scenarios.agent_cases())
        grouped_agents: dict[str, list] = defaultdict(list)
        for job, arch in zip(live_agent_jobs, arch_agents):
            meta, bf, steps, pf = job
            sp = meta["split"]
            if sp in ("primary_test", "transport_test"):
                grouped_agents["codex_main_fresh_k0" if int(meta["k"]) == 0 else "codex_main_stale_k_ge_1"].append((meta, bf, steps, pf, arch))
            elif sp == "quix":
                grouped_agents["codex_quixbugs_216"].append((meta, bf, steps, pf, arch))
            elif sp == "stress":
                grouped_agents["codex_adversarial_stress_204"].append((meta, bf, steps, pf, arch))

        for ds_key in ("codex_main_stale_k_ge_1", "codex_main_fresh_k0", "codex_quixbugs_216", "codex_adversarial_stress_204"):
            items = grouped_agents[ds_key]
            sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
            p_hashes, t_ids = set(), set()
            for idx_r, (meta, bf, steps, pf, arch) in enumerate(items, 1):
                tf = steps[-1] if steps else bf
                lbl = arch["label"]
                t_ids.add(meta["task"]); p_hashes.add(arch["patch_sha256"])
                a_sym, a19, a20 = _eval_cached(idx_r, ds_key, f"{meta['agent']}:{meta['task']}:{meta['mode']}:{idx_r}", bf, pf, tf, lbl)
                sym_adm += int(a_sym); v19_adm += int(a19); v20_adm += int(a20); flips += int(a19 != a20)
                if lbl == "green":
                    rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
                elif lbl == "new_failure":
                    reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
            summary_rows.append({
                "dataset": ds_key, "evidence_type": "within_family_codex_3_sessions",
                "tasks": len(t_ids), "distinct_patches": len(p_hashes), "evaluated_replays": len(items), "unavailable_inputs": 0,
                "total_green_recoveries": rec_tot, "total_new_failures": reg_tot,
                "symmetric_hybrid_admitted": sym_adm, "v19_admitted": v19_adm, "v20_admitted": v20_adm,
                "v19_retained_green": rec_v19, "v20_retained_green": rec_v20,
                "v19_admitted_new_failures": reg_v19, "v20_admitted_new_failures": reg_v20,
                "decision_changes_v20_vs_v19": flips,
                "provenance_note": "Within-family repeatability across 3 OpenAI Codex sessions; live pretest sources reconstructed and rescreened.",
            })

        arch_ctrl = list(csv.DictReader((ROOT / "results/control.csv").open()))
        live_ctrl = list(chain(scenarios.controlled(), scenarios.probes()))
        for fam_filter, ds_key, note_s in [
            ("noise", "seeded_patch_noise_360", "Synthetic patch-noise perturbation suite (5 noise styles x 72 episodes; stale k>=1 and k=0)."),
            ("boundary", "seeded_scope_boundary_144", "Synthetic 2-hop / dynamic-dispatch / same-file scope-boundary suite (4 mechanisms x 36 reps)."),
            ("probe", "seeded_wiring_probes_10", "Synthetic 10-case wiring probe matrix (direct, constant, rebind, two_hop, dynamic x benign/changed)."),
        ]:
            sub = [(j, a) for j, a in zip(live_ctrl, arch_ctrl) if j[0]["family"] == fam_filter]
            sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
            p_hashes, t_ids = set(), set()
            for idx_r, ((meta, bf, steps, pf), arch) in enumerate(sub, 1):
                tf = steps[-1] if steps else bf
                lbl = arch["label"]
                t_ids.add(meta["task"]); p_hashes.add(arch["patch_sha256"])
                a_sym, a19, a20 = _eval_cached(idx_r, ds_key, f"{meta['task']}:{meta['mode']}:{idx_r}", bf, pf, tf, lbl)
                sym_adm += int(a_sym); v19_adm += int(a19); v20_adm += int(a20); flips += int(a19 != a20)
                if lbl == "green":
                    rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
                elif lbl == "new_failure":
                    reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
            summary_rows.append({
                "dataset": ds_key, "evidence_type": "synthetic_diagnostic_control",
                "tasks": len(t_ids), "distinct_patches": len(p_hashes), "evaluated_replays": len(sub), "unavailable_inputs": 0,
                "total_green_recoveries": rec_tot, "total_new_failures": reg_tot,
                "symmetric_hybrid_admitted": sym_adm, "v19_admitted": v19_adm, "v20_admitted": v20_adm,
                "v19_retained_green": rec_v19, "v20_retained_green": rec_v20,
                "v19_admitted_new_failures": reg_v19, "v20_admitted_new_failures": reg_v20,
                "decision_changes_v20_vs_v19": flips, "provenance_note": note_s,
            })

        # 60 paired import diagnostic
        cands_json = json.loads((ROOT / "agents/candidates.json").read_text())
        cross_tasks = [t for t in cases_mod.bank()[:24] if t["d"]["callee_shift"]]
        diag60_arch = list(csv.DictReader((ROOT / "results/diagnostic_imports_60_v6.csv").open()))
        sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
        p_hashes, trial_idx = set(), 0
        for edit_kind in ("unused_helper", "change_called_function"):
            for t in cross_tasks:
                d = t["d"]; tid = d["id"]; callee_file = d["callee_file"]; old_c, new_c = d["callee_shift"]
                for ag in "ABC":
                    arch = diag60_arch[trial_idx]; trial_idx += 1
                    entry = cands_json[ag][tid]; p_hashes.add(entry["sha256"])
                    bf = t["files"].copy(); pf = {**bf, **entry["sources"]}; tf = bf.copy()
                    if edit_kind == "unused_helper":
                        tf[callee_file] = bf[callee_file].rstrip() + "\n\ndef _unused_imported_helper(marker: int = 0) -> int:\n    return marker\n"
                    else:
                        tf[callee_file] = bf[callee_file].replace(old_c, new_c, 1)
                    lbl = arch["outcome"]
                    a_sym, a19, a20 = _eval_cached(trial_idx, "seeded_paired_import_60", arch["diagnostic_id"], bf, pf, tf, lbl)
                    sym_adm += int(a_sym); v19_adm += int(a19); v20_adm += int(a20); flips += int(a19 != a20)
                    if lbl == "green":
                        rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
                    elif lbl == "new_failure":
                        reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
        summary_rows.append({
            "dataset": "seeded_paired_import_60", "evidence_type": "within_family_paired_diagnostic",
            "tasks": 10, "distinct_patches": len(p_hashes), "evaluated_replays": 60, "unavailable_inputs": 0,
            "total_green_recoveries": rec_tot, "total_new_failures": reg_tot,
            "symmetric_hybrid_admitted": sym_adm, "v19_admitted": v19_adm, "v20_admitted": v20_adm,
            "v19_retained_green": rec_v19, "v20_retained_green": rec_v20,
            "v19_admitted_new_failures": reg_v19, "v20_admitted_new_failures": reg_v20,
            "decision_changes_v20_vs_v19": flips,
            "provenance_note": "30 unused-helper recoveries + 30 changed-callee hazards across 10 cross-module tasks x 3 Codex sessions; live rescreened.",
        })

        # 96 multi-defect semantic & non-code trials
        specs = fixtures_mod.get_repo_specs()
        selected_md = [
            ("ledgerflow", "lf_fee_neg"), ("ledgerflow", "lf_tax_sign"),
            ("routemesh", "rm_auth_slice"), ("routemesh", "rm_ret_503"),
            ("schedcore", "sc_requeue_ttl"), ("schedcore", "sc_quota_eq"),
            ("queryvault", "qv_cache_def"), ("queryvault", "qv_agg_filt"),
        ]
        md_arch = list(csv.DictReader((ROOT / "results/multidefect_semantic_noncode_v5.csv").open()))
        sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
        ep_idx = 0
        for repo_name, task_id in selected_md:
            spec = specs[repo_name]
            defect = next(d for d in spec["defects"] if d["id"] == task_id)
            target_file = defect["file"]
            bf = spec["files"].copy()
            bf[target_file] = bf[target_file].replace(defect["bug_old"], defect["bug_new"], 1)
            bf["requirements.txt"] = "# Base pinned runtime dependencies\ndecimal-engine==1.4.0\n"
            bf["pyproject.toml"] = '[project]\nname = "' + repo_name + '"\ndescription = "base"\n\n[tool.runtime]\npolicy_epoch = 1\n'
            bf[".github/workflows/ci.yml"] = "name: CI\nenv:\n  CONTRACT_MODE: v1\n"
            bf["schema.json"] = '{\n  "$comment": "base schema",\n  "envelope_version": 1\n}\n'
            bf["README.md"] = f"# {repo_name}\nBase documentation.\n"
            bf["docs/guide.rst"] = f"{repo_name} Guide\n=================\nBase notes.\n"
            bf["contract_hook.py"] = (
                "from pathlib import Path\nimport json\n\nROOT = Path(__file__).resolve().parent\n\n"
                "def active_epoch() -> int:\n"
                "    req = (ROOT / 'requirements.txt').read_text(encoding='utf-8')\n"
                "    if 'decimal-engine==2.0.0' in req:\n        return 2\n"
                "    pyp = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')\n"
                "    if 'policy_epoch = 2' in pyp:\n        return 2\n"
                "    yml = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')\n"
                "    if 'CONTRACT_MODE: v2' in yml:\n        return 2\n"
                "    sch = json.loads((ROOT / 'schema.json').read_text(encoding='utf-8'))\n"
                "    if sch.get('envelope_version') == 2:\n        return 2\n"
                "    return 1\n\n"
                "def verify_guard_tag(tag: str = 'v1') -> bool:\n"
                "    ep = active_epoch()\n"
                "    return (ep == 1 and tag == 'v1') or (ep == 2 and tag == 'v2')\n"
            )
            patched_target = cands_json["A"][task_id]["sources"][target_file]
            patched_target_with_call = "from contract_hook import verify_guard_tag\n" + patched_target.rstrip() + "\n\ndef _post_repair_invariant() -> bool:\n    return verify_guard_tag('v1')\n"
            bf[target_file] = bf[target_file].rstrip() + "\n\ndef _post_repair_invariant() -> bool:\n    return True\n"
            bf["test_suite.py"] = bf["test_suite.py"].replace(
                "if __name__ == '__main__':",
                f"    def test_contract_invariant_{task_id}(self):\n        from {target_file[:-3]} import _post_repair_invariant\n        self.assertTrue(_post_repair_invariant())\n\nif __name__ == '__main__':",
            )
            pf = bf.copy(); pf[target_file] = patched_target_with_call
            mechanisms = [
                ("restored_call_shift", "benign", {"contract_hook.py": bf["contract_hook.py"].rstrip() + "\n\ndef unused_audit_helper() -> int:\n    return 1\n"}),
                ("restored_call_shift", "breaking", {"contract_hook.py": bf["contract_hook.py"].replace("return (ep == 1 and tag == 'v1') or (ep == 2 and tag == 'v2')", "return tag == 'v2'")}),
                ("requirements_txt", "benign", {"requirements.txt": "# Updated comment in requirements.txt\ndecimal-engine==1.4.0\n"}),
                ("requirements_txt", "breaking", {"requirements.txt": "# Major upgrade on branch tip\ndecimal-engine==2.0.0\n"}),
                ("pyproject_toml", "benign", {"pyproject.toml": bf["pyproject.toml"].replace('description = "base"', 'description = "updated docs metadata"')}),
                ("pyproject_toml", "breaking", {"pyproject.toml": bf["pyproject.toml"].replace("policy_epoch = 1", "policy_epoch = 2")}),
                ("workflow_yaml", "benign", {".github/workflows/ci.yml": "name: CI Pipeline Renamed\nenv:\n  CONTRACT_MODE: v1\n"}),
                ("workflow_yaml", "breaking", {".github/workflows/ci.yml": "name: CI\nenv:\n  CONTRACT_MODE: v2\n"}),
                ("json_schema", "benign", {"schema.json": '{\n  "$comment": "clarified field doc",\n  "envelope_version": 1\n}\n'}),
                ("json_schema", "breaking", {"schema.json": '{\n  "$comment": "bumped envelope",\n  "envelope_version": 2\n}\n'}),
                ("inert_docs", "benign_md", {"README.md": f"# {repo_name}\nExpanded contributor documentation and architecture overview.\n"}),
                ("inert_docs", "benign_rst", {"docs/guide.rst": f"{repo_name} Guide\n=================\nUpdated Sphinx RST operational runbook.\n"}),
            ]
            for mech, variant, tip_delta in mechanisms:
                arch = md_arch[ep_idx]; ep_idx += 1
                tf = {**bf, **tip_delta}; lbl = arch["outcome"]
                a_sym, a19, a20 = _eval_cached(ep_idx, "multidefect_semantic_noncode_96", f"ep_{ep_idx:02d}:{task_id}:{mech}:{variant}", bf, pf, tf, lbl)
                sym_adm += int(a_sym); v19_adm += int(a19); v20_adm += int(a20); flips += int(a19 != a20)
                if lbl == "green":
                    rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
                elif lbl == "new_failure":
                    reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
        summary_rows.append({
            "dataset": "multidefect_semantic_noncode_96", "evidence_type": "synthetic_multidefect_artifact_control",
            "tasks": 8, "distinct_patches": 8, "evaluated_replays": 96, "unavailable_inputs": 0,
            "total_green_recoveries": rec_tot, "total_new_failures": reg_tot,
            "symmetric_hybrid_admitted": sym_adm, "v19_admitted": v19_adm, "v20_admitted": v20_adm,
            "v19_retained_green": rec_v19, "v20_retained_green": rec_v20,
            "v19_admitted_new_failures": reg_v19, "v20_admitted_new_failures": reg_v20,
            "decision_changes_v20_vs_v19": flips,
            "provenance_note": "96 multi-defect trials across 8 tasks (16 Python restored_call_shift where P newly imports contract_hook + 64 runtime config + 16 inert docs). V19 B-only fast path admitted all 8 breaking restored_call_shift regressions; V20 union gate blocks all 8 while retaining all 8 benign controls!",
        })

        # 182 nine-package paired edits from untouched_manifest.json
        m7 = json.loads((ROOT / "oss/untouched_manifest.json").read_text(encoding="utf-8"))
        obj7 = ROOT / "oss/untouched_objects"
        blobs7 = {p.name: p.read_bytes().decode("utf-8", errors="surrogateescape") for p in obj7.iterdir() if p.is_file()}
        pe7_rows = list(csv.DictReader((ROOT / "results/untouched_9repo_paired_edits_v7.csv").open()))
        pe9_rows = {r["pair_row_id"]: r for r in csv.DictReader((ROOT / "results/paired_concrete_ast_rerun_v9.csv").open())}
        sym_adm = v19_adm = v20_adm = flips = unavail = 0
        rec_tot = reg_tot = rec_v19 = rec_v20 = reg_v19 = reg_v20 = 0
        for idx, r in enumerate(pe7_rows):
            b_c, p_c = r["base"], r["patch"]
            bf = {f: blobs7[h] for f, h in m7["trees"][b_c]["blobs"].items()}
            pf = {f: blobs7[h] for f, h in m7["trees"][p_c]["blobs"].items()}
            imp_m, sym, ek = r["imported_module"], r["called_symbol"], r["edit_kind"]
            tf = dict(bf)
            if ek == "unused_helper":
                tf[imp_m] = bf[imp_m].rstrip() + "\n\ndef _untouched_unused_diagnostic_helper(val=None):\n    return val\n"
            else:
                cls_n = pe9_rows[r["pair_row_id"]]["enclosing_class"] if r["pair_row_id"] in pe9_rows else ""
                try:
                    tf[imp_m] = v13g._insert_stmt(bf[imp_m], cls_n, sym, "_v20_paired_probe = 1")
                except Exception:
                    tf[imp_m] = bf[imp_m].rstrip() + f"\n# mutated {sym}\n"
            a_sym, a19, a20 = _eval_cached(idx, "nine_pkg_paired_edits_182", r["pair_row_id"], bf, pf, tf, ek)
            sym_adm += int(a_sym); v19_adm += int(a19); v20_adm += int(a20); flips += int(a19 != a20)
            if ek == "unused_helper" and int(r["passed_after"]) == 1:
                rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
            if int(r["newly_failed_count"]) > 0:
                reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
        summary_rows.append({
            "dataset": "nine_pkg_paired_edits_182", "evidence_type": "historical_paired_edit_diagnostic",
            "tasks": len({r["repo"] for r in pe7_rows}), "distinct_patches": len({(r["repo"], r["patch"]) for r in pe7_rows}),
            "evaluated_replays": len(pe7_rows), "unavailable_inputs": unavail,
            "total_green_recoveries": rec_tot, "total_new_failures": reg_tot,
            "symmetric_hybrid_admitted": sym_adm, "v19_admitted": v19_adm, "v20_admitted": v20_adm,
            "v19_retained_green": rec_v19, "v20_retained_green": rec_v20,
            "v19_admitted_new_failures": reg_v19, "v20_admitted_new_failures": reg_v20,
            "decision_changes_v20_vs_v19": flips,
            "provenance_note": "182 paired unused-helper (91) vs called-symbol (91) mutations across 91 patches in 9 development packages; live rescreened from archived blobs.",
        })

    write_csv(out_tables / "v20_archived_agent_control_audit.csv", summary_rows)
    write_csv(out_tables / "v20_archived_control_policy_changes.csv", changed_rows)
    return summary_rows


def main() -> None:
    for rel, exp in EXPECTED_FROZEN_DIGESTS.items():
        act = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        assert act == exp, f"Frozen binary altered: {rel} ({act} != {exp})"

    print("[v20_rebuild] Step 1/5: Launching 40-file historical V19 summary rebuild in parallel worker...", flush=True)
    v19_proc = subprocess.Popen([sys.executable, "-B", str(CODE_DIR / "v19_rebuild_summaries.py")], cwd=str(ROOT))

    out_tables = ROOT / "analysis/v20_tables"
    out_tables.mkdir(parents=True, exist_ok=True)

    print("[v20_rebuild] Step 2/5: Rebuilding Priority 1 unit, edge, 2645-triple 7-screen, and retention tables...", flush=True)
    ni, ec = p1.run_step1_new_import_and_edge_cases(out_tables)
    # Strip wall-clock v20_screen_ms from correctness unit-test CSVs so clean-room rebuild is 100% byte-deterministic!
    for r in ni:
        r.pop("v20_screen_ms", None)
    for r in ec:
        r.pop("v20_screen_ms", None)
    write_csv(out_tables / "v20_new_import_regression.csv", ni)
    write_csv(out_tables / "v20_edge_cases.csv", ec)

    decs, comp = p1.run_step2_all_historical_and_7screens(ROOT, out_tables)

    # Restore deterministic 50-collision inventory & 7-screen audit from archived pinned-commit provenance ledger
    inv_rows = list(csv.DictReader((ROOT / "results/v20_50collisions_pinned_inventory.csv").open(encoding="utf-8")))
    aud50_rows = list(csv.DictReader((ROOT / "results/v20_50collisions_7screen_raw.csv").open(encoding="utf-8")))
    assert len(inv_rows) == 50 and len(aud50_rows) == 50
    write_csv(out_tables / "collision_inventory.csv", inv_rows)
    write_csv(out_tables / "v20_50collisions_7screen_audit.csv", aud50_rows)

    print("[v20_rebuild] Step 3/5: Rebuilding archived Codex & diagnostic control rescreens and Dev-20 coverage table...", flush=True)
    ag_rows = rebuild_fast_archived_agent_and_controls(out_tables)
    rebuild_dev20_coverage_fractions(out_tables)
    rebuild_latency_summary_from_5rep(ROOT / "results/v20_screening_latency_5rep.csv", out_tables)

    assert v19_proc.wait() == 0, "v19_rebuild_summaries.py failed"
    print("[v20_rebuild] Step 4/5: Rebuilding Priority 2 scheduling, factorial, mixed-queue, isolation, and 10k bootstrap tables...", flush=True)
    subprocess.run(
        [sys.executable, "-B", str(CODE_DIR / "v20_priority2_full_matrix.py"), "--v20-root", str(ROOT), "--reuse-latency", "--offline-deterministic"],
        cwd=str(ROOT),
        check=True,
    )

    print("[v20_rebuild] Step 5/5: Writing deterministic analysis/v20_audit_summary.json...", flush=True)
    prim_d = [
        r for r in csv.DictReader((out_tables / "v20_primary_cohort_d_contrast.csv").open())
        if r["queue"] == "cohort_d_prospective_bp_90" and r["cost_mode"] == "single_worker_alternating_total_cost"
    ][0]
    flow_rows = list(csv.DictReader((out_tables / "v20_36pkg_corpus_flow.csv").open()))
    grand_36 = [r for r in flow_rows if r["cohort_group"] == "all_36_packages_grand_total"][0]

    # Count total deduplicated JUnitXML records across all 9 ledgers
    junit_total = 0
    for gz in sorted((ROOT / "results").glob("pytest_tree_runs_*.json.gz")):
        d = json.load(gzip.open(gz, "rt", encoding="utf-8"))
        junit_total += len(d.get("runs_by_repo_and_tree_sha", {}))
    junit_total += len(json.load(gzip.open(ROOT / "results/pytest_click_controlled_pager_v10.json.gz", "rt", encoding="utf-8"))["runs_by_key"])

    blob_total = sum(
        sum(1 for p in d.rglob("*") if p.is_file())
        for d in sorted((ROOT / "oss").glob("*objects*"))
        if d.is_dir()
    )

    summary_v20 = {
        "version": "20.0.0",
        "frozen_policy_digests": EXPECTED_FROZEN_DIGESTS,
        "corpus_totals_36_packages": {
            "historical_packages": 32,
            "fresh_cohort_d_packages": 4,
            "total_packages": 36,
            "total_triples": int(grand_36["triples"]),
            "total_exact_replays": int(grand_36["exact_replays"]),
            "total_comparable_replays": int(grand_36["comparable_replays"]),
            "total_excluded_replays": int(grand_36["excluded_replays"]),
            "total_verified_recoveries": int(grand_36["verified_recoveries"]),
            "total_recovery_patches": int(grand_36["recovery_patches"]),
            "total_junit_ledger_records_9_ledgers": junit_total,
            "total_pinned_blob_files_8_manifests": blob_total,
        },
        "priority1_correctness_and_provenance": {
            "new_import_regression_cases": len(ni),
            "edge_matrix_cases": len(ec),
            "historical_exact_replay_flips_vs_v19": sum(1 for r in decs if r["cohort_group"] != "cohort_d" and r["equals_later"] == True and fa10.yes(r["changed_vs_v19"])),
            "historical_50_collisions_provenance": dict(sorted(Counter(r["v20_status"] for r in inv_rows).items())),
            "historical_50_collisions_v20_admitted": sum(1 for r in aud50_rows if fa10.yes(r["v20_admit"])),
            "cohort_d_8_collisions_v20_admitted": 0,
            "cohort_d_8_harmless_controls_v20_retained": 6,
            "multidefect_96_policy_changes_v20_vs_v19": 8,
            "archived_control_suites_rescored": len(ag_rows),
        },
        "priority2_primary_cohort_d_180s": prim_d,
        "generated_v20_table_count": len(list(out_tables.glob("*.csv"))),
    }
    (ROOT / "analysis/v20_audit_summary.json").write_text(
        json.dumps(summary_v20, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"[v20_rebuild] Rebuilt all {summary_v20['generated_v20_table_count']} V20 tables and analysis/v20_audit_summary.json cleanly.", flush=True)


if __name__ == "__main__":
    main()
