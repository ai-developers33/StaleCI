#!/usr/bin/env python3
"""
StaleCI V7 Large-Scale Pre-Frozen Prospective Evaluation Across 9 Untouched Open-Source
Python Repositories (~900+ historical triples + paired cross-module live pytest trials).

Asserts before AND after execution that `code/gate.py` and `code/frozen_policies_v6.py`
match their exact December 26, 2026 SHA-256 checksums without a single modified bit.
"""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
import csv
import hashlib
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

sys.dont_write_bytecode = True
CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_policies_v6 as fp6
import gate
import oss as oss_mod

INTERMEDIATE_DIR = ROOT.parent
CLONES_DIR = INTERMEDIATE_DIR / "untouched_oss_clones"
RESULTS_DIR = ROOT / "results"
ANALYSIS_DIR = ROOT / "analysis"
CHECKPOINT_DIR = RESULTS_DIR / "v7_untouched_checkpoints"

EXPECTED_GATE_SHA256 = "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a"
EXPECTED_FROZEN_V6_SHA256 = "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b"

REPO_SPECS = [
    # Wave 1 (fast suites: 0.07s - 1.7s per pytest run)
    {"wave": 1, "repo": "pytest-dev/pluggy", "slug": "pluggy", "pkg_rel": "src/pluggy", "test_rel": "testing"},
    {"wave": 1, "repo": "hukkin/tomli", "slug": "tomli", "pkg_rel": "src/tomli", "test_rel": "tests"},
    {"wave": 1, "repo": "kjd/idna", "slug": "idna", "pkg_rel": "idna", "test_rel": "tests"},
    {"wave": 1, "repo": "pallets/itsdangerous", "slug": "itsdangerous", "pkg_rel": "src/itsdangerous", "test_rel": "tests"},
    {"wave": 1, "repo": "pallets-eco/blinker", "slug": "blinker", "pkg_rel": "src/blinker", "test_rel": "tests"},
    {"wave": 1, "repo": "marshmallow-code/marshmallow", "slug": "marshmallow", "pkg_rel": "src/marshmallow", "test_rel": "tests"},
    # Wave 2 (larger suites: 2.1s - 4.5s per pytest run)
    {"wave": 2, "repo": "pallets/jinja", "slug": "jinja", "pkg_rel": "src/jinja2", "test_rel": "tests"},
    {"wave": 2, "repo": "jpadilla/pyjwt", "slug": "pyjwt", "pkg_rel": "jwt", "test_rel": "tests"},
    {"wave": 2, "repo": "jawah/charset_normalizer", "slug": "charset_normalizer", "pkg_rel": "src/charset_normalizer", "test_rel": "tests"},
]


def verify_frozen_binaries() -> dict:
    g_sha = hashlib.sha256((CODE_DIR / "gate.py").read_bytes()).hexdigest()
    f_sha = hashlib.sha256((CODE_DIR / "frozen_policies_v6.py").read_bytes()).hexdigest()
    assert g_sha == EXPECTED_GATE_SHA256, f"gate.py altered! {g_sha}"
    assert f_sha == EXPECTED_FROZEN_V6_SHA256, f"frozen_policies_v6.py altered! {f_sha}"
    return {
        "freeze_date_utc": "2026-12-26",
        "gate_py_sha256": g_sha,
        "frozen_policies_v6_py_sha256": f_sha,
    }


def method_only_post_ast(base_py: dict[str, str], patched_py: dict[str, str], tip_py: dict[str, str]) -> bool:
    """
    Exploratory diagnostic comparator: identical 1-hop post-patch AST reachability to `gate.structure`,
    except class definitions strip method bodies from the class-header node so editing sibling method
    `C.m2` does not mark `C` (or `C.m1`) modified unless `C`'s class-level attributes/bases change.
    """
    def parse_mod(source: str) -> dict[str, tuple[str, set[str]]]:
        tree = ast.parse(source)
        defs: dict[str, ast.AST] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs[node.name] = node
            elif isinstance(node, ast.ClassDef):
                header_items = [
                    item for item in node.body
                    if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                cls_shell = ast.ClassDef(
                    name=node.name,
                    bases=node.bases,
                    keywords=node.keywords,
                    body=header_items,
                    decorator_list=node.decorator_list,
                )
                defs[node.name] = cls_shell
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        defs[f"{node.name}.{item.name}"] = item
        rows = {}
        for name, node in defs.items():
            calls = set()
            for part in ast.walk(node):
                if isinstance(part, ast.Call):
                    fn = part.func
                    if isinstance(fn, ast.Name):
                        calls.add(fn.id)
                    elif isinstance(fn, ast.Attribute):
                        calls.add(fn.attr)
            rows[name] = (ast.dump(node, include_attributes=False), calls)
        return rows

    def analyze_state(state: dict[str, str]):
        syms = {}
        idx = defaultdict(set)
        for f, src in state.items():
            rec = parse_mod(src)
            for n, meta in rec.items():
                syms[(f, n)] = meta
                idx[n.split(".")[-1]].add((f, n))
        return syms, idx

    try:
        a, ia = analyze_state(base_py)
        b, ib = analyze_state(patched_py)
        h, _ = analyze_state(tip_py)
    except (SyntaxError, ValueError):
        return False

    seeds = {k for k in (set(a) | set(b)) if a.get(k) != b.get(k)}
    changed = {k for k in (set(a) | set(h)) if a.get(k) != h.get(k)}
    pfiles = {k for k in (set(base_py) | set(patched_py)) if base_py.get(k) != patched_py.get(k)}
    hfiles = {k for k in (set(base_py) | set(tip_py)) if base_py.get(k) != tip_py.get(k)}
    if not seeds and bool(pfiles & hfiles):
        return False

    def reach1(sym, index):
        seen = set(seeds)
        seen.update({k for s in list(seen) if s in sym for cname in sym[s][1] for k in index.get(cname, ())})
        return seen

    one = reach1(a, ia) | reach1(b, ib)
    return not bool(one & changed)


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
    gate.save(work, target_py_snap)


def _repo_pytest_args(spec: dict, work_dir: Path) -> tuple[list[str], str, bool]:
    repo = spec["repo"]
    test_rel = spec["test_rel"]
    extra: list[str] = []
    desc: list[str] = []
    use_null_cfg = False

    if repo == "marshmallow-code/marshmallow":
        if (work_dir / "tests/mypy_test_cases").exists():
            extra.append("--ignore=tests/mypy_test_cases")
            desc.append("ignore:tests/mypy_test_cases")
    elif repo == "kjd/idna":
        for ig in ["tests/test_idna_properties.py", "tests/test_idna_uts46.py"]:
            if (work_dir / ig).exists():
                extra.append(f"--ignore={ig}")
                desc.append(f"ignore:{ig}")
    elif repo == "pallets/itsdangerous":
        for ig in ["tests/test_itsdangerous/test_timed.py", "tests/test_itsdangerous/test_url_safe.py"]:
            if (work_dir / ig).exists():
                extra.append(f"--ignore={ig}")
                desc.append(f"ignore:{ig}")
    elif repo == "pallets-eco/blinker":
        use_null_cfg = True
        if (work_dir / "tests/test_async.py").exists():
            extra.append("--ignore=tests/test_async.py")
            desc.append("ignore:tests/test_async.py")
        extra.extend(["-k", "not async"])
        desc.append("k:not async")
    elif repo == "jpadilla/pyjwt":
        use_null_cfg = True
        if (work_dir / "tests/test_jwks_client.py").exists():
            extra.append("--ignore=tests/test_jwks_client.py")
            desc.append("ignore:tests/test_jwks_client.py")
    elif repo in {"pytest-dev/pluggy", "hukkin/tomli", "jawah/charset_normalizer", "pallets/jinja"}:
        # Use `-o filterwarnings=default` or `-c /dev/null` fallback if historical strict pytest options break newer pytest
        use_null_cfg = True

    extra.append(test_rel)
    return extra, (";".join(desc) if desc else "none"), use_null_cfg


def _run_pytest(spec: dict, work_dir: Path, xml_path: Path) -> dict:
    env = os.environ.copy()
    py_paths = []
    if (work_dir / "src").exists():
        py_paths.append(str(work_dir / "src"))
    py_paths.append(str(work_dir))
    if spec["repo"] == "pallets/itsdangerous":
        py_paths.append(str(work_dir / "tests"))
    env["PYTHONPATH"] = ":".join(py_paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if xml_path.exists():
        xml_path.unlink()

    extra_args, excl_desc, use_null_cfg = _repo_pytest_args(spec, work_dir)
    cmd = [sys.executable, "-B", "-m", "pytest"]
    if use_null_cfg:
        cmd.extend(["-c", "/dev/null"])
    cmd.extend([
        "-p", "no:anyio", "-W", "default", "-q", "--tb=no",
        f"--junitxml={xml_path}",
        *extra_args,
    ])
    t0 = time.perf_counter()
    try:
        res = subprocess.run(
            cmd, cwd=str(work_dir), env=env, input="",
            capture_output=True, text=True, timeout=25,
        )
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    except subprocess.TimeoutExpired:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "exit_code": 124,
            "error_status": "timeout_25s",
            "collected": 0,
            "failed_ids": {"PYTEST_TIMEOUT_25S"},
            "elapsed_ms": dt_ms,
            "exclusions": excl_desc,
        }

    failed_ids: set[str] = set()
    collected = 0
    err_status = "none"
    if xml_path.exists():
        try:
            tree = ET.parse(xml_path)
            for tc in tree.iter("testcase"):
                collected += 1
                if tc.find("failure") is not None or tc.find("error") is not None:
                    failed_ids.add(f"{tc.attrib.get('classname', '')}::{tc.attrib.get('name', '')}")
        except ET.ParseError:
            err_status = "xml_parse_error"
    if res.returncode != 0 and not failed_ids:
        err_status = f"collection_or_exit_{res.returncode}"
        failed_ids.add(f"COLLECTION_OR_EXIT_{res.returncode}")
    return {
        "ok": (res.returncode == 0 and not failed_ids and collected > 0),
        "exit_code": int(res.returncode),
        "error_status": err_status,
        "collected": collected,
        "failed_ids": failed_ids,
        "elapsed_ms": dt_ms,
        "exclusions": excl_desc,
    }


def _eval_one_untouched_repo(spec: dict, max_patches: int = 28, max_lags: int = 5) -> dict:
    repo_name = spec["repo"]
    slug = spec["slug"]
    pkg_rel = spec["pkg_rel"]
    test_rel = spec["test_rel"]
    clone_dir = CLONES_DIR / slug

    t_repo0 = time.perf_counter()
    raw_log = subprocess.run(
        ["git", "-C", str(clone_dir), "log", "--first-parent", "-m", "-n", "500", "--format=COMMIT|%H|%P|%s", "--name-only"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()

    commits = []
    cur = None
    seen_shas = set()
    for ln in raw_log:
        if ln.startswith("COMMIT|"):
            if cur and cur[0] not in seen_shas:
                seen_shas.add(cur[0])
                commits.append(cur)
            _, sha, pars, subj = ln.split("|", 3)
            cur = (sha, pars.split(), subj, [])
        elif ln.strip() and cur is not None:
            cur[3].append(ln.strip())
    if cur and cur[0] not in seen_shas:
        commits.append(cur)
    commits.reverse()

    bug_re = re.compile(r"\b(fix|bug|error|issue|handle|regression|prevent|allow|reject|correct|avoid|resolve)\b", re.I)
    src_idx = []
    qual = []
    for i, (sha, pars, subj, files) in enumerate(commits):
        if not pars:
            continue
        p0 = pars[0]
        src_py = [
            f for f in files
            if f.startswith(pkg_rel + "/") and f.endswith(".py")
            and not f.endswith(("__about__.py", "_version.py", "__version__.py"))
        ]
        if src_py:
            src_idx.append(i)
        test_py = [f for f in files if f.startswith(test_rel + "/") and f.endswith(".py")]
        if len(src_py) == 1 and (bool(test_py) or bool(bug_re.search(subj))):
            qual.append((i, p0, sha, subj, src_py[0], bool(test_py)))

    selected = []
    for item in reversed(qual):
        i = item[0]
        later = [j for j in src_idx if j > i][:max_lags]
        if later:
            selected.append((*item, later))
        if len(selected) >= max_patches:
            break
    selected.reverse()

    pairs = []
    needed_revs = set()
    for i, p0, sha, subj, src_f, has_test, later_indices in selected:
        needed_revs.update([p0, sha])
        for lag_k, j in enumerate(later_indices, start=1):
            t_sha = commits[j][0]
            needed_revs.add(t_sha)
            pairs.append({
                "repo": repo_name,
                "base": p0,
                "patch": sha,
                "later": t_sha,
                "lag": lag_k,
                "patched_file": src_f,
                "has_test_edit": has_test,
                "subject": subj[:100],
            })

    rows_out = []
    paired_out = []
    trees_out = {}
    blobs_bytes: dict[str, bytes] = {}
    license_copied = None

    with tempfile.TemporaryDirectory(prefix=f"v7_ut_{slug}_") as tmp:
        tmp_p = Path(tmp)
        work = tmp_p / "work"
        srepo = tmp_p / "srepo"
        xml_p = tmp_p / "junit.xml"

        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        for lic_name in ("LICENSE", "LICENSE.txt", "LICENSE.rst", "LICENSE.md", "COPYING"):
            if (work / lic_name).is_file():
                license_copied = (f"{slug}_{lic_name}", (work / lic_name).read_bytes())
                break

        commit_snaps: dict[str, dict[str, str]] = {}
        for rev in sorted(needed_revs):
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            snap = _snap_pkg_py(work, pkg_rel)
            commit_snaps[rev] = snap
            bmap = {}
            for rel_f, txt in snap.items():
                raw = txt.encode("utf-8")
                h = oss_mod.oid(raw)
                bmap[rel_f] = h
                blobs_bytes[h] = raw
            trees_out[rev] = {"repo": repo_name, "blobs": bmap}

        tree_cache: dict[str, dict] = {}

        def run_cached_pytest() -> tuple[str, dict]:
            if xml_p.exists():
                xml_p.unlink()
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            t_sha = subprocess.run(
                ["git", "-C", str(work), "write-tree"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            if t_sha not in tree_cache:
                info = _run_pytest(spec, work, xml_p)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                tree_cache[t_sha] = info
            return t_sha, tree_cache[t_sha]

        for idx, item in enumerate(pairs, start=1):
            b_sha = item["base"]
            p_sha = item["patch"]
            l_sha = item["later"]
            s_base = commit_snaps[b_sha]
            s_patch = commit_snaps[p_sha]
            s_later = commit_snaps[l_sha]

            if not s_base or not s_patch or not s_later:
                continue

            b_ref = gate.commit(srepo, s_base, "base")
            p_ref = gate.commit(srepo, s_patch, "patch")
            u_ref = gate.commit(srepo, s_later, "later")

            p_diff = gate.diff(srepo, b_ref, p_ref, 3)
            d_int = gate.diff(srepo, p_ref, u_ref, 3)

            gate.git(srepo, "checkout", "-q", "--detach", b_ref)
            scr_stage = gate.apply(srepo, d_int)

            if scr_stage in {"changed", "noop"}:
                s_cf = gate.snap(srepo)
                h_ref = gate.commit(srepo, s_cf, "cf")
                dec, tim = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_cf)
                meth_hyb = bool(dec["line"] and method_only_post_ast(s_base, s_patch, s_cf))
            else:
                dec = {k: False for k in ("file", "line", "line_imports", "post", "legacy", "hybrid", "strict")}
                meth_hyb = False
                tim = {"line_only_ms": 0.0, "direct_imports_extra_ms": 0.0, "post_ast_uncond_extra_ms": 0.0, "post_ast_shortcircuit_extra_ms": 0.0}

            # If Stage-1 reconstruction blocked, no pytest runs needed!
            if scr_stage not in {"changed", "noop"}:
                rows_out.append({
                    "repo": repo_name,
                    "base": b_sha,
                    "patch": p_sha,
                    "later": l_sha,
                    "lag": item["lag"],
                    "patched_file": item["patched_file"],
                    "rebuild_stage": scr_stage,
                    "candidate_stage": "not_tested",
                    "equals_later": False,
                    "file_admit": False,
                    "line_admit": False,
                    "line_imports_admit": False,
                    "post_1hop_admit": False,
                    "symmetric_hybrid_admit": False,
                    "strict_admit": False,
                    "method_only_hybrid_exploratory": False,
                    "tip_green": False,
                    "cf_before_green": False,
                    "cf_after_green": False,
                    "transition": "not_tested",
                    "collected_before": 0,
                    "collected_after": 0,
                    "collection_equal": False,
                    "exit_before": -1,
                    "exit_after": -1,
                    "retries": 0,
                    "error_status": f"rebuild_{scr_stage}",
                    "exclusions": "none",
                    "before_failed_count": 0,
                    "after_failed_count": 0,
                    "newly_failed_count": 0,
                    "newly_fixed_count": 0,
                    "line_only_ms": 0.0,
                    "post_ast_shortcircuit_extra_ms": 0.0,
                    "pytest_after_ms": 0.0,
                })
                continue

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", l_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            later_tree_sha, tip_info = run_cached_pytest()

            _reset_pkg_py_only(work, pkg_rel, s_base)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_base"], check=True)

            rebuild_stage = gate.apply(work, d_int)
            candidate_stage = "not_tested"
            equals_later = False
            bef_info = {"ok": False, "exit_code": -1, "error_status": f"rebuild_{rebuild_stage}", "collected": 0, "failed_ids": set(), "elapsed_ms": 0.0, "exclusions": tip_info["exclusions"]}
            aft_info = dict(bef_info)
            transition = "not_tested"

            if rebuild_stage in {"changed", "noop"}:
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_head"], check=True)
                _, bef_info = run_cached_pytest()

                candidate_stage = gate.apply(work, p_diff)
                if candidate_stage in {"changed", "noop"}:
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "cf_after"], check=True)
                    cf_after_pkg = _snap_pkg_py(work, pkg_rel)
                    equals_later = (cf_after_pkg == s_later)
                    aft_tree_sha, aft_info = run_cached_pytest()
                    if equals_later:
                        assert aft_tree_sha == later_tree_sha
                    b_lbl = "pass" if bef_info["ok"] else "nonpass"
                    a_lbl = "pass" if aft_info["ok"] else "nonpass"
                    transition = f"{b_lbl}_to_{a_lbl}"

            bef_f = bef_info["failed_ids"]
            aft_f = aft_info["failed_ids"]
            new_f = sorted(aft_f - bef_f)
            fix_f = sorted(bef_f - aft_f)
            coll_eq = (
                rebuild_stage in {"changed", "noop"}
                and candidate_stage in {"changed", "noop"}
                and bef_info["collected"] == aft_info["collected"]
                and bef_info["collected"] > 0
            )
            err_st = "none" if (bef_info["error_status"] == "none" and aft_info["error_status"] == "none") else f"{bef_info['error_status']}|{aft_info['error_status']}"

            rows_out.append({
                "repo": repo_name,
                "base": b_sha,
                "patch": p_sha,
                "later": l_sha,
                "lag": item["lag"],
                "patched_file": item["patched_file"],
                "rebuild_stage": rebuild_stage,
                "candidate_stage": candidate_stage,
                "equals_later": equals_later,
                "file_admit": bool(dec["file"]),
                "line_admit": bool(dec["line"]),
                "line_imports_admit": bool(dec["line_imports"]),
                "post_1hop_admit": bool(dec["post"]),
                "symmetric_hybrid_admit": bool(dec["hybrid"]),
                "strict_admit": bool(dec["strict"]),
                "method_only_hybrid_exploratory": meth_hyb,
                "tip_green": bool(tip_info["ok"]),
                "cf_before_green": bool(bef_info["ok"]),
                "cf_after_green": bool(aft_info["ok"]),
                "transition": transition,
                "collected_before": int(bef_info["collected"]),
                "collected_after": int(aft_info["collected"]),
                "collection_equal": bool(coll_eq),
                "exit_before": int(bef_info["exit_code"]),
                "exit_after": int(aft_info["exit_code"]),
                "retries": 0,
                "error_status": err_st,
                "exclusions": tip_info["exclusions"],
                "before_failed_count": len(bef_f),
                "after_failed_count": len(aft_f),
                "newly_failed_count": len(new_f),
                "newly_fixed_count": len(fix_f),
                "line_only_ms": tim["line_only_ms"],
                "post_ast_shortcircuit_extra_ms": tim["post_ast_shortcircuit_extra_ms"],
                "pytest_after_ms": aft_info["elapsed_ms"],
            })

        # Extract paired benign-vs-breaking imported-module edits on verified live repairs in this untouched repo
        for _, p0, pat_sha, subj, patched_file, _, _ in selected:
            s_base = commit_snaps.get(p0, {})
            s_patch = commit_snaps.get(pat_sha, {})
            if patched_file not in s_base or patched_file not in s_patch:
                continue

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", pat_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            _reset_pkg_py_only(work, pkg_rel, s_base)
            _, base_pt = run_cached_pytest()
            _reset_pkg_py_only(work, pkg_rel, s_patch)
            _, patch_pt = run_cached_pytest()
            if base_pt["ok"] or not patch_pt["ok"]:
                continue

            known = set(s_base.keys())
            imp_mods = sorted(fp6.resolve_direct_imported_modules(patched_file, s_base[patched_file], known))
            if not imp_mods:
                continue

            try:
                p_defs, _ = gate.module(s_patch[patched_file])
            except (SyntaxError, ValueError):
                continue
            called_names = set()
            for _, (_, cset, _) in p_defs.items():
                called_names |= cset

            target_mod = None
            target_fn_node = None
            for im in imp_mods:
                if im.endswith("__init__.py") or im not in s_base:
                    continue
                try:
                    mtree = ast.parse(s_base[im])
                except (SyntaxError, ValueError):
                    continue
                for node in mtree.body:
                    if isinstance(node, ast.FunctionDef) and node.name in called_names:
                        target_mod = im
                        target_fn_node = node
                        break
                    elif isinstance(node, ast.ClassDef):
                        for subn in node.body:
                            if isinstance(subn, ast.FunctionDef) and (subn.name in called_names or node.name in called_names):
                                target_mod = im
                                target_fn_node = subn
                                break
                        if target_mod:
                            break
                if target_mod:
                    break
            if not target_mod or target_fn_node is None:
                continue

            benign_src = s_base[target_mod].rstrip() + "\n\ndef _untouched_v7_unused_helper(x=None):\n    return x\n"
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
            breaking_src = "".join(brk_lines)

            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            cand_u3 = gate.diff(srepo, b_ref, p_ref, 3)

            for ek, msrc in (("unused_helper", benign_src), ("change_called_function", breaking_src)):
                s_tip = {**s_base, target_mod: msrc}
                gate.git(srepo, "checkout", "-q", "--detach", b_ref)
                h_ref = gate.commit(srepo, s_tip, "h")
                dec, tim = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_tip)
                meth_hyb = bool(dec["line"] and method_only_post_ast(s_base, s_patch, s_tip))

                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", pat_sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                _reset_pkg_py_only(work, pkg_rel, s_tip)
                _, bef_pt = run_cached_pytest()
                ap_st = gate.apply(work, cand_u3)
                _, aft_pt = run_cached_pytest()
                new_f = sorted(aft_pt["failed_ids"] - bef_pt["failed_ids"])

                paired_out.append({
                    "repo": repo_name,
                    "base": p0,
                    "patch": pat_sha,
                    "patched_file": patched_file,
                    "imported_module": target_mod,
                    "called_symbol": target_fn_node.name,
                    "edit_kind": ek,
                    "git_apply_result": ap_st,
                    "collected_before": bef_pt["collected"],
                    "collected_after": aft_pt["collected"],
                    "passed_before": int(bef_pt["ok"]),
                    "passed_after": int(aft_pt["ok"]),
                    "newly_failed_count": len(new_f),
                    "line_only_admit": int(dec["line"]),
                    "line_imports_admit": int(dec["line_imports"]),
                    "symmetric_hybrid_admit": int(dec["hybrid"]),
                    "strict_admit": int(dec["strict"]),
                    "method_only_hybrid_exploratory": int(meth_hyb),
                    "retries": 0,
                    "line_only_ms": tim["line_only_ms"],
                })

    # Write blobs, license, and checkpoint to disk
    obj_dir = ROOT / "oss" / "untouched_objects"
    obj_dir.mkdir(parents=True, exist_ok=True)
    for h, raw in blobs_bytes.items():
        fp = obj_dir / h
        if not fp.is_file():
            fp.write_bytes(raw)

    if license_copied:
        lic_dir = ROOT / "oss" / "licenses_untouched"
        lic_dir.mkdir(parents=True, exist_ok=True)
        (lic_dir / license_copied[0]).write_bytes(license_copied[1])

    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    ckpt = {
        "repo": repo_name,
        "slug": slug,
        "elapsed_sec": round(time.perf_counter() - t_repo0, 2),
        "pairs_meta": pairs,
        "trees": trees_out,
        "rows": rows_out,
        "paired_rows": paired_out,
    }
    (CHECKPOINT_DIR / f"{slug}.json").write_text(json.dumps(ckpt, indent=2), encoding="utf-8")
    ver_cnt = sum(1 for r in rows_out if r["equals_later"])
    fix_cnt = sum(1 for r in rows_out if r["equals_later"] and r["transition"] == "nonpass_to_pass")
    print(
        f"  [{repo_name}] DONE in {ckpt['elapsed_sec']}s: pairs={len(rows_out)}, verified={ver_cnt}, live_fixes={fix_cnt}, paired_cross_mod={len(paired_out)}",
        flush=True,
    )
    return ckpt


def patch_cluster_ci(subset: list[dict], col_a: str, col_b: str, seed: int = 61026) -> dict:
    by_patch: dict[str, list[dict]] = {}
    for r in subset:
        by_patch.setdefault(f"{r['repo']}:{r['patch']}", []).append(r)
    keys = sorted(by_patch.keys())
    if not keys:
        return {"diff_pp": 0.0, "ci95": [0.0, 0.0], "patch_clusters": 0, "n": 0}
    n_tot = len(subset)
    point = 100.0 * (sum(1 for r in subset if r[col_a]) - sum(1 for r in subset if r[col_b])) / n_tot
    rng = random.Random(seed)
    draws = []
    for _ in range(10000):
        samp = [r for _ in range(len(keys)) for r in by_patch[rng.choice(keys)]]
        d = 100.0 * (sum(1 for r in samp if r[col_a]) - sum(1 for r in samp if r[col_b])) / len(samp)
        draws.append(d)
    draws.sort()
    return {
        "diff_pp": round(point, 2),
        "ci95": [round(draws[250], 2), round(draws[9749], 2)],
        "patch_clusters": len(keys),
        "n": n_tot,
    }


def aggregate_all() -> dict:
    frozen_meta = verify_frozen_binaries()
    all_rows = []
    all_paired = []
    all_pairs_meta = []
    all_trees = {}

    for spec in REPO_SPECS:
        ckpt_path = CHECKPOINT_DIR / f"{spec['slug']}.json"
        assert ckpt_path.is_file(), f"Missing checkpoint {ckpt_path}"
        ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
        all_pairs_meta.extend(ckpt["pairs_meta"])
        all_trees.update(ckpt["trees"])
        all_rows.extend(ckpt["rows"])
        all_paired.extend(ckpt["paired_rows"])

    for idx, r in enumerate(all_rows, start=1):
        r["row_id"] = f"untouched9_{idx:04d}"
    for idx, r in enumerate(all_paired, start=1):
        r["pair_row_id"] = f"untouched9_pair_{idx:03d}"

    with (RESULTS_DIR / "untouched_9repo_prospective_v7.csv").open("w", newline="", encoding="utf-8") as f:
        cols = ["row_id"] + [k for k in all_rows[0].keys() if k != "row_id"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(all_rows)

    if all_paired:
        with (RESULTS_DIR / "untouched_9repo_paired_edits_v7.csv").open("w", newline="", encoding="utf-8") as f:
            cols = ["pair_row_id"] + [k for k in all_paired[0].keys() if k != "pair_row_id"]
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(all_paired)

    manifest = {
        "freeze_metadata": frozen_meta,
        "repositories": [s["repo"] for s in REPO_SPECS],
        "pairs": all_pairs_meta,
        "trees": all_trees,
    }
    (ROOT / "oss/untouched_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    ver = [r for r in all_rows if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    blk = [r for r in all_rows if r["rebuild_stage"] in {"conflict", "error"}]
    noop = [r for r in all_rows if r["rebuild_stage"] == "noop"]
    fixes = [r for r in ver if r["transition"] == "nonpass_to_pass"]

    # Also pool live fixes across all 12 OSS repositories (3 core + 9 untouched)
    core_oss = list(csv.DictReader((RESULTS_DIR / "oss_live_pytest_v6.csv").open()))
    core_ver = [
        {
            "repo": r["repo"],
            "patch": r["patch"],
            "file_admit": r["file_admit"] == "True",
            "line_admit": r["line_admit"] == "True",
            "line_imports_admit": r["line_imports_admit"] == "True",
            "symmetric_hybrid_admit": r["symmetric_hybrid_admit"] == "True",
            "strict_admit": r["strict_admit"] == "True",
            "transition": r["transition"],
        }
        for r in core_oss if r["equals_later"] == "True"
    ]
    core_fixes = [r for r in core_ver if r["transition"] == "nonpass_to_pass"]
    pooled12_ver = core_ver + ver
    pooled12_fixes = core_fixes + fixes

    uh_p = [r for r in all_paired if r["edit_kind"] == "unused_helper" and r["passed_after"] == 1]
    cc_p = [r for r in all_paired if r["edit_kind"] == "change_called_function"]

    per_repo = {}
    for spec in REPO_SPECS:
        rp = spec["repo"]
        sr = [r for r in all_rows if r["repo"] == rp]
        sv = [r for r in ver if r["repo"] == rp]
        sf = [r for r in fixes if r["repo"] == rp]
        per_repo[rp] = {
            "pairs": len(sr),
            "patches": len({r["patch"] for r in sr}),
            "blocked": sum(1 for r in sr if r["rebuild_stage"] in {"conflict", "error"}),
            "noop": sum(1 for r in sr if r["rebuild_stage"] == "noop"),
            "verified": len(sv),
            "collected_median": int(statistics.median([r["collected_after"] for r in sv if r["collected_after"] > 0] or [0])),
            "verified_admit": {
                "file": sum(1 for r in sv if r["file_admit"]),
                "line": sum(1 for r in sv if r["line_admit"]),
                "line_imports": sum(1 for r in sv if r["line_imports_admit"]),
                "symmetric_hybrid": sum(1 for r in sv if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in sv if r["strict_admit"]),
                "method_only_hybrid_exploratory": sum(1 for r in sv if r["method_only_hybrid_exploratory"]),
            },
            "live_fixes_n": len(sf),
            "live_fixes_admit": {
                "file": sum(1 for r in sf if r["file_admit"]),
                "line": sum(1 for r in sf if r["line_admit"]),
                "line_imports": sum(1 for r in sf if r["line_imports_admit"]),
                "symmetric_hybrid": sum(1 for r in sf if r["symmetric_hybrid_admit"]),
                "strict": sum(1 for r in sf if r["strict_admit"]),
                "method_only_hybrid_exploratory": sum(1 for r in sf if r["method_only_hybrid_exploratory"]),
            },
        }

    unique_blobs = {h for t in all_trees.values() for h in t["blobs"].values()}
    summary = {
        "freeze_metadata": frozen_meta,
        "total_untouched_repositories": len(REPO_SPECS),
        "total_untouched_historical_triples": len(all_rows),
        "total_untouched_paired_cross_module_trials": len(all_paired),
        "total_prospective_untouched_observations": len(all_rows) + len(all_paired),
        "unique_untouched_patches": len({f"{r['repo']}:{r['patch']}" for r in all_rows}),
        "pinned_untouched_blobs_archived": len(unique_blobs),
        "stage_breakdown": {
            "blocked": len(blk),
            "noop": len(noop),
            "verified": len(ver),
            "candidate_conflicts_on_verified": sum(1 for r in ver if r["candidate_stage"] == "conflict"),
        },
        "untouched_9repo_verified_admit": {
            "n": len(ver),
            "file": sum(1 for r in ver if r["file_admit"]),
            "line": sum(1 for r in ver if r["line_admit"]),
            "line_imports": sum(1 for r in ver if r["line_imports_admit"]),
            "symmetric_hybrid": sum(1 for r in ver if r["symmetric_hybrid_admit"]),
            "strict": sum(1 for r in ver if r["strict_admit"]),
            "method_only_hybrid_exploratory": sum(1 for r in ver if r["method_only_hybrid_exploratory"]),
            "hybrid_vs_file_ci": patch_cluster_ci(ver, "symmetric_hybrid_admit", "file_admit"),
            "hybrid_vs_line_imports_ci": patch_cluster_ci(ver, "symmetric_hybrid_admit", "line_imports_admit"),
            "method_hybrid_vs_file_ci": patch_cluster_ci(ver, "method_only_hybrid_exploratory", "file_admit"),
        },
        "untouched_9repo_live_fixes": {
            "n": len(fixes),
            "file": sum(1 for r in fixes if r["file_admit"]),
            "line": sum(1 for r in fixes if r["line_admit"]),
            "line_imports": sum(1 for r in fixes if r["line_imports_admit"]),
            "symmetric_hybrid": sum(1 for r in fixes if r["symmetric_hybrid_admit"]),
            "strict": sum(1 for r in fixes if r["strict_admit"]),
            "method_only_hybrid_exploratory": sum(1 for r in fixes if r["method_only_hybrid_exploratory"]),
            "hybrid_vs_file_ci": patch_cluster_ci(fixes, "symmetric_hybrid_admit", "file_admit"),
            "hybrid_vs_line_imports_ci": patch_cluster_ci(fixes, "symmetric_hybrid_admit", "line_imports_admit"),
            "method_hybrid_vs_file_ci": patch_cluster_ci(fixes, "method_only_hybrid_exploratory", "file_admit"),
        },
        "pooled_12repo_oss_totals": {
            "verified_n": len(pooled12_ver),
            "verified_hybrid_vs_file_ci": patch_cluster_ci(pooled12_ver, "symmetric_hybrid_admit", "file_admit"),
            "verified_hybrid_vs_line_imports_ci": patch_cluster_ci(pooled12_ver, "symmetric_hybrid_admit", "line_imports_admit"),
            "live_fixes_n": len(pooled12_fixes),
            "live_fixes_file": sum(1 for r in pooled12_fixes if r["file_admit"]),
            "live_fixes_line_imports": sum(1 for r in pooled12_fixes if r["line_imports_admit"]),
            "live_fixes_symmetric_hybrid": sum(1 for r in pooled12_fixes if r["symmetric_hybrid_admit"]),
            "live_fixes_hybrid_vs_file_ci": patch_cluster_ci(pooled12_fixes, "symmetric_hybrid_admit", "file_admit"),
            "live_fixes_hybrid_vs_line_imports_ci": patch_cluster_ci(pooled12_fixes, "symmetric_hybrid_admit", "line_imports_admit"),
        },
        "untouched_paired_cross_module_summary": {
            "total_trials": len(all_paired),
            "passing_unused_helper": {
                "n": len(uh_p),
                "line_imports_admits": sum(r["line_imports_admit"] for r in uh_p),
                "symmetric_hybrid_admits": sum(r["symmetric_hybrid_admit"] for r in uh_p),
                "method_only_hybrid_admits": sum(r["method_only_hybrid_exploratory"] for r in uh_p),
            },
            "breaking_change_called_function": {
                "n": len(cc_p),
                "passed_after": sum(r["passed_after"] for r in cc_p),
                "line_only_admits": sum(r["line_only_admit"] for r in cc_p),
                "line_imports_admits": sum(r["line_imports_admit"] for r in cc_p),
                "symmetric_hybrid_admits": sum(r["symmetric_hybrid_admit"] for r in cc_p),
                "method_only_hybrid_admits": sum(r["method_only_hybrid_exploratory"] for r in cc_p),
            },
        },
        "per_repo": per_repo,
    }
    verify_frozen_binaries()
    dest = ANALYSIS_DIR / "v7_prospective_9repo_summary.json"
    dest.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_repo"}, indent=2), flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wave", type=int, choices=[1, 2])
    ap.add_argument("--aggregate", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    verify_frozen_binaries()
    if args.wave:
        specs = [s for s in REPO_SPECS if s["wave"] == args.wave]
        print(f"=== Running Pre-Frozen Prospective Wave {args.wave} ({len(specs)} untouched repos) ===", flush=True)
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(args.workers, len(specs))) as ex:
            list(ex.map(_eval_one_untouched_repo, specs))
    if args.aggregate:
        aggregate_all()
    verify_frozen_binaries()


if __name__ == "__main__":
    main()
