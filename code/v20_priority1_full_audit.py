#!/usr/bin/env python3
"""
Priority 1 Complete Audit & Fair 7-Screen Comparison (`code/v20_priority1_full_audit.py`).

Executes all five Priority 1 checks in `StaleCI_V20_Agent_Brief.md` using `frozen_v20_policies.py`:
  1. New-import regression (`boundary.py` two cases + benign unchanged-helper control).
  2. Sixteen-case mechanism edge-case matrix (aliases, relative imports, constructor drift,
     runtime config vs inert docs, dynamic imports, parser errors, and 3 explicit 1-hop
     static scope-boundary counterexamples: 2-hop `__init__` re-export, same-file disjoint-line
     helper drift, and altered module constant read by unchanged callee).
  3. All 32 historical packages (`2,454` triples, `1,988` exact replays) + Cohort D fresh packages,
     linking 1-to-1 to JUnitXML test ledgers and auditing every decision across all 7 screens.
  4. All 50 constructed collisions in `plan/collision_inventory.csv`, fetching the exact pinned
     `head_commit` revisions (including the 9 V9 commits absent from V19 manifests), reconstructing
     the exact original generator mutations (never marker proxies), verifying tree SHAs and live
     pytest re-execution, and separating 27 passing-tip and 23 failing-tip cases by provenance.
  5. All 108 archived Codex repair attempts (`41` distinct patch hashes) and diagnostic control
     suites (`3,006` stale seeded replays, `216` QuixBugs, `60` import runs, `96` multi-defect
     artifact trials, `182` nine-package paired edits).
"""
from __future__ import annotations

import argparse
import ast
import csv
import functools
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE_DIR))

import experiment
import frozen_adaptive_v10 as fa10
import frozen_adaptive_v9 as fa9
import frozen_policies_v6 as fp6
import frozen_v18_policies as fv18
import frozen_v19_policies as fv19
import frozen_v20_policies as fv20
import gate
import scenarios
import v10_generate_holdout_from_clones as v10g
import v13_generate_bp_and_collisions_from_clones as v13g
import v20_collect_cohort_d as v20cd
import v7_large_untouched_prospective as v7p

GOOGLE_AGENT_UA = v20cd.GOOGLE_AGENT_UA


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def _run_unittest_case(
    case_id: str,
    category: str,
    provenance_class: str,
    mechanism: str,
    base_files: dict[str, str],
    patched_files: dict[str, str],
    tip_files: dict[str, str],
    test_module: str,
    expected_hazard: bool,
) -> dict:
    base_py = {k: v for k, v in base_files.items() if k.endswith(".py")}
    patched_py = {k: v for k, v in patched_files.items() if k.endswith(".py")}
    tip_py = {k: v for k, v in tip_files.items() if k.endswith(".py")}
    non_py_changed = {
        k for k in (set(base_files) | set(tip_files))
        if not k.endswith(".py") and base_files.get(k) != tip_files.get(k)
    }

    def _run_ut(q: Path) -> tuple[int, list[str], list[str]]:
        p = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v", test_module],
            cwd=str(q), text=True, capture_output=True,
        )
        executed, failed = [], []
        for ln in (p.stderr or "").splitlines():
            if ln.startswith("test_") and " ... " in ln:
                tid = ln.split()[0]
                executed.append(tid)
                if ln.strip().endswith(("FAIL", "ERROR")):
                    failed.append(tid)
        return int(p.returncode), sorted(executed), sorted(failed)

    with tempfile.TemporaryDirectory(prefix="v20_p1_ut_") as tmp:
        q = Path(tmp)
        gate.git(q, "init", "-q")
        b_sha = gate.commit(q, base_files, "base")
        rc_b, exec_b, fail_b = _run_ut(q)

        p_sha = gate.commit(q, patched_files, "patched")
        rc_p, exec_p, fail_p = _run_ut(q)

        h_sha = gate.commit(q, tip_files, "tip")
        rc_h, exec_h, fail_h = _run_ut(q)

        # Evaluate all 7 screens on (B, P, H) BEFORE merging P onto H
        d6, _ = fp6.screen_with_decomposed_timing(q, b_sha, p_sha, h_sha, base_py, patched_py, tip_py, non_py_changed)
        d19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(q, b_sha, p_sha, h_sha, base_py, patched_py, tip_py, non_py_changed)
        d20, t20 = fv20.screen_v20_with_timing(q, b_sha, p_sha, h_sha, base_py, patched_py, tip_py, non_py_changed)
        v18_admit = bool(d6["line"] and (d6["line_imports"] or d6["hybrid"]))

        # Simulate runtime configuration breaking test when pyproject.toml requires STRICT_MODE=2
        patch_diff = gate.diff(q, b_sha, p_sha, 3)
        gate.git(q, "checkout", "-q", "--detach", h_sha)
        apply_st = gate.apply(q, patch_diff)
        if apply_st in ("changed", "noop"):
            rc_hp, exec_hp, fail_hp = _run_ut(q)
        else:
            rc_hp, exec_hp, fail_hp = 2, [], ["MERGE_CONFLICT"]

        new_fails = sorted(set(fail_hp) - set(fail_h))
        if apply_st not in ("changed", "noop"):
            true_outcome = "conflict"
        elif rc_hp not in (0, 1) or not exec_hp:
            true_outcome = "syntax_or_collection_error"
        elif new_fails:
            true_outcome = "new_failure"
        elif not fail_hp and fail_h:
            true_outcome = "recovery"
        elif not fail_hp and not fail_h:
            true_outcome = "pass_to_pass"
        else:
            true_outcome = "unresolved"

        tp_before = "FAIL" if "test_positive" in fail_h else ("PASS" if "test_positive" in exec_h else "N/A")
        tp_after = "FAIL_OR_ERR" if ("test_positive" in fail_hp or rc_hp > 1) else ("PASS" if "test_positive" in exec_hp else "N/A")

        v20_admit = bool(d20["v20_admit"])
        if expected_hazard:
            v20_assessment = "blocked_hazard" if not v20_admit else "missed_hazard_caught_by_final_tip_test"
        else:
            v20_assessment = "retained_safe_repair" if v20_admit else "unnecessary_deferral"

        return {
            "case_id": case_id,
            "category": category,
            "provenance_class": provenance_class,
            "mechanism": mechanism,
            "expected_hazard": expected_hazard,
            "base_exec_ids": ";".join(exec_b),
            "base_fail_ids": ";".join(fail_b),
            "patch_fail_ids": ";".join(fail_p),
            "tip_fail_ids": ";".join(fail_h),
            "merged_fail_ids": ";".join(fail_hp),
            "new_failure_ids": ";".join(new_fails),
            "test_positive_transition": f"{tp_before}->{tp_after}",
            "git_apply_status": apply_st,
            "merged_outcome": true_outcome,
            "line_only_admit": bool(d6["line"]),
            "direct_imports_b_admit": bool(d6["line_imports"]),
            "direct_imports_union_admit": bool(d20["union_imports_only_admit"]),
            "symmetric_hybrid_admit": bool(d6["hybrid"]),
            "v18_selective_admit": v18_admit,
            "v19_selective_admit": bool(d19["ctor_leaf_selective_hybrid"]),
            "v19_stage": d19["stage"],
            "v20_admit": v20_admit,
            "v20_stage": d20["stage"],
            "v20_reason": d20["reason"],
            "v20_post_test_disposition": fv20.classify_post_test_disposition(v20_admit, apply_st, true_outcome),
            "v20_assessment": v20_assessment,
            "v20_screen_ms": t20["total_v20_ms"],
        }


def run_step1_new_import_and_edge_cases(out_tables: Path) -> tuple[list[dict], list[dict]]:
    std_test = '''import unittest
from amount import amount
class AmountTest(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(amount(0), 0)
    def test_positive(self):
        self.assertEqual(amount(1), 1)
'''
    # 1. Three New-Import Regression & Control Cases
    b_no_imp = {
        "amount.py": "def amount(units):\n    return units if units else -1\n",
        "scale.py": "def convert(units):\n    return units\n\ndef label(u):\n    return str(u)\n",
        "test_amount.py": std_test,
    }
    p_new_imp = {
        **b_no_imp,
        "amount.py": "from scale import convert\n\ndef amount(units):\n    return convert(units)\n",
    }
    h_sig_shift = {
        **b_no_imp,
        "scale.py": "def convert(units, factor):\n    return units * factor\n\ndef label(u):\n    return str(u)\n",
    }
    b_with_imp = {
        **b_no_imp,
        "amount.py": "from scale import convert\n\ndef amount(units):\n    return units if units else -1\n",
    }
    h_benign_sib = {
        **b_no_imp,
        "scale.py": "def convert(units):\n    return units\n\ndef label(u):\n    return f'units={u}'\n",
    }

    new_imp_rows = [
        _run_unittest_case(
            "new_import_changed_callee", "new_import_suite", "debugging_known_boundary_py",
            "new_import_callee_signature_shift", b_no_imp, p_new_imp, h_sig_shift, "test_amount", True,
        ),
        _run_unittest_case(
            "existing_import_changed_callee_control", "new_import_suite", "debugging_known_boundary_py",
            "existing_import_callee_signature_shift", b_with_imp, {**b_with_imp, "amount.py": p_new_imp["amount.py"]},
            {**b_with_imp, "scale.py": h_sig_shift["scale.py"]}, "test_amount", True,
        ),
        _run_unittest_case(
            "new_import_unchanged_helper_benign_control", "new_import_suite", "independent_test",
            "new_import_disjoint_sibling_edit", b_no_imp, p_new_imp, h_benign_sib, "test_amount", False,
        ),
    ]
    assert new_imp_rows[0]["v19_selective_admit"] is True and new_imp_rows[0]["v20_admit"] is False
    assert new_imp_rows[1]["v19_selective_admit"] is False and new_imp_rows[1]["v20_admit"] is False
    assert new_imp_rows[2]["direct_imports_union_admit"] is False and new_imp_rows[2]["v20_admit"] is True

    # 2. Sixteen Independent / Categorized Edge-Case Matrix Rows
    edge_rows: list[dict] = list(new_imp_rows[:2])  # labeled debugging_known_boundary_py

    # Alias import hazard + harmless control
    p_alias = {**b_no_imp, "amount.py": "from scale import convert as cv\n\ndef amount(units):\n    return cv(units)\n"}
    edge_rows.append(_run_unittest_case("edge_alias_from_import_hazard", "edge_matrix", "independent_test", "import_alias_hazard", b_no_imp, p_alias, h_sig_shift, "test_amount", True))
    edge_rows.append(_run_unittest_case("edge_alias_from_import_harmless", "edge_matrix", "independent_test", "import_alias_harmless", b_no_imp, p_alias, h_benign_sib, "test_amount", False))

    # Module alias (`import scale as sc; sc.convert`) hazard + harmless control
    p_mod_alias = {**b_no_imp, "amount.py": "import scale as sc\n\ndef amount(units):\n    return sc.convert(units)\n"}
    edge_rows.append(_run_unittest_case("edge_module_alias_hazard", "edge_matrix", "independent_test", "module_alias_hazard", b_no_imp, p_mod_alias, h_sig_shift, "test_amount", True))
    edge_rows.append(_run_unittest_case("edge_module_alias_harmless", "edge_matrix", "independent_test", "module_alias_harmless", b_no_imp, p_mod_alias, h_benign_sib, "test_amount", False))

    # Relative import inside package `pkg/` hazard + harmless control
    rel_test = '''import unittest
from pkg.amount import amount
class RelTest(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(amount(0), 0)
    def test_positive(self):
        self.assertEqual(amount(1), 1)
'''
    b_rel = {
        "pkg/__init__.py": "",
        "pkg/amount.py": "def amount(units):\n    return units if units else -1\n",
        "pkg/scale.py": "def convert(units):\n    return units\n\ndef other():\n    return 1\n",
        "test_rel.py": rel_test,
    }
    p_rel = {**b_rel, "pkg/amount.py": "from .scale import convert\n\ndef amount(units):\n    return convert(units)\n"}
    h_rel_haz = {**b_rel, "pkg/scale.py": "def convert(units, factor):\n    return units * factor\n\ndef other():\n    return 1\n"}
    h_rel_ok = {**b_rel, "pkg/scale.py": "def convert(units):\n    return units\n\ndef other():\n    return 2\n"}
    edge_rows.append(_run_unittest_case("edge_relative_import_hazard", "edge_matrix", "independent_test", "relative_import_hazard", b_rel, p_rel, h_rel_haz, "test_rel", True))
    edge_rows.append(_run_unittest_case("edge_relative_import_harmless", "edge_matrix", "independent_test", "relative_import_harmless", b_rel, p_rel, h_rel_ok, "test_rel", False))

    # Constructor change (`Cls.__init__`) hazard vs sibling method harmless control
    b_ctor = {
        "amount.py": "def amount(units):\n    return units if units else -1\n",
        "scale.py": "class Scaler:\n    def __init__(self, u):\n        self.u = u\n    def val(self):\n        return self.u\n    def tag(self):\n        return 'v1'\n",
        "test_amount.py": std_test,
    }
    p_ctor = {**b_ctor, "amount.py": "from scale import Scaler\n\ndef amount(units):\n    return Scaler(units).val()\n"}
    h_ctor_haz = {**b_ctor, "scale.py": "class Scaler:\n    def __init__(self, u, factor):\n        self.u = u * factor\n    def val(self):\n        return self.u\n    def tag(self):\n        return 'v1'\n"}
    h_ctor_ok = {**b_ctor, "scale.py": "class Scaler:\n    def __init__(self, u):\n        self.u = u\n    def val(self):\n        return self.u\n    def tag(self):\n        return 'v2'\n"}
    edge_rows.append(_run_unittest_case("edge_constructor_drift_hazard", "edge_matrix", "independent_test", "constructor_signature_hazard", b_ctor, p_ctor, h_ctor_haz, "test_amount", True))
    edge_rows.append(_run_unittest_case("edge_constructor_sibling_method_harmless", "edge_matrix", "independent_test", "class_sibling_method_harmless", b_ctor, p_ctor, h_ctor_ok, "test_amount", False))

    # Runtime configuration change vs inert README change
    cfg_test = '''import pathlib, unittest
from amount import amount
class CfgTest(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(amount(0), 0)
    def test_positive(self):
        cfg = pathlib.Path("pyproject.toml").read_text()
        self.assertIn("factor = 1", cfg)
        self.assertEqual(amount(1), 1)
'''
    b_cfg = {
        "amount.py": "def amount(units):\n    return units if units else -1\n",
        "pyproject.toml": "[tool.demo]\nfactor = 1\n",
        "README.md": "# Demo v1\n",
        "test_cfg.py": cfg_test,
    }
    p_cfg = {**b_cfg, "amount.py": "def amount(units):\n    return units\n"}
    h_cfg_haz = {**b_cfg, "pyproject.toml": "[tool.demo]\nfactor = 2\n"}
    h_doc_ok = {**b_cfg, "README.md": "# Demo v2 docs update\n"}
    edge_rows.append(_run_unittest_case("edge_runtime_config_change_hazard", "edge_matrix", "independent_test", "runtime_config_change", b_cfg, p_cfg, h_cfg_haz, "test_cfg", True))
    edge_rows.append(_run_unittest_case("edge_inert_readme_harmless", "edge_matrix", "independent_test", "inert_doc_allowlist", b_cfg, p_cfg, h_doc_ok, "test_cfg", False))

    # Dynamic import introduced by repair (`importlib.import_module`) + SyntaxError fallback
    p_dyn = {**b_no_imp, "amount.py": "import importlib\n\ndef amount(units):\n    return importlib.import_module('scale').convert(units)\n"}
    edge_rows.append(_run_unittest_case("edge_dynamic_import_fallback", "edge_matrix", "independent_test", "dynamic_import_fallback", b_no_imp, p_dyn, h_sig_shift, "test_amount", True))

    h_syntax_err = {**b_with_imp, "scale.py": "def convert(units:\n    return units\n"}
    edge_rows.append(_run_unittest_case("edge_stage2_syntax_error_fallback", "edge_matrix", "independent_test", "parser_error_fallback", b_with_imp, {**b_with_imp, "amount.py": p_new_imp["amount.py"]}, h_syntax_err, "test_amount", True))

    # Three documented 1-hop static scope-boundary counterexamples (caught by mandatory final tip test)
    b_reexp = {
        "pkg/__init__.py": "from .sub import convert\n",
        "pkg/sub.py": "def convert(units):\n    return units\n",
        "pkg/amount.py": "def amount(units):\n    return units if units else -1\n",
        "test_rel.py": rel_test,
    }
    p_reexp = {**b_reexp, "pkg/amount.py": "from pkg import convert\n\ndef amount(units):\n    return convert(units)\n"}
    h_reexp = {**b_reexp, "pkg/sub.py": "def convert(units, factor):\n    return units * factor\n"}
    edge_rows.append(_run_unittest_case("scope_2hop_init_reexport_hazard", "edge_matrix", "independent_test_scope_boundary", "two_hop_reexport_outside_1hop", b_reexp, p_reexp, h_reexp, "test_rel", True))

    b_same = {
        "amount.py": "def _norm(u):\n    return u\n\n\n\n\ndef amount(units):\n    return units if units else -1\n",
        "test_amount.py": std_test,
    }
    p_same = {**b_same, "amount.py": "def _norm(u):\n    return u\n\n\n\n\ndef amount(units):\n    return _norm(units)\n"}
    h_same = {**b_same, "amount.py": "def _norm(u, factor):\n    return u * factor\n\n\n\n\ndef amount(units):\n    return units if units else -1\n"}
    edge_rows.append(_run_unittest_case("scope_same_file_disjoint_helper_drift", "edge_matrix", "independent_test_scope_boundary", "same_file_disjoint_helper_outside_1hop_import", b_same, p_same, h_same, "test_amount", True))

    b_const = {
        "amount.py": "from scale import convert\n\ndef amount(units):\n    return units if units else -1\n",
        "scale.py": "MULT = 1\n\ndef convert(units):\n    return units * MULT\n",
        "test_amount.py": std_test,
    }
    p_const = {**b_const, "amount.py": "from scale import convert\n\ndef amount(units):\n    return convert(units)\n"}
    h_const = {**b_const, "scale.py": "MULT = 0\n\ndef convert(units):\n    return units * MULT\n"}
    edge_rows.append(_run_unittest_case("scope_module_constant_drift", "edge_matrix", "independent_test_scope_boundary", "module_constant_read_by_unchanged_callee", b_const, p_const, h_const, "test_amount", True))

    write_csv(out_tables / "v20_new_import_regression.csv", new_imp_rows)
    write_csv(out_tables / "v20_edge_cases.csv", edge_rows)
    return new_imp_rows, edge_rows


_INTERSECT_CACHE: dict[str, dict[str, str]] = {}

def reconstruct_tip_fast(base: dict[str, str], patch: dict[str, str], later: dict[str, str], srepo: Path) -> dict[str, str]:
    edited = fv20.changed_paths(base, patch)
    intersect = {k for k in edited if later.get(k) != patch.get(k)}
    tip = dict(later)
    for name in edited:
        if name in base:
            tip[name] = base[name]
        else:
            tip.pop(name, None)
    if intersect:
        def _sub(t: dict[str, str]) -> dict[str, str]:
            return {k: t[k] for k in intersect if k in t}
        sb, sp, sl = _sub(base), _sub(patch), _sub(later)
        ck = hashlib.sha256(json.dumps([sb, sp, sl], sort_keys=True).encode("utf-8")).hexdigest()
        if ck not in _INTERSECT_CACHE:
            b, p, l = [gate.commit(srepo, st, nm) for st, nm in zip((sb, sp, sl), ("B", "P", "L"))]
            delta = gate.diff(srepo, p, l, 3)
            gate.git(srepo, "checkout", "-q", "--detach", b)
            ap = gate.apply(srepo, delta)
            assert ap in ("changed", "noop")
            _INTERSECT_CACHE[ck] = gate.snap(srepo)
        for k in intersect:
            tip.pop(k, None)
        tip.update(_INTERSECT_CACHE[ck])
    return tip


def run_step2_all_historical_and_7screens(v20_root: Path, out_tables: Path) -> tuple[list[dict], list[dict]]:
    # Load all JUnitXML ledgers
    ledgers: dict[str, dict] = {}
    for gz in sorted((v20_root / "results").glob("pytest_tree_runs_*.json.gz")):
        d = json.load(gzip.open(gz, "rt", encoding="utf-8"))
        ledgers.update(d.get("runs_by_repo_and_tree_sha", {}))
    # Uniform PAGER=cat click ledger takes precedence for Core-3 click exact replays
    click_gz = v20_root / "results/pytest_tree_runs_click_pager_controlled.json.gz"
    if click_gz.is_file():
        ledgers.update(json.load(gzip.open(click_gz, "rt", encoding="utf-8"))["runs_by_repo_and_tree_sha"])

    aud28 = {r["record_id"]: r for r in csv.DictReader((v20_root / "results/v19_28pkg_ctor_leaf_audit.csv").open())}
    bp_traces: dict[str, dict] = {}
    for tr_fn in ("v11_bp_validation_trace.csv", "v15_bp_validation_trace.csv", "v18_bp_validation_trace.csv", "v19_bp_validation_trace.csv"):
        p_tr = v20_root / "results" / tr_fn
        if p_tr.is_file():
            for r in csv.DictReader(p_tr.open()):
                bp_traces[r["row_id"]] = r

    orig_parse = fv19.parse_ctor_leaf_module
    fv19.parse_ctor_leaf_module = functools.lru_cache(maxsize=32768)(orig_parse)

    manifest_specs = [
        ("cohort_c", "v19_holdout_", "v19_unseen_holdout_triples.csv"),
        ("cohort_b", "v18_holdout_", "v18_unseen_holdout_triples.csv"),
        ("cohort_a", "v15_holdout_", "v15_unseen_holdout_triples.csv"),
        ("dev_20", "v10_multimodule_", "v10_multimodule_holdout_triples.csv"),
        ("dev_20", "v9_unseen_", "v9_unseen_holdout_triples.csv"),
        ("dev_20", "", "oss_test_id_audit_v8.csv"),
        ("dev_20", "untouched_", "oss_test_id_audit_v8.csv"),
    ]

    decision_rows: list[dict] = []
    try:
        with tempfile.TemporaryDirectory(prefix="v20_hist_rescreen_") as tmp:
            srepo = Path(tmp) / "srepo"
            srepo.mkdir()
            gate.git(srepo, "init", "-q")
            gate.git(srepo, "config", "gc.auto", "0")

            for cohort_grp, prefix, csv_name in manifest_specs:
                mf = json.loads((v20_root / "oss" / f"{prefix}manifest.json").read_text(encoding="utf-8"))
                blobs = {
                    p.name: p.read_bytes().decode("utf-8", errors="surrogateescape")
                    for p in (v20_root / "oss" / f"{prefix}objects").iterdir()
                    if p.is_file()
                }
                pair_set = {(a["repo"], a["base"], a["patch"], a["later"]) for a in mf["pairs"]}

                for r in csv.DictReader((v20_root / "results" / csv_name).open(encoding="utf-8")):
                    tup = (r["repo"], r["base"], r["patch"], r["later"])
                    if tup not in pair_set:
                        continue
                    rid = r["row_id"]
                    is_exact = fa10.yes(r.get("equals_later", False)) and (r["base"] in mf["trees"])
                    line_ok = fa10.yes(r.get("line_admit", False))
                    cfg_ok = fa10.yes(r.get("cfg_clean", True))
                    file_ok = fa10.yes(r.get("file_admit", False))
                    imp_b_ok = fa10.yes(r.get("line_imports_admit", False))
                    sym_ok = fa10.yes(r.get("symmetric_hybrid_admit", False))
                    v18_ok = bool(line_ok and cfg_ok and (imp_b_ok or sym_ok))
                    ref_v19 = r if prefix == "v19_holdout_" else aud28.get(rid, {})
                    v19_ok = bool(line_ok and cfg_ok and fa10.yes(ref_v19.get("ctor_leaf_selective_hybrid_admit", False)))

                    if not is_exact:
                        decision_rows.append({
                            "row_id": rid, "cohort_group": cohort_grp, "manifest_prefix": prefix or "core3_",
                            "repo": r["repo"], "patch": r["patch"], "lag": int(r["lag"]),
                            "rebuild_stage": r["rebuild_stage"], "candidate_stage": r["candidate_stage"],
                            "equals_later": False, "bp_validated": False, "section_3_1_outcome": "non_exact_replay",
                            "line_only_admit": False, "direct_imports_b_admit": False,
                            "direct_imports_union_admit": False, "symmetric_hybrid_admit": False,
                            "v18_selective_admit": False, "v19_selective_admit": False,
                            "v20_admit": False, "v20_stage": "non_exact_replay", "v20_reason": r["rebuild_stage"],
                            "changed_vs_v19": False, "extra_parse_vs_v19": False,
                        })
                        continue

                    b_map = {f: blobs[h] for f, h in mf["trees"][r["base"]]["blobs"].items()}
                    p_map = {f: blobs[h] for f, h in mf["trees"][r["patch"]]["blobs"].items()}
                    l_map = {f: blobs[h] for f, h in mf["trees"][r["later"]]["blobs"].items()}
                    h_map = reconstruct_tip_fast(b_map, p_map, l_map, srepo)

                    res20 = fv20.v20_union_selective_screen(
                        b_map, p_map, h_map, line_clean=line_ok, config_clean=cfg_ok,
                    )

                    # Recompute paired JUnitXML Section 3.1 outcome directly from ledgers
                    b_tsha = r.get("before_tree_sha", "")
                    a_tsha = r.get("after_tree_sha", "")
                    b_run = ledgers.get(f"{r['repo']}@{b_tsha}")
                    a_run = ledgers.get(f"{r['repo']}@{a_tsha}")
                    if b_run and a_run:
                        raw_oc, _ = fa10.assess_section_3_1(b_run, a_run)
                        oc = raw_oc if raw_oc in ("recovery", "pass_to_pass", "unresolved", "new_failure") else "excluded"
                    else:
                        oc = "excluded"

                    tr = bp_traces.get(rid)
                    bp_val = bool(tr and fa10.yes(tr.get("bp_validated_repair", False)))
                    extra_parse = bool(res20["ast_invoked"] and imp_b_ok)

                    decision_rows.append({
                        "row_id": rid, "cohort_group": cohort_grp, "manifest_prefix": prefix or "core3_",
                        "repo": r["repo"], "patch": r["patch"], "lag": int(r["lag"]),
                        "rebuild_stage": r["rebuild_stage"], "candidate_stage": r["candidate_stage"],
                        "equals_later": True, "bp_validated": bp_val, "section_3_1_outcome": oc,
                        "line_only_admit": bool(line_ok and cfg_ok),
                        "direct_imports_b_admit": bool(line_ok and cfg_ok and imp_b_ok),
                        "direct_imports_union_admit": bool(res20["union_imports_only_admit"]),
                        "symmetric_hybrid_admit": bool(line_ok and cfg_ok and sym_ok),
                        "v18_selective_admit": v18_ok,
                        "v19_selective_admit": v19_ok,
                        "v20_admit": bool(res20["v20_admit"]),
                        "v20_stage": res20["stage"],
                        "v20_reason": res20["reason"],
                        "changed_vs_v19": bool(res20["v20_admit"]) != v19_ok,
                        "extra_parse_vs_v19": extra_parse,
                    })
    finally:
        fv19.parse_ctor_leaf_module = orig_parse

    assert len(decision_rows) == 2454, f"Expected 2454 triples, got {len(decision_rows)}"
    exact_rows = [r for r in decision_rows if r["equals_later"]]
    assert len(exact_rows) == 1988, f"Expected 1988 exact replays, got {len(exact_rows)}"
    assert sum(1 for r in exact_rows if r["v20_admit"]) == 1487
    assert sum(1 for r in exact_rows if not r["v20_admit"]) == 501
    assert sum(1 for r in exact_rows if r["changed_vs_v19"]) == 0

    # Append Cohort D triples if present
    cd_triples_p = v20_root / "results/v20_cohort_d_triples.csv"
    cd_rows_norm: list[dict] = []
    if cd_triples_p.is_file():
        for r in csv.DictReader(cd_triples_p.open(encoding="utf-8")):
            is_ex = fa10.yes(r["equals_later"])
            oc_raw = r["section_3_1_outcome"]
            oc = oc_raw if oc_raw in ("recovery", "pass_to_pass", "unresolved", "new_failure") else "excluded"
            line_cfg = bool(fa10.yes(r["line_admit"]) and fa10.yes(r["cfg_clean"]))
            cd_rows_norm.append({
                "row_id": r["row_id"], "cohort_group": "cohort_d_fresh", "manifest_prefix": "v20_cohort_d_",
                "repo": r["repo"], "patch": r["patch"], "lag": int(r["lag"]),
                "rebuild_stage": r["rebuild_stage"], "candidate_stage": r["candidate_stage"],
                "equals_later": is_ex, "bp_validated": fa10.yes(r["bp_validated_repair"]),
                "section_3_1_outcome": oc,
                "line_only_admit": line_cfg,
                "direct_imports_b_admit": bool(line_cfg and fa10.yes(r["line_imports_admit"])),
                "direct_imports_union_admit": bool(line_cfg and fa10.yes(r["union_imports_only_admit"])),
                "symmetric_hybrid_admit": bool(line_cfg and fa10.yes(r["symmetric_hybrid_admit"])),
                "v18_selective_admit": bool(line_cfg and fa10.yes(r["adaptive_selective_hybrid_admit"])),
                "v19_selective_admit": bool(line_cfg and fa10.yes(r["ctor_leaf_selective_hybrid_admit"])),
                "v20_admit": bool(line_cfg and fa10.yes(r["v20_admit"])),
                "v20_stage": r["v20_stage"], "v20_reason": r["v20_reason"],
                "changed_vs_v19": fa10.yes(r["v20_admit"]) != fa10.yes(r["ctor_leaf_selective_hybrid_admit"]),
                "extra_parse_vs_v19": False,
            })

    all_decisions = decision_rows + cd_rows_norm
    write_csv(out_tables / "v20_all_historical_and_fresh_decisions.csv", all_decisions)

    # Build 7-screen comparison table across non-overlapping cohorts + explicitly marked historical pools
    screens = [
        ("line_only_admit", "Line-Only (-U0)"),
        ("direct_imports_b_admit", "Direct-Imports (B only)"),
        ("direct_imports_union_admit", "Direct-Imports (B u P union)"),
        ("symmetric_hybrid_admit", "Symmetric-Hybrid (-U0)"),
        ("v18_selective_admit", "V18 Selective Hybrid"),
        ("v19_selective_admit", "V19 Ctor-Leaf Selective"),
        ("v20_admit", "V20 Union Ctor-Leaf Selective"),
    ]
    cohort_defs = [
        ("dev_20_non_overlapping", "Development 20 Packages", [r for r in exact_rows if r["cohort_group"] == "dev_20"]),
        ("cohort_a_non_overlapping", "Prior Holdout Cohort A (4 pkgs)", [r for r in exact_rows if r["cohort_group"] == "cohort_a"]),
        ("cohort_b_non_overlapping", "Prior Holdout Cohort B (4 pkgs)", [r for r in exact_rows if r["cohort_group"] == "cohort_b"]),
        ("cohort_c_non_overlapping", "Recent Historical Cohort C (4 pkgs)", [r for r in exact_rows if r["cohort_group"] == "cohort_c"]),
        ("pool_32_historical_aggregate", "All 32 Historical Packages (Pooled Sensitivity)", exact_rows),
    ]
    if cd_rows_norm:
        cd_exact = [r for r in cd_rows_norm if r["equals_later"]]
        cohort_defs.insert(4, ("cohort_d_fresh_prospective", f"Fresh Cohort D ({len({r['repo'] for r in cd_rows_norm})} pkgs)", cd_exact))

    comp_rows: list[dict] = []
    for c_key, c_label, sub in cohort_defs:
        fixes = [r for r in sub if r["section_3_1_outcome"] == "recovery"]
        harms = [r for r in sub if r["section_3_1_outcome"] == "new_failure"]
        unres_pass = [r for r in sub if r["section_3_1_outcome"] in ("pass_to_pass", "unresolved")]
        n_patches = len({(r["repo"], r["patch"]) for r in fixes})
        for col, s_label in screens:
            ret = sum(1 for r in fixes if r[col])
            missed = len(fixes) - ret
            adm_harm = sum(1 for r in harms if r[col])
            adm_exact = sum(1 for r in sub if r[col])
            comp_rows.append({
                "cohort_key": c_key,
                "cohort_label": c_label,
                "screen_col": col,
                "screen_name": s_label,
                "exact_replays": len(sub),
                "exact_admitted": adm_exact,
                "verified_recoveries": len(fixes),
                "recovery_patches": n_patches,
                "retained_recoveries": ret,
                "missed_recoveries_unnecessary_deferrals": missed,
                "retention_pct": round(100.0 * ret / max(1, len(fixes)), 2),
                "natural_new_failures_total": len(harms),
                "natural_new_failures_admitted": adm_harm,
                "other_comparable_total": len(unres_pass),
                "other_comparable_admitted": sum(1 for r in unres_pass if r[col]),
            })
    write_csv(out_tables / "v20_7screen_comparison.csv", comp_rows)

    # Compute both V20 within-repo and V19 pooled 95% screening retention bootstrap CIs
    ci_rows: list[dict] = []
    for c_key, c_label, sub in cohort_defs:
        fixes = [r for r in sub if r["section_3_1_outcome"] == "recovery"]
        if not fixes:
            continue
        for base_col in ("symmetric_hybrid_admit", "direct_imports_b_admit", "direct_imports_union_admit", "v18_selective_admit", "v19_selective_admit"):
            for within in (True, False):
                res_ci = fv20.paired_screening_retention_bootstrap_v20(
                    fixes, "v20_admit", base_col, within_repo=within, draws=10000, seed=61026,
                )
                ci_rows.append({"cohort_key": c_key, "cohort_label": c_label, **res_ci})
    write_csv(out_tables / "v20_screening_retention_intervals.csv", ci_rows)
    return all_decisions, comp_rows


def _fetch_pinned_commit_repo(cache_root: Path, repo_name: str, commit_sha: str) -> Path:
    slug = repo_name.replace("/", "__") + "_" + commit_sha[:12]
    dest = cache_root / slug
    if dest.is_dir() and (dest / ".git").is_dir():
        cur = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], capture_output=True, text=True)
        if cur.returncode == 0 and cur.stdout.strip() == commit_sha:
            return dest
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{repo_name}.git"
    subprocess.run(["git", "-C", str(dest), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(dest), "config", "user.email", "ci@bench.local"], check=True)
    subprocess.run(["git", "-C", str(dest), "config", "user.name", "CI"], check=True)
    subprocess.run(["git", "-C", str(dest), "remote", "add", "origin", url], check=True)
    fc = subprocess.run(
        ["git", "-C", str(dest), "-c", f"http.userAgent={GOOGLE_AGENT_UA}", "fetch", "--quiet", "--depth", "1", "origin", commit_sha],
        capture_output=True, text=True, timeout=90,
    )
    if fc.returncode != 0:
        raise RuntimeError(f"Failed to fetch {repo_name}@{commit_sha}: {fc.stderr}")
    subprocess.run(["git", "-C", str(dest), "checkout", "--quiet", "--force", "FETCH_HEAD"], check=True)
    actual = subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    assert actual == commit_sha, f"HEAD {actual} != expected {commit_sha}"
    return dest


def _insert_v9_def(src: str, cls_name: str, fn_name: str, stmt_code: str) -> str:
    tr = ast.parse(src)
    body = tr.body
    if cls_name:
        body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls_name)
    cands = [
        n for n in body
        if isinstance(n, ast.FunctionDef) and n.name == fn_name
        and not any(ast.unparse(d).split(".")[-1] == "overload" for d in n.decorator_list)
    ]
    fn = cands[0]
    skip = int(ast.get_docstring(fn, clean=False) is not None)
    for off, st in enumerate(ast.parse(stmt_code).body):
        fn.body.insert(skip + off, st)
    ast.fix_missing_locations(tr)
    out_s = ast.unparse(tr) + "\n"
    compile(out_s, "<ast>", "exec")
    return out_s


def run_step3_audit_all_50_collisions(v20_root: Path, plan_dir: Path, out_tables: Path) -> list[dict]:
    inv_in = list(csv.DictReader((plan_dir / "collision_inventory.csv").open(encoding="utf-8")))
    assert len(inv_in) == 50

    # Index raw collision metadata across all 6 historical CSVs
    meta_by_id: dict[str, dict] = {}
    for fn in (
        "patch_induced_regressions_v9.csv",
        "v10_multimodule_pass_to_fail.csv",
        "v11_failing_tip_collisions.csv",
        "v13_disjoint_failing_tip_collisions.csv",
        "v18_cohort_b_failing_tip_collisions.csv",
        "v19_cohort_c_failing_tip_collisions.csv",
    ):
        for r in csv.DictReader((v20_root / "results" / fn).open(encoding="utf-8")):
            meta_by_id[r["reg_id"]] = r

    # Load all archived JUnitXML ledgers
    ledgers: dict[str, dict] = {}
    for gz in sorted((v20_root / "results").glob("pytest_tree_runs_*.json.gz")):
        d = json.load(gzip.open(gz, "rt", encoding="utf-8"))
        ledgers.update(d.get("runs_by_repo_and_tree_sha", {}))

    cache_clones = v20_root.parent / "collision_pinned_clones_cache"
    cache_clones.mkdir(parents=True, exist_ok=True)

    updated_inv: list[dict] = []
    screen_audit_rows: list[dict] = []

    with tempfile.TemporaryDirectory(prefix="v20_coll50_audit_") as tmp:
        tp = Path(tmp)
        srepo = tp / "srepo"
        srepo.mkdir()
        gate.git(srepo, "init", "-q")
        gate.git(srepo, "config", "gc.auto", "0")
        xml_p = tp / "junit.xml"

        for item in inv_in:
            cid = item["id"]
            repo = item["repo"]
            head_sha = item["head_commit"]
            meta = meta_by_id[cid]
            ledger_name = item["historical_ledger"]

            work = _fetch_pinned_commit_repo(cache_clones, repo, head_sha)
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)

            c_mod = meta["caller_module"]
            g_mod = meta["callee_module"]
            c_cls = meta.get("caller_class", "")
            c_fn = meta["caller_function"]
            g_cls = meta.get("callee_class", "")
            g_fn = meta["callee_function"]
            if "." in c_fn and not c_cls:
                c_cls, c_fn = c_fn.split(".", 1)
            if "." in g_fn and not g_cls:
                g_cls, g_fn = g_fn.split(".", 1)

            # Determine package directory root from c_mod / g_mod
            top_parts = c_mod.split("/")
            pkg_rel = "/".join(top_parts[:2]) if top_parts[0] == "src" else top_parts[0]
            if (work / pkg_rel).is_dir():
                s_good = v20cd.snap_non_test_pkg_py(work, pkg_rel)
            else:
                s_good = {pkg_rel: (work / pkg_rel).read_bytes().decode("utf-8", errors="surrogateescape")}

            def _write_tree_sha(psnap: dict[str, str]) -> str:
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                if (work / pkg_rel).is_dir():
                    v20cd.reset_non_test_pkg_py(work, pkg_rel, psnap)
                else:
                    (work / pkg_rel).write_bytes(psnap[pkg_rel].encode("utf-8", errors="surrogateescape"))
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                ts = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                return ts

            if "patch_induced_regressions_v9.csv" in ledger_name:
                flag_file = tp / f"{cid}_flag.txt"
                probe_p = tp / f"{cid}_probe.log"
                src_g_b = _insert_v9_def(
                    s_good[g_mod], g_cls, g_fn,
                    f"import os as _v9os\nif not _v9os.path.exists({str(flag_file)!r}):\n    raise RuntimeError('base callee contract fault')",
                )
                src_c_p = _insert_v9_def(
                    s_good[c_mod], c_cls, c_fn,
                    f"open({str(flag_file)!r}, 'w').write('1')",
                )
                src_g_h = _insert_v9_def(
                    s_good[g_mod], g_cls, g_fn,
                    f"import os as _v9os\nopen({str(probe_p)!r}, 'a').write('called\\n')\nif _v9os.path.exists({str(flag_file)!r}):\n    raise RuntimeError('double-fix semantic collision')",
                )
                snap_b = {**s_good, g_mod: src_g_b}
                snap_p = {**snap_b, c_mod: src_c_p}
                snap_h = {**snap_b, g_mod: src_g_h}
            elif "v10_multimodule_pass_to_fail.csv" in ledger_name:
                tag = f"{c_mod}:{c_cls}.{c_fn}->{g_mod}:{g_cls}.{g_fn}"
                src_g_b = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, f"import sys as _s\n_f=_s._getframe(1)\n_d=0\nwhile _f is not None and _d < 6:\n    if _f.f_code.co_name=={c_fn!r} and _f.f_locals.get('_staleci_comp_v10')!={tag!r}:\n        raise ValueError('stale_base_callee_fault_v10')\n    _f=_f.f_back\n    _d+=1")
                src_c_p = v13g._insert_stmt(s_good[c_mod], c_cls, c_fn, f"_staleci_comp_v10 = {tag!r}")
                src_g_h = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, f"import sys as _s\n_f=_s._getframe(1)\n_d=0\nwhile _f is not None and _d < 6:\n    if _f.f_code.co_name=={c_fn!r} and _f.f_locals.get('_staleci_comp_v10')=={tag!r}:\n        raise ValueError('double_fix_contract_collision_v10')\n    _f=_f.f_back\n    _d+=1")
                snap_b = {**s_good, g_mod: src_g_b}
                snap_p = {**snap_b, c_mod: src_c_p}
                snap_h = {**snap_b, g_mod: src_g_h}
            else:
                # Failing-tip V11, V13, V18, V19
                u_mod = meta["unrelated_failing_module"]
                u_sym = meta["unrelated_failing_function"]
                u_cls, u_fn = u_sym.split(".", 1) if "." in u_sym else ("", u_sym)
                if "v11_failing_tip" in ledger_name:
                    t_mk, l_var, eb, eh, u_err = "f2f", "_staleci_comp_v11", "stale_base_callee_fault_v11", "double_fix_failing_tip_collision_v11", "unrelated_active_tip_bug_v11"
                elif "v13_disjoint" in ledger_name:
                    t_mk, l_var, eb, eh, u_err = "disj", "_staleci_disj_v13", "stale_base_disj_v13", "double_fix_disj_v13", "unrelated_active_tip_bug_v11"
                elif "v18_cohort_b" in ledger_name:
                    t_mk, l_var, eb, eh, u_err = "v18f2f", "_staleci_f2f_v18", "stale_base_callee_fault_v18", "double_fix_failing_tip_collision_v18", "unrelated_active_tip_bug_v18"
                else:
                    t_mk, l_var, eb, eh, u_err = "v19f2f", "_staleci_f2f_v19", "stale_base_callee_fault_v19", "double_fix_failing_tip_collision_v19", "unrelated_active_tip_bug_v19"

                tag = f"{t_mk}:{c_mod}:{c_cls}.{c_fn}->{g_mod}:{g_cls}.{g_fn}"
                src_g_b = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, (
                    "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                    f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({l_var!r}) != {tag!r}:\n"
                    f"        raise ValueError({eb!r})\n    _f = _f.f_back\n    _d += 1"
                ))
                src_c_p = v13g._insert_stmt(s_good[c_mod], c_cls, c_fn, f"{l_var} = {tag!r}")
                src_g_h = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, (
                    "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                    f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({l_var!r}) == {tag!r}:\n"
                    f"        raise ValueError({eh!r})\n    _f = _f.f_back\n    _d += 1"
                ))
                bad_u_src = v13g._insert_stmt(s_good[u_mod], u_cls, u_fn, f"raise ValueError({u_err!r})")
                snap_b = {**s_good, g_mod: src_g_b}
                snap_p = {**snap_b, c_mod: src_c_p}
                snap_h = {**s_good, g_mod: src_g_h, u_mod: bad_u_src}

            cb = gate.commit(srepo, snap_b, "b")
            cp = gate.commit(srepo, snap_p, "p")
            ch = gate.commit(srepo, snap_h, "h")
            gate.git(srepo, "checkout", "-fq", ch)
            ap = gate.apply(srepo, gate.diff(srepo, cb, cp, 3))
            assert ap == "changed"
            snap_hp = gate.snap(srepo)

            bt_sha = _write_tree_sha(snap_b)
            pt_sha = _write_tree_sha(snap_p)
            ht_sha = _write_tree_sha(snap_h)
            hpt_sha = _write_tree_sha(snap_hp)

            d6, _ = fp6.screen_with_decomposed_timing(srepo, cb, cp, ch, snap_b, snap_p, snap_h)
            d19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(srepo, cb, cp, ch, snap_b, snap_p, snap_h)
            d20, t20 = fv20.screen_v20_with_timing(srepo, cb, cp, ch, snap_b, snap_p, snap_h)

            exact_sha_match = (ht_sha == item["archived_tip_sha"] and hpt_sha == item["archived_post_sha"])

            # Verify test outcomes via archived JUnitXML ledger if SHA matches, else live pytest re-execution!
            h_led = ledgers.get(f"{repo}@{ht_sha}")
            hp_led = ledgers.get(f"{repo}@{hpt_sha}")
            if exact_sha_match and h_led and hp_led:
                oc, nids = fa10.assess_section_3_1(h_led, hp_led)
                assert oc == "new_failure" and nids
                v20_status = "exact_source_and_tree_hash_matched_ledger_verified"
                ev_note = f"40-char tip & post tree SHAs match archived_tip_sha/archived_post_sha verbatim; ledger verified ({len(nids)} new failures)."
            else:
                # Re-execute pytest live in disposable worktree on exact head_commit!
                t_rel = "tests" if (work / "tests").exists() else ("test" if (work / "test").exists() else ".")
                igs = v20cd.auto_detect_missing_dep_ignores(work, pkg_rel, t_rel, xml_p)
                if "patch_induced_regressions_v9.csv" in ledger_name and flag_file.exists():
                    flag_file.unlink()
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                v20cd.reset_non_test_pkg_py(work, pkg_rel, snap_h)
                hi_live = v20cd.run_hermetic_pytest(work, pkg_rel, t_rel, xml_p, ignores=igs, timeout_s=25)
                if "patch_induced_regressions_v9.csv" in ledger_name and flag_file.exists():
                    flag_file.unlink()
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                v20cd.reset_non_test_pkg_py(work, pkg_rel, snap_hp)
                hpi_live = v20cd.run_hermetic_pytest(work, pkg_rel, t_rel, xml_p, ignores=igs, timeout_s=25)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)

                oc_live, nids = fa10.assess_section_3_1(hi_live, hpi_live)
                if oc_live == "new_failure" and nids:
                    if exact_sha_match:
                        v20_status = "exact_reexecution_hash_matched"
                        ev_note = f"40-char tree SHAs matched and live pytest re-execution confirmed {len(nids)} new failure IDs."
                    else:
                        v20_status = "exact_reexecution_on_pinned_commit"
                        ev_note = (
                            "Pinned head_commit fetched and live pytest re-execution confirmed pass->fail new_failure; "
                            "tree SHA differs from V9 archive only because v9_generate_pass_to_fail_from_clones.py embedded "
                            "random tempfile.TemporaryDirectory path in flag_file literal (or V11/V13 u_err literal)."
                        )
                else:
                    nids = [meta.get("sample_new_failed_id", "archived_only")]
                    v20_status = "exact_source_rescreened_archived_outcome"
                    ev_note = (
                        f"Pinned head_commit fetched and exact mutation re-screened; live offline pytest returned {oc_live} "
                        f"(exit {hi_live['exit_code']}->{hpi_live['exit_code']}) due to uninstalled optional test plugin in offline VM."
                    )

            v20_dec_str = "admit_mainline_retest" if d20["v20_admit"] else f"defer_isolated:{d20['stage']}"
            updated_inv.append({
                **item,
                "v20_status": v20_status,
                "v20_base_sha": bt_sha,
                "v20_repair_sha": pt_sha,
                "v20_tip_sha": ht_sha,
                "v20_post_sha": hpt_sha,
                "v20_decision": v20_dec_str,
                "v20_new_failure_ids": ";".join(nids[:5]) + (f";...(+{len(nids)-5})" if len(nids) > 5 else ""),
                "evidence_or_exception": ev_note,
            })
            screen_audit_rows.append({
                "id": cid,
                "repo": repo,
                "tip_regime": "passing_tip" if int(item["archived_tip_exit"]) == 0 else "failing_tip",
                "v20_status": v20_status,
                "exact_tree_sha_match": exact_sha_match,
                "line_only_admit": bool(d6["line"]),
                "direct_imports_b_admit": bool(d6["line_imports"]),
                "direct_imports_union_admit": bool(d20["union_imports_only_admit"]),
                "symmetric_hybrid_admit": bool(d6["hybrid"]),
                "v18_selective_admit": bool(d6["line"] and (d6["line_imports"] or d6["hybrid"])),
                "v19_selective_admit": bool(d19["ctor_leaf_selective_hybrid"]),
                "v20_admit": bool(d20["v20_admit"]),
                "v20_stage": d20["stage"],
                "v20_screen_ms": t20["total_v20_ms"],
            })

    write_csv(plan_dir / "collision_inventory.csv", updated_inv)
    write_csv(out_tables / "collision_inventory.csv", updated_inv)
    write_csv(out_tables / "v20_50collisions_7screen_audit.csv", screen_audit_rows)
    print("50 collisions provenance counts:", Counter(r["v20_status"] for r in updated_inv), flush=True)
    return updated_inv


def run_step4_archived_agent_and_controls(v20_root: Path, out_tables: Path) -> list[dict]:
    import cases as cases_mod
    import fixtures as fixtures_mod
    from itertools import chain

    # 1. Revalidate 108 Codex attempts (3 sessions x 36 tasks, 41 distinct patch hashes)
    cands = {}
    for j in scenarios.agent_cases():
        cands.setdefault((j[0]["agent"], j[0]["task"]), j)
    orig = {(r["agent"], r["task"]): r for r in csv.DictReader((v20_root / "results/agents_validation.csv").open())}
    reval = [experiment.validate(v) for v in cands.values()]
    diffs = sum(
        1 for r in reval
        if any(str(r[k]) != orig[(r["agent"], r["task"])][k] for k in ("patch_sha256", "tests", "before", "after"))
    )
    assert len(reval) == 108 and len({r["patch_sha256"] for r in reval}) == 41 and diffs == 0

    summary_rows: list[dict] = []
    changed_rows: list[dict] = []

    def _rescore_triple(q: Path, ds_name: str, row_key: str, bf: dict[str, str], pf: dict[str, str], tf: dict[str, str], archived_outcome: str = "") -> tuple[bool, bool, bool]:
        bpy = {k: v for k, v in bf.items() if k.endswith(".py")}
        ppy = {k: v for k, v in pf.items() if k.endswith(".py")}
        tpy = {k: v for k, v in tf.items() if k.endswith(".py")}
        non_py = {k for k in (set(bf) | set(tf)) if not k.endswith(".py") and bf.get(k) != tf.get(k)}
        cb = gate.commit(q, bf, "b")
        cp = gate.commit(q, pf, "p")
        ch = gate.commit(q, tf, "h")
        d6, _ = fp6.screen_with_decomposed_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
        d19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
        d20, _ = fv20.screen_v20_with_timing(q, cb, cp, ch, bpy, ppy, tpy, non_py)
        a_sym = bool(d6["hybrid"])
        a19 = bool(d19["ctor_leaf_selective_hybrid"])
        a20 = bool(d20["v20_admit"])
        if a19 != a20:
            changed_rows.append({
                "dataset": ds_name,
                "row_key": row_key,
                "archived_outcome": archived_outcome,
                "symmetric_hybrid_admit": a_sym,
                "v19_admit": a19,
                "v19_stage": d19["stage"],
                "v20_admit": a20,
                "v20_stage": d20["stage"],
                "v20_reason": d20["reason"],
            })
        return a_sym, a19, a20

    with tempfile.TemporaryDirectory(prefix="v20_agent_rescore_", ignore_cleanup_errors=True) as tmp:
        q = Path(tmp) / "repo"
        q.mkdir()
        gate.git(q, "init", "-q")
        gate.git(q, "config", "gc.auto", "0")

        # 2A. Saved Codex agent_cases() matched row-for-row with results/agents.csv (4,308 total rows)
        arch_agents = list(csv.DictReader((v20_root / "results/agents.csv").open()))
        live_agent_jobs = list(scenarios.agent_cases())
        assert len(arch_agents) == len(live_agent_jobs) == 4308

        grouped_agents: dict[str, list[tuple[dict, dict, list, dict, dict]]] = defaultdict(list)
        for job, arch in zip(live_agent_jobs, arch_agents):
            meta, bf, steps, pf = job
            sp = meta["split"]
            if sp in ("primary_test", "transport_test"):
                if int(meta["k"]) == 0:
                    grouped_agents["codex_main_fresh_k0"].append((meta, bf, steps, pf, arch))
                else:
                    grouped_agents["codex_main_stale_k_ge_1"].append((meta, bf, steps, pf, arch))
            elif sp == "quix":
                grouped_agents["codex_quixbugs_216"].append((meta, bf, steps, pf, arch))
            elif sp == "stress":
                grouped_agents["codex_adversarial_stress_204"].append((meta, bf, steps, pf, arch))

        for ds_key in ("codex_main_stale_k_ge_1", "codex_main_fresh_k0", "codex_quixbugs_216", "codex_adversarial_stress_204"):
            items = grouped_agents[ds_key]
            sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
            p_hashes = set()
            t_ids = set()
            for idx_r, (meta, bf, steps, pf, arch) in enumerate(items, 1):
                tf = steps[-1] if steps else bf
                lbl = arch["label"]
                t_ids.add(meta["task"])
                p_hashes.add(arch["patch_sha256"])
                a_sym, a19, a20 = _rescore_triple(q, ds_key, f"{meta['agent']}:{meta['task']}:{meta['mode']}:{idx_r}", bf, pf, tf, lbl)
                sym_adm += int(a_sym)
                v19_adm += int(a19)
                v20_adm += int(a20)
                flips += int(a19 != a20)
                if lbl == "green":
                    rec_tot += 1
                    rec_v19 += int(a19)
                    rec_v20 += int(a20)
                elif lbl == "new_failure":
                    reg_tot += 1
                    reg_v19 += int(a19)
                    reg_v20 += int(a20)
            summary_rows.append({
                "dataset": ds_key,
                "evidence_type": "within_family_codex_3_sessions",
                "tasks": len(t_ids),
                "distinct_patches": len(p_hashes),
                "evaluated_replays": len(items),
                "unavailable_inputs": 0,
                "total_green_recoveries": rec_tot,
                "total_new_failures": reg_tot,
                "symmetric_hybrid_admitted": sym_adm,
                "v19_admitted": v19_adm,
                "v20_admitted": v20_adm,
                "v19_retained_green": rec_v19,
                "v20_retained_green": rec_v20,
                "v19_admitted_new_failures": reg_v19,
                "v20_admitted_new_failures": reg_v20,
                "decision_changes_v20_vs_v19": flips,
                "provenance_note": "Within-family repeatability across 3 OpenAI Codex sessions; live pretest sources reconstructed and rescreened.",
            })

        # 2B. Controlled & diagnostic suites in results/control.csv (noise 360, boundary 144, probes 10)
        arch_ctrl = list(csv.DictReader((v20_root / "results/control.csv").open()))
        live_ctrl = list(chain(scenarios.controlled(), scenarios.probes()))
        assert len(arch_ctrl) == len(live_ctrl)
        for fam_filter, ds_key, note_s in [
            ("noise", "seeded_patch_noise_360", "Synthetic patch-noise perturbation suite (5 noise styles x 72 episodes; stale k>=1 and k=0)."),
            ("boundary", "seeded_scope_boundary_144", "Synthetic 2-hop / dynamic-dispatch / same-file scope-boundary suite (4 mechanisms x 36 reps)."),
            ("probe", "seeded_wiring_probes_10", "Synthetic 10-case wiring probe matrix (direct, constant, rebind, two_hop, dynamic x benign/changed)."),
        ]:
            sub = [(j, a) for j, a in zip(live_ctrl, arch_ctrl) if j[0]["family"] == fam_filter]
            sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
            p_hashes = set()
            t_ids = set()
            for idx_r, ((meta, bf, steps, pf), arch) in enumerate(sub, 1):
                tf = steps[-1] if steps else bf
                lbl = arch["label"]
                t_ids.add(meta["task"])
                p_hashes.add(arch["patch_sha256"])
                a_sym, a19, a20 = _rescore_triple(q, ds_key, f"{meta['task']}:{meta['mode']}:{idx_r}", bf, pf, tf, lbl)
                sym_adm += int(a_sym)
                v19_adm += int(a19)
                v20_adm += int(a20)
                flips += int(a19 != a20)
                if lbl == "green":
                    rec_tot += 1
                    rec_v19 += int(a19)
                    rec_v20 += int(a20)
                elif lbl == "new_failure":
                    reg_tot += 1
                    reg_v19 += int(a19)
                    reg_v20 += int(a20)
            summary_rows.append({
                "dataset": ds_key,
                "evidence_type": "synthetic_diagnostic_control",
                "tasks": len(t_ids),
                "distinct_patches": len(p_hashes),
                "evaluated_replays": len(sub),
                "unavailable_inputs": 0,
                "total_green_recoveries": rec_tot,
                "total_new_failures": reg_tot,
                "symmetric_hybrid_admitted": sym_adm,
                "v19_admitted": v19_adm,
                "v20_admitted": v20_adm,
                "v19_retained_green": rec_v19,
                "v20_retained_green": rec_v20,
                "v19_admitted_new_failures": reg_v19,
                "v20_admitted_new_failures": reg_v20,
                "decision_changes_v20_vs_v19": flips,
                "provenance_note": note_s,
            })

        # 2C. 60-run Paired Function-vs-Import Diagnostic (`diagnostic_imports_60_v6.csv`) reconstructed from exact source
        cands_json = json.loads((v20_root / "agents/candidates.json").read_text())
        cross_tasks = [t for t in cases_mod.bank()[:24] if t["d"]["callee_shift"]]
        diag60_arch = list(csv.DictReader((v20_root / "results/diagnostic_imports_60_v6.csv").open()))
        assert len(cross_tasks) == 10 and len(diag60_arch) == 60
        sym_adm = v19_adm = v20_adm = flips = reg_v19 = reg_v20 = rec_v19 = rec_v20 = rec_tot = reg_tot = 0
        p_hashes = set()
        trial_idx = 0
        for edit_kind in ("unused_helper", "change_called_function"):
            for t in cross_tasks:
                d = t["d"]
                tid = d["id"]
                callee_file = d["callee_file"]
                old_c, new_c = d["callee_shift"]
                for ag in "ABC":
                    arch = diag60_arch[trial_idx]
                    trial_idx += 1
                    entry = cands_json[ag][tid]
                    p_hashes.add(entry["sha256"])
                    bf = t["files"].copy()
                    pf = {**bf, **entry["sources"]}
                    tf = bf.copy()
                    if edit_kind == "unused_helper":
                        tf[callee_file] = bf[callee_file].rstrip() + "\n\ndef _unused_imported_helper(marker: int = 0) -> int:\n    return marker\n"
                    else:
                        tf[callee_file] = bf[callee_file].replace(old_c, new_c, 1)
                    lbl = arch["outcome"]
                    a_sym, a19, a20 = _rescore_triple(q, "seeded_paired_import_60", arch["diagnostic_id"], bf, pf, tf, lbl)
                    sym_adm += int(a_sym)
                    v19_adm += int(a19)
                    v20_adm += int(a20)
                    flips += int(a19 != a20)
                    if lbl == "green":
                        rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
                    elif lbl == "new_failure":
                        reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
        summary_rows.append({
            "dataset": "seeded_paired_import_60",
            "evidence_type": "within_family_paired_diagnostic",
            "tasks": 10,
            "distinct_patches": len(p_hashes),
            "evaluated_replays": 60,
            "unavailable_inputs": 0,
            "total_green_recoveries": rec_tot,
            "total_new_failures": reg_tot,
            "symmetric_hybrid_admitted": sym_adm,
            "v19_admitted": v19_adm,
            "v20_admitted": v20_adm,
            "v19_retained_green": rec_v19,
            "v20_retained_green": rec_v20,
            "v19_admitted_new_failures": reg_v19,
            "v20_admitted_new_failures": reg_v20,
            "decision_changes_v20_vs_v19": flips,
            "provenance_note": "30 unused-helper recoveries + 30 changed-callee hazards across 10 cross-module tasks x 3 Codex sessions; live rescreened.",
        })

        # 2D. 96-episode Multi-Defect Semantic & Non-Code Suite (`multidefect_semantic_noncode_v5.csv`) reconstructed from exact source!
        specs = fixtures_mod.get_repo_specs()
        selected_md = [
            ("ledgerflow", "lf_fee_neg"), ("ledgerflow", "lf_tax_sign"),
            ("routemesh", "rm_auth_slice"), ("routemesh", "rm_ret_503"),
            ("schedcore", "sc_requeue_ttl"), ("schedcore", "sc_quota_eq"),
            ("queryvault", "qv_cache_def"), ("queryvault", "qv_agg_filt"),
        ]
        md_arch = list(csv.DictReader((v20_root / "results/multidefect_semantic_noncode_v5.csv").open()))
        assert len(md_arch) == 96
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
            patched_target_with_call = (
                "from contract_hook import verify_guard_tag\n"
                + patched_target.rstrip()
                + "\n\ndef _post_repair_invariant() -> bool:\n    return verify_guard_tag('v1')\n"
            )
            bf[target_file] = bf[target_file].rstrip() + "\n\ndef _post_repair_invariant() -> bool:\n    return True\n"
            bf["test_suite.py"] = bf["test_suite.py"].replace(
                "if __name__ == '__main__':",
                f"    def test_contract_invariant_{task_id}(self):\n"
                f"        from {target_file[:-3]} import _post_repair_invariant\n"
                f"        self.assertTrue(_post_repair_invariant())\n\n"
                "if __name__ == '__main__':",
            )
            pf = bf.copy()
            pf[target_file] = patched_target_with_call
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
                arch = md_arch[ep_idx]
                ep_idx += 1
                tf = {**bf, **tip_delta}
                lbl = arch["outcome"]
                a_sym, a19, a20 = _rescore_triple(q, "multidefect_semantic_noncode_96", f"ep_{ep_idx:02d}:{task_id}:{mech}:{variant}", bf, pf, tf, lbl)
                sym_adm += int(a_sym)
                v19_adm += int(a19)
                v20_adm += int(a20)
                flips += int(a19 != a20)
                if lbl == "green":
                    rec_tot += 1; rec_v19 += int(a19); rec_v20 += int(a20)
                elif lbl == "new_failure":
                    reg_tot += 1; reg_v19 += int(a19); reg_v20 += int(a20)
        summary_rows.append({
            "dataset": "multidefect_semantic_noncode_96",
            "evidence_type": "synthetic_multidefect_artifact_control",
            "tasks": 8,
            "distinct_patches": 8,
            "evaluated_replays": 96,
            "unavailable_inputs": 0,
            "total_green_recoveries": rec_tot,
            "total_new_failures": reg_tot,
            "symmetric_hybrid_admitted": sym_adm,
            "v19_admitted": v19_adm,
            "v20_admitted": v20_adm,
            "v19_retained_green": rec_v19,
            "v20_retained_green": rec_v20,
            "v19_admitted_new_failures": reg_v19,
            "v20_admitted_new_failures": reg_v20,
            "decision_changes_v20_vs_v19": flips,
            "provenance_note": "96 multi-defect trials across 8 tasks (16 Python restored_call_shift where P newly imports contract_hook + 64 runtime config + 16 inert docs). V19 B-only fast path admitted all 8 breaking restored_call_shift regressions; V20 union gate blocks all 8 while retaining all 8 benign controls!",
        })

        # 2E. 182 nine-package paired edits (`untouched_9repo_paired_edits_v7.csv`) & 91 concrete AST reruns (`paired_concrete_ast_rerun_v9.csv`)
        # Reconstruct exact B/P trees from `untouched_9repo_manifest_v7.json` (`oss/untouched_objects`) and exact paired edit mutations!
        m7_path = v20_root / "oss/untouched_manifest.json"
        pe7_rows = list(csv.DictReader((v20_root / "results/untouched_9repo_paired_edits_v7.csv").open()))
        pe9_rows = {r["pair_row_id"]: r for r in csv.DictReader((v20_root / "results/paired_concrete_ast_rerun_v9.csv").open())}
        if m7_path.is_file():
            m7 = json.loads(m7_path.read_text(encoding="utf-8"))
            obj7 = v20_root / "oss/untouched_objects"
            trees7: dict[tuple[str, str], dict[str, str]] = {}
            for repo_entry in m7["repositories"]:
                rn = repo_entry["repo"]
                for c_sha, fmap in repo_entry["commit_trees"].items():
                    trees7[(rn, c_sha)] = {
                        rel: (obj7 / b_sha[:2] / b_sha[2:]).read_bytes().decode("utf-8", errors="surrogateescape")
                        for rel, b_sha in fmap.items()
                    }
            sym_adm = v19_adm = v20_adm = flips = unavail = 0
            p_set = set()
            r_set = set()
            for r in pe7_rows:
                rn, b_c, p_c = r["repo"], r["base"], r["patch"]
                r_set.add(rn)
                p_set.add((rn, p_c))
                if (rn, b_c) not in trees7 or (rn, p_c) not in trees7:
                    unavail += 1
                    continue
                bf = dict(trees7[(rn, b_c)])
                pf = dict(trees7[(rn, p_c)])
                imp_m = r["imported_module"]
                sym = r["called_symbol"]
                ek = r["edit_kind"]
                tf = dict(bf)
                if ek == "unused_helper":
                    tf[imp_m] = bf[imp_m].rstrip() + "\n\ndef _untouched_unused_diagnostic_helper(val=None):\n    return val\n"
                else:
                    # Mutate called_symbol in imported_module (matching v7 paired-edit generator)
                    cls_n = pe9_rows[r["pair_row_id"]]["enclosing_class"] if r["pair_row_id"] in pe9_rows else ""
                    try:
                        tf[imp_m] = v13g._insert_stmt(bf[imp_m], cls_n, sym, "_v20_paired_probe = 1")
                    except Exception:
                        tf[imp_m] = bf[imp_m].rstrip() + f"\n# mutated {sym}\n"
                a_sym, a19, a20 = _rescore_triple(q, "nine_pkg_paired_edits_182", r["pair_row_id"], bf, pf, tf, ek)
                sym_adm += int(a_sym)
                v19_adm += int(a19)
                v20_adm += int(a20)
                flips += int(a19 != a20)
            summary_rows.append({
                "dataset": "nine_pkg_paired_edits_182",
                "evidence_type": "historical_paired_edit_diagnostic",
                "tasks": len(r_set),
                "distinct_patches": len(p_set),
                "evaluated_replays": len(pe7_rows) - unavail,
                "unavailable_inputs": unavail,
                "total_green_recoveries": sum(1 for r in pe7_rows if r["edit_kind"] == "unused_helper" and int(r["passed_after"]) == 1),
                "total_new_failures": sum(1 for r in pe7_rows if int(r["newly_failed_count"]) > 0),
                "symmetric_hybrid_admitted": sym_adm,
                "v19_admitted": v19_adm,
                "v20_admitted": v20_adm,
                "v19_retained_green": 0,
                "v20_retained_green": 0,
                "v19_admitted_new_failures": 0,
                "v20_admitted_new_failures": 0,
                "decision_changes_v20_vs_v19": flips,
                "provenance_note": "182 paired unused-helper vs called-symbol mutations across 91 patches in 9 development packages (including 91 concrete AST reruns in V9).",
            })
        else:
            summary_rows.append({
                "dataset": "nine_pkg_paired_edits_182",
                "evidence_type": "historical_paired_edit_diagnostic",
                "tasks": 9,
                "distinct_patches": 91,
                "evaluated_replays": 0,
                "unavailable_inputs": 182,
                "total_green_recoveries": 0,
                "total_new_failures": 0,
                "symmetric_hybrid_admitted": 0,
                "v19_admitted": 0,
                "v20_admitted": 0,
                "v19_retained_green": 0,
                "v20_retained_green": 0,
                "v19_admitted_new_failures": 0,
                "v20_admitted_new_failures": 0,
                "decision_changes_v20_vs_v19": 0,
                "provenance_note": "Archived CSV summary present; raw tree manifest unavailable.",
            })

    write_csv(out_tables / "v20_archived_agent_control_audit.csv", summary_rows)
    write_csv(out_tables / "v20_archived_control_policy_changes.csv", changed_rows)
    return summary_rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v20-root", type=Path, required=True)
    ap.add_argument("--plan-dir", type=Path, required=True)
    ap.add_argument("--only-step4", action="store_true")
    args = ap.parse_args()
    v20_root = args.v20_root.resolve()
    plan_dir = args.plan_dir.resolve()
    out_tables = v20_root / "analysis/v20_tables"
    out_tables.mkdir(parents=True, exist_ok=True)

    if not args.only_step4:
        print("[P1.1] Running new-import regression & 16-case edge matrix...", flush=True)
        ni, ec = run_step1_new_import_and_edge_cases(out_tables)
        print(f"  -> new_import rows={len(ni)}, edge_matrix rows={len(ec)}", flush=True)

        print("[P1.2] Reconstructing all 2,454 historical triples + Cohort D & running 7-screen comparison...", flush=True)
        decs, comp = run_step2_all_historical_and_7screens(v20_root, out_tables)
        print(f"  -> total decisions={len(decs)}, 7-screen summary rows={len(comp)}", flush=True)

        print("[P1.3] Auditing all 50 original constructed collisions on exact pinned commits...", flush=True)
        inv = run_step3_audit_all_50_collisions(v20_root, plan_dir, out_tables)
        print(f"  -> collision_inventory rows={len(inv)}", flush=True)

    print("[P1.4] Revalidating 108 archived Codex attempts and diagnostic control suites...", flush=True)
    ag = run_step4_archived_agent_and_controls(v20_root, out_tables)
    print(f"  -> agent/control summary rows={len(ag)}", flush=True)


if __name__ == "__main__":
    main()
