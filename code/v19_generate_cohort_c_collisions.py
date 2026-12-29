#!/usr/bin/env python3
"""
Policy-blind outcome-first cross-module failing-tip collision generator for V19 Fresh Unseen
Holdout Cohort C (`code/v19_generate_cohort_c_collisions.py`).

Uses the exact 3-mechanism (`ctor_init`, `method_direct`, `fn`) policy-blind generator across
`python-hyper/rfc3986`, `python-hyper/wsproto`, and `theskumar/python-dotenv` (`max_keep=2` per
package) and appends linked JUnitXML records into `--out-root/results/pytest_tree_runs_v19_holdout.json.gz`.
Verifies all 7 frozen SHA-256 policy digests before and after execution.
"""
from __future__ import annotations

import argparse
import ast
import csv
import gzip
import json
import subprocess
import sys
import tempfile
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v18_policies as fv18
import frozen_v19_policies as fv19
import gate
import v10_generate_holdout_from_clones as v10g
import v13_generate_bp_and_collisions_from_clones as v13g
import v18_generate_holdout_from_clones as v18g
import v19_generate_holdout_from_clones as v19g
import v7_large_untouched_prospective as v7p


def build_cohort_c_collisions(clones_dir: Path, input_root: Path, out_root: Path) -> tuple[int, int, int]:
    v19g.verify_all_seven_frozen(input_root)
    out_r = v10g._prepare_fresh_out_root(input_root, out_root)
    (out_r / "results").mkdir(parents=True, exist_ok=True)

    in_led_path = input_root / "results/pytest_tree_runs_v19_holdout.json.gz"
    out_led_path = out_r / "results/pytest_tree_runs_v19_holdout.json.gz"
    ledger = dict(json.loads(gzip.open(in_led_path, "rt", encoding="utf-8").read())["runs_by_repo_and_tree_sha"])
    mf = json.loads((input_root / "oss/v19_holdout_manifest.json").read_text(encoding="utf-8"))

    coll_rows: list[dict] = []
    log_rows: list[dict] = []
    added_runs = 0

    target_repos = [
        ("python-hyper/rfc3986", 2),
        ("python-hyper/wsproto", 2),
        ("theskumar/python-dotenv", 2),
    ]

    for repo_name, max_keep in target_repos:
        spec = fv19.V19_FRESH_COHORT_C_SPECS[repo_name]
        slug = spec["slug"]
        pkg_rel = spec["pkg_rel"]
        test_rel = spec["test_rel"]
        cdir = clones_dir / slug
        if not cdir.is_dir():
            continue
        cfg = v19g.HEAD_COLLECTION_SETTINGS_V19.get(repo_name, {})
        ignores_cfg = cfg.get("ignores", [])
        extra_args = cfg.get("extra_pytest_args", [])
        unset_keys = cfg.get("unset_env_keys", [])
        head_sha = mf["repos"][repo_name]["head_commit"]

        with tempfile.TemporaryDirectory(prefix=f"v19_coll_{slug}_") as tmp:
            tp = Path(tmp)
            work = tp / "work"
            srepo = tp / "srepo"
            xml_p = tp / "junit.xml"
            subprocess.run(["git", "clone", "--quiet", str(cdir), str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
            srepo.mkdir()
            gate.git(srepo, "init", "-q")

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            eff_pkg_rel = v19g.resolve_pkg_dir_rel(work, pkg_rel)
            raw_good = v10g.snap_pkg_py(work, eff_pkg_rel)
            s_good = {k: v for k, v in raw_good.items() if not v18g.is_test_relpath(k)}
            known = set(s_good.keys())

            def reset_non_test(psnap: dict[str, str]) -> None:
                base = work / eff_pkg_rel
                if base.is_dir():
                    for p in list(base.rglob("*.py")):
                        rel = p.relative_to(work).as_posix()
                        if v18g.is_test_relpath(rel):
                            continue
                        if p.is_file() and rel not in psnap:
                            p.unlink()
                for rel, txt in psnap.items():
                    dst = work / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(txt.encode("utf-8", errors="surrogateescape"))

            def eval_snap(psnap: dict[str, str], record_in_ledger: bool = False) -> tuple[str, dict]:
                nonlocal added_runs
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                reset_non_test(psnap)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                ts = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                k = f"{repo_name}@{ts}"
                if k in ledger:
                    inf = ledger[k]
                else:
                    igs = [ig for ig in ignores_cfg if (work / ig).exists()]
                    eff_trel = v18g.resolve_test_target(work, eff_pkg_rel, test_rel)
                    inf = v18g.run_pytest_junit_v18(work, xml_p, eff_trel, igs, extra_args, unset_keys, timeout_s=35)
                if record_in_ledger and k not in ledger:
                    ledger[k] = inf
                    added_runs += 1
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                return ts, inf

            unrelated_faults = []
            for u_mod, u_src in sorted(s_good.items()):
                if u_mod.endswith("__init__.py"):
                    continue
                try:
                    utr = ast.parse(u_src)
                except SyntaxError:
                    continue
                ufns = []
                for n in utr.body:
                    if isinstance(n, ast.FunctionDef) and len(n.body) >= 1 and not n.name.startswith("__"):
                        ufns.append(("", n.name))
                    elif isinstance(n, ast.ClassDef):
                        for sub in n.body:
                            if isinstance(sub, ast.FunctionDef) and len(sub.body) >= 1 and not sub.name.startswith("__"):
                                ufns.append((n.name, sub.name))
                for u_cls, u_fn in ufns[:6]:
                    try:
                        bad_u = v13g._insert_stmt(u_src, u_cls, u_fn, "raise ValueError('unrelated_active_tip_bug_v19')")
                    except Exception:
                        continue
                    _, ui = eval_snap({**s_good, u_mod: bad_u}, record_in_ledger=False)
                    if ui["exit_code"] == 1 and fa10.is_ordinary_pretest_run(ui) and 1 <= len(ui["failed_call_ids"]) <= 60:
                        unrelated_faults.append((u_mod, u_cls, u_fn, bad_u, set(ui["failed_call_ids"])))
                        if len(unrelated_faults) >= 4:
                            break
                if len(unrelated_faults) >= 4:
                    break

            candidates = v13g.enum_three_mechanism_edges(s_good, known)
            ordered_cands = [c for c in candidates if c[0] == "ctor_init"][:8] + [c for c in candidates if c[0] != "ctor_init"][:20]
            print(f"[{slug}] Found {len(unrelated_faults)} unrelated faults and {len(candidates)} cross-module edges.", flush=True)

            kept = 0
            for idx_a, (kind, c_mod, c_cls, c_fn, g_mod, g_cls, g_fn) in enumerate(ordered_cands[:24], 1):
                if kept >= max_keep:
                    break
                uf_match = next((uf for uf in unrelated_faults if uf[0] not in (c_mod, g_mod)), None)
                c_sym = f"{c_cls}.{c_fn}".lstrip(".")
                g_sym = f"{g_cls}.{g_fn}".lstrip(".")
                base_rec = {
                    "attempt_id": f"{slug}_v19_f2f_att_{idx_a:02d}",
                    "stress_reg_id": "",
                    "repo": repo_name,
                    "tip_regime": "cohort_c_failing_tip_exit1",
                    "mechanism": kind,
                    "caller_module": c_mod,
                    "caller_symbol": c_sym,
                    "callee_module": g_mod,
                    "callee_symbol": g_sym,
                    "unrelated_failing_module": uf_match[0] if uf_match else "",
                }
                if uf_match is None:
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": "no_disjoint_unrelated_fault", "new_failed_ids": 0})
                    continue
                u_mod, u_cls, u_fn, bad_u_src, u_failed_set = uf_match
                try:
                    tag = f"v19f2f:{c_mod}:{c_cls}.{c_fn}->{g_mod}:{g_cls}.{g_fn}"
                    loc_var = "_staleci_f2f_v19"
                    src_g_b = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, (
                        "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                        f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({loc_var!r}) != {tag!r}:\n"
                        "        raise ValueError('stale_base_callee_fault_v19')\n    _f = _f.f_back\n    _d += 1"
                    ))
                    src_c_p = v13g._insert_stmt(s_good[c_mod], c_cls, c_fn, f"{loc_var} = {tag!r}")
                    src_g_h = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, (
                        "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                        f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({loc_var!r}) == {tag!r}:\n"
                        "        raise ValueError('double_fix_failing_tip_collision_v19')\n    _f = _f.f_back\n    _d += 1"
                    ))
                except Exception as exc:
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"ast_insert_skip:{type(exc).__name__}", "new_failed_ids": 0})
                    continue

                snap_b = {**s_good, g_mod: src_g_b}
                snap_p = {**snap_b, c_mod: src_c_p}
                snap_h = {**s_good, g_mod: src_g_h, u_mod: bad_u_src}

                bt, bi = eval_snap(snap_b, record_in_ledger=False)
                if bi["exit_code"] != 1 or not fa10.is_ordinary_pretest_run(bi):
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"base_exit_{bi['exit_code']}", "new_failed_ids": 0})
                    continue
                if not (set(bi["failed_call_ids"]) - u_failed_set):
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": "unrelated_masks_base", "new_failed_ids": 0})
                    continue
                pt, pi = eval_snap(snap_p, record_in_ledger=False)
                oc_bp, _ = fa10.assess_section_3_1(bi, pi)
                if oc_bp != "recovery" or pi["exit_code"] != 0:
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"bp_not_recovery:{oc_bp}", "new_failed_ids": 0})
                    continue

                cb0 = gate.commit(srepo, snap_b, f"b_{idx_a}")
                cp0 = gate.commit(srepo, snap_p, f"p_{idx_a}")
                ch0 = gate.commit(srepo, snap_h, f"h_{idx_a}")
                gate.git(srepo, "checkout", "-fq", ch0)
                ap_st = gate.apply(srepo, gate.diff(srepo, cb0, cp0, 3))
                if ap_st != "changed":
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"git_apply_{ap_st}", "new_failed_ids": 0})
                    continue
                snap_hp = gate.snap(srepo)
                ht, hi = eval_snap(snap_h, record_in_ledger=False)
                hpt, hpi = eval_snap(snap_hp, record_in_ledger=False)
                oc_hhp, nids = fa10.assess_section_3_1(hi, hpi)
                if hi["exit_code"] != 1 or hpi["exit_code"] != 1 or oc_hhp != "new_failure" or not nids:
                    log_rows.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"tip_outcome_{oc_hhp}", "new_failed_ids": len(nids)})
                    continue

                kept += 1
                reg_id = f"v19_f2f_{slug}_{kept:02d}"
                for ts_i, inf_i in ((bt, bi), (pt, pi), (ht, hi), (hpt, hpi)):
                    k_led = f"{repo_name}@{ts_i}"
                    if k_led not in ledger:
                        ledger[k_led] = inf_i
                        added_runs += 1
                dec, _ = fp6.screen_with_decomposed_timing(srepo, cb0, cp0, ch0, snap_b, snap_p, snap_h)
                v18_sel, _ = fv18.screen_adaptive_selective_hybrid_with_timing(srepo, cb0, cp0, ch0, snap_b, snap_p, snap_h)
                v19_sel, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(srepo, cb0, cp0, ch0, snap_b, snap_p, snap_h)
                meth = bool(dec["line"] and v7p.method_only_post_ast(snap_b, snap_p, snap_h))
                row = {
                    "reg_id": reg_id, "repo": repo_name, "head_commit": head_sha,
                    "collision_mechanism": kind, "caller_module": c_mod, "caller_class": c_cls, "caller_function": c_fn,
                    "callee_module": g_mod, "callee_class": g_cls, "callee_function": g_fn,
                    "unrelated_failing_module": u_mod, "unrelated_failing_function": f"{u_cls}.{u_fn}".lstrip("."),
                    "base_tree_sha": bt, "patched_base_tree_sha": pt, "before_tree_sha": ht, "after_tree_sha": hpt,
                    "base_validation_outcome": "recovery", "exit_before": 1, "exit_after": 1,
                    "preexisting_failed_id_count": len(hi["failed_call_ids"]),
                    "new_failed_id_count": len(nids), "sample_new_failed_id": nids[0],
                    "executed_test_count": len(hi["executed_ids"]),
                    "section_3_1_outcome": oc_hhp,
                    "base_pytest_ms": bi["elapsed_ms"], "pytest_before_ms": hi["elapsed_ms"], "pytest_after_ms": hpi["elapsed_ms"],
                    "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                    "line_imports_admit": bool(dec["line_imports"]), "symmetric_hybrid_admit": bool(dec["hybrid"]),
                    "adaptive_selective_hybrid_admit": bool(v18_sel["adaptive_selective_hybrid"]),
                    "ctor_leaf_ast_admit": bool(v19_sel["stage2_ctor_leaf_ast_ok"]),
                    "ctor_leaf_selective_hybrid_admit": bool(v19_sel["ctor_leaf_selective_hybrid"]),
                    "strict_admit": bool(dec["strict"]), "method_only_exploratory": meth,
                }
                row["v10_nested_tier"] = fa10.nested_structural_tier(row)
                row["v19_two_tier_risk"] = fv19.two_tier_risk_level(row)
                coll_rows.append(row)
                log_rows.append({**base_rec, "stress_reg_id": reg_id, "outcome_eligible": True, "rejection_reason": "included_outcome_first", "new_failed_ids": len(nids)})
                print(
                    f"  [KEPT {reg_id}] {c_mod}:{c_sym} -> {g_mod}:{g_sym} | +{len(nids)} new fails | "
                    f"Line={row['line_admit']} Imp={row['line_imports_admit']} SymHyb={row['symmetric_hybrid_admit']} V19Sel={row['ctor_leaf_selective_hybrid_admit']}",
                    flush=True,
                )

    if coll_rows:
        with (out_r / "results/v19_cohort_c_failing_tip_collisions.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(coll_rows[0].keys()))
            w.writeheader(); w.writerows(coll_rows)
    if log_rows:
        with (out_r / "results/v19_cohort_c_collision_candidate_log.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(log_rows[0].keys()))
            w.writeheader(); w.writerows(log_rows)
    with gzip.open(out_led_path, "wt", encoding="utf-8", compresslevel=6) as gz:
        json.dump({"runs_by_repo_and_tree_sha": dict(sorted(ledger.items()))}, gz, sort_keys=True)

    v19g.verify_all_seven_frozen(input_root)
    return len(coll_rows), len(log_rows), len(ledger)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build policy-blind cross-module failing-tip collisions on V19 Cohort C.")
    ap.add_argument("--clones-dir", type=Path, required=True)
    ap.add_argument("--out-root", type=Path, required=True)
    ap.add_argument("--input-root", type=Path, default=DEFAULT_INPUT_ROOT)
    args = ap.parse_args()
    n_c, n_l, n_led = build_cohort_c_collisions(args.clones_dir.resolve(), args.input_root.resolve(), args.out_root.resolve())
    print(f"Built {n_c} Cohort C failing-tip collisions ({n_l} logged attempts); Cohort C ledger now has {n_led} linked records.")


if __name__ == "__main__":
    main()
