#!/usr/bin/env python3
"""Unit tests for V5 extensions: symmetric -U0, requirements.txt guard, counterexamples, and CSV integrity."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import gate
import v5_extensions as v5


class TestV5Extensions(unittest.TestCase):
    def test_requirements_txt_never_inert(self):
        self.assertTrue(v5.classify_non_py_diff_v5({"requirements.txt"})["has_runtime_artifact"])
        self.assertTrue(v5.classify_non_py_diff_v5({"requirements-dev.txt"})["has_runtime_artifact"])
        self.assertTrue(v5.classify_non_py_diff_v5({"constraints.txt"})["has_runtime_artifact"])
        self.assertTrue(v5.classify_non_py_diff_v5({"pyproject.toml"})["has_runtime_artifact"])
        self.assertTrue(v5.classify_non_py_diff_v5({".github/workflows/ci.yml"})["has_runtime_artifact"])
        self.assertTrue(v5.classify_non_py_diff_v5({"schema.json"})["has_runtime_artifact"])

    def test_explicit_docs_inert(self):
        res = v5.classify_non_py_diff_v5({"README.md", "LICENSE.txt", "NOTICE.txt", "docs/design.rst", "docs/notes.txt"})
        self.assertFalse(res["has_runtime_artifact"])
        self.assertEqual(len(res["inert_docs"]), 5)

    def test_symmetric_u0_recovers_nearby_edit_while_u3_rejects(self):
        base = {"m.py": "def a():\n    return 1\n\ndef b():\n    x = 10\n    return x - 1\n"}
        cand = {"m.py": "def a():\n    return 1\n\ndef b():\n    x = 10\n    return x\n"}
        tip = {"m.py": "def a():\n    return 2\n\ndef b():\n    x = 10\n    return x - 1\n"}
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            gate.git(r, "init", "-q")
            b = gate.commit(r, base, "b")
            p = gate.commit(r, cand, "p")
            h = gate.commit(r, tip, "h")
            dec, _ = gate.screen(r, b, p, h, base, cand, tip, cache=False)
            self.assertTrue(dec["hybrid"])
            self.assertFalse(dec["legacy"])
            self.assertEqual(gate.apply(r, gate.diff(r, b, p, 3)), "changed")

    def test_module_constant_counterexample_caught_only_by_strict(self):
        base = {
            "codec.py": "SEP = ':'\ndef encode(x):\n    return x + SEP\n",
            "svc.py": "from codec import encode\ndef run(x):\n    return x\n",
        }
        cand = {
            "codec.py": base["codec.py"],
            "svc.py": "from codec import encode\ndef run(x):\n    return encode(x)\n",
        }
        tip = {
            "codec.py": "SEP = '/'\ndef encode(x):\n    return x + SEP\n",
            "svc.py": base["svc.py"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            gate.git(r, "init", "-q")
            b = gate.commit(r, base, "b")
            p = gate.commit(r, cand, "p")
            h = gate.commit(r, tip, "h")
            dec, _ = gate.screen(r, b, p, h, base, cand, tip, cache=False)
            self.assertTrue(dec["post"])
            self.assertTrue(dec["hybrid"])
            self.assertFalse(dec["strict"])

    def test_git_apply_check_3way_exit_zero_trap(self):
        base = {"f.py": "def g():\n    return 1\n"}
        cand = {"f.py": "def g():\n    return 2\n"}
        tip = {"f.py": "def g():\n    return 3\n"}
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            gate.git(r, "init", "-q")
            b = gate.commit(r, base, "b")
            p = gate.commit(r, cand, "p")
            _ = gate.commit(r, tip, "h")
            patch = gate.diff(r, b, p, 3)
            chk = gate.git(r, "apply", "--check", "--3way", "-", patch=patch, ok=False)
            self.assertEqual(chk.returncode, 0)
            self.assertEqual(gate.apply(r, patch), "conflict")

    def test_v5_extension_outputs_consistent(self):
        summary = json.loads((ROOT / "analysis/v5_extensions_summary.json").read_text())
        self.assertEqual(summary["oss_live_pytest"]["total_pairs"], 181)
        self.assertEqual(summary["oss_live_pytest"]["verified_reconstructions"], 155)
        self.assertEqual(summary["oss_live_pytest"]["verified_admit_totals"]["symmetric_hybrid"], 88)
        self.assertEqual(summary["oss_live_pytest"]["verified_admit_totals"]["file"], 67)
        self.assertEqual(summary["multidefect_semantic_noncode"]["total_episodes"], 96)
        self.assertEqual(summary["multidefect_semantic_noncode"]["distinct_tasks"], 8)
        self.assertEqual(
            summary["multidefect_semantic_noncode"]["policies"]["artifact_aware_hybrid_admit"]["new_failures_admitted"],
            0,
        )
        self.assertEqual(
            summary["multidefect_semantic_noncode"]["policies"]["broken_txt_hybrid_admit"]["new_failures_admitted"],
            8,
        )
        self.assertTrue(summary["presynthesis_cascade_leakfree"]["zero_future_leak_verified"])
        self.assertEqual(summary["runner_contention_12alloc"]["total_decision_drift"], 0)

    def test_oss_live_csv_tree_consistency(self):
        with (ROOT / "results/oss_live_pytest_v5.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 181)
        verified = [r for r in rows if r["equals_later"] == "True"]
        self.assertEqual(len(verified), 155)
        for r in verified:
            self.assertEqual(r["tip_green"], r["cf_after_green"])

    def test_cascade_no_future_leak_in_csv(self):
        with (ROOT / "results/presynthesis_cascade_leakfree_v5.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1296)
        for r in rows:
            k = int(r["k"])
            s_star = int(r["s_star"])
            k1 = int(r["k1"])
            if k > 0 and s_star > k1:
                self.assertEqual(r["stage1_pre_ast_abort"], "False")


if __name__ == "__main__":
    unittest.main()
