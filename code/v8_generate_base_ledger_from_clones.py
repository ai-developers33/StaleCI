#!/usr/bin/env python3
"""
Stage `stale_ci_v8/` from `stale_ci_v7/` and execute the complete P0 + P1 executable audits:
  1. Full JUnitXML node-ID set & per-test outcome audit across all 12 repositories
     (181 core triples + 899 untouched triples + 182 paired cross-module runs), archiving:
       - `results/pytest_tree_runs_v8.json.gz`: deduplicated per-(repo, tree_sha) executed IDs,
         skipped IDs, assertion-failure IDs, setup/collection-error IDs, exit codes, exclusions,
         and environment digest.
       - `results/oss_test_id_audit_v8.csv`: per-triple exact `same_nonempty_id_set`,
         `strict_id_verified_fix`, `strict_id_failing_entry`, and `audit_category`.
       - `results/paired_edits_test_id_audit_v8.csv`: per-paired-edit exact ID-set audit PLUS
         static AST call-mechanism classification (`direct_fn_call`, `direct_attr_call`, or
         `constructor_name_match_only`).
  2. Automatic visible failure-traceback localization audit across all 24 base tasks and
     1,296 two-stage pre-synthesis cascade episodes (`results/traceback_localization_audit_v8.csv`),
     comparing real parsed tracebacks against simulated oracle symbol localization.
  3. Exact paired patch-cluster (`random.Random(61026)`, 10,000 draws, indices 250 & 9749) and
     exploratory project-cluster bootstrap intervals (`analysis/v8_audit_summary.json` and
     `analysis/v8_tables/*.csv`).
"""
from __future__ import annotations

import ast
import concurrent.futures
import csv
import gzip
import hashlib
import json
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

ARCHIVE_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = ARCHIVE_ROOT
ROOT = ARCHIVE_ROOT
CORE_CLONES = ARCHIVE_ROOT / "clones"
UNTOUCHED_CLONES = ARCHIVE_ROOT / "clones"

EXPECTED_GATE_SHA256 = "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a"
EXPECTED_FROZEN_V6_SHA256 = "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b"


def _resolve_clone_dir(clones_base: Path, slug: str, clone_kind: str) -> Path:
    for cand in [clones_base / slug, clones_base / "oss_repos" / slug, clones_base / "untouched_oss_clones" / slug]:
        if (cand / ".git").exists() or cand.is_dir():
            return cand
    raise FileNotFoundError(f"Missing required local Git clone for '{slug}' under --clones-dir={clones_base}")


def stage_v8(src_root: Path, out_root: Path) -> None:
    if out_root.resolve() == src_root.resolve() or out_root.resolve() == ARCHIVE_ROOT.resolve():
        raise SystemExit('ERROR: --out-root must be separate from read-only --src-root / archive root.')
    if out_root.exists() and any(out_root.iterdir()):
        raise SystemExit(f"ERROR: Refusing to modify non-empty --out-root '{out_root}'. Supply a fresh output directory.")
    shutil.copytree(
        src_root,
        out_root,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "spe_stale_ci_manuscript_v*"),
    )
    (out_root / "analysis" / "v8_tables").mkdir(parents=True, exist_ok=True)
    print(f"Staged clean V8 workspace at {out_root}.", flush=True)


CORE_SPECS = {
    "pallets/click": {"slug": "click", "pkg_rel": "src/click", "test_rel": "tests", "clone_base": "core"},
    "psf/requests": {"slug": "requests", "pkg_rel": "src/requests", "test_rel": "tests", "clone_base": "core"},
    "pallets/flask": {"slug": "flask", "pkg_rel": "src/flask", "test_rel": "tests", "clone_base": "core"},
}

UNTOUCHED_SPECS = {
    "pytest-dev/pluggy": {"slug": "pluggy", "pkg_rel": "src/pluggy", "test_rel": "testing", "clone_base": "untouched"},
    "hukkin/tomli": {"slug": "tomli", "pkg_rel": "src/tomli", "test_rel": "tests", "clone_base": "untouched"},
    "kjd/idna": {"slug": "idna", "pkg_rel": "idna", "test_rel": "tests", "clone_base": "untouched"},
    "pallets/itsdangerous": {"slug": "itsdangerous", "pkg_rel": "src/itsdangerous", "test_rel": "tests", "clone_base": "untouched"},
    "pallets-eco/blinker": {"slug": "blinker", "pkg_rel": "src/blinker", "test_rel": "tests", "clone_base": "untouched"},
    "marshmallow-code/marshmallow": {"slug": "marshmallow", "pkg_rel": "src/marshmallow", "test_rel": "tests", "clone_base": "untouched"},
    "pallets/jinja": {"slug": "jinja", "pkg_rel": "src/jinja2", "test_rel": "tests", "clone_base": "untouched"},
    "jpadilla/pyjwt": {"slug": "pyjwt", "pkg_rel": "jwt", "test_rel": "tests", "clone_base": "untouched"},
    "jawah/charset_normalizer": {"slug": "charset_normalizer", "pkg_rel": "src/charset_normalizer", "test_rel": "tests", "clone_base": "untouched"},
}

ALL_SPECS = {**CORE_SPECS, **UNTOUCHED_SPECS}


def _snap_pkg_py(root: Path, pkg_rel: str) -> dict[str, str]:
    pkg_dir = root / pkg_rel
    out = {}
    if pkg_dir.exists():
        for p in sorted(pkg_dir.rglob("*.py")):
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return out


def _reset_pkg_py_only(work: Path, pkg_rel: str, target_py_snap: dict[str, str]) -> None:
    current_py = _snap_pkg_py(work, pkg_rel)
    for rel_p in set(current_py.keys()) - set(target_py_snap.keys()):
        (work / rel_p).unlink()
    for rel_p, content in target_py_snap.items():
        dst = work / rel_p
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")


def _build_pytest_cmd(repo_name: str, spec: dict, work_dir: Path, xml_path: Path) -> tuple[list[str], dict[str, str], str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable, "-B", "-m", "pytest"]
    desc: list[str] = []

    if spec["clone_base"] == "core":
        env["PYTHONPATH"] = str(work_dir / "src")
        cmd.extend(["-p", "no:anyio", "-W", "default", "-q", "--tb=no", f"--junitxml={xml_path}"])
        if repo_name == "pallets/click":
            for ig in ["tests/typing", "tests/unit", "tests/test_abort_interrupt.py", "tests/test_termui.py", "tests/test_options.py"]:
                if (work_dir / ig).exists():
                    cmd.append(f"--ignore={ig}")
                    desc.append(f"ignore:{ig}")
            cmd.extend(["-k", "not test_expand_args", "tests"])
            desc.append("k:not test_expand_args")
        elif repo_name == "psf/requests":
            for ig in ["tests/test_requests.py", "tests/test_testserver.py", "tests/test_lowlevel.py"]:
                if (work_dir / ig).exists():
                    cmd.append(f"--ignore={ig}")
                    desc.append(f"ignore:{ig}")
            cmd.append("tests")
        elif repo_name == "pallets/flask":
            cmd.extend(["-k", "not test_get_version", "tests"])
            desc.append("k:not test_get_version")
        return cmd, env, (";".join(desc) if desc else "none")

    # Untouched 9 repos: exact same command & PYTHONPATH as v7_large_untouched_prospective.py
    py_paths = []
    if (work_dir / "src").exists():
        py_paths.append(str(work_dir / "src"))
    py_paths.append(str(work_dir))
    if repo_name == "pallets/itsdangerous":
        py_paths.append(str(work_dir / "tests"))
    env["PYTHONPATH"] = ":".join(py_paths)

    use_null_cfg = False
    extra: list[str] = []
    if repo_name == "marshmallow-code/marshmallow":
        if (work_dir / "tests/mypy_test_cases").exists():
            extra.append("--ignore=tests/mypy_test_cases")
            desc.append("ignore:tests/mypy_test_cases")
    elif repo_name == "kjd/idna":
        for ig in ["tests/test_idna_properties.py", "tests/test_idna_uts46.py"]:
            if (work_dir / ig).exists():
                extra.append(f"--ignore={ig}")
                desc.append(f"ignore:{ig}")
    elif repo_name == "pallets/itsdangerous":
        for ig in ["tests/test_itsdangerous/test_timed.py", "tests/test_itsdangerous/test_url_safe.py"]:
            if (work_dir / ig).exists():
                extra.append(f"--ignore={ig}")
                desc.append(f"ignore:{ig}")
    elif repo_name == "pallets-eco/blinker":
        use_null_cfg = True
        if (work_dir / "tests/test_async.py").exists():
            extra.append("--ignore=tests/test_async.py")
            desc.append("ignore:tests/test_async.py")
        extra.extend(["-k", "not async"])
        desc.append("k:not async")
    elif repo_name == "jpadilla/pyjwt":
        use_null_cfg = True
        if (work_dir / "tests/test_jwks_client.py").exists():
            extra.append("--ignore=tests/test_jwks_client.py")
            desc.append("ignore:tests/test_jwks_client.py")
    elif repo_name in {"pytest-dev/pluggy", "hukkin/tomli", "jawah/charset_normalizer", "pallets/jinja"}:
        use_null_cfg = True

    if use_null_cfg:
        cmd.extend(["-c", "/dev/null"])
        desc.append("null_cfg")
    cmd.extend(["-p", "no:anyio", "-W", "default", "-q", "--tb=no", f"--junitxml={xml_path}", *extra, spec["test_rel"]])
    return cmd, env, (";".join(desc) if desc else "none")


def _run_pytest_full_ids(repo_name: str, spec: dict, work_dir: Path, xml_path: Path) -> dict:
    if xml_path.exists():
        xml_path.unlink()
    cmd, env, excl_desc = _build_pytest_cmd(repo_name, spec, work_dir, xml_path)
    timeout_s = 30 if spec["clone_base"] == "core" else 25
    t0 = time.perf_counter()
    try:
        res = subprocess.run(cmd, cwd=str(work_dir), env=env, input="", capture_output=True, text=True, timeout=timeout_s)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    except subprocess.TimeoutExpired:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "exit_code": 124,
            "error_status": f"timeout_{timeout_s}s",
            "total_xml_cases": 0,
            "executed_ids": [],
            "skipped_ids": [],
            "failed_call_ids": [],
            "setup_or_error_ids": [],
            "duplicate_ids": [],
            "exclusions": excl_desc,
            "elapsed_ms": dt_ms,
            "stderr_head": "TIMEOUT",
        }

    executed_ids: list[str] = []
    skipped_ids: list[str] = []
    failed_call_ids: list[str] = []
    setup_or_error_ids: list[str] = []
    seen_all: Counter = Counter()
    total_xml = 0
    err_status = "none"

    if xml_path.exists():
        try:
            tree = ET.parse(xml_path)
            for tc in tree.iter("testcase"):
                total_xml += 1
                cid = f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}"
                seen_all[cid] += 1
                if seen_all[cid] > 1:
                    cid = f"{cid}#{seen_all[cid]}"
                is_skip = tc.find("skipped") is not None
                is_fail = tc.find("failure") is not None
                is_err = tc.find("error") is not None
                if is_skip and not is_fail and not is_err:
                    skipped_ids.append(cid)
                else:
                    executed_ids.append(cid)
                    if is_fail:
                        failed_call_ids.append(cid)
                    if is_err:
                        setup_or_error_ids.append(cid)
        except ET.ParseError:
            err_status = "xml_parse_error"

    dups = sorted(k for k, cnt in seen_all.items() if cnt > 1)
    if res.returncode == 2 or (res.returncode != 0 and not failed_call_ids and not setup_or_error_ids):
        err_status = f"collection_or_exit_{res.returncode}"
    elif setup_or_error_ids:
        err_status = "setup_or_collection_testcase_error"
    elif total_xml == 0:
        err_status = f"empty_collection_exit_{res.returncode}"

    return {
        "exit_code": int(res.returncode),
        "error_status": err_status,
        "total_xml_cases": total_xml,
        "executed_ids": sorted(executed_ids),
        "skipped_ids": sorted(skipped_ids),
        "failed_call_ids": sorted(failed_call_ids),
        "setup_or_error_ids": sorted(setup_or_error_ids),
        "duplicate_ids": dups,
        "exclusions": excl_desc,
        "elapsed_ms": dt_ms,
        "stderr_head": (res.stderr or res.stdout or "").strip().splitlines()[-1][:160] if (res.returncode != 0 and total_xml <= 1) else "",
    }


def _audit_one_repo(args) -> dict:
    repo_name, triples, paired_rows = args
    spec = ALL_SPECS[repo_name]
    slug = spec["slug"]
    pkg_rel = spec["pkg_rel"]
    clone_dir = _resolve_clone_dir(CORE_CLONES, slug, spec["clone_base"])

    sys.path.insert(0, str(ROOT / "code"))
    import gate
    import frozen_policies_v6 as fp6

    t0 = time.perf_counter()
    tree_ledger: dict[str, dict] = {}
    triple_audits: list[dict] = []
    paired_audits: list[dict] = []

    needed_revs = set()
    for r in triples:
        if r["rebuild_stage"] in {"changed", "noop"}:
            needed_revs.update([r["base"], r["patch"], r["later"]])
    for r in paired_rows:
        needed_revs.update([r["base"], r["patch"]])

    with tempfile.TemporaryDirectory(prefix=f"v8_id_{slug}_") as tmp:
        tmp_p = Path(tmp)
        work = tmp_p / "work"
        srepo = tmp_p / "srepo"
        xml_p = tmp_p / "junit.xml"
        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        commit_snaps: dict[str, dict[str, str]] = {}
        for rev in sorted(needed_revs):
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            commit_snaps[rev] = _snap_pkg_py(work, pkg_rel)

        def eval_current_worktree() -> str:
            if xml_p.exists():
                xml_p.unlink()
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if t_sha not in tree_ledger:
                info = _run_pytest_full_ids(repo_name, spec, work, xml_p)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                tree_ledger[t_sha] = info
            return t_sha

        for r in triples:
            row_id = r["row_id"]
            reb = r["rebuild_stage"]
            cand = r["candidate_stage"]
            eq_lat = str(r["equals_later"]) in {"True", "1", "true"}

            if reb not in {"changed", "noop"} or cand not in {"changed", "noop"}:
                cat = f"stage1_{reb}" if reb not in {"changed", "noop"} else f"stage2_{cand}"
                triple_audits.append({
                    "row_id": row_id,
                    "panel": "core_3repo" if spec["clone_base"] == "core" else "holdout_9repo",
                    "repo": repo_name,
                    "base": r["base"],
                    "patch": r["patch"],
                    "later": r["later"],
                    "lag": int(r["lag"]),
                    "rebuild_stage": reb,
                    "candidate_stage": cand,
                    "equals_later": eq_lat,
                    "before_tree_sha": "",
                    "after_tree_sha": "",
                    "total_xml_before": 0,
                    "total_xml_after": 0,
                    "executed_before": 0,
                    "executed_after": 0,
                    "same_all_xml_ids": False,
                    "same_executed_nonempty_ids": False,
                    "exit_before": -1,
                    "exit_after": -1,
                    "failed_call_before": 0,
                    "failed_call_after": 0,
                    "setup_error_before": 0,
                    "setup_error_after": 0,
                    "newly_failed_exact_ids": 0,
                    "newly_fixed_exact_ids": 0,
                    "v7_reported_fix": False,
                    "strict_id_failing_entry": False,
                    "strict_id_verified_fix": False,
                    "audit_category": cat,
                    "file_admit": str(r["file_admit"]) in {"True", "1"},
                    "line_admit": str(r["line_admit"]) in {"True", "1"},
                    "line_imports_admit": str(r["line_imports_admit"]) in {"True", "1"},
                    "symmetric_hybrid_admit": str(r["symmetric_hybrid_admit"]) in {"True", "1"},
                    "strict_admit": str(r["strict_admit"]) in {"True", "1"},
                    "method_only_exploratory": str(r.get("method_only_hybrid_exploratory", "False")) in {"True", "1"},
                })
                continue

            b_sha, p_sha, l_sha = r["base"], r["patch"], r["later"]
            s_base, s_patch, s_later = commit_snaps[b_sha], commit_snaps[p_sha], commit_snaps[l_sha]
            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            u_ref = gate.commit(srepo, s_later, "l")
            p_diff = gate.diff(srepo, b_ref, p_ref, 3)
            d_int = gate.diff(srepo, p_ref, u_ref, 3)

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", l_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            _reset_pkg_py_only(work, pkg_rel, s_base)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_b"], check=True)
            w_reb = gate.apply(work, d_int)
            assert w_reb in {"changed", "noop"}
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_h"], check=True)
            bef_t = eval_current_worktree()

            w_cand = gate.apply(work, p_diff)
            assert w_cand in {"changed", "noop"}
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_hp"], check=True)
            aft_t = eval_current_worktree()

            bi = tree_ledger[bef_t]
            ai = tree_ledger[aft_t]

            b_all = set(bi["executed_ids"]) | set(bi["skipped_ids"])
            a_all = set(ai["executed_ids"]) | set(ai["skipped_ids"])
            b_exec = set(bi["executed_ids"])
            a_exec = set(ai["executed_ids"])
            same_all = (b_all == a_all and len(b_all) > 0)
            same_exec = (b_exec == a_exec and len(b_exec) > 0)

            b_fail = set(bi["failed_call_ids"])
            a_fail = set(ai["failed_call_ids"])
            b_err = set(bi["setup_or_error_ids"])
            a_err = set(ai["setup_or_error_ids"])

            new_fail_exact = len((a_fail | a_err) - (b_fail | b_err)) if same_exec else 0
            new_fix_exact = len(b_fail - a_fail) if same_exec else 0
            v7_fix = (r["transition"] == "nonpass_to_pass")

            # Strict §3.1 criterion:
            # 1) Exact source match (and non-noop rebuild for panel consistency: reb=='changed', cand=='changed', eq_lat==True)
            # 2) Non-empty identical executed test ID sets before and after (and identical full collected XML ID sets)
            # 3) Genuine test assertion failure before (exit_before == 1, failed_call_before > 0, setup_error_before == 0, error_status == 'none')
            # 4) Clean pass or normal test failure after (exit_after in {0, 1}, setup_error_after == 0, error_status == 'none')
            exact_tree = (reb == "changed" and cand == "changed" and eq_lat)
            strict_entry = (
                exact_tree
                and same_exec
                and same_all
                and bi["exit_code"] == 1
                and bi["error_status"] == "none"
                and len(b_fail) > 0
                and len(b_err) == 0
                and ai["exit_code"] in {0, 1}
                and ai["error_status"] == "none"
                and len(a_err) == 0
            )
            strict_fix = bool(strict_entry and ai["exit_code"] == 0 and len(a_fail) == 0)

            if not exact_tree:
                cat = "rebuild_noop_nonexact" if reb == "noop" else "tree_mismatch_vs_later"
            elif bi["total_xml_cases"] == 0 and ai["total_xml_cases"] == 0:
                cat = "empty_collection_both"
            elif bi["exit_code"] == 2 and ai["exit_code"] == 2:
                cat = "collection_exit2_both"
            elif not same_exec or not same_all:
                if bi["exit_code"] == 2 and ai["exit_code"] == 0:
                    cat = "collection_error_repaired_id_mismatch"
                elif len(b_all) == len(a_all):
                    cat = "same_count_different_test_ids"
                else:
                    cat = "test_id_count_mismatch"
            elif bi["error_status"] != "none" or ai["error_status"] != "none" or len(b_err) > 0 or len(a_err) > 0:
                cat = "setup_or_collection_error"
            elif bi["exit_code"] == 0 and ai["exit_code"] == 0:
                cat = "strict_id_pass_to_pass"
            elif strict_fix:
                cat = "strict_id_verified_fix"
            elif strict_entry and ai["exit_code"] == 1:
                cat = "strict_id_still_failing"
            else:
                cat = f"other_exit_{bi['exit_code']}_to_{ai['exit_code']}"

            triple_audits.append({
                "row_id": row_id,
                "panel": "core_3repo" if spec["clone_base"] == "core" else "holdout_9repo",
                "repo": repo_name,
                "base": b_sha,
                "patch": p_sha,
                "later": l_sha,
                "lag": int(r["lag"]),
                "rebuild_stage": reb,
                "candidate_stage": cand,
                "equals_later": eq_lat,
                "before_tree_sha": bef_t,
                "after_tree_sha": aft_t,
                "total_xml_before": bi["total_xml_cases"],
                "total_xml_after": ai["total_xml_cases"],
                "executed_before": len(b_exec),
                "executed_after": len(a_exec),
                "same_all_xml_ids": same_all,
                "same_executed_nonempty_ids": same_exec,
                "exit_before": bi["exit_code"],
                "exit_after": ai["exit_code"],
                "failed_call_before": len(b_fail),
                "failed_call_after": len(a_fail),
                "setup_error_before": len(b_err),
                "setup_error_after": len(a_err),
                "newly_failed_exact_ids": new_fail_exact,
                "newly_fixed_exact_ids": new_fix_exact,
                "v7_reported_fix": v7_fix,
                "strict_id_failing_entry": strict_entry,
                "strict_id_verified_fix": strict_fix,
                "audit_category": cat,
                "file_admit": str(r["file_admit"]) in {"True", "1"},
                "line_admit": str(r["line_admit"]) in {"True", "1"},
                "line_imports_admit": str(r["line_imports_admit"]) in {"True", "1"},
                "symmetric_hybrid_admit": str(r["symmetric_hybrid_admit"]) in {"True", "1"},
                "strict_admit": str(r["strict_admit"]) in {"True", "1"},
                "method_only_exploratory": str(r.get("method_only_hybrid_exploratory", "False")) in {"True", "1"},
            })

        # Audit paired cross-module runs for untouched repos (exact ID sets + static selection reason)
        for pr in paired_rows:
            p0, pat_sha = pr["base"], pr["patch"]
            patched_file = pr["patched_file"]
            target_mod = pr["imported_module"]
            s_base = commit_snaps[p0]
            s_patch = commit_snaps[pat_sha]

            p_defs, _ = gate.module(s_patch[patched_file])
            b_defs, _ = gate.module(s_base[patched_file])
            all_called = set()
            for _, (_, cset, _) in p_defs.items():
                all_called |= cset
            seed_defs = {k for k in (set(b_defs) | set(p_defs)) if b_defs.get(k, (None,))[0] != p_defs.get(k, (None,))[0]}
            seed_called = set()
            for sk in seed_defs:
                if sk in p_defs:
                    seed_called |= p_defs[sk][1]
                if sk in b_defs:
                    seed_called |= b_defs[sk][1]

            mtree = ast.parse(s_base[target_mod])
            target_fn_node = None
            enclosing_cls = None
            selection_reason = "unknown"
            for node in mtree.body:
                if isinstance(node, ast.FunctionDef) and node.name in all_called:
                    target_fn_node = node
                    selection_reason = "seed_direct_fn_call" if node.name in seed_called else "nonseed_file_fn_call"
                    break
                elif isinstance(node, ast.ClassDef):
                    for subn in node.body:
                        if isinstance(subn, ast.FunctionDef) and (subn.name in all_called or node.name in all_called):
                            target_fn_node = subn
                            enclosing_cls = node.name
                            if subn.name in seed_called:
                                selection_reason = "seed_direct_method_call"
                            elif node.name in seed_called:
                                selection_reason = "seed_constructor_match_uncalled_method"
                            elif subn.name in all_called:
                                selection_reason = "nonseed_file_method_call"
                            else:
                                selection_reason = "nonseed_file_constructor_match_uncalled_method"
                            break
                    if target_fn_node is not None:
                        break

            assert target_fn_node is not None
            if pr["edit_kind"] == "unused_helper":
                msrc = s_base[target_mod].rstrip() + "\n\ndef _untouched_v7_unused_helper(x=None):\n    return x\n"
            else:
                src_lines = s_base[target_mod].splitlines(keepends=True)
                b_idx = target_fn_node.body[0].lineno - 1
                if (
                    isinstance(target_fn_node.body[0], ast.Expr)
                    and isinstance(getattr(target_fn_node.body[0], "value", None), ast.Constant)
                    and isinstance(target_fn_node.body[0].value.value, str)
                    and len(target_fn_node.body) > 1
                ):
                    b_idx = target_fn_node.body[1].lineno - 1
                raw_ln = src_lines[b_idx]
                indent = raw_ln[: len(raw_ln) - len(raw_ln.lstrip())]
                brk_lines = list(src_lines)
                brk_lines.insert(b_idx, f"{indent}raise RuntimeError('concurrent imported contract break')\n")
                msrc = "".join(brk_lines)

            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            cand_u3 = gate.diff(srepo, b_ref, p_ref, 3)
            s_tip = {**s_base, target_mod: msrc}

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", pat_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            _reset_pkg_py_only(work, pkg_rel, s_tip)
            bef_t = eval_current_worktree()
            ap_st = gate.apply(work, cand_u3)
            assert ap_st == "changed"
            aft_t = eval_current_worktree()

            bi = tree_ledger[bef_t]
            ai = tree_ledger[aft_t]
            b_exec = set(bi["executed_ids"])
            a_exec = set(ai["executed_ids"])
            b_all = b_exec | set(bi["skipped_ids"])
            a_all = a_exec | set(ai["skipped_ids"])
            same_exec = (b_exec == a_exec and len(b_exec) > 0 and b_all == a_all)
            b_bad = set(bi["failed_call_ids"]) | set(bi["setup_or_error_ids"])
            a_bad = set(ai["failed_call_ids"]) | set(ai["setup_or_error_ids"])
            new_bad_ids = sorted(a_bad - b_bad) if same_exec else []

            if not same_exec:
                p_status = "empty_collection_or_id_mismatch"
            elif ai["exit_code"] == 0 and not a_bad:
                p_status = "strict_id_passed_after"
            elif len(new_bad_ids) > 0:
                p_status = "strict_id_newly_failed_test"
            else:
                p_status = "strict_id_nonpassing_no_new_id"

            paired_audits.append({
                "pair_row_id": pr["pair_row_id"],
                "repo": repo_name,
                "base": p0,
                "patch": pat_sha,
                "patched_file": patched_file,
                "imported_module": target_mod,
                "enclosing_class": enclosing_cls or "",
                "mutated_function": target_fn_node.name,
                "selection_mechanism": selection_reason,
                "edit_kind": pr["edit_kind"],
                "before_tree_sha": bef_t,
                "after_tree_sha": aft_t,
                "executed_before": len(b_exec),
                "executed_after": len(a_exec),
                "same_executed_nonempty_ids": same_exec,
                "exit_before": bi["exit_code"],
                "exit_after": ai["exit_code"],
                "newly_failed_exact_count": len(new_bad_ids),
                "newly_failed_sample_id": new_bad_ids[0] if new_bad_ids else "",
                "strict_status": p_status,
                "line_only_admit": str(pr["line_only_admit"]) in {"True", "1"},
                "line_imports_admit": str(pr["line_imports_admit"]) in {"True", "1"},
                "symmetric_hybrid_admit": str(pr["symmetric_hybrid_admit"]) in {"True", "1"},
                "strict_admit": str(pr["strict_admit"]) in {"True", "1"},
                "method_only_exploratory": str(pr["method_only_hybrid_exploratory"]) in {"True", "1"},
            })

    dt = round(time.perf_counter() - t0, 1)
    print(f"  [v8_audit] Finished {repo_name}: {len(triple_audits)} triples, {len(paired_audits)} paired, {len(tree_ledger)} unique trees in {dt}s", flush=True)
    return {
        "repo": repo_name,
        "tree_ledger": tree_ledger,
        "triple_audits": triple_audits,
        "paired_audits": paired_audits,
    }


def run_traceback_localization_audit() -> dict:
    """Parse real visible unittest failure tracebacks on all 24 base tasks and evaluate the 1,296-episode cascade."""
    sys.path.insert(0, str(ROOT / "code"))
    import gate
    import scenarios

    all_tasks = []
    seen_t = set()
    for split, s, i, t, style, ch, k, ev, seed in scenarios.schedule():
        tid = t["d"]["id"]
        if tid not in seen_t:
            seen_t.add(tid)
            all_tasks.append(t)
    assert len(all_tasks) == 24

    tb_re = re.compile(r'File "([^"]+)", line (\d+), in ([A-Za-z0-9_<>]+)')
    task_loc_rows = []
    task_parsed_Map: dict[str, list[tuple[str, str]]] = {}

    with tempfile.TemporaryDirectory(prefix="v8_tb_") as tmp:
        tmp_p = Path(tmp)
        for idx, t in enumerate(all_tasks):
            d = t["d"]
            tid = d["id"]
            base, _, _ = scenarios.shifted(t, "R1", 0, 100)
            w = tmp_p / f"t_{idx}"
            gate.save(w, base)
            res = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=str(w), capture_output=True, text=True)
            out = (res.stdout or "") + "\n" + (res.stderr or "")

            py_defs_by_file: dict[str, list[tuple[str, int, int]]] = {}
            for fn, src in base.items():
                if not fn.endswith(".py") or fn.startswith("tests/"):
                    continue
                tree = ast.parse(src)
                spans = []
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        spans.append((node.name, node.lineno, getattr(node, "end_lineno", node.lineno)))
                    elif isinstance(node, ast.ClassDef):
                        for sub in node.body:
                            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                spans.append((f"{node.name}.{sub.name}", sub.lineno, getattr(sub, "end_lineno", sub.lineno)))
                        spans.append((node.name, node.lineno, getattr(node, "end_lineno", node.lineno)))
                py_defs_by_file[fn] = spans

            prod_frames: list[tuple[str, str]] = []
            for raw_path, lineno_s, func_n in tb_re.findall(out):
                lineno = int(lineno_s)
                try:
                    rel = Path(raw_path).resolve().relative_to(w.resolve()).as_posix()
                except ValueError:
                    continue
                if rel not in py_defs_by_file:
                    continue
                matched_sym = None
                # Match innermost enclosing class.method or top-level function by line span
                best_len = 10**9
                for sym_n, l0, l1 in py_defs_by_file[rel]:
                    if l0 <= lineno <= l1 and (l1 - l0) < best_len:
                        matched_sym = sym_n
                        best_len = l1 - l0
                if matched_sym is None:
                    matched_sym = func_n
                pair = (rel, matched_sym)
                if pair not in prod_frames:
                    prod_frames.append(pair)

            oracle = (d["file"], d["symbol"])
            if not prod_frames:
                resolution = "missing_no_prod_frame"
                deepest = ("", "")
            else:
                deepest = prod_frames[-1]
                if deepest == oracle and len(prod_frames) == 1:
                    resolution = "exact_unique_frame"
                elif deepest == oracle:
                    resolution = "exact_deepest_frame_multi"
                elif oracle in prod_frames:
                    resolution = "ambiguous_oracle_in_outer_frame"
                else:
                    resolution = "assertion_only_no_faulty_frame"

            task_parsed_Map[tid] = prod_frames
            task_loc_rows.append({
                "task_id": tid,
                "repo": t["repo"],
                "oracle_file": oracle[0],
                "oracle_symbol": oracle[1],
                "prod_frame_count": len(prod_frames),
                "deepest_tb_file": deepest[0],
                "deepest_tb_symbol": deepest[1],
                "all_prod_frames": ";".join(f"{a}:{b}" for a, b in prod_frames),
                "resolution": resolution,
            })

    tb_csv = ROOT / "results" / "traceback_localization_audit_v8.csv"
    with tb_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(task_loc_rows[0].keys()))
        w.writeheader()
        w.writerows(task_loc_rows)

    # Re-evaluate the 1,296-episode cascade comparing:
    #   (1) Oracle faulty symbol (309 / 1,002)
    #   (2) Automatic traceback deepest production frame
    #   (3) Automatic traceback union of visible production frames
    with (ROOT / "results" / "control.csv").open(encoding="utf-8") as f:
        ctrl_rows = [r for r in csv.DictReader(f) if r["split"] in {"primary_test", "transport_test"}]
    sched_lookup = {}
    for split, s, i, t, style, ch, k, ev, seed in scenarios.schedule():
        if split in {"primary_test", "transport_test"}:
            sched_lookup[(split, str(s), str(i))] = (t, style, ch, k, ev, seed)

    p1_probs = {1: [(0, 1 / 3), (1, 2 / 3)], 2: [(0, 0.20), (1, 0.50), (2, 0.30)], 3: [(0, 0.15), (1, 0.35), (2, 0.30), (3, 0.20)]}
    oracle_aborts = 0
    deepest_aborts = 0
    deepest_false_green_aborts = 0
    union_aborts = 0
    union_false_green_aborts = 0

    for row in ctrl_rows:
        key = (row["split"], str(row["session"]), str(row["index"]))
        t, style, ch, k, ev, seed = sched_lookup[key]
        d = t["d"]
        f_file = d["file"]
        rng = random.Random(910000 + seed)
        if k == 0:
            s_star, k1 = 0, 0
        else:
            s_star = rng.randint(1, k)
            u = rng.random()
            acc = 0.0
            k1 = k
            for cand_k1, prob in p1_probs[k]:
                acc += prob
                if u <= acc:
                    k1 = cand_k1
                    break

        if k1 == 0:
            continue
        base, _, _ = scenarios.shifted(t, "R1", 0, seed)
        cur = dict(base)
        state_at_k1 = dict(base)
        for step in range(1, k + 1):
            if step != s_star:
                cur["docs/notes.md"] = cur.get("docs/notes.md", "") + f"step-{seed}-{step}\n"
            elif ev == "R1":
                a, b = d["other"]
                cur[d["other_file"]] = cur[d["other_file"]].replace(a, b, 1)
            elif ev == "R2":
                a, b = d["same"]
                cur[f_file] = cur[f_file].replace(a, b, 1)
            elif ev == "R3":
                a, b = d["near"]
                cur[f_file] = cur[f_file].replace(a, b, 1)
            elif ev == "R4":
                a, b = d["conflict"]
                cur[f_file] = cur[f_file].replace(a, b, 1)
            elif ev == "R5":
                a, b = d["callee"]
                cur[d["callee_file"]] = cur[d["callee_file"]].replace(a, b, 1)
            elif ev == "R6":
                a = d["bug_new"]
                cur[f_file] = cur[f_file].replace(a, a + "  # TODO: review edge case", 1)
            if step == k1:
                state_at_k1 = cur.copy()

        py_base = {fn: src for fn, src in base.items() if fn.endswith(".py")}
        py_k1 = {fn: src for fn, src in state_at_k1.items() if fn.endswith(".py")}
        base_syms = {}
        base_idx = defaultdict(set)
        k1_syms = {}
        for fn, src in py_base.items():
            rec, _ = gate.cached_module(src)
            for sym_n, meta in rec.items():
                base_syms[(fn, sym_n)] = meta
                base_idx[sym_n.split(".")[-1]].add((fn, sym_n))
        for fn, src in py_k1.items():
            rec, _ = gate.cached_module(src)
            for sym_n, meta in rec.items():
                k1_syms[(fn, sym_n)] = meta
        changed_k1 = {k_sym for k_sym in (set(base_syms) | set(k1_syms)) if base_syms.get(k_sym) != k1_syms.get(k_sym)}

        def aborts_from_seeds(seeds: list[tuple[str, str]]) -> bool:
            if not seeds:
                return False
            reach = set(seeds)
            for sk in list(seeds):
                if sk in base_syms:
                    for cname in base_syms[sk][1]:
                        reach.update(base_idx.get(cname, set()))
            return bool(reach & changed_k1)

        if aborts_from_seeds([(f_file, d["symbol"])]):
            oracle_aborts += 1
        frames = task_parsed_Map[d["id"]]
        if aborts_from_seeds([frames[-1]] if frames else []):
            deepest_aborts += 1
            if row["label"] == "green":
                deepest_false_green_aborts += 1
        if aborts_from_seeds(frames):
            union_aborts += 1
            if row["label"] == "green":
                union_false_green_aborts += 1

    res_counts = dict(Counter(r["resolution"] for r in task_loc_rows))
    return {
        "tasks_total": 24,
        "resolution_breakdown": res_counts,
        "oracle_stale_aborts": oracle_aborts,
        "tb_deepest_frame_stale_aborts": deepest_aborts,
        "tb_deepest_frame_false_green_aborts": deepest_false_green_aborts,
        "tb_all_prod_frames_stale_aborts": union_aborts,
        "tb_all_prod_frames_false_green_aborts": union_false_green_aborts,
        "stale_episodes_total": 1002,
    }


def paired_bootstrap_ci(rows: list[dict], target_col: str, comp_col: str, cluster_mode: str = "patch", seed: int = 61026, n_boot: int = 10000) -> dict:
    """Exact match to reviewer's `audit.py` paired cluster bootstrap (sorted cluster keys, random.Random(61026), indices 250 and 9749)."""
    if not rows:
        return {"n": 0, "clusters": 0, "target_admitted": 0, "comp_admitted": 0, "diff_pp": 0.0, "ci95": [0.0, 0.0]}
    by_cl: dict[str, list[int]] = defaultdict(list)
    t_sum = 0
    c_sum = 0
    for r in rows:
        key = f"{r['repo']}:{r['patch']}" if cluster_mode == "patch" else r["repo"]
        tv = int(bool(r[target_col]))
        cv = int(bool(r[comp_col]))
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


def main() -> None:
    global ROOT, CORE_CLONES, UNTOUCHED_CLONES
    import argparse
    ap = argparse.ArgumentParser(description='Rebuild V8 base 12-repository JUnitXML ledger from local Git clones.')
    ap.add_argument('--clones-dir', type=Path, required=True, help='Directory containing local repository clones.')
    ap.add_argument('--out-root', type=Path, required=True, help='Fresh target staging directory (never deletes existing directories).')
    ap.add_argument('--src-root', type=Path, default=ARCHIVE_ROOT, help='Source archive root.')
    args = ap.parse_args()
    src_root = args.src_root.resolve()
    out_root = args.out_root.resolve()
    clones_dir = args.clones_dir.resolve()
    if out_root == src_root:
        raise SystemExit('ERROR: Refusing in-place overwrite of active archive; provide a fresh --out-root.')
    if out_root.exists() and any(out_root.iterdir()):
        raise SystemExit(f"ERROR: Refusing to overwrite non-empty --out-root '{out_root}'.")
    # Pre-validate required clones exist before staging output directory
    for repo, spec in ALL_SPECS.items():
        _resolve_clone_dir(clones_dir, spec['slug'], spec['clone_base'])
    ROOT = out_root
    CORE_CLONES = clones_dir
    UNTOUCHED_CLONES = clones_dir
    t_all = time.perf_counter()
    stage_v8(src_root, out_root)

    g_sha = hashlib.sha256((ROOT / "code/gate.py").read_bytes()).hexdigest()
    f_sha = hashlib.sha256((ROOT / "code/frozen_policies_v6.py").read_bytes()).hexdigest()
    assert g_sha == EXPECTED_GATE_SHA256
    assert f_sha == EXPECTED_FROZEN_V6_SHA256

    with (ROOT / "results/oss_live_pytest_v6.csv").open(encoding="utf-8") as f:
        core_rows = list(csv.DictReader(f))
    with (ROOT / "results/untouched_9repo_prospective_v7.csv").open(encoding="utf-8") as f:
        holdout_rows = list(csv.DictReader(f))
    with (ROOT / "results/untouched_9repo_paired_edits_v7.csv").open(encoding="utf-8") as f:
        paired_rows = list(csv.DictReader(f))

    by_repo_triples: dict[str, list[dict]] = defaultdict(list)
    for r in core_rows + holdout_rows:
        by_repo_triples[r["repo"]].append(r)
    by_repo_paired: dict[str, list[dict]] = defaultdict(list)
    for r in paired_rows:
        by_repo_paired[r["repo"]].append(r)

    tasks = [(repo, by_repo_triples[repo], by_repo_paired[repo]) for repo in ALL_SPECS]
    print(f"Launching 12-repository JUnitXML test-ID audit across {len(core_rows) + len(holdout_rows)} triples + {len(paired_rows)} paired runs...", flush=True)

    full_ledger: dict[str, dict] = {}
    all_triple_audits: list[dict] = []
    all_paired_audits: list[dict] = []

    with concurrent.futures.ProcessPoolExecutor(max_workers=6) as ex:
        for res in ex.map(_audit_one_repo, tasks):
            repo = res["repo"]
            for t_sha, info in res["tree_ledger"].items():
                full_ledger[f"{repo}@{t_sha}"] = info
            all_triple_audits.extend(res["triple_audits"])
            all_paired_audits.extend(res["paired_audits"])

    # Sort back into canonical row order
    order_triples = {r["row_id"]: idx for idx, r in enumerate(core_rows + holdout_rows)}
    all_triple_audits.sort(key=lambda x: order_triples[x["row_id"]])
    order_paired = {r["pair_row_id"]: idx for idx, r in enumerate(paired_rows)}
    all_paired_audits.sort(key=lambda x: order_paired[x["pair_row_id"]])

    # Save versioned environment & per-tree node-ID ledger
    import pytest as pytest_pkg
    git_ver = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    ledger_payload = {
        "environment_digest": {
            "python_version": sys.version.split()[0],
            "pytest_version": pytest_pkg.__version__,
            "git_version": git_ver,
            "platform": platform.platform(),
            "audit_rule_frozen": "strict_section_3_1_nonempty_identical_test_ids_exit1_call_failure_to_exit0_clean",
        },
        "unique_evaluated_trees": len(full_ledger),
        "runs_by_repo_and_tree_sha": dict(sorted(full_ledger.items())),
    }
    with gzip.open(ROOT / "results/pytest_tree_runs_v8.json.gz", "wt", encoding="utf-8", compresslevel=9) as gz:
        json.dump(ledger_payload, gz, separators=(",", ":"), sort_keys=True)

    with (ROOT / "results/oss_test_id_audit_v8.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_triple_audits[0].keys()))
        w.writeheader()
        w.writerows(all_triple_audits)

    with (ROOT / "results/paired_edits_test_id_audit_v8.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_paired_audits[0].keys()))
        w.writeheader()
        w.writerows(all_paired_audits)

    tb_summary = run_traceback_localization_audit()

    # Compute full V8 statistical breakdown
    core_aud = [r for r in all_triple_audits if r["panel"] == "core_3repo"]
    hold_aud = [r for r in all_triple_audits if r["panel"] == "holdout_9repo"]

    core_trees = [r for r in core_aud if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    hold_trees = [r for r in hold_aud if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    pool_trees = core_trees + hold_trees

    core_strict_fixes = [r for r in core_trees if r["strict_id_verified_fix"]]
    hold_strict_fixes = [r for r in hold_trees if r["strict_id_verified_fix"]]
    pool_strict_fixes = core_strict_fixes + hold_strict_fixes

    core_v7_fixes = [r for r in core_trees if r["v7_reported_fix"]]
    hold_v7_fixes = [r for r in hold_trees if r["v7_reported_fix"]]
    pool_v7_fixes = core_v7_fixes + hold_v7_fixes

    hold_strict_entries = [r for r in hold_trees if r["strict_id_failing_entry"]]
    pool_strict_entries = [r for r in pool_trees if r["strict_id_failing_entry"]]

    def tradeoff_rows(sub: list[dict]) -> list[dict]:
        out = []
        for lbl, col in [
            ("Line-Only (-U0)", "line_admit"),
            ("File-Overlap", "file_admit"),
            ("Line + Direct-Imports", "line_imports_admit"),
            ("Symmetric-Hybrid (-U0)", "symmetric_hybrid_admit"),
            ("Strict-2Hop-Bind", "strict_admit"),
            ("Method-Only (Exploratory)", "method_only_exploratory"),
        ]:
            adm = [r for r in sub if r[col]]
            rec = sum(1 for r in adm if r["strict_id_verified_fix"])
            still_fail = sum(1 for r in adm if not r["strict_id_verified_fix"])
            new_fail = sum(1 for r in adm if r["newly_failed_exact_ids"] > 0)
            out.append({
                "policy": lbl,
                "eligible_failing_entries": len(sub),
                "retest_admissions": len(adm),
                "strict_id_recoveries": rec,
                "still_failing": still_fail,
                "new_failed_ids": new_fail,
            })
        return out

    # Manifest skipped empty-tree check
    um = json.loads((ROOT / "oss/untouched_manifest.json").read_text())
    manifest_total_pairs = len(um["pairs"])
    manifest_empty_skipped = manifest_total_pairs - len(hold_aud)

    paired_by_kind_status = Counter((r["edit_kind"], r["strict_status"]) for r in all_paired_audits)
    brk_rows = [r for r in all_paired_audits if r["edit_kind"] == "change_called_function"]
    brk_admitted_hyb = [r for r in brk_rows if r["symmetric_hybrid_admit"]]

    v8_summary = {
        "elapsed_sec": round(time.perf_counter() - t_all, 2),
        "frozen_binaries_verified": {"gate_py": g_sha, "frozen_policies_v6_py": f_sha},
        "holdout_manifest_flow": {
            "manifest_pairs": manifest_total_pairs,
            "skipped_empty_package_snapshots": manifest_empty_skipped,
            "recorded_triples": len(hold_aud),
            "audit_categories": dict(Counter(r["audit_category"] for r in hold_aud)),
            "exact_tree_matches": len(hold_trees),
            "v7_aggregate_transitions_to_pass": len(hold_v7_fixes),
            "strict_id_failing_entries": len(hold_strict_entries),
            "strict_id_verified_fixes": len(hold_strict_fixes),
        },
        "core_3repo_flow": {
            "recorded_triples": len(core_aud),
            "audit_categories": dict(Counter(r["audit_category"] for r in core_aud)),
            "exact_tree_matches": len(core_trees),
            "v7_aggregate_transitions_to_pass": len(core_v7_fixes),
            "strict_id_verified_fixes": len(core_strict_fixes),
        },
        "paired_intervals": {
            "holdout_trees_vs_file_patch": paired_bootstrap_ci(hold_trees, "symmetric_hybrid_admit", "file_admit", "patch"),
            "holdout_trees_vs_imports_patch": paired_bootstrap_ci(hold_trees, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "holdout_trees_vs_line_patch": paired_bootstrap_ci(hold_trees, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled_trees_vs_file_patch": paired_bootstrap_ci(pool_trees, "symmetric_hybrid_admit", "file_admit", "patch"),
            "pooled_trees_vs_imports_patch": paired_bootstrap_ci(pool_trees, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "holdout_strict_fixes_vs_file_patch": paired_bootstrap_ci(hold_strict_fixes, "symmetric_hybrid_admit", "file_admit", "patch"),
            "holdout_strict_fixes_vs_imports_patch": paired_bootstrap_ci(hold_strict_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "holdout_strict_fixes_vs_line_patch": paired_bootstrap_ci(hold_strict_fixes, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled_strict_fixes_vs_file_patch": paired_bootstrap_ci(pool_strict_fixes, "symmetric_hybrid_admit", "file_admit", "patch"),
            "pooled_strict_fixes_vs_imports_patch": paired_bootstrap_ci(pool_strict_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "pooled_strict_fixes_vs_line_patch": paired_bootstrap_ci(pool_strict_fixes, "symmetric_hybrid_admit", "line_admit", "patch"),
            "pooled_strict_fixes_vs_imports_repo_exploratory": paired_bootstrap_ci(pool_strict_fixes, "symmetric_hybrid_admit", "line_imports_admit", "repo"),
            "holdout_v7_aggregate_vs_imports_patch": paired_bootstrap_ci(hold_v7_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
            "pooled_v7_aggregate_vs_imports_patch": paired_bootstrap_ci(pool_v7_fixes, "symmetric_hybrid_admit", "line_imports_admit", "patch"),
        },
        "holdout_failing_entry_tradeoff": tradeoff_rows(hold_strict_entries),
        "paired_targeted_edits_audit": {
            "kind_status_counts": {f"{k[0]}::{k[1]}": v for k, v in sorted(paired_by_kind_status.items())},
            "break_selection_mechanisms_all_91": dict(Counter(r["selection_mechanism"] for r in brk_rows)),
            "break_selection_mechanisms_hybrid_admitted_33": dict(Counter(r["selection_mechanism"] for r in brk_admitted_hyb)),
            "strict_new_failed_by_status": [
                {
                    "status": st,
                    "cases": sum(1 for r in brk_rows if r["strict_status"] == st),
                    "projects": len({r["repo"] for r in brk_rows if r["strict_status"] == st}),
                    "line_admits": sum(1 for r in brk_rows if r["strict_status"] == st and r["line_only_admit"]),
                    "imports_admits": sum(1 for r in brk_rows if r["strict_status"] == st and r["line_imports_admit"]),
                    "hybrid_admits": sum(1 for r in brk_rows if r["strict_status"] == st and r["symmetric_hybrid_admit"]),
                    "method_only_admits": sum(1 for r in brk_rows if r["strict_status"] == st and r["method_only_exploratory"]),
                }
                for st in ("strict_id_newly_failed_test", "strict_id_nonpassing_no_new_id", "empty_collection_or_id_mismatch")
            ],
            "unused_helper_by_status": [
                {
                    "status": st,
                    "cases": sum(1 for r in all_paired_audits if r["edit_kind"] == "unused_helper" and r["strict_status"] == st),
                    "projects": len({r["repo"] for r in all_paired_audits if r["edit_kind"] == "unused_helper" and r["strict_status"] == st}),
                    "imports_admits": sum(1 for r in all_paired_audits if r["edit_kind"] == "unused_helper" and r["strict_status"] == st and r["line_imports_admit"]),
                    "hybrid_admits": sum(1 for r in all_paired_audits if r["edit_kind"] == "unused_helper" and r["strict_status"] == st and r["symmetric_hybrid_admit"]),
                }
                for st in ("strict_id_passed_after", "empty_collection_or_id_mismatch")
            ],
        },
        "per_repo_v8_table": [],
        "traceback_localization_audit": tb_summary,
    }

    for repo in list(CORE_SPECS.keys()) + list(UNTOUCHED_SPECS.keys()):
        r_all = [r for r in all_triple_audits if r["repo"] == repo]
        r_tr = [r for r in r_all if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
        r_fx = [r for r in r_tr if r["strict_id_verified_fix"]]
        r_v7 = [r for r in r_tr if r["v7_reported_fix"]]
        v8_summary["per_repo_v8_table"].append({
            "repo": repo,
            "panel": "core" if repo in CORE_SPECS else "holdout",
            "recorded_triples": len(r_all),
            "stage1_blocked_or_empty": sum(1 for r in r_all if r["rebuild_stage"] not in {"changed", "noop"}),
            "nonmatching_or_noop": len(r_all) - sum(1 for r in r_all if r["rebuild_stage"] not in {"changed", "noop"}) - len(r_tr),
            "exact_trees": len(r_tr),
            "trees_line": sum(1 for r in r_tr if r["line_admit"]),
            "trees_file": sum(1 for r in r_tr if r["file_admit"]),
            "trees_imports": sum(1 for r in r_tr if r["line_imports_admit"]),
            "trees_hybrid": sum(1 for r in r_tr if r["symmetric_hybrid_admit"]),
            "trees_strict": sum(1 for r in r_tr if r["strict_admit"]),
            "trees_method_exp": sum(1 for r in r_tr if r["method_only_exploratory"]),
            "v7_transitions": len(r_v7),
            "strict_fixes": len(r_fx),
            "fixes_line": sum(1 for r in r_fx if r["line_admit"]),
            "fixes_file": sum(1 for r in r_fx if r["file_admit"]),
            "fixes_imports": sum(1 for r in r_fx if r["line_imports_admit"]),
            "fixes_hybrid": sum(1 for r in r_fx if r["symmetric_hybrid_admit"]),
            "fixes_strict": sum(1 for r in r_fx if r["strict_admit"]),
            "fixes_method_exp": sum(1 for r in r_fx if r["method_only_exploratory"]),
        })

    (ROOT / "analysis/v8_audit_summary.json").write_text(json.dumps(v8_summary, indent=2), encoding="utf-8")
    with (ROOT / "analysis/v8_tables/table7_oss_v8.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(v8_summary["per_repo_v8_table"][0].keys()))
        w.writeheader()
        w.writerows(v8_summary["per_repo_v8_table"])

    g_sha2 = hashlib.sha256((ROOT / "code/gate.py").read_bytes()).hexdigest()
    f_sha2 = hashlib.sha256((ROOT / "code/frozen_policies_v6.py").read_bytes()).hexdigest()
    assert g_sha2 == EXPECTED_GATE_SHA256
    assert f_sha2 == EXPECTED_FROZEN_V6_SHA256

    print(json.dumps(v8_summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
