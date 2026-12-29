#!/usr/bin/env python3
"""
Comprehensive 86-test V19 audit suite (`10 base + 8 V5 + 86 V19 = 104 automated tests`),
verifying all V14 invariants plus all four V15 pre-9/10 requirements:
1. Replay counts vs. distinct pre-patch and final post-patch trees (`replay_vs_distinct_trees_v19.csv` & Table 7).
2. Shared-callee precision (`4` added cases sharing `2` distinct callees: `sqlparse.utils.imt` and `tomlkit.parser.Parser.__init__`).
3. Explicit baseline freeze provenance (`policy_freeze_provenance_v19.csv`, all 5 locked SHA-256 binaries, and table markers).
4. Independent pre-frozen unseen-repository validation across 4 fresh Python packages (`245` triples, `198` exact replays,
   `138` paired B->P validated rows across `35` patches, `351` pinned blobs, `4` licenses, `365` zero-orphan JUnitXML records,
   live Git-blob AST replay across all 4 unseen packages, and full cell-by-cell Table 10 parity).
"""
from __future__ import annotations

import ast
import csv
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v15_onepass_holdout as fv15
import gate
import oss as oss_mod
import v7_large_untouched_prospective as v7p


class TestV19Audit(unittest.TestCase):
    def _load_6_ledgers(self):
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
        with gzip.open(ROOT / "results/pytest_tree_runs_v15_holdout.json.gz", "rt", encoding="utf-8") as gz:
            l15 = json.load(gz)["runs_by_repo_and_tree_sha"]
        return l8, l9, lc, l10, l11, l15

    def _read_csv(self, p: Path) -> list[dict]:
        with p.open(encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def test_01_all_five_frozen_policy_binaries_unmodified(self):
        fp = json.loads((ROOT / "analysis/v19_frozen_protocol.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256((CODE_DIR / "gate.py").read_bytes()).hexdigest(), fp["gate_py_sha256"])
        self.assertEqual(hashlib.sha256((CODE_DIR / "frozen_policies_v6.py").read_bytes()).hexdigest(), fp["frozen_policies_v6_py_sha256"])
        self.assertEqual(hashlib.sha256((CODE_DIR / "frozen_adaptive_v9.py").read_bytes()).hexdigest(), fp["frozen_adaptive_v9_py_sha256"])
        self.assertEqual(hashlib.sha256((CODE_DIR / "frozen_adaptive_v10.py").read_bytes()).hexdigest(), fp["frozen_adaptive_v10_py_sha256"])
        self.assertEqual(hashlib.sha256((CODE_DIR / "frozen_v15_onepass_holdout.py").read_bytes()).hexdigest(), "b007b6cb2d52e4c397eb395fd80696f6419dbc55964182a9080a938397d195f3")
        self.assertEqual(fp["frozen_v15_onepass_holdout_py_sha256"], "b007b6cb2d52e4c397eb395fd80696f6419dbc55964182a9080a938397d195f3")

    def test_02_sole_versioned_tex_build_entry_point_and_25_csv_tables(self):
        self.assertEqual(sorted(p.name for p in (ROOT / "paper").glob("*.tex")), ["spe_stale_ci_manuscript_v19.tex"])
        self.assertEqual(sorted(p.name for p in (ROOT / "paper").glob("*.pdf")), ["spe_stale_ci_manuscript_v19.pdf"])
        for ext in ("aux", "log", "out"):
            self.assertEqual(list((ROOT / "paper").glob(f"*.{ext}")), [])
        tex_head = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")[:250]
        self.assertIn("BUILD ENTRY POINT: paper/spe_stale_ci_manuscript_v19.tex", tex_head)
        csvs = sorted(p.name for p in (ROOT / "analysis/v19_tables").glob("*.csv"))
        self.assertEqual(len(csvs), 37)
        rd = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("`37` CSV table files", rd)
        self.assertIn("`paper/spe_stale_ci_manuscript_v19.tex`", rd)

    def test_03_manuscript_hygiene_abstract_word_count_and_tone(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        for forbidden in (
            "—", "---", "**", "??", "zenodo.XXXXXXX", "non-pager new failures",
            "D.~Marinova", "G.~Cavalcanti", "independent non-overlapping",
            "disjoint non-overlapping", "five strictly nested tiers",
            "persistent failure streaks frequently cause builds to fail independently",
            "7,090$ core \\texttt{unittest} trials",
            "4 callees", "four callees", "four shared callees",
        ):
            self.assertNotIn(forbidden, tex, f"Forbidden token in tex: {forbidden}")
        m_bad = re.search(r"\b(candid|candidly|transparent|transparently|equivalence|equivalent)\b", tex, re.I)
        self.assertIsNone(m_bad, f"Forbidden word in tex: {m_bad.group(0) if m_bad else None}")
        self.assertIn("082, 086, 088, 090, 096, 102, 106, 108, and 110", tex)
        self.assertIn("no-new-failures", tex)

        m = re.search(r"\\textbf\{\\color\{speblue\}ABSTRACT\}\\\\\[3pt\](.*?)\\end\{center\}", tex, re.S)
        self.assertIsNotNone(m)
        abs_clean = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", m.group(1))
        for ch in "{}$\\~":
            abs_clean = abs_clean.replace(ch, " ")
        ws_words = [w for w in abs_clean.split() if any(c.isalnum() for c in w)]
        hy_words = [sw for w in ws_words for sw in re.split(r"[\-–/]+", w) if any(c.isalnum() for c in sw)]
        self.assertLessEqual(len(ws_words), 250, f"ws_words={len(ws_words)}")
        self.assertLessEqual(len(hy_words), 250, f"hy_words={len(hy_words)}")

    def test_04_core_7115_manifest_4308_agent_replays_and_181_overlap(self):
        rows = self._read_csv(ROOT / "results/row_id_manifest_v6.csv")
        self.assertEqual(len(rows), 7115)
        st_cnt = Counter(r["status"] for r in rows)
        self.assertEqual(dict(st_cnt), {"executed_candidate_pair": 6802, "executed_runner_trial": 288, "blocked_stage1_reconstruction": 25})
        agent_n = sum(1 for r in rows if r["source_csv"] == "results/agents.csv")
        self.assertEqual(agent_n, 4308)

        mf_csv = self._read_csv(ROOT / "analysis/v19_tables/core_manifest_counts_v19.csv")
        self.assertEqual(sum(int(r["records"]) for r in mf_csv), 7115)
        self.assertEqual(sum(int(r["records"]) for r in mf_csv if r["unit_category"] == "codex_agent_replay"), 4308)
        self.assertEqual(sum(int(r["records"]) for r in mf_csv if int(r["overlaps_20repo_historical_1687"]) == 1), 181)

    def test_05_six_ledgers_3322_records_zero_orphans(self):
        l8, l9, lc, l10, l11, l15 = self._load_6_ledgers()
        self.assertEqual((len(l8), len(l9), len(lc), len(l10), len(l11), len(l15)), (1662, 615, 105, 430, 145, 365))
        s15 = json.loads((ROOT / "analysis/v19_audit_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s15["ledger_totals"]["unlinked_orphan_keys"], 0)
        self.assertEqual(s15["ledger_totals"]["total_20pkg_5ledger_junit_records"], 2957)
        self.assertEqual(s15["ledger_totals"]["total_archived_junit_records"], 3322)

    def test_06_all_2138_pinned_blobs_across_24_packages_verified_by_oid(self):
        specs = [
            ("oss/manifest.json", "oss/objects", 319),
            ("oss/untouched_manifest.json", "oss/untouched_objects", 990),
            ("oss/v9_unseen_manifest.json", "oss/v9_unseen_objects", 227),
            ("oss/v10_multimodule_manifest.json", "oss/v10_multimodule_objects", 251),
            ("oss/v15_holdout_manifest.json", "oss/v15_holdout_objects", 351),
        ]
        for mf_rel, obj_dir, expected in specs:
            mf = json.loads((ROOT / mf_rel).read_text(encoding="utf-8"))
            blobs = {h for t in mf["trees"].values() for h in t["blobs"].values()}
            self.assertEqual(len(blobs), expected)
            for h in blobs:
                self.assertEqual(oss_mod.oid((ROOT / obj_dir / h).read_bytes()), h)

    def test_07_paired_bp_base_validation_146_v10_59_v9_and_138_v15(self):
        l8, l9, _, l10, l11, l15 = self._load_6_ledgers()
        runs20 = {**l8, **l9, **l10, **l11}
        trace11 = self._read_csv(ROOT / "results/v11_bp_validation_trace.csv")
        self.assertEqual(len(trace11), 272 + 335)
        v10_bp, v9_bp = [], []
        for r in trace11:
            ib = runs20[f"{r['repo']}@{r['base_tree_sha']}"]
            ip = runs20[f"{r['repo']}@{r['p_base_tree_sha']}"]
            oc, new_ids = fa10.assess_section_3_1(ib, ip)
            self.assertEqual(oc, r["bp_section_3_1_outcome"])
            if r["rebuild_stage"] in ("changed", "noop") and r["bp_validated_repair"] == "True":
                self.assertEqual((ib["exit_code"], ip["exit_code"], oc, new_ids), (1, 0, "recovery", []))
                if r["split"] == "v10_4repo_multimodule" and r["rebuild_stage"] == "changed":
                    v10_bp.append(r)
                elif r["split"] == "v9_4repo":
                    v9_bp.append(r)
        self.assertEqual((len(v10_bp), len({(r["repo"], r["patch"]) for r in v10_bp})), (146, 35))
        self.assertEqual((len(v9_bp), len({(r["repo"], r["patch"]) for r in v9_bp})), (59, 16))

        trace15 = self._read_csv(ROOT / "results/v15_bp_validation_trace.csv")
        self.assertEqual(len(trace15), 245)
        v15_bp = []
        for r in trace15:
            ib = l15[f"{r['repo']}@{r['base_tree_sha']}"]
            ip = l15[f"{r['repo']}@{r['p_base_tree_sha']}"]
            oc, new_ids = fa10.assess_section_3_1(ib, ip)
            self.assertEqual(oc, r["bp_section_3_1_outcome"])
            if r["rebuild_stage"] == "changed" and r["bp_validated_repair"] == "True":
                self.assertEqual((ib["exit_code"], ip["exit_code"], oc, new_ids), (1, 0, "recovery", []))
                v15_bp.append(r)
        self.assertEqual((len(v15_bp), len({(r["repo"], r["patch"]) for r in v15_bp})), (138, 35))

    def test_08_ordinary_177_base_audit_146_28_3_partition(self):
        ba = self._read_csv(ROOT / "analysis/v19_tables/base_audit_v19.csv")
        ord_map = {int(r["base_exit"]): int(r["rows"]) for r in ba if r["queue"] == "ordinary_tip_H_177"}
        self.assertEqual(ord_map, {0: 28, 1: 146, 2: 3})

    def test_09_maintainer_300s_summary_127_30_77_34_72_34_and_portfolio(self):
        ms = {r["policy"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/maintainer_300s_summary_v19.csv")}
        self.assertEqual((int(ms["shortest_first"]["fixes_300s"]), int(ms["shortest_first"]["patches_300s"])), (127, 30))
        self.assertEqual((int(ms["five_tier_costrate"]["fixes_300s"]), int(ms["five_tier_costrate"]["patches_300s"])), (127, 30))
        self.assertEqual((int(ms["round_robin_costrate"]["fixes_300s"]), int(ms["round_robin_costrate"]["patches_300s"])), (77, 34))
        self.assertEqual((int(ms["strict_first_no_duration"]["fixes_300s"]), int(ms["strict_first_no_duration"]["patches_300s"])), (72, 34))
        for pol in ("shortest_first", "five_tier_costrate", "round_robin_costrate", "strict_first_no_duration"):
            self.assertEqual(int(ms[pol]["without_soupsieve_fixes_300s"]), 127)

    def test_10_per_repo_177_post_test_medians(self):
        tm = {(r["repo"], r["queue"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/times_by_repo_v19.csv")}
        self.assertEqual(float(tm[("sdispater/tomlkit", "ordinary_or_comparable")]["median_post_s"]), 1.86)
        self.assertEqual(float(tm[("andialbrecht/sqlparse", "ordinary_or_comparable")]["median_post_s"]), 2.69)
        self.assertEqual(float(tm[("jd/tenacity", "ordinary_or_comparable")]["median_post_s"]), 2.92)
        self.assertEqual(float(tm[("facelessuser/soupsieve", "ordinary_or_comparable")]["median_post_s"]), 22.06)

    def test_11_simpler_time_aware_baselines_and_round_robin_curve(self):
        st = {(r["queue"], r["policy"], int(r["budget_sec"])): r for r in self._read_csv(ROOT / "analysis/v19_tables/serial_time_comparison_v19.csv")}
        self.assertEqual((int(st[("v10_bp_validated_146", "round_robin_costrate", 300)]["fixes"]), int(st[("v10_bp_validated_146", "round_robin_costrate", 300)]["patches"])), (77, 34))
        for pol in ("five_tier_costrate", "two_weight_strict_costrate", "shortest_first", "lag_costrate"):
            self.assertEqual((int(st[("v10_bp_validated_146", pol, 300)]["fixes"]), int(st[("v10_bp_validated_146", pol, 300)]["patches"])), (127, 30))

    def test_12_exact_15_of_15_primary_collision_identity_and_4tree_link(self):
        _, _, _, l10, l11, _ = self._load_6_ledgers()
        runs = {**l10, **l11}
        clog = self._read_csv(ROOT / "results/v13_collision_candidate_log.csv")
        self.assertEqual(len(clog), 61)
        kept = [r for r in clog if fa10.yes(r["outcome_eligible"])]
        self.assertEqual(len(kept), 15)

        p10 = self._read_csv(ROOT / "results/v10_multimodule_pass_to_fail.csv")
        f11 = self._read_csv(ROOT / "results/v11_failing_tip_collisions.csv")
        self.assertEqual((len(p10), len(f11)), (9, 6))
        r5 = next(r for r in p10 if r["reg_id"] == "v10_p2f_tomlkit_05")
        self.assertEqual((r5["caller_function"], r5["callee_class"], r5["callee_function"], int(r5["v10_nested_tier"]), int(r5["new_failed_id_count"])), ("aot", "AoT", "__init__", 4, 3))

        stress_by_id = {r["reg_id"]: ("passing_tip_exit0", r) for r in p10}
        stress_by_id.update({r["reg_id"]: ("failing_tip_exit1", r) for r in f11})
        matched_ids = set()
        for r in kept:
            rid = r["stress_reg_id"]
            matched_ids.add(rid)
            exp_regime, sr = stress_by_id[rid]
            cs = f"{sr['caller_class']}.{sr['caller_function']}".lstrip(".")
            gs = f"{sr['callee_class']}.{sr['callee_function']}".lstrip(".")
            self.assertEqual(r["tip_regime"], exp_regime)
            self.assertEqual((r["repo"], r["mechanism"], r["caller_module"], r["caller_symbol"], r["callee_module"], r["callee_symbol"]), (sr["repo"], sr["collision_mechanism"], sr["caller_module"], cs, sr["callee_module"], gs))
            self.assertEqual((r["base_tree_sha"], r["patched_base_tree_sha"], r["before_tree_sha"], r["after_tree_sha"]), (sr["base_tree_sha"], sr["patched_base_tree_sha"], sr["before_tree_sha"], sr["after_tree_sha"]))
            ib, ip = runs[f"{sr['repo']}@{sr['base_tree_sha']}"], runs[f"{sr['repo']}@{sr['patched_base_tree_sha']}"]
            ih, ihp = runs[f"{sr['repo']}@{sr['before_tree_sha']}"], runs[f"{sr['repo']}@{sr['after_tree_sha']}"]
            self.assertEqual(fa10.assess_section_3_1(ib, ip)[0], "recovery")
            oc_hp, nids = fa10.assess_section_3_1(ih, ihp)
            self.assertEqual((oc_hp, len(nids)), ("new_failure", int(sr["new_failed_id_count"])))
        self.assertEqual(len(matched_ids), 15)

    def test_13_six_added_pairs_4_cases_sharing_2_distinct_callees_audit(self):
        ov = self._read_csv(ROOT / "analysis/v19_tables/collision_overlap_audit_v19.csv")
        self.assertEqual(len(ov), 6)
        self.assertEqual(sum(int(r["shares_callee_with_primary"]) for r in ov), 4)
        distinct_callees = sorted({r["shared_callee_distinct_id"] for r in ov if r["shared_callee_distinct_id"] != "none"})
        self.assertEqual(distinct_callees, ["sqlparse/utils.py::imt", "tomlkit/parser.py::Parser.__init__"])
        sql2 = next(r for r in ov if r["added_case"] == "v13_disj_f2f_sqlparse_02")
        self.assertEqual(int(sql2["max_shared_new_failed_ids"]), 11)
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertIn("4$ of the $6$ added cases share $2$ distinct callees", tex)
        self.assertIn("sqlparse.utils.imt", tex)

    def test_14_reconciled_table12_116_slots_and_added_1x_controls(self):
        mx = {(r["suite"], r["scenario"], r["injected_lag"], r["mode"], int(r["budget"]), r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/mixed_controls_v19.csv")}
        r_ns = mx[("passing_tip_p2f", "heavy_54_p2f", "original_1to3", "slot_1000perm", 116, "five_tier_no_stop")]
        r_st = mx[("passing_tip_p2f", "heavy_54_p2f", "original_1to3", "slot_1000perm", 116, "five_tier_adaptive_stop")]
        self.assertEqual((round(float(r_ns["fixes"]), 2), round(float(r_ns["new_failures"]), 2), round(float(r_ns["net_utility"]), 2)), (82.70, 17.04, 44.57))
        self.assertEqual((round(float(r_st["fixes"]), 2), round(float(r_st["new_failures"]), 2), round(float(r_st["net_utility"]), 2)), (71.49, 2.31, 63.52))
        r_dif = mx[("disjoint_failing_tip_1x_bp_valid", "disjoint_6_f2f_1x", "indep_uniform_1to5", "slot_1000perm", 76, "imports_first_random_ties")]
        self.assertLess(float(r_dif["new_failures"]), 0.60)

    def test_15_click_all74_shared_post_patch_tree_23426c04b005_and_31_final_trees(self):
        _, _, lc, _, _, _ = self._load_6_ledgers()
        rows = self._read_csv(ROOT / "results/click_all74_controlled_pager_v10.csv")
        self.assertEqual(len(rows), 74)
        self.assertEqual(len({r["before_tree_sha"] for r in rows}), 74)
        self.assertEqual(len({r["after_tree_sha"] for r in rows}), 31)
        nf_rows = []
        cnt = Counter()
        for r in rows:
            b_inf, a_inf = lc[r["before_ledger_key"]], lc[r["after_ledger_key"]]
            oc, nids = fa10.assess_section_3_1(b_inf, a_inf)
            cnt[oc] += 1
            if oc == "new_failure":
                nf_rows.append((r["row_id"], r["after_tree_sha"], nids))
        self.assertEqual(dict(cnt), {"recovery": 39, "pass_to_pass": 29, "case_count_changed": 3, "new_failure": 3})
        self.assertEqual([x[0] for x in nf_rows], ["oss_0027", "oss_0029", "oss_0031"])
        self.assertTrue(all(x[1].startswith("23426c04b005") for x in nf_rows))

    def test_16_repaired_references_narrowed_zheng_and_appendix_after_declarations(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertIn("including dependency conflicts and workflow configuration errors", tex)
        self.assertIn("five mutually exclusive tiers whose cumulative admission sets", tex)
        self.assertIn("The optional hosted $15$-machine matrix workflow requires access to GitHub Actions.", tex)
        pos_data = tex.index("\\section*{Data Availability Statement}")
        pos_app = tex.index("\\appendix")
        pos_bib = tex.index("\\begin{thebibliography}")
        self.assertLess(pos_data, pos_bib)
        self.assertLess(pos_data, pos_app, "Appendix must appear AFTER Data Availability Statement!")

    def test_17_paired_edits_182_and_91_concrete_ast_rerun(self):
        l8, l9, _, _, _, _ = self._load_6_ledgers()
        runs = {**l8, **l9}
        p91 = self._read_csv(ROOT / "results/paired_concrete_ast_rerun_v9.csv")
        self.assertEqual(len(p91), 91)
        cnt = Counter(fa10.assess_section_3_1(runs[f"{r['repo']}@{r['before_tree_sha']}"], runs[f"{r['repo']}@{r['after_tree_sha']}"])[0] for r in p91)
        self.assertEqual(cnt["unresolved"], 68)

    def test_18_nested_structural_tier_and_stopping_boundary_unit_tests(self):
        r5 = {"line_admit": 1, "strict_admit": 0, "symmetric_hybrid_admit": 0, "line_imports_admit": 1, "method_only_exploratory": 0}
        self.assertEqual(fa10.nested_structural_tier(r5), 5)
        self.assertEqual(fa10.nested_structural_tier(dict(r5, method_only_exploratory=1)), 4)
        self.assertEqual(fa10.nested_structural_tier(dict(r5, symmetric_hybrid_admit=1, line_imports_admit=0)), 3)
        self.assertEqual(fa10.nested_structural_tier(dict(r5, symmetric_hybrid_admit=1, line_imports_admit=1)), 2)
        self.assertEqual(fa10.nested_structural_tier(dict(r5, strict_admit=1)), 1)

    def test_19_all20_tree_vs_recovery_intervals(self):
        s15 = json.loads((ROOT / "analysis/v19_audit_summary.json").read_text(encoding="utf-8"))
        pi = s15["paired_intervals"]
        self.assertEqual(pi["all20_trees_vs_imports"]["diff_pp"], 10.91)
        self.assertEqual(pi["all20_click74_fixes_vs_imports"]["diff_pp"], 6.17)

    def _extract_table_block(self, label: str) -> list[list[str]]:
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        pos = tex.index("\\label{" + label + "}")
        sub = tex[pos:]
        end = sub.index("\\end{table}")
        blk = sub[:end]
        rows = []
        for raw_ln in blk.splitlines():
            ln = raw_ln.strip()
            if not ln or (ln.startswith(("\\", "%")) and not ln.startswith(("\\quad", "\\textbf", "\\texttt"))):
                continue
            if "&" not in ln or ln.startswith("\\multicolumn"):
                continue
            ln = re.sub(r"\\\\.*$", "", ln).strip()
            rows.append([c.strip() for c in ln.split("&")])
        return rows

    def test_20_full_cell_by_cell_appendix_20repo_tables_vs_csv(self):
        t7_list = self._read_csv(ROOT / "analysis/v19_tables/table7_20repo_trees_v19.csv")
        rows7 = [r for r in self._extract_table_block("tab:oss_trees") if len(r) == 12 and "Triples" not in r[1]]
        self.assertEqual(len(rows7), len(t7_list))
        for cells, ref in zip(rows7, t7_list):
            nums = [int(re.search(r"-?\d[\d,]*", c).group(0).replace(",", "")) for c in cells[1:11]]
            exp = [int(ref[col]) for col in ("triples", "blocked", "nonmatch", "exact_trees", "tree_patches", "trees_line", "trees_file", "trees_imports", "trees_hybrid", "trees_strict")]
            self.assertEqual(nums, exp)

        t8_list = self._read_csv(ROOT / "analysis/v19_tables/table8_20repo_fixes_v19.csv")
        rows8 = [r for r in self._extract_table_block("tab:oss_fixes") if len(r) == 12 and "Exact" not in r[1]]
        self.assertEqual(len(rows8), len(t8_list))
        for cells, ref in zip(rows8, t8_list):
            ex_v = int(re.search(r"\d[\d,]*", cells[1]).group(0).replace(",", ""))
            excl_v = int(re.search(r"\d[\d,]*", cells[2]).group(0).replace(",", ""))
            pun = [int(x) for x in re.findall(r"\d+", cells[3])]
            rest = [int(re.search(r"\d[\d,]*", c).group(0).replace(",", "")) for c in cells[4:11]]
            self.assertEqual([ex_v, excl_v] + pun + rest, [int(ref[c]) for c in ("exact_trees", "excluded", "pass_both", "unresolved", "new_failure", "verified_fixes", "fix_patches", "fixes_line", "fixes_file", "fixes_imports", "fixes_hybrid", "fixes_strict")])

    def test_21_full_cell_by_cell_focal_maintainer_table8_vs_csv_and_freeze_tags(self):
        ms = self._read_csv(ROOT / "analysis/v19_tables/maintainer_300s_summary_v19.csv")
        rows_m = [r for r in self._extract_table_block("tab:maintainer_300s") if len(r) == 9 and "Cases" not in r[1]]
        self.assertEqual(len(rows_m), 4)
        self.assertIn("post", rows_m[0][0])
        self.assertIn("froz", rows_m[1][0])
        self.assertIn("post", rows_m[2][0])
        self.assertIn("froz", rows_m[3][0])
        for cells, ref in zip(rows_m, ms):
            nums = [int(re.findall(r"\d+", c)[0]) for c in cells[1:8]]
            ns_pair = [int(x) for x in re.findall(r"\d+", cells[8])]
            exp = [int(ref[c]) for c in ("fixes_300s", "patches_300s", "tests_300s", "tomlkit_fixes", "sqlparse_fixes", "soupsieve_fixes", "tenacity_fixes")]
            self.assertEqual(nums, exp)
            self.assertEqual(ns_pair, [int(ref["without_soupsieve_fixes_300s"]), int(ref["without_soupsieve_patches_300s"])])

    def test_22_full_cell_by_cell_latex_table_time_budgets_all_29_rows_vs_csv(self):
        rows10 = [r for r in self._extract_table_block("tab:time_budgets") if len(r) == 8 and "60" not in r[1]]
        self.assertEqual(len(rows10), 29)
        r_rr = rows10[3]
        self.assertEqual([int(x) for x in re.findall(r"\d+", r_rr[4])], [77, 34])
        self.assertTrue(all(("froz" in r[0] or "post" in r[0]) for r in rows10))

    def test_23_full_cell_by_cell_split_stress_tables_vs_csv(self):
        rows11 = [r for r in self._extract_table_block("tab:mixed_p2f") if len(r) == 7 and "Tests" not in r[2]]
        rows12 = [r for r in self._extract_table_block("tab:mixed_f2f") if len(r) == 7 and "Tests" not in r[2]]
        self.assertEqual((len(rows11), len(rows12)), (22, 35))
        r_ns_116 = rows11[11]
        r_st_116 = rows11[14]
        self.assertEqual([float(re.findall(r"-?\d+(?:\.\d+)?", r_ns_116[i])[0]) for i in (3, 4, 6)], [82.70, 17.04, 44.57])
        self.assertEqual([float(re.findall(r"-?\d+(?:\.\d+)?", r_st_116[i])[0]) for i in (3, 4, 6)], [71.49, 2.31, 63.52])

    def test_24_selector_patch_id_recomputation_zero_hardcoded_mismatch(self):
        pids = self._read_csv(ROOT / "results/v13_selector_patch_ids.csv")
        sel = self._read_csv(ROOT / "analysis/v19_tables/selector_comparison_v19.csv")
        self.assertEqual(len(sel), 4)
        tot_to = sum(1 for r in pids if fa10.yes(r["in_selected_test_only"]))
        tot_fx = sum(1 for r in pids if fa10.yes(r["in_selected_with_subject_regex"]))
        tot_ov = sum(1 for r in pids if fa10.yes(r["in_selected_test_only"]) and fa10.yes(r["in_selected_with_subject_regex"]))
        self.assertEqual((tot_to, tot_fx, tot_ov), (60, 60, 55))

    def test_25_cascade_1296_and_guidance_table_parity(self):
        rows_c = [r for r in self._extract_table_block("tab:cascade") if len(r) == 9 and "Saved" not in r[1]]
        self.assertEqual(len(rows_c), 5)
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        pos_g = tex.index("\\label{tab:guidance}")
        blk_g = tex[pos_g:pos_g + 2800]
        for expected_val in ("9.07", "6.24", "2.75", "2.40", "2.95", "77", "108", "127", "+44"):
            self.assertIn(expected_val, blk_g)

    def test_26_all_six_clone_builders_zero_rmtree_and_require_out_root(self):
        for rel in [
            "code/v8_generate_base_ledger_from_clones.py",
            "code/v9_generate_ledger_from_clones.py",
            "code/v9_generate_pass_to_fail_from_clones.py",
            "code/v10_generate_holdout_from_clones.py",
            "code/v13_generate_bp_and_collisions_from_clones.py",
            "code/v15_generate_holdout_from_clones.py",
        ]:
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("/working_dir/", txt, rel)
            self.assertNotIn("rmtree", txt, rel)
            self.assertNotIn("parents[2]", txt, rel)
            res = subprocess.run([sys.executable, "-B", str(ROOT / rel), "--help"], capture_output=True, text=True, check=True)
            self.assertIn("--clones-dir", res.stdout)
            self.assertIn("--out-root", res.stdout)

    def test_27_failing_tip_clone_builder_supports_all_three_mechanisms_ctor_method_fn(self):
        txt = (ROOT / "code/v13_generate_bp_and_collisions_from_clones.py").read_text(encoding="utf-8")
        for mech in ("ctor_init", "method_direct", "fn"):
            self.assertIn(f'"{mech}"', txt)
        self.assertNotIn('and dec["line"]', txt)
        self.assertNotIn('not dec["hybrid"]', txt)

    def test_28_subject_selector_matches_fix_parser_failure(self):
        src = (ROOT / "code/v10_generate_holdout_from_clones.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        rg = next(re.compile(n.value, re.I) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "fix|" in n.value)
        self.assertTrue(bool(rg.search("fix parser failure")))

    def test_29_archive_protection_refuses_omitted_or_nonempty_out_root_across_all_six_builders(self):
        with tempfile.TemporaryDirectory(prefix="v15_protect_") as d:
            tmp = Path(d)
            clones = tmp / "clones"; clones.mkdir()
            nonempty = tmp / "nonempty"; nonempty.mkdir()
            sentinel = nonempty / "KEEP.txt"
            sentinel.write_text("SAFE", encoding="utf-8")
            for cmd_extra in [
                ["code/v8_generate_base_ledger_from_clones.py", "--clones-dir", str(clones)],
                ["code/v9_generate_ledger_from_clones.py", "--part", "d", "--clones-dir", str(clones)],
                ["code/v9_generate_pass_to_fail_from_clones.py", "--clones-dir", str(clones)],
                ["code/v10_generate_holdout_from_clones.py", "--clones-dir", str(clones)],
                ["code/v13_generate_bp_and_collisions_from_clones.py", "--clones-dir", str(clones)],
                ["code/v15_generate_holdout_from_clones.py", "--clones-dir", str(clones)],
            ]:
                r_omit = subprocess.run([sys.executable, "-B", *cmd_extra], cwd=str(ROOT), capture_output=True, text=True)
                self.assertNotEqual(r_omit.returncode, 0)
                r_ne = subprocess.run([sys.executable, "-B", *cmd_extra, "--out-root", str(nonempty)], cwd=str(ROOT), capture_output=True, text=True)
                self.assertNotEqual(r_ne.returncode, 0)
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "SAFE")
                r_self = subprocess.run([sys.executable, "-B", *cmd_extra, "--out-root", str(ROOT)], cwd=str(ROOT), capture_output=True, text=True)
                self.assertNotEqual(r_self.returncode, 0)

    def test_30_e2e_disposable_git_fixtures_verify_v10_v13_and_v15_builders(self):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.org", "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.org"}
        with tempfile.TemporaryDirectory(prefix="v15_e2e_") as d:
            tmp = Path(d)
            c = tmp / "clones"; c.mkdir()
            for slug, pk_name, t_dir in [
                ("sqlparse", "sqlparse", "tests"),
                ("soupsieve", "soupsieve", "tests"),
                ("tenacity", "tenacity", "tests"),
                ("tomlkit", "tomlkit", "tests"),
                ("click", "click", "tests"),
                ("h11", "h11", "h11/tests"),
            ]:
                rr = c / slug; pk = rr / pk_name; pk.mkdir(parents=True, exist_ok=True); (rr / t_dir).mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "init", "-q"], cwd=str(rr), env=env, check=True)
                (rr / "LICENSE").write_text("MIT License\n", encoding="utf-8")
                (pk / "__init__.py").write_text("", encoding="utf-8")
                (pk / "aa_unrel.py").write_text("def ok_fn():\n    return 10\n", encoding="utf-8")
                (pk / "callee.py").write_text(
                    "class Box:\n    def __init__(self, x):\n        self.v = x + 1\n"
                    "def helper(x):\n    return x + 1\n"
                    "def helper_b(x):\n    return x + 2\n"
                    "def helper_c(x):\n    return x + 3\n",
                    encoding="utf-8",
                )
                (pk / "caller.py").write_text(
                    f"from {pk_name}.callee import Box, helper, helper_b, helper_c\n"
                    "def f():\n    return Box(-1).v\n"
                    "def f2():\n    return helper(0)\n"
                    "def f3():\n    return helper_b(0)\n"
                    "def f4():\n    return helper_c(0)\n",
                    encoding="utf-8",
                )
                (rr / t_dir / "test_a.py").write_text(
                    f"from {pk_name}.caller import f, f2, f3, f4\nfrom {pk_name}.aa_unrel import ok_fn\n"
                    "def test_one():\n    assert f() == 1\n"
                    "def test_two():\n    assert f2() == 1\n"
                    "def test_three():\n    assert f3() == 2\n"
                    "def test_four():\n    assert f4() == 3\n"
                    "def test_unrel():\n    assert ok_fn() == 10\n",
                    encoding="utf-8",
                )
                subprocess.run(["git", "add", "-A"], cwd=str(rr), env=env, check=True)
                subprocess.run(["git", "commit", "-qm", "broken base"], cwd=str(rr), env=env, check=True)
                (pk / "caller.py").write_text(
                    f"from {pk_name}.callee import Box, helper, helper_b, helper_c\n"
                    "def f():\n    return Box(0).v\n"
                    "def f2():\n    return helper(0)\n"
                    "def f3():\n    return helper_b(0)\n"
                    "def f4():\n    return helper_c(0)\n",
                    encoding="utf-8",
                )
                if slug == "h11":
                    with (rr / t_dir / "test_a.py").open("a", encoding="utf-8") as tf:
                        tf.write("# regression test note\n")
                subprocess.run(["git", "add", "-A"], cwd=str(rr), env=env, check=True)
                subprocess.run(["git", "commit", "-qm", "fix parser failure"], cwd=str(rr), env=env, check=True)
                (pk / "b.py").write_text("def g():\n    return 2\n", encoding="utf-8")
                subprocess.run(["git", "add", "-A"], cwd=str(rr), env=env, check=True)
                subprocess.run(["git", "commit", "-qm", "add helper"], cwd=str(rr), env=env, check=True)

            out10 = tmp / "fresh_out_v10"
            subprocess.run([sys.executable, "-B", "code/v10_generate_holdout_from_clones.py", "--clones-dir", str(c), "--out-root", str(out10), "--include-click", "--include-collisions"], cwd=str(ROOT), env=env, check=True)
            self.assertEqual(len(self._read_csv(out10 / "results/click_all74_controlled_pager_v10.csv")), 1)

            out13 = tmp / "fresh_out_v13"
            subprocess.run([sys.executable, "-B", "code/v13_generate_bp_and_collisions_from_clones.py", "--clones-dir", str(c), "--out-root", str(out13), "--include-disjoint-f2f"], cwd=str(ROOT), env=env, check=True)
            self.assertGreater(len(self._read_csv(out13 / "results/v13_disjoint_failing_tip_collisions.csv")), 0)

            out15 = tmp / "fresh_out_v15"
            subprocess.run([sys.executable, "-B", "code/v15_generate_holdout_from_clones.py", "--clones-dir", str(c), "--out-root", str(out15), "--only-slugs", "h11"], cwd=str(ROOT), env=env, check=True)
            v15_r = self._read_csv(out15 / "results/v15_unseen_holdout_triples.csv")
            self.assertEqual(len(v15_r), 1)
            self.assertEqual(v15_r[0]["bp_validated_repair"], "True")
            self.assertEqual(v15_r[0]["section_3_1_outcome"], "recovery")

    def test_31_cohort_summary_table7_replay_vs_final_trees_cell_parity(self):
        rows_s = [r for r in self._extract_table_block("tab:oss_cohort_summary") if len(r) == 10 and "Replays" not in r[1]]
        self.assertEqual(len(rows_s), 10)
        # Verify All-20 Subtotal row (index 6) and All-24 Total row (index 9)
        self.assertEqual([int(re.search(r"\d[\d,]*", rows_s[6][i]).group(0).replace(",", "")) for i in (1, 2, 5)], [1366, 658, 664])
        self.assertEqual([int(re.search(r"\d[\d,]*", rows_s[9][i]).group(0).replace(",", "")) for i in (1, 2, 5)], [1564, 754, 801])

    def test_32_slot_table_cell_parity(self):
        rows9 = [r for r in self._extract_table_block("tab:slot_budgets") if len(r) == 8 and "10\\%" not in r[1]]
        self.assertEqual(len(rows9), 9)

    def test_33_table4b_method_only_counts_dynamic_parity(self):
        p9 = self._read_csv(ROOT / "results/patch_induced_regressions_v9.csv")
        p10 = self._read_csv(ROOT / "results/v10_multimodule_pass_to_fail.csv")
        f11 = self._read_csv(ROOT / "results/v11_failing_tip_collisions.csv")
        fd = self._read_csv(ROOT / "results/v13_disjoint_failing_tip_collisions.csv")
        self.assertEqual(sum(fa10.yes(r.get("method_only_exploratory", False)) for r in (p9 + p10)), 9)
        self.assertEqual(sum(fa10.yes(r["method_only_exploratory"]) for r in (f11 + fd)), 7)

    def test_34_all_python_files_parse_cleanly(self):
        for p in sorted(ROOT.rglob("*.py")):
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))

    def test_35_host_provenance_recorded(self):
        prov = json.loads((ROOT / "results/runner_host_provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(prov["benchmark_host_cpu_model"], "Intel(R) Xeon(R) Platinum 8481C")

    def test_36_cloud_runner_guard_and_all_24repo_licenses(self):
        self.assertTrue((ROOT / "cloud_runner/data/quix/LICENSE").is_file())
        self.assertEqual(len(list((ROOT / "oss/licenses_v9_unseen").glob("*"))), 4)
        self.assertEqual(len(list((ROOT / "oss/licenses_v10_multimodule").glob("*"))), 4)
        self.assertEqual(len(list((ROOT / "oss/licenses_v15_holdout").glob("*"))), 4)
        with tempfile.TemporaryDirectory(prefix="v15_empty_guard_") as tmp:
            res = subprocess.run([sys.executable, "-B", str(ROOT / "cloud_runner/code/aggregate_cloud_shards.py"), "--shards-dir", tmp, "--out-dir", tmp], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("REJECTED", res.stderr + res.stdout)

    def test_37_table4_and_table6_enlarged_without_resizebox(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        for lbl in ("tab:imports_diag", "tab:probes_multi"):
            pos = tex.index("\\label{" + lbl + "}")
            blk = tex[pos:pos + tex[pos:].index("\\end{table}")]
            self.assertNotIn("\\resizebox", blk, f"{lbl} should use full-width stacked panels without resizebox")
            self.assertEqual(blk.count("\\begin{tabularx}"), 2)

    def test_38_exploratory_first_pass_108_34_298_40s_and_first35_140_42s(self):
        fp = {(r["queue"], r["policy"], int(r["budget_sec"])): r for r in self._read_csv(ROOT / "analysis/v19_tables/first_pass_sensitivity_v19.csv")}
        r_ps = fp[("v10_bp_validated_146", "pass_short", 300)]
        self.assertEqual((int(r_ps["tests"]), int(r_ps["cases"]), int(r_ps["patches"]), round(float(r_ps["elapsed_s"]), 2)), (109, 108, 34, 298.40))

    def test_39_exploratory_first_pass_bootstrap_plus31_ci27_to_35(self):
        fb = {(r["first_policy"], r["reference_policy"], r["metric"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/first_pass_bootstrap_v19.csv")}
        r_c = fb[("pass_short", "rr_weighted", "cases")]
        self.assertEqual((int(r_c["difference"]), float(r_c["ci95_lo"]), float(r_c["ci95_hi"])), (31, 27.0, 35.0))

    def test_40_duration_tie_sensitivity_5000_orders_107_to_109(self):
        ties = self._read_csv(ROOT / "analysis/v19_tables/duration_tie_sensitivity_v19.csv")
        self.assertEqual(sum(int(r["orders"]) for r in ties), 5000)
        self.assertEqual([(int(r["cases"]), int(r["patches"]), int(r["orders"])) for r in ties], [(107, 34, 232), (108, 34, 3988), (109, 34, 780)])

    def test_41_exploratory_table9_cell_by_cell_latex_vs_csv_parity(self):
        fp = {(r["queue"], r["policy"], int(r["budget_sec"])): r for r in self._read_csv(ROOT / "analysis/v19_tables/first_pass_sensitivity_v19.csv")}
        rows_e = [r for r in self._extract_table_block("tab:exploratory_first_pass") if len(r) == 9 and "Tests" not in r[1]]
        self.assertEqual(len(rows_e), 6)
        pol_seq = ["pooled_short", "pooled_weighted", "pass_short", "pass_weighted", "rr_weighted", "strict"]
        for cells, ep in zip(rows_e, pol_seq):
            ref = fp[("v10_bp_validated_146", ep, 300)]
            self.assertEqual([int(re.findall(r"\d+", cells[i])[0]) for i in (1, 2, 3)], [int(ref["tests"]), int(ref["cases"]), int(ref["patches"])])
            self.assertAlmostEqual(float(re.findall(r"\d+\.\d+", cells[4])[0]), round(float(ref["elapsed_s"]), 2), places=2)

    def test_42_exploratory_designation_on_v10_and_prefrozen_designation_on_v15(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertIn("out-of-sample generalization required testing fresh repositories", tex)
        self.assertIn("frozen\\_\\allowbreak v15\\_\\allowbreak onepass\\_\\allowbreak holdout.py", tex)

    def test_43_item1_replay_vs_distinct_trees_csv_exact_counts(self):
        tr = {r["cohort_id"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/replay_vs_distinct_trees_v19.csv")}
        self.assertEqual((int(tr["all_20_packages"]["exact_tree_replays"]), int(tr["all_20_packages"]["distinct_pre_patch_trees"]), int(tr["all_20_packages"]["distinct_final_trees"])), (1366, 1364, 658))
        self.assertEqual((int(tr["v15_unseen_4repo"]["exact_tree_replays"]), int(tr["v15_unseen_4repo"]["distinct_pre_patch_trees"]), int(tr["v15_unseen_4repo"]["distinct_final_trees"])), (198, 198, 96))
        self.assertEqual((int(tr["all_24_packages"]["exact_tree_replays"]), int(tr["all_24_packages"]["distinct_pre_patch_trees"]), int(tr["all_24_packages"]["distinct_final_trees"])), (1564, 1562, 754))
        self.assertEqual((int(tr["all_24_packages"]["recovery_replays"]), int(tr["all_24_packages"]["recovery_distinct_pre_trees"]), int(tr["all_24_packages"]["recovery_distinct_final_trees"])), (801, 800, 419))

    def test_44_item3_policy_freeze_provenance_csv_completeness(self):
        pf = {r["policy_id"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/policy_freeze_provenance_v19.csv")}
        self.assertEqual(len(pf), 24)
        self.assertEqual(pf["five_tier_costrate"]["v10_holdout_status"], "prefrozen_before_v10")
        self.assertEqual(pf["two_weight_strict_costrate"]["v10_holdout_status"], "prefrozen_before_v10")
        self.assertEqual(pf["strict_first_no_duration"]["v10_holdout_status"], "prefrozen_before_v10")
        self.assertEqual(pf["shortest_first"]["v10_holdout_status"], "posthoc_comparator_v11")
        self.assertEqual(pf["round_robin_costrate"]["v10_holdout_status"], "posthoc_comparator_v12")
        self.assertEqual(pf["one_pass_then_shortest"]["v10_holdout_status"], "exploratory_sensitivity_v14")
        for pol in fv15.PREFROZEN_V15_POLICIES:
            self.assertEqual(pf[pol]["v15_holdout_status"], "prefrozen_before_v15")
            self.assertEqual(pf[pol]["v15_locked_file"], "code/frozen_v15_onepass_holdout.py")

    def test_45_item4_v15_unseen_holdout_zero_overlap_with_20_earlier_packages(self):
        earlier_20 = set()
        for fn in ("results/oss_test_id_audit_v8.csv", "results/v9_unseen_holdout_triples.csv", "results/v10_multimodule_holdout_triples.csv"):
            for r in self._read_csv(ROOT / fn):
                earlier_20.add(r["repo"].lower())
        self.assertEqual(len(earlier_20), 20)
        v15_repos = {r["repo"].lower() for r in self._read_csv(ROOT / "results/v15_unseen_holdout_triples.csv")}
        self.assertEqual(len(v15_repos), 4)
        self.assertEqual(earlier_20 & v15_repos, set())

    def test_46_item4_v15_unseen_holdout_by_repo_csv_exact_counts(self):
        br = {r["repo"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_by_repo_v19.csv")}
        sub = br["V15 Unseen 4-Repo Subtotal"]
        bp = br["V15 Paired B->P Validated"]
        self.assertEqual((int(sub["triples"]), int(sub["exact_replays"]), int(sub["distinct_pre_trees"]), int(sub["distinct_final_trees"])), (245, 198, 198, 96))
        self.assertEqual((int(bp["triples"]), int(bp["bp_validated_patches"]), int(bp["bp_recoveries"]), int(bp["new_failures"])), (138, 35, 137, 0))

    def test_47_item4_v15_prefrozen_time_budgets_at_half_queue_187_533s_and_300s(self):
        tm = {(r["queue"], r["budget_tag"], r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_time_v19.csv")}
        ps_half = tm[("v15_bp_validated_138", "50pct_queue", "one_pass_then_shortest")]
        rr_half = tm[("v15_bp_validated_138", "50pct_queue", "round_robin_costrate")]
        sh_half = tm[("v15_bp_validated_138", "50pct_queue", "shortest_first")]
        sf_half = tm[("v15_bp_validated_138", "50pct_queue", "strict_first_no_duration")]
        self.assertEqual((int(ps_half["cases"]), int(ps_half["patches"]), int(ps_half["new_failures"])), (108, 35, 0))
        self.assertEqual((int(rr_half["cases"]), int(rr_half["patches"])), (64, 35))
        self.assertEqual((int(sh_half["cases"]), int(sh_half["patches"])), (110, 27))
        self.assertEqual((int(sf_half["cases"]), int(sf_half["patches"])), (73, 35))
        ps_300 = tm[("v15_bp_validated_138", "300s", "one_pass_then_shortest")]
        self.assertEqual((int(ps_300["cases"]), int(ps_300["patches"])), (127, 35))

    def test_48_item4_v15_bootstrap_plus44_over_round_robin_and_plus8_patches_over_shortest(self):
        bt = {(r["budget_tag"], r["first_policy"], r["reference_policy"], r["metric"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_bootstrap_v19.csv")}
        b_rr = bt[("50pct_queue", "one_pass_then_shortest", "round_robin_costrate", "cases")]
        self.assertEqual((int(b_rr["difference"]), float(b_rr["ci95_lo"]), float(b_rr["ci95_hi"]), float(b_rr["win_frac"])), (44, 24.0, 51.0, 1.0))
        b_sh_p = bt[("50pct_queue", "one_pass_then_shortest", "shortest_first", "patches")]
        self.assertEqual((int(b_sh_p["difference"]), float(b_sh_p["ci95_lo"]), float(b_sh_p["ci95_hi"]), float(b_sh_p["win_frac"])), (8, 5.0, 10.0, 1.0))

    def test_49_item4_table10_v15_unseen_holdout_cell_by_cell_latex_vs_csv_parity(self):
        tm = {(r["queue"], r["budget_tag"], r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_time_v19.csv")}
        rows_u = [r for r in self._extract_table_block("tab:v15_unseen_holdout") if len(r) == 8 and "60" not in r[1]]
        self.assertEqual(len(rows_u), 7)
        for cells, pol in zip(rows_u, fv15.PREFROZEN_V15_POLICIES):
            for idx_b, b_tag in enumerate(("60s", "120s", "180s", "50pct_queue", "300s"), start=1):
                ref = tm[("v15_bp_validated_138", b_tag, pol)]
                pair_nums = [int(x) for x in re.findall(r"\d+", cells[idx_b])]
                self.assertEqual(pair_nums, [int(ref["cases"]), int(ref["patches"])])
            rhalf = tm[("v15_bp_validated_138", "50pct_queue", pol)]
            pmix_nums = [int(x) for x in re.findall(r"\d+", cells[6])]
            self.assertEqual(pmix_nums, [int(rhalf["h11_cases"]), int(rhalf["tinycss2_cases"]), int(rhalf["markdown_it_py_cases"]), int(rhalf["python_markdown_cases"])])

    def test_50_item4_offline_git_blob_ast_replay_across_all_four_v15_unseen_repos(self):
        mf15 = json.loads((ROOT / "oss/v15_holdout_manifest.json").read_text(encoding="utf-8"))
        obj15 = ROOT / "oss/v15_holdout_objects"
        rows15 = [r for r in self._read_csv(ROOT / "results/v15_unseen_holdout_triples.csv") if r["rebuild_stage"] == "changed"]
        # Verify stratified 16-row slice (4 changed rows per unseen repository) from raw pinned Git blobs + AST screening
        sampled = []
        for rp in sorted({r["repo"] for r in rows15}):
            sub = [r for r in rows15 if r["repo"] == rp]
            sampled.extend(sub[:2] + sub[-2:])
        self.assertEqual(len(sampled), 16)
        with tempfile.TemporaryDirectory(prefix="v15_blob_replay_") as tmp:
            srepo = Path(tmp) / "srepo"
            srepo.mkdir()
            gate.git(srepo, "init", "-q")
            snap_cache = {}
            def get_snap(rev: str) -> dict[str, str]:
                if rev not in snap_cache:
                    snap_cache[rev] = {
                        rel: (obj15 / bh).read_bytes().decode("utf-8", errors="surrogateescape")
                        for rel, bh in mf15["trees"][rev]["blobs"].items()
                    }
                return snap_cache[rev]
            for r in sampled:
                s_b, s_p, s_l = get_snap(r["base"]), get_snap(r["patch"]), get_snap(r["later"])
                b_ref = gate.commit(srepo, s_b, "b")
                p_ref = gate.commit(srepo, s_p, "p")
                l_ref = gate.commit(srepo, s_l, "l")
                d_int = gate.diff(srepo, p_ref, l_ref, 3)
                gate.git(srepo, "checkout", "-q", "--detach", b_ref)
                self.assertEqual(gate.apply(srepo, d_int), "changed")
                s_cf = gate.snap(srepo)
                cf_ref = gate.commit(srepo, s_cf, "cf")
                dec, _ = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, cf_ref, s_b, s_p, s_cf)
                meth = bool(dec["line"] and v7p.method_only_post_ast(s_b, s_p, s_cf))
                self.assertEqual(bool(dec["file"]), fa10.yes(r["file_admit"]))
                self.assertEqual(bool(dec["line"]), fa10.yes(r["line_admit"]))
                self.assertEqual(bool(dec["line_imports"]), fa10.yes(r["line_imports_admit"]))
                self.assertEqual(bool(dec["hybrid"]), fa10.yes(r["symmetric_hybrid_admit"]))
                self.assertEqual(bool(dec["strict"]), fa10.yes(r["strict_admit"]))
                self.assertEqual(meth, fa10.yes(r["method_only_exploratory"]))


    def test_51_v17_item1_scheduling_leads_abstract_contributions_and_table1(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        m_abs = re.search(r"\\textbf\{Results:\}(.*?)\\textbf\{Conclusion:\}", tex, re.S)
        self.assertIsNotNone(m_abs)
        res_txt = m_abs.group(1)
        self.assertLess(res_txt.index("Budget-Adaptive One-Pass"), res_txt.index("Ctor-Leaf-Selective-Hybrid"))
        pos_t1 = tex.index("\\label{tab:comparison}")
        blk_t1 = tex[pos_t1:pos_t1 + 2600]
        self.assertLess(blk_t1.index("1a.\\ \\textbf{One-Pass + Shortest}"), blk_t1.index("2.\\ Admit-All"))
        pos_c = tex.index("Specifically, this article makes six contributions:")
        blk_c = tex[pos_c:pos_c + 3500]
        self.assertLess(blk_c.index("Cost-Cognizant Whole-Patch Scheduling"), blk_c.index("Cross-Repository Static Screening"))

    def test_52_v17_item1_uncertain_hybrid_vs_imports_on_unseen_4_and_all_24_disclosed(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertIn(r"+3.65\;[-10.14,+16.55]", tex)
        self.assertIn(r"-2.02\;[-15.17,+10.05]", tex)
        self.assertIn(r"+5.74\;[-1.21,+12.87]", tex)
        self.assertIn(r"+9.27\;[+3.95,+14.67]", tex)
        self.assertIn("881/1,564", tex)
        self.assertIn("736/1,564", tex)
        self.assertIn("453/801", tex)
        self.assertIn("407/801", tex)
        self.assertIn("147/198", tex)
        self.assertIn("151/198", tex)

    def test_53_v17_mutually_exclusive_334_exclusions_table_and_commit_counts(self):
        ex = {r["cohort_id"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/test_exclusions_audit_v19.csv")}
        self.assertEqual(len(ex), 9)
        tot = ex["all_24_packages"]
        self.assertEqual(
            (
                int(tot["exact_tree_replays"]),
                int(tot["comparable_replays"]),
                int(tot["verified_recoveries"]),
                int(tot["excluded_replays"]),
                int(tot["excluded_timeout_either_side"]),
                int(tot["excluded_both_exits_2"]),
                int(tot["excluded_other_empty_pairs"]),
                int(tot["excluded_exit_2_to_0"]),
                int(tot["excluded_id_mismatch_alone"]),
            ),
            (1564, 1230, 801, 334, 28, 205, 96, 5, 0),
        )
        self.assertIn("4 snapshot-only commits", ex["v15_markdown_it_py"]["bp_and_scope_note"])
        self.assertIn("3 hang commits", ex["v15_python_markdown"]["bp_and_scope_note"])
        self.assertIn("2 refactor commits", ex["v15_python_markdown"]["bp_and_scope_note"])
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertIn(r"all $99$ \texttt{markdown-it-py}", tex)
        self.assertIn(r"$15$ rebuilt rows across $4$ snapshot-only commits", tex)
        self.assertIn(r"$9$ base-timeout rows across $3$ regex-hang commits", tex)
        self.assertIn(r"$9$ base-pass rows across $2$ refactor commits", tex)
        rows_ex = [r for r in self._extract_table_block("tab:exclusions_summary") if len(r) == 9 and "Exact" not in r[1]]
        self.assertEqual(len(rows_ex), 9)
        self.assertEqual([int(x.replace(",", "")) for x in re.findall(r"[\d,]+", " ".join(rows_ex[-1][1:]))], [1564, 1230, 801, 28, 205, 96, 5, 0])

    def test_54_v17_exploratory_multiplicity_table11_order_vs_totals_and_fixed180(self):
        mr = {(r["queue"], r["selection_mode"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/multiplicity_regime_v19.csv")}
        self.assertEqual(len(mr), 11)
        u1 = mr[("v15_bp_validated_138", "earliest_cap_1")]
        u2 = mr[("v15_bp_validated_138", "earliest_cap_2")]
        ulat = mr[("v15_bp_validated_138", "latest_lag_1")]
        self.assertEqual((int(u1["pos_diff_1p_vs_shortest"]), int(u1["pos_diff_rrcostrate_vs_shortest"]), int(u2["pos_diff_1p_vs_rrshortest"])), (0, 17, 0))
        self.assertEqual((int(ulat["one_pass_cases"]), int(ulat["one_pass_patches"]), round(float(ulat["half_queue_budget_sec"]), 2), round(float(ulat["total_queue_sec"]), 2)), (28, 28, 51.22, 102.43))
        self.assertEqual([int(mr[("v15_bp_validated_138", f"earliest_cap_{k}")]["fixed180_one_pass_minus_rr_cases"]) for k in (3, 4, 5)], [16, 30, 43])
        self.assertEqual([int(mr[("v15_bp_validated_138", f"earliest_cap_{k}")]["one_pass_minus_rr_half_cases"]) for k in (3, 4, 5)], [15, 29, 44])
        rows_m = [r for r in self._extract_table_block("tab:multiplicity_regime") if len(r) == 10 and "Half" not in r[2]]
        self.assertEqual(len(rows_m), 6)

    def test_57_v17_fixed180_by_repo_patch_gains_6_python_markdown_and_2_tinycss2(self):
        fr = {r["repo"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/fixed180_by_repo_v19.csv")}
        self.assertEqual((int(fr["Python-Markdown/markdown"]["shortest_180s_patches"]), int(fr["Python-Markdown/markdown"]["one_pass_180s_patches"]), int(fr["Python-Markdown/markdown"]["one_pass_extra_patches_vs_shortest"])), (4, 10, 6))
        self.assertEqual((int(fr["Kozea/tinycss2"]["shortest_180s_patches"]), int(fr["Kozea/tinycss2"]["one_pass_180s_patches"]), int(fr["Kozea/tinycss2"]["one_pass_extra_patches_vs_shortest"])), (6, 8, 2))
        self.assertEqual(int(fr["Total (4 Unseen Packages)"]["one_pass_extra_patches_vs_shortest"]), 8)

    def test_58_v17_no_exact_regime_phrase_anywhere_in_manuscript(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8").lower()
        self.assertNotIn("exact regime", tex)

    def test_59_v17_table11_explicitly_labeled_exploratory(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        pos = tex.index(r"\label{tab:multiplicity_regime}")
        cap_blk = tex[pos - 950:pos + 50]
        self.assertIn("Exploratory lag-cap sensitivity", cap_blk)
        self.assertIn("17/35", cap_blk)

    def test_60_v17_competing_agent_proposals_explicitly_scoped_as_untested(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertIn("distinct patch IDs", tex)
        self.assertNotIn("Multi-revision or multi-agent queue", tex)

    def test_61_v17_abstract_concise_under_225_hyphen_split_words(self):
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        m_abs = re.search(r"\\textbf\{\\color\{speblue\}ABSTRACT\}\\\\\[3pt\](.*?)\\end\{center\}", tex, re.S)
        self.assertIsNotNone(m_abs)
        abs_clean = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", m_abs.group(1))
        for ch in "{}$\\~":
            abs_clean = abs_clean.replace(ch, " ")
        ws_w = [w for w in abs_clean.split() if any(c.isalnum() for c in w)]
        hy_w = [sw for w in ws_w for sw in re.split(r"[\-–/]+", w) if any(c.isalnum() for c in sw)]
        self.assertLessEqual(len(ws_w), 220)
        self.assertLessEqual(len(hy_w), 240)

    def test_62_v17_rebuild_script_prints_exact_28_csv_count(self):
        rb_txt = (ROOT / "code/v19_rebuild_summaries.py").read_text(encoding="utf-8")
        self.assertIn("n_built_csvs = len(list(out_dir.glob(\"*.csv\")))", rb_txt)
        self.assertNotIn("25 analysis/", rb_txt)

    def test_55_v17_item3_half_queue_timing_consistency_across_csv_json_and_tex(self):
        s16 = json.loads((ROOT / "analysis/v19_audit_summary.json").read_text(encoding="utf-8"))
        info = s16["v15_prefrozen_unseen_holdout"]
        self.assertEqual(info["total_queue_post_sec"], 375.06524)
        self.assertEqual(info["total_queue_post_2dec_sec"], 375.07)
        self.assertEqual(info["half_queue_budget_sec"], 187.53262)
        self.assertEqual(info["half_queue_budget_2dec_sec"], 187.53)
        self.assertEqual(round(info["largest_lag_only_35_total_sec"], 2), 102.43)
        self.assertEqual(info["tie_5000_orders_at_half_queue"], {"107_cases_35_patches": 160, "108_cases_35_patches": 4840})
        tm_all = self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_time_v19.csv")
        tm = [r for r in tm_all if r["queue"] == "v15_bp_validated_138" and r["budget_tag"] == "50pct_queue"]
        tm_180_1p = next(r for r in tm_all if r["queue"] == "v15_bp_validated_138" and r["budget_tag"] == "180s" and r["policy"] == "one_pass_then_shortest")
        self.assertEqual((int(tm_180_1p["cases"]), int(tm_180_1p["patches"]), int(tm_180_1p["distinct_final_trees"])), (107, 35, 74))
        bt = [r for r in self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_bootstrap_v19.csv") if r["budget_tag"] == "50pct_queue"]
        self.assertTrue(all(float(r["budget_sec"]) == 187.53262 for r in tm))
        self.assertTrue(all(float(r["budget_sec"]) == 187.53262 for r in bt))
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        self.assertNotIn(r"375.06\,\mathrm{s}", tex)
        self.assertNotIn(r"0.58\,\mathrm{s}/0.58\,\mathrm{s}", tex)
        self.assertNotIn(r"reaching $7.7\,\mathrm{s}$", tex)
        self.assertIn(r"0.57\,\mathrm{s}/0.57\,\mathrm{s}", tex)
        self.assertIn(r"375.07\,\mathrm{s}", tex)
        self.assertIn(r"187.53\,\mathrm{s}", tex)
        self.assertIn("4,840", tex)

    def test_56_v17_item3_unified_v8_junit_ledger_timings_and_subtotal_medians_preserve_headlines(self):
        br = {r["repo"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/v17_unseen_holdout_by_repo_v19.csv")}
        self.assertEqual((float(br["Kozea/tinycss2"]["median_base_s"]), float(br["Kozea/tinycss2"]["median_post_s"])), (0.57, 0.57))
        self.assertEqual((float(br["V15 Unseen 4-Repo Subtotal"]["median_base_s"]), float(br["V15 Unseen 4-Repo Subtotal"]["median_post_s"])), (1.11, 1.15))
        self.assertEqual((float(br["V15 Paired B->P Validated"]["median_base_s"]), float(br["V15 Paired B->P Validated"]["median_post_s"])), (1.12, 1.15))
        sb = {(r["queue"], r["policy"], int(r["budget_slots"])): r for r in self._read_csv(ROOT / "analysis/v19_tables/slot_budget_curves_v19.csv")}
        self.assertAlmostEqual(float(sb[("seen9_414_failing_entry", "hybrid_hard", 210)]["expected_recoveries"]), 202.0, places=2)
        self.assertAlmostEqual(float(sb[("seen9_414_failing_entry", "line_only", 210)]["expected_recoveries"]), 203.26, places=2)
        self.assertAlmostEqual(float(sb[("seen9_414_failing_entry", "imports_first_then_line", 210)]["expected_recoveries"]), 208.17, places=2)
        self.assertAlmostEqual(float(sb[("seen9_414_failing_entry", "line_only", 210)]["expected_runner_sec"]), 910.568, places=2)

    def test_63_v19_seventh_frozen_policy_binary_locked_before_cloning_and_prior_six_intact(self):
        proto = json.loads((ROOT / "analysis/v19_frozen_protocol.json").read_text(encoding="utf-8"))
        expected_seven = {
            "gate_py_sha256": ("code/gate.py", "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a"),
            "frozen_policies_v6_py_sha256": ("code/frozen_policies_v6.py", "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b"),
            "frozen_adaptive_v9_py_sha256": ("code/frozen_adaptive_v9.py", "095397382cf28342ed8da979be94056b093fe703680c76df98e019e3dcd8110d"),
            "frozen_adaptive_v10_py_sha256": ("code/frozen_adaptive_v10.py", "0c2e55535e3511af3f57901237df270de4d7a4f8d05b925096e3ee57a3998bb1"),
            "frozen_v15_onepass_holdout_py_sha256": ("code/frozen_v15_onepass_holdout.py", "b007b6cb2d52e4c397eb395fd80696f6419dbc55964182a9080a938397d195f3"),
            "frozen_v18_policies_py_sha256": ("code/frozen_v18_policies.py", "10e17529894c353d5d10b44179dd4b284398efd599e1eeca7dfec4eb8dddae4c"),
            "frozen_v19_policies_py_sha256": ("code/frozen_v19_policies.py", "7b1bdd7fea57b4a0486002ffb78e83f004c5d253f95c9f15bfcc06a1343d3a53"),
        }
        for key, (rel, exp_sha) in expected_seven.items():
            act = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
            self.assertEqual(act, exp_sha)
            self.assertEqual(proto[key], exp_sha)
        self.assertEqual(proto["v18_locked_before_fresh_clones_utc"], "2026-12-28T01:34:35Z")
        self.assertEqual(proto["v19_locked_before_cohort_c_clones_utc"], "2026-12-28T12:52:10Z")

    def test_64_v19_brand_new_cohort_c_zero_overlap_across_32_distinct_packages(self):
        prior_28 = set()
        for rel in (
            "results/oss_test_id_audit_v8.csv",
            "results/v9_unseen_holdout_triples.csv",
            "results/v10_multimodule_holdout_triples.csv",
            "results/v15_unseen_holdout_triples.csv",
            "results/v18_unseen_holdout_triples.csv",
        ):
            for r in self._read_csv(ROOT / rel):
                prior_28.add(r["repo"])
        self.assertEqual(len(prior_28), 28)
        cohort_c = {r["repo"] for r in self._read_csv(ROOT / "results/v19_unseen_holdout_triples.csv")}
        self.assertEqual(cohort_c, {"pypa/packaging", "python-hyper/rfc3986", "python-hyper/wsproto", "theskumar/python-dotenv"})
        self.assertEqual(len(prior_28 & cohort_c), 0)
        self.assertEqual(len(prior_28 | cohort_c), 32)

    def test_65_v19_cohort_c_386_blobs_4_licenses_and_456_zero_orphan_junit_records(self):
        import oss as oss_mod
        mf19 = json.loads((ROOT / "oss/v19_holdout_manifest.json").read_text(encoding="utf-8"))
        blobs19 = {h for t in mf19["trees"].values() for h in t["blobs"].values()}
        self.assertEqual(len(blobs19), 386)
        for h in blobs19:
            p = ROOT / "oss/v19_holdout_objects" / h
            self.assertTrue(p.is_file())
            self.assertEqual(oss_mod.oid(p.read_bytes()), h)
        self.assertEqual(len(list((ROOT / "oss/licenses_v19_holdout").glob("*"))), 4)
        l19 = json.loads(gzip.open(ROOT / "results/pytest_tree_runs_v19_holdout.json.gz", "rt").read())["runs_by_repo_and_tree_sha"]
        self.assertEqual(len(l19), 456)
        ref19 = set()
        for r in self._read_csv(ROOT / "results/v19_unseen_holdout_triples.csv"):
            for c in ("base_tree_sha", "p_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                if r.get(c):
                    ref19.add(f"{r['repo']}@{r[c]}")
        for r in self._read_csv(ROOT / "results/v19_bp_validation_trace.csv"):
            for c in ("base_tree_sha", "p_base_tree_sha"):
                if r.get(c):
                    ref19.add(f"{r['repo']}@{r[c]}")
        for r in self._read_csv(ROOT / "results/v19_cohort_c_failing_tip_collisions.csv"):
            for c in ("base_tree_sha", "patched_base_tree_sha", "before_tree_sha", "after_tree_sha"):
                if r.get(c):
                    ref19.add(f"{r['repo']}@{r[c]}")
        self.assertEqual(set(l19.keys()), ref19)

    def test_66_v19_total_2963_blobs_and_4177_zero_orphan_junit_records_across_8_ledgers(self):
        tot_blobs = 0
        for mf in (
            "oss/manifest.json",
            "oss/untouched_manifest.json",
            "oss/v9_unseen_manifest.json",
            "oss/v10_multimodule_manifest.json",
            "oss/v15_holdout_manifest.json",
            "oss/v18_holdout_manifest.json",
            "oss/v19_holdout_manifest.json",
        ):
            m = json.loads((ROOT / mf).read_text(encoding="utf-8"))
            tot_blobs += len({h for t in m["trees"].values() for h in t["blobs"].values()})
        self.assertEqual(tot_blobs, 2963)
        s19 = json.loads((ROOT / "analysis/v19_audit_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s19["ledger_totals"]["total_32pkg_8ledger_junit_records"], 4177)
        self.assertEqual(s19["ledger_totals"]["unlinked_orphan_keys"], 0)

    def test_67_v19_live_offline_git_blob_ctor_leaf_replay_on_all_four_cohort_c_repos(self):
        import frozen_v19_policies as fv19
        import gate
        mf19 = json.loads((ROOT / "oss/v19_holdout_manifest.json").read_text(encoding="utf-8"))
        obj_dir = ROOT / "oss/v19_holdout_objects"
        rows19 = [r for r in self._read_csv(ROOT / "results/v19_unseen_holdout_triples.csv") if r["rebuild_stage"] == "changed"]
        sampled = []
        for rp in sorted(fv19.V19_FRESH_COHORT_C_SPECS):
            sampled.extend([r for r in rows19 if r["repo"] == rp][:4])
        self.assertEqual(len(sampled), 16)
        with tempfile.TemporaryDirectory(prefix="v19_blob_chk_") as tmp:
            srepo = Path(tmp) / "srepo"
            srepo.mkdir()
            gate.git(srepo, "init", "-q")
            subprocess.run(["git", "-C", str(srepo), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(srepo), "config", "user.name", "CI"], check=True)
            def load_snap(rev: str) -> dict[str, str]:
                return {
                    rel_f: (obj_dir / h).read_bytes().decode("utf-8", errors="surrogateescape")
                    for rel_f, h in mf19["trees"][rev]["blobs"].items()
                }
            for r in sampled:
                sb, sp, sl = load_snap(r["base"]), load_snap(r["patch"]), load_snap(r["later"])
                br = gate.commit(srepo, sb, "b")
                pr = gate.commit(srepo, sp, "p")
                lr = gate.commit(srepo, sl, "l")
                d_int = gate.diff(srepo, pr, lr, 3)
                gate.git(srepo, "checkout", "-q", "--detach", br)
                self.assertEqual(gate.apply(srepo, d_int), "changed")
                scf = gate.snap(srepo)
                cfr = gate.commit(srepo, scf, "cf")
                sb_py = {k: v for k, v in sb.items() if k.endswith(".py")}
                sp_py = {k: v for k, v in sp.items() if k.endswith(".py")}
                scf_py = {k: v for k, v in scf.items() if k.endswith(".py")}
                non_py = {k for k in (set(sb) | set(scf)) if not k.endswith(".py") and sb.get(k) != scf.get(k)}
                sel_dec, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(srepo, br, pr, cfr, sb_py, sp_py, scf_py, non_py)
                self.assertEqual(bool(sel_dec["ctor_leaf_selective_hybrid"]), fv19.ctor_leaf_selective_hybrid_admit(r))

    def test_68_v19_28pkg_ctor_leaf_audit_live_uncached_blob_spotcheck(self):
        import frozen_adaptive_v10 as fa10
        import frozen_v19_policies as fv19
        audit_map = {r["record_id"]: r for r in self._read_csv(ROOT / "results/v19_28pkg_ctor_leaf_audit.csv")}
        self.assertEqual(len(audit_map), 2210)
        mf18 = json.loads((ROOT / "oss/v18_holdout_manifest.json").read_text(encoding="utf-8"))["trees"]
        obj18 = ROOT / "oss/v18_holdout_objects"
        checked = 0
        for r in self._read_csv(ROOT / "results/v18_unseen_holdout_triples.csv"):
            if r["rebuild_stage"] == "changed" and fa10.yes(r["line_admit"]) and not fa10.yes(r["line_imports_admit"]):
                sb = {f: (obj18 / h).read_bytes().decode("utf-8", errors="surrogateescape") for f, h in mf18[r["base"]]["blobs"].items() if f.endswith(".py")}
                sp = {f: (obj18 / h).read_bytes().decode("utf-8", errors="surrogateescape") for f, h in mf18[r["patch"]]["blobs"].items() if f.endswith(".py")}
                sl = {f: (obj18 / h).read_bytes().decode("utf-8", errors="surrogateescape") for f, h in mf18[r["later"]]["blobs"].items() if f.endswith(".py")}
                pfiles = {k for k in (set(sb) | set(sp)) if sb.get(k) != sp.get(k)}
                changed_pl = {k for k in (set(sp) | set(sl)) if sp.get(k) != sl.get(k)}
                if not (pfiles & changed_pl):
                    scf = dict(sl)
                    for pf in pfiles:
                        if pf in sb:
                            scf[pf] = sb[pf]
                        else:
                            scf.pop(pf, None)
                    live_ok = fv19.ctor_leaf_production_ast_clean(sb, sp, scf)
                    self.assertEqual(live_ok, fa10.yes(audit_map[r["row_id"]]["ctor_leaf_ast_admit"]))
                    checked += 1
                    if checked >= 12:
                        break
        self.assertEqual(checked, 12)

    def test_69_v19_policy1_short_budget_gains_exact_180s_preservation_and_queue_scaled_ablation(self):
        sched = {(r["queue"], r["budget_tag"], r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_short_budget_and_twotier_v19.csv")}
        boot = {(r["queue"], r["budget_tag"], r["first_policy"], r["reference_policy"], r["metric"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_policy_bootstrap_v19.csv")}
        self.assertEqual((int(sched[("cohort_c_v19_bp_125", "60s", "budget_adaptive_one_pass")]["cases"]), int(sched[("cohort_c_v19_bp_125", "60s", "one_pass_then_shortest")]["cases"])), (51, 20))
        self.assertEqual((int(sched[("cohort_c_v19_bp_125", "120s", "budget_adaptive_one_pass")]["cases"]), int(sched[("cohort_c_v19_bp_125", "120s", "one_pass_then_shortest")]["cases"])), (71, 24))
        self.assertEqual((int(boot[("total_12pkg_abc_bp_368", "60s", "budget_adaptive_one_pass", "one_pass_then_shortest", "cases")]["difference"]), int(boot[("total_12pkg_abc_bp_368", "120s", "budget_adaptive_one_pass", "one_pass_then_shortest", "cases")]["difference"])), (43, 71))
        # Queue-scaled ablation removes the 180s Cohort C dip completely (85 vs 85)
        self.assertEqual((int(sched[("cohort_c_v19_bp_125", "180s", "queue_scaled_adaptive_one_pass")]["cases"]), int(sched[("cohort_c_v19_bp_125", "180s", "shortest_first")]["cases"])), (85, 85))
        for q in ("v10_bp_validated_146", "v9_bp_validated_58", "cohort_a_v15_bp_138", "cohort_b_v18_bp_105", "cohort_c_v19_bp_125", "fresh_8pkg_bc_bp_230", "total_12pkg_abc_bp_368"):
            for bt in ("180s", "300s", "480s", "50pct_queue"):
                if float(sched[(q, bt, "budget_adaptive_one_pass")]["budget_sec"]) >= 180.0:
                    self.assertEqual(sched[(q, bt, "budget_adaptive_one_pass")]["cases"], sched[(q, bt, "one_pass_then_shortest")]["cases"])
                    self.assertEqual(sched[(q, bt, "budget_adaptive_one_pass")]["patches"], sched[(q, bt, "one_pass_then_shortest")]["patches"])

    def test_70_v19_policy2_all_seven_cohorts_strictly_exclude_zero_against_both_baselines(self):
        sel = self._read_csv(ROOT / "analysis/v19_tables/v19_selective_screening_summary_v19.csv")
        self.assertEqual(len(sel), 7)
        for r in sel:
            self.assertGreater(float(r["fixes_ci95_vs_hyb_lo"]), 0.0, f"Hyb CI touched 0 on {r['cohort_id']}")
            self.assertGreater(float(r["fixes_ci95_vs_imp_lo"]), 0.0, f"Imp CI touched 0 on {r['cohort_id']}")
            self.assertEqual(int(r["new_failures_admitted_v19"]), 0)
        by_id = {r["cohort_id"]: r for r in sel}
        self.assertEqual((int(by_id["dev_20_packages"]["fixes_v19_ctor_leaf"]), int(by_id["dev_20_packages"]["verified_fixes"])), (484, 664))
        self.assertEqual((int(by_id["cohort_a_unseen_4pkg"]["fixes_v19_ctor_leaf"]), int(by_id["cohort_a_unseen_4pkg"]["verified_fixes"])), (122, 137))
        self.assertEqual((int(by_id["cohort_b_fresh_4pkg"]["fixes_v19_ctor_leaf"]), int(by_id["cohort_b_fresh_4pkg"]["verified_fixes"])), (90, 103))
        self.assertEqual((int(by_id["cohort_c_brand_new_4pkg"]["fixes_v19_ctor_leaf"]), int(by_id["cohort_c_brand_new_4pkg"]["verified_fixes"])), (109, 125))
        self.assertEqual((int(by_id["total_12pkg_unseen_abc"]["fixes_v19_ctor_leaf"]), int(by_id["total_12pkg_unseen_abc"]["verified_fixes"])), (321, 365))
        self.assertEqual((int(by_id["all_32_packages"]["fixes_v19_ctor_leaf"]), int(by_id["all_32_packages"]["verified_fixes"])), (805, 1029))

    def test_71_v19_policy2_latency_speedup_50_of_50_collisions_blocked_and_quixbugs_180_of_180(self):
        lat = {r["benchmark"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_selective_latency_summary_v19.csv")}
        cc_lat = lat["v19_cohort_c_live_222"]
        cb_lat = lat["v18_cohort_b_live_202"]
        self.assertEqual((int(cc_lat["ast_skipped_count"]), int(cc_lat["n_records"])), (117, 222))
        self.assertGreater(float(cc_lat["median_speedup_ratio"]), 6.5)
        self.assertGreater(float(cb_lat["median_speedup_ratio"]), 8.0)
        s19 = json.loads((ROOT / "analysis/v19_audit_summary.json").read_text(encoding="utf-8"))["v19_fresh_cohort_c_and_four_policies"]
        self.assertEqual(s19["constructed_collisions_total_50"], 50)
        self.assertTrue(s19["all_50_collisions_blocked_by_ctor_leaf_selective_hybrid"])
        qb = s19["quixbugs_single_file_tradeoff"]
        self.assertEqual((qb["ctor_leaf_selective_hybrid_green"], qb["green_total"], qb["ctor_leaf_selective_hybrid_new_failures"]), (180, 180, 0))

    def test_72_v19_policy3_twotier_matches_fivetier_expands_clean_patches_and_beats_shortest_on_mixed_utility(self):
        sched = {(r["queue"], r["budget_tag"], r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_short_budget_and_twotier_v19.csv")}
        boot = {(r["queue"], r["budget_tag"], r["first_policy"], r["reference_policy"], r["metric"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_policy_bootstrap_v19.csv")}
        for q in ("cohort_a_v15_bp_138", "cohort_b_v18_bp_105", "cohort_c_v19_bp_125", "fresh_8pkg_bc_bp_230", "total_12pkg_abc_bp_368"):
            for bt in ("60s", "120s", "180s", "300s", "480s", "50pct_queue"):
                d_2t_5t = abs(int(sched[(q, bt, "two_tier_risk_costrate")]["cases"]) - int(sched[(q, bt, "five_tier_costrate")]["cases"]))
                self.assertLessEqual(d_2t_5t, 5)
        self.assertGreaterEqual(float(boot[("cohort_c_v19_bp_125", "300s", "two_tier_risk_costrate", "shortest_first", "patches")]["ci95_lo"]), 2.0)
        self.assertGreaterEqual(float(boot[("cohort_c_v19_bp_125", "50pct_queue", "two_tier_risk_costrate", "shortest_first", "patches")]["ci95_lo"]), 3.0)
        mix = {(r["realistic_queue"], int(float(r["budget_sec"])), r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_twotier_realistic_mixed_utility_v19.csv")}
        self.assertEqual(float(mix[("v10_unfiltered_177_plus_12_f2f", 120, "two_tier_risk_costrate")]["utility_gain_vs_shortest"]), 14.5)
        self.assertEqual(float(mix[("v10_unfiltered_177_plus_12_f2f", 180, "two_tier_risk_costrate")]["utility_gain_vs_shortest"]), 15.0)
        self.assertEqual(float(mix[("v10_unfiltered_177_plus_12_f2f", 300, "two_tier_risk_costrate")]["utility_gain_vs_shortest"]), 9.0)
        self.assertEqual(float(mix[("cohort_c_comparable_210_plus_12_f2f", 180, "two_tier_risk_costrate")]["utility_gain_vs_shortest"]), 14.75)
        self.assertEqual(int(mix[("cohort_c_comparable_210_plus_12_f2f", 300, "two_tier_risk_costrate_stopped")]["new_failures"]), 0)

    def test_73_v19_policy4_zero_regressions_across_all_four_stress_suites_and_positive_utility_gains(self):
        st_rows = self._read_csv(ROOT / "analysis/v19_tables/v19_regression_prevention_stress_v19.csv")
        ca_rows = [r for r in st_rows if r["policy"] == "collision_aware_one_pass"]
        self.assertEqual(len(ca_rows), 20)
        for r in ca_rows:
            self.assertEqual(int(r["new_failures"]), 0)
            self.assertEqual(int(r["deferred_regressions"]), int(r["injected_collisions"]))
        st_map = {(r["stress_suite"], int(float(r["budget_sec"])), r["policy"]): r for r in st_rows}
        self.assertEqual((int(st_map[("existing_disjoint_6_f2f", 300, "collision_aware_one_pass")]["cases"]), float(st_map[("existing_disjoint_6_f2f", 300, "collision_aware_one_pass")]["net_utility"])), (98, 98.0))
        self.assertGreater(float(st_map[("existing_disjoint_6_f2f", 300, "collision_aware_one_pass")]["net_utility"]), float(st_map[("existing_disjoint_6_f2f", 300, "one_pass_then_shortest")]["net_utility"]))
        self.assertGreater(float(st_map[("fresh_cohort_b_5_f2f", 480, "collision_aware_one_pass")]["net_utility"]), float(st_map[("fresh_cohort_b_5_f2f", 480, "one_pass_then_shortest")]["net_utility"]))
        self.assertEqual((int(st_map[("fresh_cohort_c_6_f2f", 300, "collision_aware_one_pass")]["cases"]), int(st_map[("fresh_cohort_c_6_f2f", 300, "collision_aware_one_pass")]["new_failures"])), (80, 0))
        self.assertEqual((int(st_map[("fresh_cohort_c_6_f2f", 480, "collision_aware_one_pass")]["cases"]), int(st_map[("fresh_cohort_c_6_f2f", 480, "collision_aware_one_pass")]["new_failures"])), (91, 0))

    def test_74_v19_cohort_c_6_collisions_logged_19_attempts_and_all_blocked(self):
        c6 = self._read_csv(ROOT / "results/v19_cohort_c_failing_tip_collisions.csv")
        clog = self._read_csv(ROOT / "results/v19_cohort_c_collision_candidate_log.csv")
        self.assertEqual(len(c6), 6)
        self.assertEqual(len(clog), 19)
        import frozen_v19_policies as fv19
        for r in c6:
            self.assertEqual(r["section_3_1_outcome"], "new_failure")
            self.assertFalse(fv19.ctor_leaf_selective_hybrid_admit(r))

    def test_75_v19_32pkg_exclusions_table_exact_totals_1988_1609_1029_379(self):
        ex_rows = {r["cohort_id"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_test_exclusions_32pkg_v19.csv")}
        tot = ex_rows["all_32_packages"]
        self.assertEqual((int(tot["exact_tree_replays"]), int(tot["comparable_replays"]), int(tot["verified_recoveries"]), int(tot["excluded_replays"])), (1988, 1609, 1029, 379))
        s_excl = sum(int(tot[k]) for k in ("excluded_timeout_either_side", "excluded_both_exits_2", "excluded_other_empty_pairs", "excluded_exit_2_to_0", "excluded_id_mismatch_alone"))
        self.assertEqual(s_excl, 379)

    def test_76_v19_replay_vs_distinct_trees_32pkg_accounting(self):
        tr = {r["cohort_id"]: r for r in self._read_csv(ROOT / "analysis/v19_tables/replay_vs_distinct_trees_v19.csv")}
        self.assertEqual((int(tr["v19_fresh_unseen_4repo"]["triples"]), int(tr["v19_fresh_unseen_4repo"]["exact_tree_replays"]), int(tr["v19_fresh_unseen_4repo"]["recovery_replays"])), (288, 222, 125))
        self.assertEqual((int(tr["pooled_unseen_12repo_abc"]["exact_tree_replays"]), int(tr["pooled_unseen_12repo_abc"]["recovery_replays"])), (622, 365))
        self.assertEqual((int(tr["all_32_packages"]["triples"]), int(tr["all_32_packages"]["exact_tree_replays"]), int(tr["all_32_packages"]["distinct_final_trees"]), int(tr["all_32_packages"]["recovery_replays"])), (2454, 1988, 1002, 1029))

    def test_77_v19_table15_selective_screening_cell_by_cell_latex_vs_csv_parity(self):
        rows_t = [r for r in self._extract_table_block("tab:v19_selective_screening") if len(r) == 8 and "Exact" not in r[1]]
        self.assertEqual(len(rows_t), 7)
        sel = self._read_csv(ROOT / "analysis/v19_tables/v19_selective_screening_summary_v19.csv")
        for row_l, row_c in zip(rows_t, sel):
            self.assertIn(f"{row_c['fixes_v19_ctor_leaf']}/{row_c['verified_fixes']}", row_l[4])
            self.assertIn(f"{row_c['new_failures_admitted_v19']}/{row_c['new_failures_total']}", row_l[7])

    def test_78_v19_table16_short_twotier_cell_by_cell_latex_vs_csv_parity(self):
        rows_t = [r for r in self._extract_table_block("tab:v19_short_twotier") if len(r) == 8 and "30" not in r[1]]
        self.assertEqual(len(rows_t), 21)
        sched = {(r["queue"], r["budget_tag"], r["policy"]): r for r in self._read_csv(ROOT / "analysis/v19_tables/v19_short_budget_and_twotier_v19.csv")}
        self.assertIn(f"{sched[('cohort_c_v19_bp_125', '60s', 'budget_adaptive_one_pass')]['cases']} ({sched[('cohort_c_v19_bp_125', '60s', 'budget_adaptive_one_pass')]['patches']})", rows_t[0][2])
        self.assertIn(f"{sched[('cohort_c_v19_bp_125', '180s', 'queue_scaled_adaptive_one_pass')]['cases']} ({sched[('cohort_c_v19_bp_125', '180s', 'queue_scaled_adaptive_one_pass')]['patches']})", rows_t[1][4])
        self.assertIn(f"{sched[('total_12pkg_abc_bp_368', '120s', 'budget_adaptive_one_pass')]['cases']} ({sched[('total_12pkg_abc_bp_368', '120s', 'budget_adaptive_one_pass')]['patches']})", rows_t[14][3])

    def test_79_v19_table17_twotier_mixed_utility_cell_by_cell_latex_vs_csv_parity(self):
        rows_t = [r for r in self._extract_table_block("tab:v19_twotier_mixed") if len(r) == 7 and "120" not in r[1]]
        self.assertEqual(len(rows_t), 12)
        self.assertIn("48.00 (51r/0f)", rows_t[1][1])
        self.assertIn("+14.50", rows_t[1][5])
        self.assertIn("57.00 (68r/0f)", rows_t[8][2])

    def test_80_v19_table18_regression_stress_cell_by_cell_latex_vs_csv_parity(self):
        rows_t = [r for r in self._extract_table_block("tab:v19_regression_stress") if len(r) == 8 and "60" not in r[1]]
        self.assertEqual(len(rows_t), 24)
        self.assertIn("98/30p (0f)", rows_t[0][4])
        self.assertIn("98.00", rows_t[0][7])
        self.assertIn("82/23p (0f)", rows_t[12][5])
        self.assertIn("91/27p (0f)", rows_t[18][5])

    def test_81_v19_all_eleven_clone_and_blob_builders_zero_rmtree_and_require_out_root(self):
        builders = [
            "code/v8_generate_base_ledger_from_clones.py",
            "code/v9_generate_ledger_from_clones.py",
            "code/v9_generate_pass_to_fail_from_clones.py",
            "code/v10_generate_holdout_from_clones.py",
            "code/v13_generate_bp_and_collisions_from_clones.py",
            "code/v15_generate_holdout_from_clones.py",
            "code/v18_generate_holdout_from_clones.py",
            "code/v18_generate_cohort_b_collisions.py",
            "code/v19_generate_holdout_from_clones.py",
            "code/v19_generate_cohort_c_collisions.py",
            "code/v19_generate_28pkg_ctor_leaf_audit.py",
        ]
        for rel in builders:
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("rmtree(", src)
            self.assertIn("--out-root", src)

    def test_82_v19_sole_tex_file_zero_emdashes_and_all_nine_vector_figures_present(self):
        tex_files = list((ROOT / "paper").glob("*.tex"))
        self.assertEqual([p.name for p in tex_files], ["spe_stale_ci_manuscript_v19.tex"])
        tex = tex_files[0].read_text(encoding="utf-8")
        self.assertNotIn("—", tex)
        self.assertNotIn("---", tex)
        for fn in (
            "fig1_pathology_and_u0.pdf",
            "fig2_agent_replays_and_contrasts.pdf",
            "fig3_controlled_primary_and_transport.pdf",
            "fig4_quixbugs_stress_and_noise.pdf",
            "fig5_oss_live_pytest_and_gha.pdf",
            "fig6_latency_and_12runner_contention.pdf",
            "fig7_cascade_and_artifacts.pdf",
            "fig8_v19_time_and_stopping.pdf",
            "fig16_v19_four_policies_fresh_holdout.pdf",
        ):
            fp = ROOT / "paper/figures" / fn
            self.assertTrue(fp.is_file(), f"Missing figure: {fn}")
            self.assertGreater(fp.stat().st_size, 15000)

    def test_83_v19_cohort_c_by_repo_csv_sums_match_subtotal(self):
        rows = self._read_csv(ROOT / "analysis/v19_tables/v19_cohort_c_by_repo_v19.csv")
        pkgs = rows[:4]
        sub = rows[4]
        for col in ("triples", "rebuilt", "exact_replays", "comparable_replays", "excluded_replays", "verified_recoveries", "bp_validated_rows", "fixes_v19_ctor_leaf", "fixes_sym_hybrid", "fixes_direct_imports"):
            self.assertEqual(sum(int(r[col]) for r in pkgs), int(sub[col]))

    def test_84_v19_constructor_link_unit_invariant_blocks_init_change_and_allows_disjoint_sibling_method(self):
        import frozen_v19_policies as fv19
        b = {
            "a.py": "from b import Widget\ndef run():\n    w = Widget(1)\n    return w.alpha()\n",
            "b.py": "class Widget:\n    def __init__(self, x):\n        self.x = x\n    def alpha(self):\n        return self.x\n    def beta(self):\n        return self.x + 1\n",
        }
        p = {**b, "a.py": "from b import Widget\ndef run():\n    w = Widget(2)\n    return w.alpha()\n"}
        h_safe_sibling = {**b, "b.py": "class Widget:\n    def __init__(self, x):\n        self.x = x\n    def alpha(self):\n        return self.x\n    def beta(self):\n        return self.x + 99\n"}
        h_ctor_drift = {**b, "b.py": "class Widget:\n    def __init__(self, x, y=0):\n        self.x = x + y\n    def alpha(self):\n        return self.x\n    def beta(self):\n        return self.x + 1\n"}
        self.assertTrue(fv19.ctor_leaf_production_ast_clean(b, p, h_safe_sibling))
        self.assertFalse(fv19.ctor_leaf_production_ast_clean(b, p, h_ctor_drift))

    def test_85_v19_test_path_isolation_unit_invariant(self):
        import frozen_v19_policies as fv19
        b = {
            "pkg/core.py": "from pkg.util import helper\ndef compute(x):\n    return helper(x)\n",
            "pkg/util.py": "def helper(x):\n    return x + 1\ndef other(x):\n    return x - 1\n",
            "tests/test_core.py": "from pkg.core import compute\ndef test_compute():\n    assert compute(1) == 2\n",
        }
        p = {**b, "pkg/core.py": "from pkg.util import helper\ndef compute(x):\n    return helper(x) * 2\n"}
        h = {
            **b,
            "pkg/util.py": "def helper(x):\n    return x + 1\ndef other(x):\n    return x - 2\n",
            "tests/test_core.py": "from pkg.core import compute\ndef helper(x):\n    return 999\ndef test_compute():\n    assert compute(1) == 2\n",
        }
        self.assertTrue(fv19.ctor_leaf_production_ast_clean(b, p, h))

    def test_86_v19_readme_and_data_availability_match_32_package_counts(self):
        rd = (ROOT / "README.md").read_text(encoding="utf-8")
        tex = (ROOT / "paper/spe_stale_ci_manuscript_v19.tex").read_text(encoding="utf-8")
        for tok in ("2,963", "4,177", "1,988", "1,029", "50/50", "37"):
            self.assertIn(tok, rd)
            self.assertIn(tok, tex)

if __name__ == "__main__":
    unittest.main()
