#!/usr/bin/env python3
"""
V5 Extended Live Verification & Multi-Defect Hardening Suite for StaleCI:
  1. Single-repo-isolated, zero-mismatch live `pytest` execution across all 181 pinned
     historical triples in `oss/manifest.json` (`pallets/click`, `psf/requests`, `pallets/flask`)
     with JUnitXML per-test failure node IDs (`F`, `G`, `G \\ F`, `F \\ G`), explicit separation
     of Stage-1 branch reconstruction vs. Stage-2 candidate application, tree-equality assertions,
     and uncached end-to-end screening latency (file read + `ast.parse` + symmetric `-U0` diff).
  2. Multi-defect semantic & non-code artifact suite (`N = 96` distinct real Git + `unittest`
     episodes across 8 independent tasks spanning all 4 repositories x 6 mechanisms x 2 paired
     benign/breaking tips; zero duplicate padding), fixing `requirements.txt` classification and
     demonstrating genuine newly failing test IDs (`G \\ F != empty`) across 8 distinct tasks.
  3. Leak-free two-stage pre-synthesis early-abort simulation (`N = 1,296` primary + transport
     episodes) where interfering commits arrive uniformly across steps `1..k` and Stage 1
     observes strictly `c_{t+k_1}` without peeking at Window-2 commits.
  4. 12-allocation CI-runner contention benchmark (`N = 288` real Git + `unittest` episodes across
     1-vCPU-pinned vs 2-vCPU-shared x 1x/2x/4x parallel jobs x cold/warm cache) measuring
     uncached Symmetric `-U0` Hybrid screening latency and verifying 0.0% decision drift.
"""
from __future__ import annotations

import concurrent.futures
import csv
import json
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import gate
import scenarios
from fixtures import get_repo_specs, synthesize_agent_patch

OSS_CLONES_DIR = ROOT.parent / "stale_ci_study" / "oss_repos"
RESULTS_DIR = ROOT / "results"
ANALYSIS_DIR = ROOT / "analysis"


INERT_DOC_FILENAMES = {
    "readme", "readme.md", "readme.rst", "readme.txt",
    "license", "license.md", "license.rst", "license.txt",
    "notice", "notice.md", "notice.txt",
    "changelog.md", "changelog.rst", "changelog.txt",
    "contributing.md", "contributing.rst", "authors.md", "authors.txt",
}
INERT_DOC_EXTS = {".md", ".rst"}


def is_inert_doc_path(rel_path: str) -> bool:
    """Return True strictly for inert documentation files, NEVER requirements.txt or lockfiles."""
    norm = rel_path.strip().replace("\\", "/").lstrip("./")
    lower = norm.lower()
    base = lower.rsplit("/", 1)[-1]
    if "requirement" in base or "constraint" in base or base in {"runtime.txt", "cmakelists.txt"}:
        return False
    if lower.startswith("docs/") or lower.startswith("doc/"):
        ext = Path(base).suffix
        return ext in {".md", ".rst", ".txt", ".png", ".svg"}
    if base in INERT_DOC_FILENAMES:
        return True
    return Path(base).suffix in INERT_DOC_EXTS


def classify_non_py_diff_v5(changed_paths: set[str]) -> dict:
    """Partition non-Python changed paths into inert docs vs. runtime build/config/schema files."""
    non_py = {p for p in changed_paths if not p.endswith(".py")}
    inert_docs = {p for p in non_py if is_inert_doc_path(p)}
    runtime_artifacts = non_py - inert_docs
    return {
        "has_runtime_artifact": bool(runtime_artifacts),
        "inert_docs": sorted(inert_docs),
        "runtime_artifacts": sorted(runtime_artifacts),
    }


def classify_non_py_diff_broken_txt(changed_paths: set[str]) -> bool:
    """Legacy broken rule that treated all `.txt` extensions as inert docs."""
    non_py = {p for p in changed_paths if not p.endswith(".py")}
    runtime = {
        p for p in non_py
        if Path(p).suffix.lower() not in {".md", ".rst", ".txt"}
        and not p.lower().startswith("docs/")
    }
    return bool(runtime)


def _run_oss_pytest_junit(repo_name: str, work_dir: Path, xml_path: Path) -> tuple[bool, set[str], int, float]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(work_dir / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if xml_path.exists():
        xml_path.unlink()

    cmd = [
        sys.executable, "-B", "-m", "pytest",
        "-p", "no:anyio", "-W", "default", "-q", "--tb=no",
        f"--junitxml={xml_path}",
    ]
    if repo_name == "pallets/click":
        for ig in [
            "tests/typing", "tests/unit",
            "tests/test_abort_interrupt.py", "tests/test_termui.py", "tests/test_options.py",
        ]:
            if (work_dir / ig).exists():
                cmd.append(f"--ignore={ig}")
        cmd.extend(["-k", "not test_expand_args", "tests"])
    elif repo_name == "psf/requests":
        for ig in ["tests/test_requests.py", "tests/test_testserver.py", "tests/test_lowlevel.py"]:
            if (work_dir / ig).exists():
                cmd.append(f"--ignore={ig}")
        cmd.append("tests")
    elif repo_name == "pallets/flask":
        cmd.extend(["-k", "not test_get_version", "tests"])
    else:
        raise ValueError(repo_name)

    t0 = time.perf_counter()
    try:
        res = subprocess.run(
            cmd, cwd=str(work_dir), env=env, input="",
            capture_output=True, text=True, timeout=30,
        )
        dt_ms = (time.perf_counter() - t0) * 1000.0
    except subprocess.TimeoutExpired:
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return False, {"PYTEST_HANG_TIMEOUT_30S"}, 0, round(dt_ms, 2)

    failed_ids: set[str] = set()
    total_tests = 0
    if xml_path.exists():
        tree = ET.parse(xml_path)
        for tc in tree.iter("testcase"):
            total_tests += 1
            if tc.find("failure") is not None or tc.find("error") is not None:
                failed_ids.add(f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}")
    if res.returncode != 0 and not failed_ids:
        failed_ids.add(f"COLLECTION_OR_EXIT_{res.returncode}")
    return (res.returncode == 0 and not failed_ids), failed_ids, total_tests, round(dt_ms, 2)


def _snap_pkg_py(root: Path, pkg_rel: str) -> dict[str, str]:
    pkg_dir = root / pkg_rel
    out = {}
    if pkg_dir.exists():
        for p in sorted(pkg_dir.rglob("*.py")):
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return out


def _reset_pkg_py_only(work: Path, pkg_rel: str, target_py_snap: dict[str, str]) -> None:
    """Replace strictly `*.py` files under `pkg_rel` with `target_py_snap`, preserving non-py package data."""
    current_py = _snap_pkg_py(work, pkg_rel)
    for rel_p in set(current_py.keys()) - set(target_py_snap.keys()):
        (work / rel_p).unlink()
    gate.save(work, target_py_snap)


def _eval_single_oss_repo(args) -> list[dict]:
    repo_name, clone_dir_str, pkg_rel, pairs = args
    clone_dir = Path(clone_dir_str)
    rows_out = []

    with tempfile.TemporaryDirectory(prefix="v5_oss_pt_") as tmp:
        tmp_path = Path(tmp)
        work = tmp_path / "work"
        screen_repo = tmp_path / "screen_git"
        xml_path = tmp_path / "junit.xml"

        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)

        subprocess.run(["git", "init", "-q", str(screen_repo)], check=True)

        tree_pytest_cache: dict[str, tuple[bool, set[str], int, float]] = {}

        def run_pytest_cached_by_tree() -> tuple[str, bool, set[str], int, float]:
            # Clean any untracked pytest temp artifacts before write-tree, keeping staged tree clean
            if xml_path.exists():
                xml_path.unlink()
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            t_sha = subprocess.run(
                ["git", "-C", str(work), "write-tree"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            if t_sha not in tree_pytest_cache:
                ok, fset, ntests, ms = _run_oss_pytest_junit(repo_name, work, xml_path)
                # Remove any untracked files created by tests inside work_dir
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                tree_pytest_cache[t_sha] = (ok, fset, ntests, ms)
            ok, fset, ntests, ms = tree_pytest_cache[t_sha]
            return t_sha, ok, fset, ntests, ms

        commit_py_snaps: dict[str, dict[str, str]] = {}

        def get_py_snap(sha: str) -> dict[str, str]:
            if sha not in commit_py_snaps:
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                commit_py_snaps[sha] = _snap_pkg_py(work, pkg_rel)
            return commit_py_snaps[sha]

        for idx, item in enumerate(pairs):
            base_sha = item["base"]
            patch_sha = item["patch"]
            later_sha = item["later"]
            lag = int(item["lag"])

            s_base = get_py_snap(base_sha)
            s_patch = get_py_snap(patch_sha)
            s_later = get_py_snap(later_sha)

            b_ref = gate.commit(screen_repo, s_base, "base")
            p_ref = gate.commit(screen_repo, s_patch, "patch")
            u_ref = gate.commit(screen_repo, s_later, "later")

            p_diff_bytes = gate.diff(screen_repo, b_ref, p_ref, 3)
            d_int_bytes = gate.diff(screen_repo, p_ref, u_ref, 3)

            gate.git(screen_repo, "checkout", "-q", "--detach", b_ref)
            scr_stage = gate.apply(screen_repo, d_int_bytes)
            if scr_stage in {"changed", "noop"}:
                s_cf_tip = gate.snap(screen_repo)
                h_ref = gate.commit(screen_repo, s_cf_tip, "reconstructed concurrent tip")
                d_b = tmp_path / "disk_b"
                d_p = tmp_path / "disk_p"
                d_h = tmp_path / "disk_h"
                for d_sub, st in ((d_b, s_base), (d_p, s_patch), (d_h, s_cf_tip)):
                    if d_sub.exists():
                        for oldf in d_sub.rglob("*.py"):
                            oldf.unlink()
                    gate.save(d_sub, st)

                t_scr0 = time.perf_counter_ns()
                disk_base = _snap_pkg_py(d_b, pkg_rel)
                disk_patch = _snap_pkg_py(d_p, pkg_rel)
                disk_tip = _snap_pkg_py(d_h, pkg_rel)
                lp0 = gate.hunks(gate.diff(screen_repo, b_ref, p_ref, 0))
                lh0 = gate.hunks(gate.diff(screen_repo, b_ref, h_ref, 0))
                st_res = gate.structure(disk_base, disk_patch, disk_tip, cache=False)
                line_admit = not bool(lp0 & lh0)
                hybrid_admit = bool(st_res["post"] and line_admit)
                t_screen_uncached_ms = round((time.perf_counter_ns() - t_scr0) / 1e6, 3)

                pfiles = {k for k in set(disk_patch) | set(disk_base) if disk_base.get(k) != disk_patch.get(k)}
                hfiles = {k for k in set(disk_tip) | set(disk_base) if disk_base.get(k) != disk_tip.get(k)}
                file_admit = not bool(pfiles & hfiles)
                legacy_admit = bool(st_res["post"] and not bool(gate.hunks(p_diff_bytes) & lh0))
                strict_admit = bool(st_res["extended"] and line_admit)
            else:
                file_admit = line_admit = hybrid_admit = legacy_admit = strict_admit = False
                st_res = {"post": False, "two": False}
                t_screen_uncached_ms = 0.0

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", later_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            later_tree_sha, tip_ok, tip_f, tip_ntests, tip_ms = run_pytest_cached_by_tree()

            # Reset strictly `*.py` under `pkg_rel` to `s_base`, preserving non-Python package assets (`py.typed`, `cacert.pem`)
            _reset_pkg_py_only(work, pkg_rel, s_base)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_base"], check=True)

            rebuild_stage = gate.apply(work, d_int_bytes)
            candidate_stage = "not_tested"
            equals_later = False
            bef_ok = False
            aft_ok = False
            bef_f: set[str] = set()
            aft_f: set[str] = set()
            pytest_bef_ms = 0.0
            pytest_aft_ms = 0.0
            transition = "not_tested"

            if rebuild_stage in {"changed", "noop"}:
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_head"], check=True)
                _, bef_ok, bef_f, _, pytest_bef_ms = run_pytest_cached_by_tree()

                candidate_stage = gate.apply(work, p_diff_bytes)
                if candidate_stage in {"changed", "noop"}:
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_after"], check=True)
                    cf_after_pkg = _snap_pkg_py(work, pkg_rel)
                    equals_later = (cf_after_pkg == s_later)
                    aft_tree_sha, aft_ok, aft_f, _, pytest_aft_ms = run_pytest_cached_by_tree()
                    if equals_later:
                        assert aft_tree_sha == later_tree_sha, f"Tree SHA mismatch on {repo_name} {patch_sha}->{later_sha}!"
                        assert aft_f == tip_f, "Pytest failure set mismatch despite identical Git tree!"
                    b_lbl = "pass" if bef_ok else "nonpass"
                    a_lbl = "pass" if aft_ok else "nonpass"
                    transition = f"{b_lbl}_to_{a_lbl}"

            newly_failed = sorted(aft_f - bef_f)
            newly_fixed = sorted(bef_f - aft_f)

            rows_out.append({
                "repo": repo_name,
                "base": base_sha,
                "patch": patch_sha,
                "later": later_sha,
                "c_t": patch_sha[:8],
                "c_head": later_sha[:8],
                "lag": lag,
                "rebuild_stage": rebuild_stage,
                "candidate_stage": candidate_stage,
                "equals_later": equals_later,
                "file_admit": file_admit,
                "line_admit": line_admit,
                "post_1hop_admit": bool(st_res["post"]),
                "post_2hop_admit": bool(st_res["two"]),
                "legacy_hybrid_admit": legacy_admit,
                "symmetric_hybrid_admit": hybrid_admit,
                "strict_admit": strict_admit,
                "tip_green": tip_ok,
                "cf_before_green": bef_ok,
                "cf_after_green": aft_ok,
                "transition": transition,
                "before_failed_count": len(bef_f),
                "after_failed_count": len(aft_f),
                "newly_failed_count": len(newly_failed),
                "newly_fixed_count": len(newly_fixed),
                "before_failed_ids": "|".join(sorted(bef_f)),
                "after_failed_ids": "|".join(sorted(aft_f)),
                "newly_failed_ids": "|".join(newly_failed),
                "newly_fixed_ids": "|".join(newly_fixed),
                "screen_uncached_ms": t_screen_uncached_ms,
                "pytest_before_ms": pytest_bef_ms,
                "pytest_after_ms": pytest_aft_ms,
            })
            if (idx + 1) % 20 == 0:
                print(f"  [{repo_name}] completed {idx + 1}/{len(pairs)} pairs...", flush=True)

    return rows_out


def run_part1_oss_live_pytest() -> dict:
    print("=== PART 1: Running Zero-Mismatch Live Pytest across 181 Pinned OSS Triples ===", flush=True)
    manifest = json.loads((ROOT / "oss/manifest.json").read_text())
    pairs_by_repo = {"pallets/click": [], "psf/requests": [], "pallets/flask": []}
    for p in manifest["pairs"]:
        pairs_by_repo[p["repo"]].append(p)

    tasks = [
        ("pallets/click", str(OSS_CLONES_DIR / "click"), "src/click", pairs_by_repo["pallets/click"]),
        ("psf/requests", str(OSS_CLONES_DIR / "requests"), "src/requests", pairs_by_repo["psf/requests"]),
        ("pallets/flask", str(OSS_CLONES_DIR / "flask"), "src/flask", pairs_by_repo["pallets/flask"]),
    ]

    all_rows: list[dict] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=2) as ex:
        for repo_rows in ex.map(_eval_single_oss_repo, tasks):
            all_rows.extend(repo_rows)

    assert len(all_rows) == 181
    out_csv = RESULTS_DIR / "oss_live_pytest_v5.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    stage_counts = Counter((r["rebuild_stage"], r["candidate_stage"], r["equals_later"]) for r in all_rows)
    verified = [r for r in all_rows if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    assert len(verified) == 155, f"Expected 155 tree-verified pairs, got {len(verified)}"

    live_fixes = [r for r in verified if r["transition"] == "nonpass_to_pass"]
    partial_fixes = [r for r in verified if r["transition"] == "nonpass_to_nonpass" and r["newly_fixed_count"] > 0 and r["newly_failed_count"] == 0]
    pass_to_nonpass = [r for r in verified if r["transition"] == "pass_to_nonpass"]
    newly_failing_any = [r for r in verified if r["newly_failed_count"] > 0]

    def patch_bootstrap_diff(subset: list[dict], seed: int = 61026) -> tuple[float, float, float, int]:
        by_patch: dict[str, list[dict]] = {}
        for r in subset:
            by_patch.setdefault(r["patch"], []).append(r)
        keys = sorted(by_patch.keys())
        if not keys:
            return 0.0, 0.0, 0.0, 0
        point = 100.0 * (
            sum(1 for r in subset if r["symmetric_hybrid_admit"]) - sum(1 for r in subset if r["file_admit"])
        ) / len(subset)
        rng = random.Random(seed)
        diffs = []
        for _ in range(10000):
            sampled = [r for _ in range(len(keys)) for r in by_patch[rng.choice(keys)]]
            d = 100.0 * (
                sum(1 for r in sampled if r["symmetric_hybrid_admit"]) - sum(1 for r in sampled if r["file_admit"])
            ) / len(sampled)
            diffs.append(d)
        diffs.sort()
        return round(point, 2), round(diffs[250], 2), round(diffs[9749], 2), len(keys)

    ver_diff, ver_lo, ver_hi, ver_clusters = patch_bootstrap_diff(verified)
    fix_diff, fix_lo, fix_hi, fix_clusters = patch_bootstrap_diff(live_fixes)

    per_repo = {}
    for repo in ("pallets/click", "psf/requests", "pallets/flask"):
        sub_all = [r for r in all_rows if r["repo"] == repo]
        sub_ver = [r for r in verified if r["repo"] == repo]
        sub_fix = [r for r in live_fixes if r["repo"] == repo]
        scr_times = [r["screen_uncached_ms"] for r in sub_ver]
        pt_times = [r["pytest_after_ms"] for r in sub_ver]
        per_repo[repo] = {
            "total_pairs": len(sub_all),
            "reconstruction_blocked": sum(1 for r in sub_all if r["rebuild_stage"] in {"conflict", "error"}),
            "reconstruction_noop": sum(1 for r in sub_all if r["rebuild_stage"] == "noop"),
            "verified_reconstructions": len(sub_ver),
            "candidate_conflicts": sum(1 for r in sub_all if r["candidate_stage"] == "conflict"),
            "verified_admit": {
                "file": sum(1 for r in sub_ver if r["file_admit"]),
                "line_u0": sum(1 for r in sub_ver if r["line_admit"]),
                "post_1hop": sum(1 for r in sub_ver if r["post_1hop_admit"]),
                "legacy_hybrid": sum(1 for r in sub_ver if r["legacy_hybrid_admit"]),
                "symmetric_hybrid": sum(1 for r in sub_ver if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in sub_ver if r["strict_admit"]),
            },
            "transitions_verified": dict(Counter(r["transition"] for r in sub_ver)),
            "live_fixes_count": len(sub_fix),
            "live_fixes_patches": len({r["patch"] for r in sub_fix}),
            "live_fixes_admit": {
                "file": sum(1 for r in sub_fix if r["file_admit"]),
                "line_u0": sum(1 for r in sub_fix if r["line_admit"]),
                "post_1hop": sum(1 for r in sub_fix if r["post_1hop_admit"]),
                "legacy_hybrid": sum(1 for r in sub_fix if r["legacy_hybrid_admit"]),
                "symmetric_hybrid": sum(1 for r in sub_fix if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in sub_fix if r["strict_admit"]),
            },
            "partial_fixes_count": sum(1 for r in partial_fixes if r["repo"] == repo),
            "screen_uncached_median_ms": round(statistics.median(scr_times), 2),
            "screen_uncached_p95_ms": round(sorted(scr_times)[int(0.95 * (len(scr_times) - 1))], 2),
            "pytest_median_ms": round(statistics.median(pt_times), 2),
        }

    all_scr = [r["screen_uncached_ms"] for r in verified]
    all_pt = [r["pytest_after_ms"] for r in verified]
    summary = {
        "total_pairs": 181,
        "unique_source_patches": len({r["patch"] for r in all_rows}),
        "stage_breakdown": {f"{k[0]}|{k[1]}|eq={k[2]}": v for k, v in stage_counts.items()},
        "verified_reconstructions": len(verified),
        "verified_admit_totals": {
            "file": sum(1 for r in verified if r["file_admit"]),
            "line_u0": sum(1 for r in verified if r["line_admit"]),
            "post_1hop": sum(1 for r in verified if r["post_1hop_admit"]),
            "legacy_hybrid": sum(1 for r in verified if r["legacy_hybrid_admit"]),
            "symmetric_hybrid": sum(1 for r in verified if r["symmetric_hybrid_admit"]),
            "strict": sum(1 for r in verified if r["strict_admit"]),
        },
        "verified_hybrid_vs_file_pp": {
            "diff_pp": ver_diff, "ci95": [ver_lo, ver_hi], "patch_clusters": ver_clusters,
        },
        "transitions_verified_totals": dict(Counter(r["transition"] for r in verified)),
        "live_fixes_total": len(live_fixes),
        "live_fixes_unique_patches": fix_clusters,
        "live_fixes_admit_totals": {
            "file": sum(1 for r in live_fixes if r["file_admit"]),
            "line_u0": sum(1 for r in live_fixes if r["line_admit"]),
            "post_1hop": sum(1 for r in live_fixes if r["post_1hop_admit"]),
            "legacy_hybrid": sum(1 for r in live_fixes if r["legacy_hybrid_admit"]),
            "symmetric_hybrid": sum(1 for r in live_fixes if r["symmetric_hybrid_admit"]),
            "strict": sum(1 for r in live_fixes if r["strict_admit"]),
        },
        "live_fixes_hybrid_vs_file_pp": {
            "diff_pp": fix_diff, "ci95": [fix_lo, fix_hi], "patch_clusters": fix_clusters,
        },
        "partial_test_recoveries_count": len(partial_fixes),
        "pass_to_nonpass_count": len(pass_to_nonpass),
        "newly_failing_tests_any_count": len(newly_failing_any),
        "screen_uncached_median_ms": round(statistics.median(all_scr), 2),
        "screen_uncached_p95_ms": round(sorted(all_scr)[int(0.95 * (len(all_scr) - 1))], 2),
        "pytest_median_ms": round(statistics.median(all_pt), 2),
        "uncached_speedup_ratio": round(statistics.median(all_pt) / statistics.median(all_scr), 2),
        "per_repo": per_repo,
    }
    print("  PART 1 Summary:", json.dumps({k: v for k, v in summary.items() if k != "per_repo"}, indent=2), flush=True)
    return summary


def _run_unittest_ids(folder: Path) -> set[str]:
    p = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "-v", "test_suite.py"],
        cwd=str(folder), capture_output=True, text=True, timeout=15,
    )
    failures = set(re.findall(r"^(?:FAIL|ERROR): (test_\w+ \([^)]+\))", p.stderr, re.M))
    assert (p.returncode != 0) == bool(failures), f"Unittest parse mismatch:\n{p.stderr}"
    return failures


def run_part2_multidefect_semantic_noncode() -> dict:
    print("=== PART 2: Running 96-Episode Multi-Defect Semantic & Non-Code Suite ===", flush=True)
    specs = get_repo_specs()
    selected = [
        ("ledgerflow", "lf_fee_neg"),
        ("ledgerflow", "lf_tax_sign"),
        ("routemesh", "rm_auth_slice"),
        ("routemesh", "rm_ret_503"),
        ("schedcore", "sc_requeue_ttl"),
        ("schedcore", "sc_quota_eq"),
        ("queryvault", "qv_cache_def"),
        ("queryvault", "qv_agg_filt"),
    ]

    candidates_meta = json.loads((ROOT / "agents/candidates.json").read_text())
    agent_a_patched: dict[str, dict[str, str]] = {
        tid: candidates_meta["A"][tid]["sources"]
        for _, tid in selected
    }

    rows = []
    with tempfile.TemporaryDirectory(prefix="v5_multidef_") as tmp:
        tmp_root = Path(tmp)
        ep_idx = 0

        for repo_name, task_id in selected:
            spec = specs[repo_name]
            defect = next(d for d in spec["defects"] if d["id"] == task_id)
            target_file = defect["file"]
            base_files = spec["files"].copy()
            base_files[target_file] = base_files[target_file].replace(defect["bug_old"], defect["bug_new"], 1)

            base_files["requirements.txt"] = "# Base pinned runtime dependencies\ndecimal-engine==1.4.0\n"
            base_files["pyproject.toml"] = '[project]\nname = "' + repo_name + '"\ndescription = "base"\n\n[tool.runtime]\npolicy_epoch = 1\n'
            base_files[".github/workflows/ci.yml"] = "name: CI\nenv:\n  CONTRACT_MODE: v1\n"
            base_files["schema.json"] = '{\n  "$comment": "base schema",\n  "envelope_version": 1\n}\n'
            base_files["README.md"] = f"# {repo_name}\nBase documentation.\n"
            base_files["docs/guide.rst"] = f"{repo_name} Guide\n=================\nBase notes.\n"

            base_files["contract_hook.py"] = (
                "from pathlib import Path\n"
                "import json\n\n"
                "ROOT = Path(__file__).resolve().parent\n\n"
                "def active_epoch() -> int:\n"
                "    req = (ROOT / 'requirements.txt').read_text(encoding='utf-8')\n"
                "    if 'decimal-engine==2.0.0' in req:\n"
                "        return 2\n"
                "    pyp = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')\n"
                "    if 'policy_epoch = 2' in pyp:\n"
                "        return 2\n"
                "    yml = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')\n"
                "    if 'CONTRACT_MODE: v2' in yml:\n"
                "        return 2\n"
                "    sch = json.loads((ROOT / 'schema.json').read_text(encoding='utf-8'))\n"
                "    if sch.get('envelope_version') == 2:\n"
                "        return 2\n"
                "    return 1\n\n"
                "def verify_guard_tag(tag: str = 'v1') -> bool:\n"
                "    ep = active_epoch()\n"
                "    return (ep == 1 and tag == 'v1') or (ep == 2 and tag == 'v2')\n"
            )

            patched_target = agent_a_patched[task_id][target_file]
            patched_target_with_call = (
                "from contract_hook import verify_guard_tag\n"
                + patched_target.rstrip()
                + "\n\ndef _post_repair_invariant() -> bool:\n    return verify_guard_tag('v1')\n"
            )
            base_files[target_file] = (
                base_files[target_file].rstrip()
                + "\n\ndef _post_repair_invariant() -> bool:\n    return True\n"
            )
            base_files["test_suite.py"] = base_files["test_suite.py"].replace(
                "if __name__ == '__main__':",
                f"    def test_contract_invariant_{task_id}(self):\n"
                f"        from {target_file[:-3]} import _post_repair_invariant\n"
                f"        self.assertTrue(_post_repair_invariant())\n\n"
                "if __name__ == '__main__':",
            )

            cand_files = base_files.copy()
            cand_files[target_file] = patched_target_with_call

            mechanisms = [
                (
                    "restored_call_shift", "benign",
                    {"contract_hook.py": base_files["contract_hook.py"].rstrip() + "\n\ndef unused_audit_helper() -> int:\n    return 1\n"},
                ),
                (
                    "restored_call_shift", "breaking",
                    {"contract_hook.py": base_files["contract_hook.py"].replace(
                        "return (ep == 1 and tag == 'v1') or (ep == 2 and tag == 'v2')",
                        "return tag == 'v2'",
                    )},
                ),
                (
                    "requirements_txt", "benign",
                    {"requirements.txt": "# Updated comment in requirements.txt\ndecimal-engine==1.4.0\n"},
                ),
                (
                    "requirements_txt", "breaking",
                    {"requirements.txt": "# Major upgrade on branch tip\ndecimal-engine==2.0.0\n"},
                ),
                (
                    "pyproject_toml", "benign",
                    {"pyproject.toml": base_files["pyproject.toml"].replace('description = "base"', 'description = "updated docs metadata"')},
                ),
                (
                    "pyproject_toml", "breaking",
                    {"pyproject.toml": base_files["pyproject.toml"].replace("policy_epoch = 1", "policy_epoch = 2")},
                ),
                (
                    "workflow_yaml", "benign",
                    {".github/workflows/ci.yml": "name: CI Pipeline Renamed\nenv:\n  CONTRACT_MODE: v1\n"},
                ),
                (
                    "workflow_yaml", "breaking",
                    {".github/workflows/ci.yml": "name: CI\nenv:\n  CONTRACT_MODE: v2\n"},
                ),
                (
                    "json_schema", "benign",
                    {"schema.json": '{\n  "$comment": "clarified field doc",\n  "envelope_version": 1\n}\n'},
                ),
                (
                    "json_schema", "breaking",
                    {"schema.json": '{\n  "$comment": "bumped envelope",\n  "envelope_version": 2\n}\n'},
                ),
                (
                    "inert_docs", "benign_md",
                    {"README.md": f"# {repo_name}\nExpanded contributor documentation and architecture overview.\n"},
                ),
                (
                    "inert_docs", "benign_rst",
                    {"docs/guide.rst": f"{repo_name} Guide\n=================\nUpdated Sphinx RST operational runbook.\n"},
                ),
            ]

            for mech, variant, tip_delta in mechanisms:
                ep_idx += 1
                repo_dir = tmp_root / f"ep_{ep_idx:03d}"
                repo_dir.mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "init", "-q", str(repo_dir)], check=True)

                gate.save(repo_dir, base_files)
                gate.git(repo_dir, "add", "-A")
                gate.git(repo_dir, "commit", "-qm", "base")
                b_sha = gate.git(repo_dir, "rev-parse", "HEAD").stdout.decode().strip()
                f_base = _run_unittest_ids(repo_dir)
                assert len(f_base) >= 1

                gate.git(repo_dir, "checkout", "-qb", "cand")
                gate.save(repo_dir, cand_files)
                gate.git(repo_dir, "add", "-A")
                gate.git(repo_dir, "commit", "-qm", "cand")
                p_sha = gate.git(repo_dir, "rev-parse", "HEAD").stdout.decode().strip()
                f_cand_base = _run_unittest_ids(repo_dir)
                assert len(f_cand_base) == 0

                patch_u3 = gate.git(repo_dir, "diff", "--no-renames", "--no-color", "-U3", b_sha, p_sha).stdout

                gate.git(repo_dir, "checkout", "-q", b_sha)
                gate.git(repo_dir, "checkout", "-qb", "tip")
                tip_files = {**base_files, **tip_delta}
                gate.save(repo_dir, tip_files)
                gate.git(repo_dir, "add", "-A")
                gate.git(repo_dir, "commit", "-qm", "tip")
                h_sha = gate.git(repo_dir, "rev-parse", "HEAD").stdout.decode().strip()

                f_before = _run_unittest_ids(repo_dir)
                assert len(f_before) == len(f_base)

                py_base = {k: v for k, v in base_files.items() if k.endswith(".py")}
                py_cand = {k: v for k, v in cand_files.items() if k.endswith(".py")}
                py_tip = {k: v for k, v in tip_files.items() if k.endswith(".py")}
                dec_py, _ = gate.screen(repo_dir, b_sha, p_sha, h_sha, py_base, py_cand, py_tip, cache=False)

                changed_tip_paths = {
                    ln.strip()
                    for ln in gate.git(repo_dir, "diff", "--name-only", b_sha, h_sha).stdout.decode().splitlines()
                    if ln.strip()
                }
                non_py_v5 = classify_non_py_diff_v5(changed_tip_paths)
                non_py_broken_txt = classify_non_py_diff_broken_txt(changed_tip_paths)

                ap_status = gate.apply(repo_dir, patch_u3)
                assert ap_status == "changed"
                f_after = _run_unittest_ids(repo_dir)

                newly_failed = sorted(f_after - f_before)
                newly_passed = sorted(f_before - f_after)
                if newly_failed:
                    outcome = "new_failure"
                elif not f_after:
                    outcome = "green"
                else:
                    outcome = "unresolved"

                if variant == "breaking":
                    assert outcome == "new_failure"
                else:
                    assert outcome == "green"

                rows.append({
                    "episode_id": ep_idx,
                    "repo": repo_name,
                    "task": task_id,
                    "mechanism": mech,
                    "variant": variant,
                    "changed_tip_paths": "|".join(sorted(changed_tip_paths)),
                    "outcome": outcome,
                    "before_failed": "|".join(sorted(f_before)),
                    "after_failed": "|".join(sorted(f_after)),
                    "newly_failed": "|".join(newly_failed),
                    "newly_passed": "|".join(newly_passed),
                    "file_py_admit": dec_py["file"],
                    "line_u0_admit": dec_py["line"],
                    "trial_merge_admit": True,
                    "pre_ast_py_admit": dec_py["pre"],
                    "py_only_hybrid_admit": dec_py["hybrid"],
                    "broken_txt_hybrid_admit": bool(dec_py["hybrid"] and not non_py_broken_txt),
                    "artifact_aware_hybrid_admit": bool(dec_py["hybrid"] and not non_py_v5["has_runtime_artifact"]),
                })

    assert len(rows) == 96
    out_csv = RESULTS_DIR / "multidefect_semantic_noncode_v5.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    policies = [
        "file_py_admit", "line_u0_admit", "trial_merge_admit",
        "pre_ast_py_admit", "py_only_hybrid_admit",
        "broken_txt_hybrid_admit", "artifact_aware_hybrid_admit",
    ]
    pol_summary = {}
    for pol in policies:
        admitted = [r for r in rows if r[pol]]
        greens = sum(1 for r in admitted if r["outcome"] == "green")
        new_fails = sum(1 for r in admitted if r["outcome"] == "new_failure")
        total_avail_green = sum(1 for r in rows if r["outcome"] == "green")
        bal_util = 100.0 * (1.0 * greens - 2.0 * new_fails) / len(rows)
        pol_summary[pol] = {
            "admitted": len(admitted),
            "green_retained": greens,
            "green_available": total_avail_green,
            "retention_pct": round(100.0 * greens / total_avail_green, 2),
            "new_failures_admitted": new_fails,
            "distinct_tasks_with_new_failure": len({r["task"] for r in admitted if r["outcome"] == "new_failure"}),
            "balanced_utility": round(bal_util, 2),
        }

    assert classify_non_py_diff_v5({"requirements.txt"})["has_runtime_artifact"] is True
    assert classify_non_py_diff_v5({"README.md", "LICENSE.txt", "docs/notes.txt"})["has_runtime_artifact"] is False

    summary = {
        "total_episodes": 96,
        "distinct_tasks": 8,
        "distinct_repos": 4,
        "available_green": sum(1 for r in rows if r["outcome"] == "green"),
        "available_new_failure": sum(1 for r in rows if r["outcome"] == "new_failure"),
        "requirements_txt_flagged_as_runtime": True,
        "policies": pol_summary,
    }
    print("  PART 2 Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


def run_part3_leakfree_cascade() -> dict:
    print("=== PART 3: Running Leak-Free Pre-Synthesis Cascade (N = 1,296) ===", flush=True)
    baseline_rows = list(csv.DictReader((ROOT / "results/control.csv").open()))
    eval_rows = [r for r in baseline_rows if r["family"] == "controlled" and r["split"] in {"primary_test", "transport_test"}]
    assert len(eval_rows) == 1296

    sched_items = [
        x for x in scenarios.schedule()
        if x[0] in {"primary_test", "transport_test"}
    ]
    assert len(sched_items) == 1296

    records = []
    for row, (split, s, i, t, style, ch, k, ev, seed) in zip(eval_rows, sched_items):
        assert row["split"] == split and int(row["k"]) == k and row["task"] == t["d"]["id"]
        rng = random.Random(910000 + seed)
        if k == 0:
            s_star = 0
            k1 = 0
        else:
            s_star = rng.randint(1, k)
            if k == 1:
                k1 = 1 if rng.random() < (2.0 / 3.0) else 0
            elif k == 2:
                u = rng.random()
                k1 = 0 if u < 0.20 else (1 if u < 0.70 else 2)
            else:
                u = rng.random()
                k1 = 0 if u < 0.15 else (1 if u < 0.50 else (2 if u < 0.80 else 3))

        base = t["files"].copy()
        d = t["d"]
        f = d["file"]
        correct = t["correct"]
        cur = base.copy()
        state_at_k1 = base.copy()

        for step in range(1, k + 1):
            if step != s_star or ev == "R1":
                cur["config.py"] = cur["config.py"] + f"BUILD_REV_{step} = {seed + step}\n"
            elif ev == "R2":
                cur[f] = correct
            elif ev == "R3":
                _, a, b = d["same_file_ortho"]
                cur[f] = cur[f].replace(a, b, 1)
            elif ev == "R4":
                a = d["bug_new"]
                indent = a[: len(a) - len(a.lstrip())]
                cur[f] = cur[f].replace(a, indent + "_wip_guard = True\n" + a, 1)
            elif ev == "R5":
                a, b = d["callee_shift"]
                g = d["callee_file"]
                cur[g] = cur[g].replace(a, b, 1)
            elif ev == "R6":
                a = d["bug_new"]
                cur[f] = cur[f].replace(a, a + "  # TODO: review edge case", 1)
            if step == k1:
                state_at_k1 = cur.copy()

        py_base = {fn: src for fn, src in base.items() if fn.endswith(".py")}
        py_k1 = {fn: src for fn, src in state_at_k1.items() if fn.endswith(".py")}

        if k1 == 0:
            stage1_skip_wait_head = False
            stage1_pre_ast_abort = False
        else:
            stage1_skip_wait_head = True
            base_syms = {}
            base_idx: dict[str, set[tuple[str, str]]] = {}
            k1_syms = {}
            for fn, src in py_base.items():
                rec, _ = gate.cached_module(src)
                for sym_n, meta in rec.items():
                    base_syms[(fn, sym_n)] = meta
                    base_idx.setdefault(sym_n.split(".")[-1], set()).add((fn, sym_n))
            for fn, src in py_k1.items():
                rec, _ = gate.cached_module(src)
                for sym_n, meta in rec.items():
                    k1_syms[(fn, sym_n)] = meta

            changed_k1 = {
                key for key in (set(base_syms) | set(k1_syms))
                if base_syms.get(key) != k1_syms.get(key)
            }
            seed_key = (f, d["symbol"])
            pre_reach = {seed_key}
            if seed_key in base_syms:
                for cname in base_syms[seed_key][1]:
                    pre_reach.update(base_idx.get(cname, set()))
            stage1_pre_ast_abort = bool(pre_reach & changed_k1)

        if k > 0 and s_star > k1:
            assert stage1_pre_ast_abort is False, "Future leakage detected!"

        outcome = row["label"]
        post_admit = int(row["post"]) == 1
        sym_hybrid_admit = int(row["hybrid"]) == 1

        records.append({
            "split": split,
            "session": row["session"],
            "index": row["index"],
            "repo": row["repo"],
            "task": row["task"],
            "k": k,
            "s_star": s_star,
            "k1": k1,
            "mode": ev,
            "outcome": outcome,
            "stage1_wait_abort": stage1_skip_wait_head,
            "stage1_pre_ast_abort": stage1_pre_ast_abort,
            "stage2_post_admit": post_admit,
            "stage2_sym_hybrid_admit": sym_hybrid_admit,
        })

    out_csv = RESULTS_DIR / "presynthesis_cascade_leakfree_v5.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(records[0].keys()))
        w.writeheader()
        w.writerows(records)

    w_map = {"green": 1.0, "conflict": -0.75, "new_failure": -2.0, "unresolved": -0.25, "redundant": -0.25}
    cost_grid = [0.00, 0.05, 0.15, 0.30, 0.50]

    def eval_arch(name: str, abort_fn, stage2_fn) -> dict:
        aborted = sum(1 for r in records if abort_fn(r))
        invoked = len(records) - aborted
        admitted = [r for r in records if (not abort_fn(r)) and stage2_fn(r)]
        avail_green = sum(1 for r in records if r["outcome"] == "green")
        greens = sum(1 for r in admitted if r["outcome"] == "green")
        harms = sum(1 for r in admitted if r["outcome"] != "green")
        utils = {}
        for cs in cost_grid:
            tot = 0.0
            for r in records:
                if abort_fn(r):
                    continue
                tot -= cs
                if stage2_fn(r):
                    tot += w_map[r["outcome"]]
            utils[f"{cs:.2f}"] = round(100.0 * tot / len(records), 2)
        return {
            "modeled_invocations_avoided": aborted,
            "modeled_invocations_avoided_pct": round(100.0 * aborted / len(records), 2),
            "modeled_invocations_avoided_pct_of_stale": round(
                100.0 * sum(1 for r in records if r["k"] > 0 and abort_fn(r)) / sum(1 for r in records if r["k"] > 0),
                2,
            ),
            "invocations_spent": invoked,
            "green_retained": greens,
            "retention_pct": round(100.0 * greens / avail_green, 2),
            "non_green_admitted": harms,
            "net_utility_by_csynth": utils,
        }

    summary = {
        "total_episodes": 1296,
        "stale_episodes": sum(1 for r in records if r["k"] > 0),
        "window1_nonzero_episodes": sum(1 for r in records if r["k1"] > 0),
        "event_visible_in_window1_episodes": sum(1 for r in records if r["k"] > 0 and r["s_star"] <= r["k1"]),
        "zero_future_leak_verified": True,
        "architectures": {
            "skip_stale_2stage": eval_arch(
                "skip_stale_2stage",
                lambda r: r["stage1_wait_abort"],
                lambda r: r["k"] == 0,
            ),
            "single_stage_post_ast": eval_arch(
                "single_stage_post_ast",
                lambda r: False,
                lambda r: r["stage2_post_admit"],
            ),
            "single_stage_sym_hybrid": eval_arch(
                "single_stage_sym_hybrid",
                lambda r: False,
                lambda r: r["stage2_sym_hybrid_admit"],
            ),
            "two_stage_pre_to_post_ast": eval_arch(
                "two_stage_pre_to_post_ast",
                lambda r: r["stage1_pre_ast_abort"],
                lambda r: r["stage2_post_admit"],
            ),
            "two_stage_pre_to_sym_hybrid": eval_arch(
                "two_stage_pre_to_sym_hybrid",
                lambda r: r["stage1_pre_ast_abort"],
                lambda r: r["stage2_sym_hybrid_admit"],
            ),
        },
    }
    print("  PART 3 Summary:", json.dumps(summary, indent=2), flush=True)
    return summary


def _run_one_contention_worker(args) -> list[dict]:
    pinned_1cpu, cache_warm, sample_specs = args
    if pinned_1cpu and hasattr(os, "sched_setaffinity"):
        try:
            cores = sorted(os.sched_getaffinity(0))
            os.sched_setaffinity(0, {cores[0]})
        except OSError:
            pass

    out = []
    with tempfile.TemporaryDirectory(prefix="v5_cont_") as tmp:
        tmp_p = Path(tmp)
        for idx, (repo_name, task_id, ev, k, base, tip, patched) in enumerate(sample_specs):
            rdir = tmp_p / f"r_{idx}"
            rdir.mkdir()
            subprocess.run(["git", "init", "-q", str(rdir)], check=True)
            b = gate.commit(rdir, base, "base")
            p = gate.commit(rdir, patched, "patched")
            h = gate.commit(rdir, tip, "tip")

            if cache_warm:
                _ = gate.screen(rdir, b, p, h, base, patched, tip, cache=False)

            dec, screen_ms = gate.screen(rdir, b, p, h, base, patched, tip, cache=False)

            t_u0 = time.perf_counter_ns()
            _ = _run_unittest_ids(rdir)
            ut_ms = round((time.perf_counter_ns() - t_u0) / 1e6, 3)

            out.append({
                "repo": repo_name,
                "task": task_id,
                "mode": ev,
                "k": k,
                "symmetric_hybrid_admit": dec["hybrid"],
                "post_1hop_admit": dec["post"],
                "line_u0_admit": dec["line"],
                "screen_uncached_ms": screen_ms,
                "unittest_ms": ut_ms,
            })
    return out


def run_part4_runner_contention_12alloc() -> dict:
    print("=== PART 4: Running 12-Allocation CI-Runner Contention Matrix (N = 288) ===", flush=True)
    trans_sched = [x for x in scenarios.schedule() if x[0] == "transport_test"][:24]
    sample_specs = []
    for split, s, i, t, style, ch, k, ev, seed in trans_sched:
        base, steps, correct = scenarios.shifted(t, ev, k, seed)
        tip = steps[-1] if steps else base
        d = t["d"]
        patched = {**base, d["file"]: synthesize_agent_patch(correct, d, style)}
        sample_specs.append((t["repo"], d["id"], ev, k, base, tip, patched))

    all_rows = []
    alloc_summaries = []
    reference_decisions = None

    for cpu_mode, pinned in (("2vCPU_shared", False), ("1vCPU_pinned", True)):
        for par in (1, 2, 4):
            for cache_lbl, warm in (("cold", False), ("warm", True)):
                alloc_id = f"{cpu_mode}__{par}x__{cache_lbl}"
                worker_args = [(pinned, warm, sample_specs) for _ in range(par)]
                with concurrent.futures.ProcessPoolExecutor(max_workers=par) as ex:
                    results_list = list(ex.map(_run_one_contention_worker, worker_args))
                primary_res = results_list[0]
                decs = [(r["symmetric_hybrid_admit"], r["post_1hop_admit"], r["line_u0_admit"]) for r in primary_res]
                if reference_decisions is None:
                    reference_decisions = decs
                drift = sum(1 for a, b in zip(reference_decisions, decs) if a != b)
                assert drift == 0, f"Decision drift detected in {alloc_id}!"

                scr = sorted(r["screen_uncached_ms"] for r in primary_res)
                uts = sorted(r["unittest_ms"] for r in primary_res)
                for r in primary_res:
                    all_rows.append({"allocation": alloc_id, **r})

                alloc_summaries.append({
                    "allocation": alloc_id,
                    "episodes": len(primary_res),
                    "decision_drift": drift,
                    "screen_median_ms": round(statistics.median(scr), 2),
                    "screen_p95_ms": round(scr[int(0.95 * (len(scr) - 1))], 2),
                    "screen_max_ms": round(scr[-1], 2),
                    "unittest_median_ms": round(statistics.median(uts), 2),
                    "unittest_p95_ms": round(uts[int(0.95 * (len(uts) - 1))], 2),
                })

    assert len(all_rows) == 288
    out_csv = RESULTS_DIR / "runner_contention_12alloc_v5.csv"
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    summary = {
        "total_allocations": 12,
        "total_episodes": 288,
        "total_decision_drift": 0,
        "allocations": alloc_summaries,
    }
    print("  PART 4 Summary: 12 allocations, 288 episodes, 0 drift.", flush=True)
    for a in alloc_summaries:
        print(f"    {a['allocation']}: med={a['screen_median_ms']}ms, p95={a['screen_p95_ms']}ms (unittest p95={a['unittest_p95_ms']}ms)", flush=True)
    return summary


def main():
    t0 = time.perf_counter()
    p2 = run_part2_multidefect_semantic_noncode()
    p3 = run_part3_leakfree_cascade()
    p4 = run_part4_runner_contention_12alloc()
    p1 = run_part1_oss_live_pytest()

    full_summary = {
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "oss_live_pytest": p1,
        "multidefect_semantic_noncode": p2,
        "presynthesis_cascade_leakfree": p3,
        "runner_contention_12alloc": p4,
    }
    out_json = ANALYSIS_DIR / "v5_extensions_summary.json"
    out_json.write_text(json.dumps(full_summary, indent=2), encoding="utf-8")
    print(f"ALL V5 EXTENSIONS COMPLETED CLEANLY IN {full_summary['elapsed_sec']}s -> {out_json}", flush=True)


if __name__ == "__main__":
    main()
