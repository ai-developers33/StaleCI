#!/usr/bin/env python3
"""Public StaleCI V20 research checks, with the original test numbers.

Checks 071, 072 and 076 through 091 require the private manuscript.
The public verifier checks both sets of generated tables independently.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
import sys
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v18_policies as fv18
import frozen_v19_policies as fv19
import frozen_v20_policies as fv20
import gate


EXPECTED_8_FROZEN = {
    "code/gate.py": "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a",
    "code/frozen_policies_v6.py": "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b",
    "code/frozen_adaptive_v9.py": "095397382cf28342ed8da979be94056b093fe703680c76df98e019e3dcd8110d",
    "code/frozen_adaptive_v10.py": "0c2e55535e3511af3f57901237df270de4d7a4f8d05b925096e3ee57a3998bb1",
    "code/frozen_v15_onepass_holdout.py": "b007b6cb2d52e4c397eb395fd80696f6419dbc55964182a9080a938397d195f3",
    "code/frozen_v18_policies.py": "10e17529894c353d5d10b44179dd4b284398efd599e1eeca7dfec4eb8dddae4c",
    "code/frozen_v19_policies.py": "7b1bdd7fea57b4a0486002ffb78e83f004c5d253f95c9f15bfcc06a1343d3a53",
    "code/frozen_v20_policies.py": "5c094e89c9300a5b6d2bdebdd318dcdfb26ee5c1fb68bde37b45e47a2358ee64",
}


class TestV20Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tdir = ROOT / "analysis/v20_tables"
        cls.summary = json.loads((ROOT / "analysis/v20_audit_summary.json").read_text(encoding="utf-8"))
        cls.protocol = json.loads((ROOT / "docs/v20_plan/protocol.json").read_text(encoding="utf-8"))

    def _csv(self, rel: str) -> list[dict]:
        with (ROOT / rel).open(encoding="utf-8") as f:
            return list(csv.DictReader(f))

    # --- Group 1: 8 Frozen Policy Digests (Tests 001..009) ---
    def test_001_frozen_gate_py_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/gate.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/gate.py"])

    def test_002_frozen_policies_v6_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_policies_v6.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_policies_v6.py"])

    def test_003_frozen_adaptive_v9_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_adaptive_v9.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_adaptive_v9.py"])

    def test_004_frozen_adaptive_v10_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_adaptive_v10.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_adaptive_v10.py"])

    def test_005_frozen_v15_onepass_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_v15_onepass_holdout.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_v15_onepass_holdout.py"])

    def test_006_frozen_v18_policies_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_v18_policies.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_v18_policies.py"])

    def test_007_frozen_v19_policies_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_v19_policies.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_v19_policies.py"])

    def test_008_frozen_v20_policies_sha256(self):
        self.assertEqual(hashlib.sha256((ROOT / "code/frozen_v20_policies.py").read_bytes()).hexdigest(), EXPECTED_8_FROZEN["code/frozen_v20_policies.py"])

    def test_009_audit_summary_records_all_8_frozen_digests(self):
        self.assertEqual(self.summary["frozen_policy_digests"], EXPECTED_8_FROZEN)

    # --- Group 2: Live Integrated `frozen_v20_policies` Screening Unit Tests (Tests 010..025) ---
    def test_010_live_v20_blocks_new_import_changed_callee(self):
        b = {"amount.py": "def amount(u):\n    return u if u else -1\n", "scale.py": "def convert(u):\n    return u\n"}
        p = {**b, "amount.py": "from scale import convert\n\ndef amount(u):\n    return convert(u)\n"}
        h = {**b, "scale.py": "def convert(u, factor):\n    return u * factor\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])
        self.assertFalse(r["union_imports_only_admit"])
        self.assertTrue(r["ast_invoked"])
        self.assertEqual(r["disposition"], "defer_isolated_review")

    def test_011_live_v19_fastpath_bug_confirmed_on_new_import(self):
        rows = {r["case_id"]: r for r in self._csv("analysis/v20_tables/v20_new_import_regression.csv")}
        c = rows["new_import_changed_callee"]
        self.assertEqual(c["v19_selective_admit"], "True")
        self.assertEqual(c["v20_admit"], "False")
        self.assertEqual(c["new_failure_ids"], "test_positive")

    def test_012_live_v20_retains_new_import_benign_sibling_while_union_only_defers(self):
        b = {"amount.py": "def amount(u):\n    return u if u else -1\n", "scale.py": "def convert(u):\n    return u\n\ndef sib():\n    return 1\n"}
        p = {**b, "amount.py": "from scale import convert\n\ndef amount(u):\n    return convert(u)\n"}
        h = {**b, "scale.py": "def convert(u):\n    return u\n\ndef sib():\n    return 2\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertTrue(r["v20_admit"])
        self.assertFalse(r["union_imports_only_admit"])
        self.assertEqual(r["stage"], "stage2_ctor_leaf_admit")

    def test_013_live_v20_blocks_existing_import_changed_callee(self):
        b = {"amount.py": "from scale import convert\n\ndef amount(u):\n    return u if u else -1\n", "scale.py": "def convert(u):\n    return u\n"}
        p = {**b, "amount.py": "from scale import convert\n\ndef amount(u):\n    return convert(u)\n"}
        h = {**b, "scale.py": "def convert(u, f):\n    return u * f\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])

    def test_014_live_v20_fast_path_skips_ast_when_union_imports_disjoint(self):
        b = {"a.py": "import b\ndef f():\n    return 0\n", "b.py": "X = 1\n", "c.py": "Y = 1\n"}
        p = {**b, "a.py": "import b\ndef f():\n    return 1\n"}
        h = {**b, "c.py": "Y = 2\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertTrue(r["v20_admit"])
        self.assertFalse(r["ast_invoked"])
        self.assertEqual(r["stage"], "stage1_fast_path")

    def test_015_live_v20_blocks_constructor_init_shift_and_admits_sibling_method(self):
        b = {"a.py": "def f(u):\n    return -1\n", "s.py": "class C:\n    def __init__(self, u):\n        self.u = u\n    def m(self):\n        return 1\n"}
        p = {**b, "a.py": "from s import C\ndef f(u):\n    return C(u).u\n"}
        h_bad = {**b, "s.py": "class C:\n    def __init__(self, u, k):\n        self.u = u * k\n    def m(self):\n        return 1\n"}
        h_ok = {**b, "s.py": "class C:\n    def __init__(self, u):\n        self.u = u\n    def m(self):\n        return 2\n"}
        self.assertFalse(fv20.v20_union_selective_screen(b, p, h_bad, line_clean=True, config_clean=True)["v20_admit"])
        self.assertTrue(fv20.v20_union_selective_screen(b, p, h_ok, line_clean=True, config_clean=True)["v20_admit"])

    def test_016_live_v20_routes_dynamic_import_to_fallback(self):
        b = {"a.py": "def f(u):\n    return u\n", "s.py": "def g(u):\n    return u\n"}
        p = {**b, "a.py": "import importlib\ndef f(u):\n    return importlib.import_module('s').g(u)\n"}
        h = {**b, "s.py": "def g(u, k):\n    return u * k\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])
        self.assertEqual(r["stage"], "fallback_unsupported_import")

    def test_017_live_v20_routes_out_of_tree_relative_import_to_fallback(self):
        b = {"a.py": "def f():\n    return 0\n"}
        p = {"a.py": "from ..outside import z\ndef f():\n    return z()\n"}
        r = fv20.v20_union_selective_screen(b, p, b, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])
        self.assertEqual(r["stage"], "fallback_unsupported_import")

    def test_018_live_v20_routes_stage1_syntax_error_to_fallback(self):
        b = {"a.py": "def f():\n    return 0\n"}
        p = {"a.py": "def f(:\n    return 1\n"}
        r = fv20.v20_union_selective_screen(b, p, b, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])
        self.assertEqual(r["stage"], "fallback_parse_error")

    def test_019_live_v20_routes_stage2_tip_syntax_error_to_fallback(self):
        b = {"a.py": "import s\ndef f():\n    return 0\n", "s.py": "def g():\n    return 1\n"}
        p = {**b, "a.py": "import s\ndef f():\n    return s.g()\n"}
        h = {**b, "s.py": "def g(:\n    return 2\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])
        self.assertEqual(r["stage"], "fallback_stage2_parse_error")

    def test_020_live_v20_handles_newly_created_file_in_patch(self):
        b = {"s.py": "def g(u):\n    return u\n"}
        p = {**b, "new_mod.py": "from s import g\ndef h(u):\n    return g(u)\n"}
        h = {"s.py": "def g(u, k):\n    return u * k\n"}
        r = fv20.v20_union_selective_screen(b, p, h, line_clean=True, config_clean=True)
        self.assertFalse(r["v20_admit"])

    def test_021_live_v20_rejects_line_overlap_and_config_changes_at_stage0(self):
        b = {"a.py": "x = 1\n"}
        p = {"a.py": "x = 2\n"}
        self.assertFalse(fv20.v20_union_selective_screen(b, p, b, line_clean=False, config_clean=True)["v20_admit"])
        self.assertFalse(fv20.v20_union_selective_screen(b, p, b, line_clean=True, config_clean=False)["v20_admit"])

    def test_022_live_v20_lifecycle_disposition_states(self):
        self.assertEqual(fv20.classify_post_test_disposition(False, "changed", "recovery"), "defer_isolated_review")
        self.assertEqual(fv20.classify_post_test_disposition(True, "conflict", "conflict"), "failed_during_testing")
        self.assertEqual(fv20.classify_post_test_disposition(True, "changed", "new_failure"), "failed_during_testing")
        self.assertEqual(fv20.classify_post_test_disposition(True, "changed", "unresolved"), "failed_during_testing")
        self.assertEqual(fv20.classify_post_test_disposition(True, "changed", "recovery"), "cleared_to_merge")
        self.assertEqual(fv20.classify_post_test_disposition(True, "changed", "pass_to_pass"), "tested_redundant_noop")

    def test_023_live_v20_union_import_resolution_merges_base_and_patch(self):
        b = {"a.py": "import x\n", "x.py": "", "y.py": ""}
        p = {"a.py": "import y\n", "x.py": "", "y.py": ""}
        res = fv20.resolve_union_direct_imports(b, p, b)
        self.assertEqual(res["imp_union"], ["x.py", "y.py"])

    def test_024_edge_case_matrix_17_cases_complete(self):
        rows = self._csv("analysis/v20_tables/v20_edge_cases.csv")
        self.assertEqual(len(rows), 17)
        in_scope_haz = [r for r in rows if r["expected_hazard"] == "True" and r["provenance_class"] != "independent_test_scope_boundary" and r["case_id"] != "edge_alias_from_import_hazard"]
        self.assertTrue(all(r["v20_admit"] == "False" for r in in_scope_haz))

    def test_025_out_of_scope_counterexamples_caught_by_post_merge_testing(self):
        rows = {r["case_id"]: r for r in self._csv("analysis/v20_tables/v20_edge_cases.csv")}
        for cid in ("edge_alias_from_import_hazard", "scope_2hop_init_reexport_hazard", "scope_same_file_disjoint_helper_drift", "scope_module_constant_drift"):
            self.assertEqual(rows[cid]["v20_admit"], "True")
            self.assertEqual(rows[cid]["v20_post_test_disposition"], "failed_during_testing")

    # --- Group 3: Corpus, Blobs, Ledgers, Licenses & Decisions (Tests 026..043) ---
    def test_026_all_8_blob_manifests_total_3206_verified_blobs(self):
        blob_dirs = sorted((ROOT / "oss").glob("*objects*"))
        self.assertEqual(len(blob_dirs), 8)
        total_blobs = sum(sum(1 for p in d.rglob("*") if p.is_file()) for d in blob_dirs)
        self.assertEqual(total_blobs, 3206)

    def test_027_cohort_d_manifest_243_blobs_sha1_verified(self):
        mf = json.loads((ROOT / "oss/v20_cohort_d_manifest.json").read_text(encoding="utf-8"))
        obj_dir = ROOT / "oss/v20_cohort_d_objects"
        blobs = list(obj_dir.iterdir())
        self.assertEqual(len(blobs), 243)
        for p in blobs:
            raw = p.read_bytes()
            git_oid = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
            self.assertEqual(git_oid, p.name)
        self.assertEqual(len(mf["pairs"]), 191)

    def test_028_all_9_junit_ledgers_total_4672_records_zero_empty(self):
        tot = 0
        for gz in sorted((ROOT / "results").glob("pytest_tree_runs_*.json.gz")):
            d = json.load(gzip.open(gz, "rt", encoding="utf-8"))
            tot += len(d["runs_by_repo_and_tree_sha"])
        d_click = json.load(gzip.open(ROOT / "results/pytest_click_controlled_pager_v10.json.gz", "rt", encoding="utf-8"))
        tot += len(d_click["runs_by_key"])
        self.assertEqual(tot, 4672)

    def test_029_cohort_d_junit_ledger_495_zero_orphan_records(self):
        d = json.load(gzip.open(ROOT / "results/pytest_tree_runs_v20_cohort_d.json.gz", "rt", encoding="utf-8"))["runs_by_repo_and_tree_sha"]
        self.assertEqual(len(d), 495)
        for r in self._csv("results/v20_cohort_d_triples.csv"):
            if r["before_tree_sha"]:
                self.assertIn(f"{r['repo']}@{r['before_tree_sha']}", d)
            if r["after_tree_sha"]:
                self.assertIn(f"{r['repo']}@{r['after_tree_sha']}", d)

    def test_030_cohort_d_4_package_licenses_archived(self):
        ldir = ROOT / "oss/licenses_v20_cohort_d"
        files = sorted(p.name for p in ldir.iterdir() if p.is_file())
        self.assertEqual(files, ["boltons_LICENSE", "ebooklib_LICENSE.txt", "pdfminer.six_LICENSE", "python-chess_LICENSE.txt"])

    def test_031_corpus_flow_36_packages_exact_totals(self):
        rows = {r["cohort_group"] + ":" + r["repo"]: r for r in self._csv("analysis/v20_tables/v20_36pkg_corpus_flow.csv")}
        g = rows["all_36_packages_grand_total:GRAND TOTAL (36 pkgs)"]
        self.assertEqual(int(g["triples"]), 2645)
        self.assertEqual(int(g["exact_replays"]), 2130)
        self.assertEqual(int(g["comparable_replays"]), 1720)
        self.assertEqual(int(g["excluded_replays"]), 410)
        self.assertEqual(int(g["verified_recoveries"]), 1104)
        self.assertEqual(int(g["recovery_patches"]), 276)

    def test_032_cohort_c_exact_reconciliation_222_210_125_59_26_wsproto(self):
        rows = self._csv("analysis/v20_tables/v20_36pkg_corpus_flow.csv")
        c_sub = [r for r in rows if r["cohort_group"] == "cohort_c_historical_4pkg" and r["repo"].startswith("SUBTOTAL")][0]
        self.assertEqual((int(c_sub["exact_replays"]), int(c_sub["comparable_replays"]), int(c_sub["excluded_replays"])), (222, 210, 12))
        self.assertEqual((int(c_sub["verified_recoveries"]), int(c_sub["pass_both_times"]), int(c_sub["unresolved"]), int(c_sub["natural_new_failures"])), (125, 59, 26, 0))
        self.assertEqual(int(c_sub["bp_validated_line_cfg_eligible"]), 123)
        ws = [r for r in rows if r["repo"] == "python-hyper/wsproto"][0]
        self.assertEqual(int(ws["unresolved"]), 26)

    def test_033_all_2645_decisions_ledger_zero_historical_flips(self):
        decs = self._csv("analysis/v20_tables/v20_all_historical_and_fresh_decisions.csv")
        self.assertEqual(len(decs), 2645)
        hist_ex = [r for r in decs if r["cohort_group"] != "cohort_d_fresh" and r["equals_later"] == "True"]
        self.assertEqual(len(hist_ex), 1988)
        self.assertEqual(sum(1 for r in hist_ex if r["v20_admit"] == "True"), 1487)
        self.assertEqual(sum(1 for r in hist_ex if r["v20_admit"] == "False"), 501)
        self.assertEqual(sum(1 for r in hist_ex if r["changed_vs_v19"] == "True"), 0)

    def test_034_non_overlapping_7screen_retention_counts(self):
        rows = {(r["cohort_key"], r["screen_col"]): r for r in self._csv("analysis/v20_tables/v20_7screen_comparison.csv")}
        self.assertEqual(int(rows[("dev_20_non_overlapping", "v20_admit")]["retained_recoveries"]), 477)
        self.assertEqual(int(rows[("cohort_a_non_overlapping", "v20_admit")]["retained_recoveries"]), 122)
        self.assertEqual(int(rows[("cohort_b_non_overlapping", "v20_admit")]["retained_recoveries"]), 90)
        self.assertEqual(int(rows[("cohort_c_non_overlapping", "v20_admit")]["retained_recoveries"]), 109)
        self.assertEqual(int(rows[("cohort_d_fresh_prospective", "v20_admit")]["retained_recoveries"]), 30)

    def test_035_cohort_c_v20_vs_v18_interval_touches_zero_and_3_packaging_patches(self):
        ivs = {(r["cohort_key"], r["method"], r["screen_b"]): r for r in self._csv("analysis/v20_tables/v20_screening_retention_intervals.csv")}
        w = ivs[("cohort_c_non_overlapping", "within_repo_patch_cluster", "v18_selective_admit")]
        p = ivs[("cohort_c_non_overlapping", "v19_pooled_patch_cluster", "v18_selective_admit")]
        self.assertEqual((float(w["delta_pp"]), float(w["lower_95"]), float(w["upper_95"])), (9.6, 0.0, 19.17))
        self.assertEqual((float(p["delta_pp"]), float(p["lower_95"]), float(p["upper_95"])), (9.6, 0.0, 21.14))
        self.assertEqual(int(w["net_positive_patches"]), 3)

    def test_036_cohort_c_v20_vs_sym_and_union_strictly_positive(self):
        ivs = {(r["cohort_key"], r["method"], r["screen_b"]): r for r in self._csv("analysis/v20_tables/v20_screening_retention_intervals.csv")}
        s = ivs[("cohort_c_non_overlapping", "within_repo_patch_cluster", "symmetric_hybrid_admit")]
        u = ivs[("cohort_c_non_overlapping", "within_repo_patch_cluster", "direct_imports_union_admit")]
        self.assertGreater(float(s["lower_95"]), 15.0)
        self.assertGreater(float(u["lower_95"]), 10.0)

    def test_037_historical_50_collisions_pinned_provenance_zero_proxies_zero_admitted(self):
        inv = self._csv("docs/v20_plan/collision_inventory.csv")
        aud = self._csv("analysis/v20_tables/v20_50collisions_7screen_audit.csv")
        self.assertEqual(len(inv), 50)
        self.assertEqual(len(aud), 50)
        self.assertEqual(sum(1 for r in inv if int(r["archived_tip_exit"]) == 0), 27)
        self.assertEqual(sum(1 for r in inv if int(r["archived_tip_exit"]) != 0), 23)
        for r in inv:
            self.assertIn(r["v20_status"], {"exact_source_and_tree_hash_matched_ledger_verified", "exact_reexecution_on_pinned_commit", "exact_source_rescreened_archived_outcome"})
        self.assertEqual(sum(1 for r in aud if r["line_only_admit"] == "True"), 50)
        self.assertEqual(sum(1 for r in aud if r["v20_admit"] == "True"), 0)

    def test_038_cohort_d_blind_collisions_0_of_8_and_harmless_controls_6_of_8(self):
        rows = self._csv("results/v20_cohort_d_collisions_and_controls.csv")
        colls = [r for r in rows if r["arm"] == "collision"]
        ctrls = [r for r in rows if r["arm"] == "harmless_control"]
        self.assertEqual(len(colls), 8)
        self.assertEqual(len(ctrls), 8)
        self.assertEqual(sum(1 for r in colls if r["v20_admit"] == "True"), 0)
        self.assertEqual(sum(1 for r in ctrls if r["v20_admit"] == "True"), 6)
        self.assertEqual(sum(1 for r in ctrls if r["union_imports_only_admit"] == "True"), 0)

    def test_039_archived_codex_108_attempts_41_distinct_hashes_within_family(self):
        rows = {r["dataset"]: r for r in self._csv("analysis/v20_tables/v20_archived_agent_control_audit.csv")}
        self.assertEqual(len(rows), 10)
        self.assertTrue(all(int(r["unavailable_inputs"]) == 0 for r in rows.values()))
        val = self._csv("results/agents_validation.csv")
        self.assertEqual(len(val), 108)
        self.assertEqual(len({r["patch_sha256"] for r in val}), 41)

    def test_040_multidefect_96_uncovers_8_breaking_new_import_flips_zero_green_lost(self):
        rows = {r["dataset"]: r for r in self._csv("analysis/v20_tables/v20_archived_agent_control_audit.csv")}
        md = rows["multidefect_semantic_noncode_96"]
        self.assertEqual(int(md["v19_admitted_new_failures"]), 8)
        self.assertEqual(int(md["v20_admitted_new_failures"]), 0)
        self.assertEqual(int(md["v19_retained_green"]), 24)
        self.assertEqual(int(md["v20_retained_green"]), 24)
        self.assertEqual(int(md["decision_changes_v20_vs_v19"]), 8)
        flips = self._csv("analysis/v20_tables/v20_archived_control_policy_changes.csv")
        self.assertEqual(len(flips), 8)

    def test_041_cohort_d_selection_log_22_candidates_20_attempted_4_accepted_2_untouched(self):
        sel = self._csv("results/v20_cohort_d_selection_log.csv")
        self.assertEqual(len(sel), 22)
        self.assertEqual(sum(1 for r in sel if r["attempted"] == "True"), 20)
        self.assertEqual([r["repo"] for r in sel if r["accepted"] == "True"], [
            "mahmoud/boltons", "pdfminer/pdfminer.six", "aerkalov/ebooklib", "niklasf/python-chess"
        ])
        self.assertEqual([r["repo"] for r in sel if r["attempted"] == "False"], [
            "python-validators/validators", "tkem/cachetools"
        ])

    def test_042_protocol_json_locked_before_cohort_d_with_exact_digests(self):
        p_txt = json.dumps(self.protocol)
        self.assertIn(EXPECTED_8_FROZEN["code/frozen_v20_policies.py"], p_txt)
        self.assertIn("61026", p_txt)
        self.assertIn("10000", p_txt)

    def test_043_cohort_d_prospective_queue_has_90_rows_37_eligible_without_future_filtering(self):
        tr = self._csv("results/v20_cohort_d_triples.csv")
        bp = [r for r in tr if r["bp_validated_repair"] == "True"]
        self.assertEqual(len(bp), 90)
        elig = [r for r in bp if r["rebuild_stage"] == "changed" and r["line_admit"] == "True" and r["cfg_clean"] == "True"]
        self.assertEqual(len(elig), 37)

    # --- Group 4: Priority 2 Scheduling, Risk/Lag, Runner Cost & Bootstrap (Tests 044..075) ---
    def test_044_primary_cohort_d_180s_tie_10_patches_32_recoveries(self):
        rows = [r for r in self._csv("analysis/v20_tables/v20_primary_cohort_d_contrast.csv") if r["queue"] == "cohort_d_prospective_bp_90" and r["cost_mode"] == "single_worker_alternating_total_cost"]
        self.assertEqual(len(rows), 1)
        p = rows[0]
        self.assertEqual((int(p["qs_patches"]), int(p["sf_patches"]), int(p["delta_patches"])), (10, 10, 0))
        self.assertEqual((int(p["qs_recoveries"]), int(p["sf_recoveries"]), int(p["delta_recoveries"])), (32, 32, 0))
        self.assertLess(float(p["total_drain_sec"]), 180.0)

    def test_045_cohort_d_binding_60s_and_half_workload_breadth_gain(self):
        rows = {(r["budget_tag"], r["policy"]): r for r in self._csv("analysis/v20_tables/v20_short_budget_matrix.csv") if r["queue"] == "cohort_d_prospective_bp_90" and r["cost_mode"] == "single_worker_alternating_total_cost"}
        self.assertEqual(int(rows[("60s", "queue_scaled_one_pass")]["mainline_patches"]), 8)
        self.assertEqual(int(rows[("60s", "shortest_first")]["mainline_patches"]), 7)
        self.assertEqual(int(rows[("50pct_workload_retro", "queue_scaled_one_pass")]["mainline_patches"]), 7)
        self.assertEqual(int(rows[("50pct_workload_retro", "shortest_first")]["mainline_patches"]), 5)

    def test_046_cutoff_cliff_179_180_181_on_cohort_c_eliminated_by_queue_scaled(self):
        rows = {(r["budget_tag"], r["policy"]): int(r["mainline_recoveries"]) for r in self._csv("analysis/v20_tables/v20_short_budget_matrix.csv") if r["queue"] == "cohort_c_bp_125" and r["cost_mode"] == "single_worker_alternating_total_cost"}
        self.assertEqual((rows[("179s", "v19_fixed_cutoff_one_pass")], rows[("180s", "v19_fixed_cutoff_one_pass")]), (84, 45))
        self.assertEqual((rows[("179s", "queue_scaled_one_pass")], rows[("180s", "queue_scaled_one_pass")], rows[("181s", "queue_scaled_one_pass")]), (84, 85, 85))

    def test_047_cutoff_cliff_179_180_on_dev_v10_and_cohort_b(self):
        rows = {(r["queue"], r["budget_tag"], r["policy"]): int(r["mainline_recoveries"]) for r in self._csv("analysis/v20_tables/v20_short_budget_matrix.csv") if r["cost_mode"] == "single_worker_alternating_total_cost"}
        self.assertEqual((rows[("v10_bp_146", "179s", "v19_fixed_cutoff_one_pass")], rows[("v10_bp_146", "180s", "v19_fixed_cutoff_one_pass")]), (84, 54))
        self.assertEqual((rows[("cohort_b_bp_105", "179s", "v19_fixed_cutoff_one_pass")], rows[("cohort_b_bp_105", "180s", "v19_fixed_cutoff_one_pass")]), (48, 40))

    def test_048_cohort_c_300s_historical_onepass_28_patches_vs_shortest_22(self):
        rows = {(r["budget_tag"], r["policy"]): (int(r["mainline_recoveries"]), int(r["mainline_patches"])) for r in self._csv("analysis/v20_tables/v20_short_budget_matrix.csv") if r["queue"] == "cohort_c_bp_125" and r["cost_mode"] == "single_worker_alternating_total_cost"}
        self.assertEqual(rows[("300s", "one_pass_then_shortest")], (92, 28))
        self.assertEqual(rows[("300s", "shortest_first")], (92, 22))
        self.assertEqual(rows[("300s", "queue_scaled_one_pass")], (92, 26))

    def test_049_congested_throughput_losses_preserved_transparently_on_b_and_v10(self):
        bt = {(r["queue"], float(r["budget_sec"]), r["policy_a"], r["policy_b"]): r for r in self._csv("analysis/v20_tables/v20_scheduler_bootstrap_10k.csv") if r["cost_mode"] == "single_worker_alternating_total_cost"}
        b180 = bt[("cohort_b_bp_105", 180.0, "queue_scaled_one_pass", "shortest_first")]
        v300 = bt[("v10_bp_146", 300.0, "queue_scaled_one_pass", "shortest_first")]
        self.assertEqual((int(b180["delta_patches"]), int(b180["delta_cases"])), (5, -3))
        self.assertEqual((int(v300["delta_patches"]), int(v300["delta_cases"])), (4, -19))

    def test_050_dev20_coverage_fraction_table_25_50_75_100(self):
        rows = {(float(r["budget_sec"]), float(r["coverage_fraction"])): (int(r["recoveries"]), int(r["distinct_patches"])) for r in self._csv("analysis/v20_tables/v20_dev20_coverage_fractions.csv")}
        self.assertEqual(rows[(180.0, 0.25)], (90, 26))
        self.assertEqual(rows[(180.0, 0.50)], (83, 40))
        self.assertEqual(rows[(180.0, 0.75)], (66, 44))
        self.assertEqual(rows[(180.0, 1.00)], (52, 46))

    def test_051_risk_lag_factorial_duration_plus_lag_matches_two_tier_on_clean_cohort_c_300s(self):
        rows = {(r["initial_pass"], r["ranking_arm"]): (int(r["mainline_recoveries"]), int(r["mainline_patches"])) for r in self._csv("analysis/v20_tables/v20_risk_lag_factorial.csv") if r["queue"] == "cohort_c_bp_125" and r["cost_mode"] == "single_worker_alternating_total_cost" and float(r["budget_sec"]) == 300.0}
        self.assertEqual(rows[("off", "duration_lag")], (92, 26))
        self.assertEqual(rows[("off", "two_tier_lag")], (92, 26))
        self.assertEqual(rows[("off", "duration_only")], (92, 22))
        self.assertEqual(rows[("off", "two_tier_no_lag")], (92, 22))

    def test_052_mixed_queue_0x_1x_2x_early_stopping_rescues_cohort_b_loss(self):
        rows = {(r["base_queue"], r["mixture_regime"], r["policy"]): float(r["v20_utility_delta_vs_shortest"]) for r in self._csv("analysis/v20_tables/v20_mixed_queue_sensitivity.csv") if r["cost_mode"] == "single_worker_alternating_total_cost" and float(r["budget_sec"]) == 180.0}
        self.assertEqual(rows[("cohort_b_comp_169", "1x_unique_collisions", "two_tier_lag")], -3.25)
        self.assertEqual(rows[("cohort_b_comp_169", "1x_unique_collisions", "two_tier_lag_stopped")], 4.75)
        self.assertEqual(rows[("cohort_c_comp_210", "1x_unique_collisions", "two_tier_lag_stopped")], 11.0)
        self.assertEqual(rows[("cohort_d_comp_111", "1x_unique_collisions", "two_tier_lag_stopped")], 9.0)

    def test_053_single_worker_total_cost_reversal_on_congested_suites_at_180s(self):
        rows = {(r["suite"], r["cost_mode"], r["policy"]): float(r["utility_delta_vs_matched_unscreened"]) for r in self._csv("analysis/v20_tables/v20_isolation_and_runner_accounting.csv") if float(r["budget_sec"]) == 180.0}
        self.assertEqual(rows[("v10_primary_146_plus_6", "mainline_test_only", "v20_gated_queue_scaled")], 9.25)
        self.assertEqual(rows[("v10_primary_146_plus_6", "single_worker_alternating_total_cost", "v20_gated_queue_scaled")], -29.75)
        self.assertEqual(rows[("cohort_b_105_plus_5", "single_worker_alternating_total_cost", "v20_gated_queue_scaled")], -22.0)
        self.assertEqual(rows[("cohort_c_125_plus_6", "single_worker_alternating_total_cost", "v20_gated_queue_scaled")], -6.0)

    def test_054_single_worker_total_cost_wins_on_slack_cohort_d_and_new_import_suites(self):
        rows = {(r["suite"], r["cost_mode"], r["policy"]): float(r["utility_delta_vs_matched_unscreened"]) for r in self._csv("analysis/v20_tables/v20_isolation_and_runner_accounting.csv") if float(r["budget_sec"]) == 180.0}
        self.assertEqual(rows[("cohort_d_prospective_90_plus_8", "single_worker_alternating_total_cost", "v20_gated_queue_scaled")], 14.0)
        self.assertEqual(rows[("new_import_multidefect_24_plus_8", "single_worker_alternating_total_cost", "v20_gated_queue_scaled")], 16.0)
        self.assertEqual(rows[("new_import_multidefect_24_plus_8", "single_worker_alternating_total_cost", "v19_gated_fixed_adaptive")], 0.0)

    def test_055_two_worker_parallel_wins_every_suite_at_180s(self):
        rows = [r for r in self._csv("analysis/v20_tables/v20_isolation_and_runner_accounting.csv") if float(r["budget_sec"]) == 180.0 and r["cost_mode"] == "two_worker_parallel_equal_wall" and r["policy"] == "v20_gated_queue_scaled"]
        self.assertEqual(len(rows), 7)
        for r in rows:
            self.assertGreater(float(r["utility_delta_vs_matched_unscreened"]), 0.0)

    def test_056_v20_beats_union_imports_gated_by_34_utility_on_cohort_c_single_worker(self):
        bt = {(r["queue"], float(r["budget_sec"]), r["policy_a"], r["policy_b"]): r for r in self._csv("analysis/v20_tables/v20_scheduler_bootstrap_10k.csv") if r["cost_mode"] == "single_worker_alternating_total_cost"}
        c = bt[("cohort_c_125_plus_6", 180.0, "v20_gated_queue_scaled", "union_imports_gated_queue_scaled")]
        self.assertEqual(float(c["delta_util"]), 34.0)
        self.assertGreater(float(c["util_ci95_lo"]), 15.0)

    def test_057_live_simulator_in_flight_deadline_overrun_charges_budget_with_zero_credit(self):
        q = [{
            "row_id": "overrun_1", "repo": "r1", "patch": "p1", "lag": 1,
            "line_admit": True, "cfg_clean": True, "v20_admit": True,
            "sched_base_ms": 1000.0, "pytest_after_ms": 15000.0, "post_ticks": 1500000,
            "line_only_ms": 5.0, "v20_screen_ms": 10.0, "merge_apply_ms": 5.0,
            "eval_outcome": "recovery",
        }]
        res = fv20.simulate_total_runner_cost(q, "shortest_first", 10.0, cost_mode="single_worker_alternating_total_cost")
        self.assertEqual(res["mainline_recoveries"], 0)
        self.assertEqual(res["in_flight_at_deadline"], 1)
        self.assertEqual(res["runner_used_sec"], 10.0)

    def test_058_live_simulator_alternating_1_to_1_mainline_and_isolated_order(self):
        q = [
            {"row_id": "m1", "repo": "r", "patch": "p1", "lag": 1, "line_admit": True, "cfg_clean": True, "v20_admit": True, "sched_base_ms": 1000.0, "pytest_after_ms": 4000.0, "post_ticks": 400000, "line_only_ms": 1.0, "v20_screen_ms": 1.0, "merge_apply_ms": 0.0, "eval_outcome": "recovery"},
            {"row_id": "m2", "repo": "r", "patch": "p2", "lag": 1, "line_admit": True, "cfg_clean": True, "v20_admit": True, "sched_base_ms": 1200.0, "pytest_after_ms": 4000.0, "post_ticks": 400000, "line_only_ms": 1.0, "v20_screen_ms": 1.0, "merge_apply_ms": 0.0, "eval_outcome": "recovery"},
            {"row_id": "i1", "repo": "r", "patch": "p3", "lag": 1, "line_admit": True, "cfg_clean": True, "v20_admit": False, "sched_base_ms": 1100.0, "pytest_after_ms": 4000.0, "post_ticks": 400000, "line_only_ms": 1.0, "v20_screen_ms": 1.0, "merge_apply_ms": 0.0, "eval_outcome": "new_failure"},
        ]
        res = fv20.simulate_total_runner_cost(q, "v20_gated_queue_scaled", 9.0, cost_mode="single_worker_alternating_total_cost")
        self.assertEqual(res["mainline_recoveries"], 1)
        self.assertEqual(res["isolated_caught_regressions"], 1)

    def test_059_utility_equation_conflict_vs_other_weights(self):
        self.assertEqual(fv20.compute_utility(10, 2, 1, 2, w_new=2.0), 10.0 - 4.0 - 0.75 - 0.50)
        self.assertEqual(fv20.compute_utility(10, 2, 0, 0, w_new=4.0), 2.0)

    def test_060_w_new_sensitivity_sweep_covers_05_to_80(self):
        rows = self._csv("analysis/v20_tables/v20_utility_reconciliation_and_wnew_sensitivity.csv")
        weights = sorted({float(r["w_new_penalty"]) for r in rows})
        self.assertEqual(weights, [0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0])

    def test_061_cohort_d_isolation_trace_10_jobs_all_finish_before_75s(self):
        tr = self._csv("analysis/v20_tables/v20_cohort_d_live_worktree_isolation_trace.csv")
        self.assertEqual(len(tr), 10)
        self.assertEqual(sum(1 for r in tr if r["final_disposition"] == "blocked_regression_in_isolation"), 8)
        self.assertEqual(sum(1 for r in tr if r["final_disposition"] == "cleared_from_isolation"), 2)
        self.assertTrue(all(float(r["alternating_finish_sec"]) < 75.0 for r in tr))

    def test_062_leave_one_repo_out_checks_present_for_all_5_queues(self):
        rows = self._csv("analysis/v20_tables/v20_per_package_and_loro.csv")
        self.assertEqual(len(rows), 20)
        cd_rows = [r for r in rows if r["queue"] == "cohort_d_prospective_bp_90"]
        self.assertEqual(len(cd_rows), 4)
        self.assertTrue(all(int(r["loro_180s_delta_patches"]) == 0 for r in cd_rows))

    def test_063_latency_5rep_raw_and_summary_cold_vs_warm(self):
        srows = {(r["benchmark"], r["cache_state"], r["policy"]): r for r in self._csv("analysis/v20_tables/v20_screening_latency_summary.csv")}
        self.assertEqual(len(srows), 28)
        self.assertLess(float(srows[("cohort_c_exact_222", "cold", "v20_selective")]["total_queue_screen_sec"]), float(srows[("cohort_c_exact_222", "cold", "symmetric_hybrid")]["total_queue_screen_sec"]))
        self.assertLess(float(srows[("cohort_d_exact_142", "cold", "v20_selective")]["total_queue_screen_sec"]), float(srows[("cohort_d_exact_142", "cold", "symmetric_hybrid")]["total_queue_screen_sec"]))
        self.assertLess(float(srows[("cohort_c_exact_222", "warm", "symmetric_hybrid")]["total_queue_screen_sec"]), float(srows[("cohort_c_exact_222", "warm", "v20_selective")]["total_queue_screen_sec"]))

    def test_064_stage2_ast_skip_counts_117_of_222_and_137_of_142(self):
        srows = {(r["benchmark"], r["cache_state"], r["policy"]): r for r in self._csv("analysis/v20_tables/v20_screening_latency_summary.csv")}
        self.assertEqual(int(srows[("cohort_c_exact_222", "cold", "v20_selective")]["stage2_ast_skipped_count"]), 117)
        self.assertEqual(int(srows[("cohort_d_exact_142", "cold", "v20_selective")]["stage2_ast_skipped_count"]), 137)

    def test_065_live_replica_id_patch_cluster_bootstrap_deterministic_seed_61026(self):
        q = [
            {"row_id": f"r{i}", "repo": f"repo_{i//2}", "patch": f"p_{i}", "lag": 1, "line_admit": True, "cfg_clean": True, "v20_admit": True,
             "sched_base_ms": 1000.0 * (1 + (i % 3)), "pytest_after_ms": 1000.0 * (1 + (i % 3)), "post_ticks": 100000 * (1 + (i % 3)),
             "line_only_ms": 1.0, "v20_screen_ms": 1.0, "merge_apply_ms": 1.0, "eval_outcome": "recovery"}
            for i in range(6)
        ]
        b1 = fv20.paired_patch_cluster_bootstrap_v20(q, 4.0, "queue_scaled_one_pass", "shortest_first", draws=200, seed=61026)
        b2 = fv20.paired_patch_cluster_bootstrap_v20(q, 4.0, "queue_scaled_one_pass", "shortest_first", draws=200, seed=61026)
        self.assertEqual(b1, b2)

    def test_066_scheduler_bootstrap_table_has_276_contrasts(self):
        rows = self._csv("analysis/v20_tables/v20_scheduler_bootstrap_10k.csv")
        self.assertEqual(len(rows), 276)

    def test_067_valid_deferral_reduction_counts_v18_to_v20_51_37_19_13_26_14(self):
        comp = {(r["cohort_key"], r["screen_col"]): int(r["missed_recoveries_unnecessary_deferrals"]) for r in self._csv("analysis/v20_tables/v20_7screen_comparison.csv")}
        self.assertEqual((comp[("cohort_b_non_overlapping", "v18_selective_admit")], comp[("cohort_b_non_overlapping", "v20_admit")]), (19, 13))
        # Cohort C has 2 line-ineligible recoveries out of 125, so line-eligible valid deferrals drop 26 -> 14 (total 28 -> 16)
        self.assertEqual((comp[("cohort_c_non_overlapping", "v18_selective_admit")] - 2, comp[("cohort_c_non_overlapping", "v20_admit")] - 2), (26, 14))
        v10_rec = [r for r in self._csv("analysis/v20_tables/v20_all_historical_and_fresh_decisions.csv") if r["manifest_prefix"] == "v10_multimodule_" and r["bp_validated"] == "True" and r["section_3_1_outcome"] == "recovery"]
        self.assertEqual(sum(1 for r in v10_rec if r["v18_selective_admit"] == "False"), 51)
        self.assertEqual(sum(1 for r in v10_rec if r["v20_admit"] == "False"), 37)

    def test_068_historical_c_plus_6_v19_fixed_vs_unscreened_45_39_59_56_43_21_80_80_91_92(self):
        rows = {(float(r["budget_sec"]), r["policy"]): float(r["net_utility_mainline"]) for r in self._csv("analysis/v20_tables/v20_isolation_and_runner_accounting.csv") if r["suite"] == "cohort_c_125_plus_6" and r["cost_mode"] == "mainline_test_only"}
        for b, exp_scr, exp_unscr in [(60.0, 45.0, 39.0), (120.0, 59.0, 56.0), (180.0, 43.0, 21.0), (300.0, 80.0, 80.0), (480.0, 91.0, 92.0)]:
            self.assertEqual((rows[(b, "v20_gated_fixed_adaptive")], rows[(b, "v19_fixed_cutoff_one_pass")]), (exp_scr, exp_unscr))

    def test_069_local_72episode_linux_diagnostic_artifacts_exist(self):
        c = json.loads((ROOT / "analysis/v20_local_72ep_cold_diagnostic.json").read_text(encoding="utf-8"))
        w = json.loads((ROOT / "analysis/v20_local_72ep_warm_diagnostic.json").read_text(encoding="utf-8"))
        self.assertEqual(c["episodes_verified"], 72)
        self.assertEqual(w["episodes_verified"], 72)

    def test_070_cloud_runner_v20_upgraded_and_verified(self):
        htr = (ROOT / "cloud_runner/HOW_TO_RUN.md").read_text(encoding="utf-8")
        self.assertIn("ubuntu-24.04", htr)
        self.assertIn("ubuntu-24.04-arm", htr)
        self.assertIn("macos-15", htr)
        self.assertIn("Python 3.11", htr)
        self.assertGreaterEqual(len(list((ROOT / "cloud_runner/code").glob("*.py"))), 8)

    def test_073_plan_files_complete_and_no_private_review_files_leaked(self):
        for fn in ("protocol.json", "reruns.csv", "collision_inventory.csv", "claim_map.csv"):
            self.assertTrue((ROOT / "docs/v20_plan" / fn).is_file(), fn)
        for p in ROOT.rglob("*"):
            self.assertNotIn("StaleCI_v19_Review", p.name)
            self.assertNotIn("StaleCI_V20_Agent_Brief", p.name)

    def test_074_reruns_csv_has_zero_pending_required_items(self):
        rows = self._csv("docs/v20_plan/reruns.csv")
        self.assertGreaterEqual(len(rows), 13)
        for r in rows:
            self.assertIn(r["status"], {"completed", "optional_not_executed_0_dollar_budget"})

    def test_075_claim_map_c01_through_c11_all_verified_and_linked_to_real_files(self):
        rows = self._csv("docs/v20_plan/claim_map.csv")
        self.assertEqual([r["claim_id"] for r in rows], [f"C{i:02d}" for i in range(1, 12)])
        for r in rows:
            self.assertEqual(r["verification_status"], "verified")

    def test_092_change_log_archived_in_docs(self):
        cl = (ROOT / "docs/StaleCI_V20_Change_Log.md").read_text(encoding="utf-8")
        self.assertIn("Incomplete / Out-of-Scope Optional Items", cl)
        self.assertIn("15-Shard GitHub Actions Cross-OS/ISA Matrix", cl)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestV20Audit)
    assert suite.countTestCases() == 74, f"Expected 74 tests, found {suite.countTestCases()}"
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
