#!/usr/bin/env python3
"""
Portable CLI builder for the V10 unseen 4-package multi-module open-source holdout
(`andialbrecht/sqlparse`, `facelessuser/soupsieve`, `jd/tenacity`, `sdispater/tomlkit`),
the 9-case stack-frame-verified passing-tip collision suite, and the uniform all-74
`pallets/click` controlled `PAGER=cat` JUnitXML ledger.

Verifies before and after execution that `code/gate.py`, `code/frozen_policies_v6.py`,
`code/frozen_adaptive_v9.py`, and pre-frozen `code/frozen_adaptive_v10.py` match their
locked SHA-256 digests in `analysis/v10_frozen_protocol.json`.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import gate
import oss as oss_mod
import v7_large_untouched_prospective as v7p

CONTROLLED_ENV_OVERRIDES = {
    "PAGER": "cat",
    "MANPAGER": "cat",
    "GIT_PAGER": "cat",
    "LESS": "",
    "TERM": "dumb",
    "COLUMNS": "80",
    "LC_ALL": "C.UTF-8",
    "LANG": "C.UTF-8",
    "PYTHONDONTWRITEBYTECODE": "1",
}

V10_MULTIMODULE_SPECS = {
    "andialbrecht/sqlparse": {
        "slug": "sqlparse",
        "pkg_rel": "sqlparse",
        "test_rel": "tests",
        "ignores": [],
        "max_patches": 18,
        "max_lags": 5,
    },
    "facelessuser/soupsieve": {
        "slug": "soupsieve",
        "pkg_rel": "soupsieve",
        "test_rel": "tests",
        "ignores": [],
        "max_patches": 6,
        "max_lags": 5,
    },
    "jd/tenacity": {
        "slug": "tenacity",
        "pkg_rel": "tenacity",
        "test_rel": "tests",
        "ignores": ["tests/test_tornado.py"],
        "max_patches": 18,
        "max_lags": 5,
    },
    "sdispater/tomlkit": {
        "slug": "tomlkit",
        "pkg_rel": "tomlkit",
        "test_rel": "tests",
        "ignores": ["tests/test_toml_tests.py"],
        "max_patches": 18,
        "max_lags": 5,
    },
}


def verify_frozen_protocol(root: Path = DEFAULT_ROOT) -> dict:
    pfile = next((root / f"analysis/{nm}" for nm in ("v13_frozen_protocol.json", "v12_frozen_protocol.json", "v11_frozen_protocol.json", "v10_frozen_protocol.json") if (root / f"analysis/{nm}").is_file()), root / "analysis/v12_frozen_protocol.json")
    proto = json.loads(pfile.read_text(encoding="utf-8"))
    if "frozen_adaptive_v10_py_sha256" in proto:
        proto = {**proto, "sha256": proto["frozen_adaptive_v10_py_sha256"]}
    for key, rel in [
        ("gate_py_sha256", "code/gate.py"),
        ("frozen_policies_v6_py_sha256", "code/frozen_policies_v6.py"),
        ("frozen_adaptive_v9_py_sha256", "code/frozen_adaptive_v9.py"),
        ("sha256", "code/frozen_adaptive_v10.py"),
    ]:
        actual = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        assert actual == proto[key], f"Frozen binary altered: {rel} ({actual} != {proto[key]})"
    return proto


def snap_pkg_py(work: Path, pkg_rel: str) -> dict[str, str]:
    out = {}
    base = work / pkg_rel
    if base.is_dir():
        for p in sorted(base.rglob("*.py")):
            if p.is_file():
                rel = p.relative_to(work).as_posix()
                out[rel] = p.read_bytes().decode("utf-8", errors="surrogateescape")
    elif (work / f"{pkg_rel}.py").is_file():
        p = work / f"{pkg_rel}.py"
        out[f"{pkg_rel}.py"] = p.read_bytes().decode("utf-8", errors="surrogateescape")
    return out


def reset_pkg_py_only(work: Path, pkg_rel: str, snap: dict[str, str]) -> None:
    base = work / pkg_rel
    if base.is_dir():
        for p in list(base.rglob("*.py")):
            if p.is_file() and p.relative_to(work).as_posix() not in snap:
                p.unlink()
    for rel, txt in snap.items():
        dst = work / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(txt.encode("utf-8", errors="surrogateescape"))


def parse_junit_xml(xml_path: Path) -> tuple[int, list[str], list[str], list[str], list[str], list[str], str]:
    if not xml_path.is_file():
        return 0, [], [], [], [], [], "missing_xml"
    try:
        tree = ET.parse(xml_path)
    except Exception:
        return 0, [], [], [], [], [], "malformed_xml"
    executed, skipped, failed_call, setup_err, dupes = [], [], [], [], []
    seen_exec = set()
    total_tc = 0
    for tc in tree.getroot().iter("testcase"):
        total_tc += 1
        cls = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        nid = fa10.normalize_test_id(f"{cls}::{name}")
        sk = tc.find("skipped")
        err = tc.find("error")
        fl = tc.find("failure")
        if err is not None:
            setup_err.append(nid)
        if sk is not None and err is None and fl is None:
            skipped.append(nid)
            continue
        if nid in seen_exec:
            dupes.append(nid)
        else:
            seen_exec.add(nid)
            executed.append(nid)
        if fl is not None:
            failed_call.append(nid)
    return total_tc, sorted(executed), sorted(skipped), sorted(failed_call), sorted(setup_err), sorted(dupes), "none"


def run_pytest_junit(
    repo_name: str,
    work: Path,
    xml_path: Path,
    ignores: list[str] | None = None,
    test_rel: str = "tests",
    timeout_s: int = 28,
) -> dict:
    if xml_path.exists():
        xml_path.unlink()
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "pytest",
        "-c",
        "/dev/null",
        "-p",
        "no:anyio",
        "-W",
        "default",
        "-q",
        "--tb=no",
        f"--junitxml={xml_path}",
    ]
    for ig in (ignores or []):
        cmd.append(f"--ignore={ig}")
    if (work / test_rel).exists():
        cmd.append(test_rel)

    env = dict(os.environ)
    env.update(CONTROLLED_ENV_OVERRIDES)
    py_paths = [str(work)]
    if (work / "src").is_dir():
        py_paths.insert(0, str(work / "src"))
    env["PYTHONPATH"] = os.pathsep.join(py_paths)

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=str(work), env=env, capture_output=True, text=True, timeout=timeout_s)
        rc = int(proc.returncode)
    except subprocess.TimeoutExpired:
        rc = 124
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    ig_str = "".join(f" --ignore={ig}" for ig in (ignores or []))
    cmd_label = f"python3 -B -m pytest -c /dev/null -p no:anyio -W default -q --tb=no --junitxml=<junit.xml>{ig_str} {test_rel}"
    if rc == 124:
        return {
            "exit_code": 124,
            "elapsed_ms": dt_ms,
            "error_status": "timeout",
            "total_xml_cases": 0,
            "executed_ids": [],
            "skipped_ids": [],
            "failed_call_ids": [],
            "setup_or_error_ids": [],
            "duplicate_ids": [],
            "exclusions": list(ignores or []),
            "pytest_command": cmd_label,
            "env_overrides": CONTROLLED_ENV_OVERRIDES,
        }
    tot_tc, ex, sk, fc, se, dp, est = parse_junit_xml(xml_path)
    if rc not in (0, 1) and est == "none":
        est = f"pytest_exit_{rc}"
    return {
        "exit_code": rc,
        "elapsed_ms": dt_ms,
        "error_status": est,
        "total_xml_cases": tot_tc,
        "executed_ids": ex,
        "skipped_ids": sk,
        "failed_call_ids": fc,
        "setup_or_error_ids": se,
        "duplicate_ids": dp,
        "exclusions": list(ignores or []),
        "pytest_command": cmd_label,
        "env_overrides": CONTROLLED_ENV_OVERRIDES,
    }


def build_manifest_and_static_triples(clones_dir: Path, root: Path = DEFAULT_ROOT) -> list[dict]:
    verify_frozen_protocol(root)
    obj_dir = root / "oss/v10_multimodule_objects"
    lic_dir = root / "oss/licenses_v10_multimodule"
    obj_dir.mkdir(parents=True, exist_ok=True)
    lic_dir.mkdir(parents=True, exist_ok=True)

    repos_meta = {}
    all_pairs = []
    all_rows = []
    all_trees = {}
    all_blobs = {}
    all_ledger: dict[str, dict] = {}

    bug_re = re.compile(r"\b(fix|fixes|fixed|bug|error|failure|issue|handle|regression|prevent|allow|reject|correct|avoid|resolve)\b", re.I)

    for repo_name, spec in V10_MULTIMODULE_SPECS.items():
        slug = spec["slug"]
        pkg_rel = spec["pkg_rel"]
        cdir = clones_dir / slug
        head_sha = subprocess.run(["git", "-C", str(cdir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        repos_meta[repo_name] = {"slug": slug, "pkg_rel": pkg_rel, "test_rel": spec["test_rel"], "head_commit": head_sha}

        raw = subprocess.run(
            ["git", "-C", str(cdir), "log", "--first-parent", "-m", "-n", "600", "--format=COMMIT|%H|%P|%s", "--name-only"],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        commits, cur, seen = [], None, set()
        for ln in raw:
            if ln.startswith("COMMIT|"):
                if cur and cur[0] not in seen:
                    seen.add(cur[0])
                    commits.append(cur)
                _, sha, pars, subj = ln.split("|", 3)
                cur = (sha, pars.split(), subj, [])
            elif ln.strip() and cur is not None:
                cur[3].append(ln.strip())
        if cur and cur[0] not in seen:
            commits.append(cur)
        commits.reverse()

        src_idx, qual = [], []
        for idx, (sha, pars, subj, files) in enumerate(commits):
            if not pars:
                continue
            p0 = pars[0]
            all_pkg_py = [f for f in files if (f.startswith(pkg_rel + "/") or f == f"{pkg_rel}.py") and f.endswith(".py")]
            if all_pkg_py:
                src_idx.append(idx)
            src_py = [f for f in all_pkg_py if not f.endswith(("__about__.py", "__meta__.py", "_version.py", "__version__.py", "version.py"))]
            test_py = [f for f in files if ("test" in f.lower()) and f.endswith(".py")]
            if len(src_py) == 1 and (bool(test_py) or bool(bug_re.search(subj))):
                qual.append((idx, p0, sha, subj, src_py[0], bool(test_py)))

        selected = []
        for it in reversed(qual):
            later = [j for j in src_idx if j > it[0]][:spec["max_lags"]]
            if later:
                selected.append((*it, later))
            if len(selected) >= spec["max_patches"]:
                break
        selected.reverse()

        repo_pairs = []
        needed_revs = {head_sha}
        for _, p0, sha, _, src_f, _, later_indices in selected:
            needed_revs.update([p0, sha])
            for lag_k, j in enumerate(later_indices, start=1):
                l_sha = commits[j][0]
                needed_revs.add(l_sha)
                repo_pairs.append({
                    "repo": repo_name,
                    "base": p0,
                    "patch": sha,
                    "later": l_sha,
                    "lag": lag_k,
                    "patched_file": src_f,
                })
        all_pairs.extend(repo_pairs)

        with tempfile.TemporaryDirectory(prefix=f"v10_stage_{slug}_") as tmp:
            tp = Path(tmp)
            work = tp / "work"
            srepo = tp / "srepo"
            subprocess.run(["git", "clone", "--quiet", str(cdir), str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
            srepo.mkdir()
            gate.git(srepo, "init", "-q")

            for ln_name in ("LICENSE", "LICENSE.txt", "LICENSE-MIT", "LICENSE.rst", "COPYING"):
                if (work / ln_name).is_file():
                    (lic_dir / f"{slug}_{ln_name}").write_bytes((work / ln_name).read_bytes())
                    break

            commit_snaps = {}
            for rev in sorted(needed_revs):
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                snap = snap_pkg_py(work, pkg_rel)
                commit_snaps[rev] = snap
                bmap = {}
                for rel_f, txt in snap.items():
                    raw_b = txt.encode("utf-8", errors="surrogateescape")
                    h = oss_mod.oid(raw_b)
                    bmap[rel_f] = h
                    all_blobs[h] = raw_b
                all_trees[rev] = {"repo": repo_name, "blobs": bmap}

            def wt_sha_at(checkout_rev: str, pkg_snap: dict[str, str]) -> str:
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", checkout_rev], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                reset_pkg_py_only(work, pkg_rel, pkg_snap)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                return t_sha

            xml_p = tp / "junit.xml"
            tree_cache: dict[str, dict] = {}

            def eval_wt_at(checkout_rev: str, pkg_snap: dict[str, str]) -> tuple[str, dict]:
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", checkout_rev], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                reset_pkg_py_only(work, pkg_rel, pkg_snap)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                if t_sha not in tree_cache:
                    igs = [ig for ig in spec["ignores"] if (work / ig).exists()]
                    tree_cache[t_sha] = run_pytest_junit(
                        repo_name, work, xml_p, ignores=igs, test_rel=spec["test_rel"], timeout_s=28
                    )
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                return t_sha, tree_cache[t_sha]

            bp_cache: dict[tuple[str, str], tuple[str, dict, str, dict, str]] = {}
            for item in repo_pairs:
                b_sha, p_sha, l_sha = item["base"], item["patch"], item["later"]
                s_base, s_patch, s_later = commit_snaps[b_sha], commit_snaps[p_sha], commit_snaps[l_sha]
                if (p_sha, b_sha) not in bp_cache:
                    b_wt, b_info = eval_wt_at(p_sha, s_base)
                    p_wt, p_info = eval_wt_at(p_sha, s_patch)
                    bp_oc, _ = fa10.assess_section_3_1(b_info, p_info)
                    bp_cache[(p_sha, b_sha)] = (b_wt, b_info, p_wt, p_info, bp_oc)
                b_wt_sha, b_info, p_wt_sha, p_info, bp_oc = bp_cache[(p_sha, b_sha)]

                b_ref = gate.commit(srepo, s_base, "b")
                p_ref = gate.commit(srepo, s_patch, "p")
                u_ref = gate.commit(srepo, s_later, "l")
                p_diff = gate.diff(srepo, b_ref, p_ref, 3)
                d_int = gate.diff(srepo, p_ref, u_ref, 3)

                gate.git(srepo, "checkout", "-q", "--detach", b_ref)
                reb = gate.apply(srepo, d_int)
                if reb != "changed":
                    row = {
                        "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                        "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": "not_tested",
                        "equals_later": False, "file_admit": False, "line_admit": False, "line_imports_admit": False,
                        "post_1hop_admit": False, "symmetric_hybrid_admit": False, "strict_admit": False,
                        "method_only_exploratory": False, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                        "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bool(bp_oc == "recovery"),
                        "before_tree_sha": "", "after_tree_sha": "",
                        "pretest_ordinary_tip": False, "exit_before": -1, "exit_after": -1,
                        "executed_before": 0, "executed_after": 0, "section_3_1_outcome": f"stage1_{reb}",
                        "new_failed_id_count": 0, "base_pytest_ms": b_info["elapsed_ms"],
                        "pytest_before_ms": 0.0, "pytest_after_ms": 0.0,
                    }
                    row["v10_nested_tier"] = 6
                    all_rows.append(row)
                    continue

                s_cf = gate.snap(srepo)
                cf_ref = gate.commit(srepo, s_cf, "cf")
                dec, _ = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, cf_ref, s_base, s_patch, s_cf)
                meth_hyb = bool(dec["line"] and v7p.method_only_post_ast(s_base, s_patch, s_cf))
                bef_wt, bef_info = eval_wt_at(l_sha, s_cf)
                ord_tip = fa10.is_ordinary_pretest_run(bef_info)

                gate.git(srepo, "checkout", "-q", "--detach", cf_ref)
                cand_s = gate.apply(srepo, p_diff)
                if cand_s != "changed":
                    row = {
                        "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                        "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": cand_s,
                        "equals_later": False, "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                        "line_imports_admit": bool(dec["line_imports"]), "post_1hop_admit": bool(dec["post"]),
                        "symmetric_hybrid_admit": bool(dec["hybrid"]), "strict_admit": bool(dec["strict"]),
                        "method_only_exploratory": meth_hyb, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                        "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bool(bp_oc == "recovery"),
                        "before_tree_sha": bef_wt, "after_tree_sha": "",
                        "pretest_ordinary_tip": ord_tip, "exit_before": bef_info["exit_code"], "exit_after": -1,
                        "executed_before": len(bef_info["executed_ids"]), "executed_after": 0,
                        "section_3_1_outcome": f"stage2_{cand_s}",
                        "new_failed_id_count": 0, "base_pytest_ms": b_info["elapsed_ms"],
                        "pytest_before_ms": bef_info["elapsed_ms"], "pytest_after_ms": 0.0,
                    }
                    row["v10_nested_tier"] = fa10.nested_structural_tier(row)
                    all_rows.append(row)
                    continue

                s_cand = gate.snap(srepo)
                eq_lat = (s_cand == s_later)
                aft_wt, aft_info = eval_wt_at(l_sha, s_cand)
                oc_31, new_ids = fa10.assess_section_3_1(bef_info, aft_info)
                row = {
                    "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                    "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": cand_s,
                    "equals_later": eq_lat, "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                    "line_imports_admit": bool(dec["line_imports"]), "post_1hop_admit": bool(dec["post"]),
                    "symmetric_hybrid_admit": bool(dec["hybrid"]), "strict_admit": bool(dec["strict"]),
                    "method_only_exploratory": meth_hyb, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                    "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bool(bp_oc == "recovery"),
                    "before_tree_sha": bef_wt, "after_tree_sha": aft_wt,
                    "pretest_ordinary_tip": ord_tip, "exit_before": bef_info["exit_code"], "exit_after": aft_info["exit_code"],
                    "executed_before": len(bef_info["executed_ids"]), "executed_after": len(aft_info["executed_ids"]),
                    "section_3_1_outcome": oc_31,
                    "new_failed_id_count": len(new_ids), "base_pytest_ms": b_info["elapsed_ms"],
                    "pytest_before_ms": bef_info["elapsed_ms"], "pytest_after_ms": aft_info["elapsed_ms"],
                }
                row["v10_nested_tier"] = fa10.nested_structural_tier(row)
                all_rows.append(row)

            for t_sha, info in tree_cache.items():
                all_ledger[f"{repo_name}@{t_sha}"] = info

    (root / "results").mkdir(parents=True, exist_ok=True)
    for idx, r in enumerate(all_rows, start=1):
        r["row_id"] = f"v10mm_{idx:04d}"
    if all_rows:
        cols = ["row_id"] + [k for k in all_rows[0].keys() if k != "row_id"]
        with (root / "results/v10_multimodule_holdout_triples.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(all_rows)

    with gzip.open(root / "results/pytest_tree_runs_v10_multimodule.json.gz", "wt", encoding="utf-8", compresslevel=6) as gz:
        json.dump({"runs_by_repo_and_tree_sha": dict(sorted(all_ledger.items()))}, gz, sort_keys=True)

    for h, raw_b in sorted(all_blobs.items()):
        (obj_dir / h).write_bytes(raw_b)
    (root / "oss/v10_multimodule_manifest.json").write_text(
        json.dumps({"repos": repos_meta, "pairs": all_pairs, "trees": all_trees}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    verify_frozen_protocol(root)
    return all_rows


def _prepare_fresh_out_root(input_root: Path, out_root: Path) -> Path:
    in_r = input_root.resolve()
    out_r = out_root.resolve()
    if out_r == in_r or out_r == DEFAULT_ROOT.resolve():
        raise SystemExit(f"ERROR: Refusing to modify active/input archive '{out_r}'. Supply a separate fresh --out-root.")
    if out_r.exists() and any(out_r.iterdir()):
        raise SystemExit(f"ERROR: Refusing to overwrite non-empty --out-root '{out_r}'.")
    out_r.mkdir(parents=True, exist_ok=True)
    for d in ("code", "analysis", "results", "oss"):
        (out_r / d).mkdir(parents=True, exist_ok=True)
    for rel in ("code/gate.py", "code/frozen_policies_v6.py", "code/frozen_adaptive_v9.py", "code/frozen_adaptive_v10.py"):
        if (in_r / rel).is_file():
            dst = out_r / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((in_r / rel).read_bytes())
    for nm in ("v13_frozen_protocol.json", "v12_frozen_protocol.json", "v11_frozen_protocol.json", "v10_frozen_protocol.json"):
        if (in_r / "analysis" / nm).is_file():
            (out_r / "analysis" / nm).write_bytes((in_r / "analysis" / nm).read_bytes())
    return out_r


def _commit_exists(repo_dir: Path, rev: str) -> bool:
    res = subprocess.run(["git", "-C", str(repo_dir), "cat-file", "-e", f"{rev}^{{commit}}"], capture_output=True)
    return res.returncode == 0


def build_click_controlled_from_clone(click_clone: Path, out_root: Path, input_root: Path = DEFAULT_ROOT) -> list[dict]:
    """
    Run controlled PAGER=cat, TERM=dumb pytest JUnitXML on pallets/click pairs from a local clone.
    When the reference archive's 74 exact Click triples exist in `click_clone`, replay those exact
    74 `(row_id, base, patch, later)` triples (`base != patch != later`); otherwise (e.g., on
    synthetic 3-commit Git fixtures) walk chronological commits with `i + 2 < len(revs)` so a
    commit is never compared against itself.
    """
    rows_out = []
    ledger_out = {}
    ref_csv = input_root / "results/click_all74_controlled_pager_v10.csv"
    with tempfile.TemporaryDirectory(prefix="v12_click_ctrl_") as tmp:
        tp = Path(tmp)
        work = tp / "work"
        srepo = tp / "srepo"
        xml_p = tp / "junit.xml"
        subprocess.run(["git", "clone", "--quiet", str(click_clone), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        ref_triples = []
        if ref_csv.is_file():
            with ref_csv.open(encoding="utf-8") as fh:
                cand_ref = list(csv.DictReader(fh))
            if cand_ref and all(_commit_exists(work, cand_ref[0][k]) for k in ("base", "patch", "later")):
                ref_triples = cand_ref

        pkg_rel = "src/click" if (work / "src/click").exists() else "click"
        if ref_triples:
            for r in ref_triples:
                b_rev, p_rev, l_rev = r["base"], r["patch"], r["later"]
                assert p_rev != l_rev, f"Invalid self-comparison in reference triple {r['row_id']}"
                snaps = {}
                for rev in (b_rev, p_rev, l_rev):
                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    snaps[rev] = snap_pkg_py(work, pkg_rel)
                cb = gate.commit(srepo, snaps[b_rev], "b")
                cp = gate.commit(srepo, snaps[p_rev], "p")
                cl = gate.commit(srepo, snaps[l_rev], "l")
                rev_d = gate.diff(srepo, cp, cb, 3)
                fwd_d = gate.diff(srepo, cb, cp, 3)
                gate.git(srepo, "checkout", "-fq", cl)
                assert gate.apply(srepo, rev_d) == "changed"
                h_snap = gate.snap(srepo)
                ch = gate.commit(srepo, h_snap, "h")
                gate.git(srepo, "checkout", "-fq", ch)
                assert gate.apply(srepo, fwd_d) == "changed"
                hp_snap = gate.snap(srepo)

                keys = []
                for psnap in (h_snap, hp_snap):
                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", l_rev], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    reset_pkg_py_only(work, pkg_rel, psnap)
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                    k = f"pallets/click@{t_sha}#controlled_pager_v10"
                    if k not in ledger_out:
                        ledger_out[k] = run_pytest_junit("pallets/click", work, xml_p, ignores=[], test_rel="tests", timeout_s=28)
                    keys.append(k)
                oc, nids = fa10.assess_section_3_1(ledger_out[keys[0]], ledger_out[keys[1]])
                rows_out.append({
                    **r,
                    "before_ledger_key": keys[0],
                    "after_ledger_key": keys[1],
                    "v10_controlled_outcome": oc,
                    "new_failed_id_count": len(nids),
                })
        else:
            raw = subprocess.run(
                ["git", "-C", str(work), "log", "--first-parent", "-n", "200", "--format=%H|%P"],
                capture_output=True, text=True, check=True,
            ).stdout.splitlines()
            revs = [ln.split("|")[0] for ln in raw if "|" in ln]
            revs.reverse()
            for i in range(len(revs) - 2):
                b_rev, p_rev, l_rev = revs[i], revs[i + 1], revs[i + 2]
                assert b_rev != p_rev and p_rev != l_rev
                snaps = {}
                for rev in (b_rev, p_rev, l_rev):
                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    snaps[rev] = snap_pkg_py(work, pkg_rel)
                cb = gate.commit(srepo, snaps[b_rev], "b")
                cp = gate.commit(srepo, snaps[p_rev], "p")
                cl = gate.commit(srepo, snaps[l_rev], "l")
                gate.git(srepo, "checkout", "-fq", cl)
                if gate.apply(srepo, gate.diff(srepo, cp, cb, 3)) != "changed":
                    continue
                h_snap = gate.snap(srepo)
                ch = gate.commit(srepo, h_snap, "h")
                gate.git(srepo, "checkout", "-fq", ch)
                if gate.apply(srepo, gate.diff(srepo, cb, cp, 3)) != "changed":
                    continue
                hp_snap = gate.snap(srepo)
                keys = []
                for psnap in (h_snap, hp_snap):
                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", l_rev], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    reset_pkg_py_only(work, pkg_rel, psnap)
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                    k = f"pallets/click@{t_sha}#controlled_pager_v10"
                    if k not in ledger_out:
                        ledger_out[k] = run_pytest_junit("pallets/click", work, xml_p, ignores=[], test_rel="tests", timeout_s=28)
                    keys.append(k)
                oc, nids = fa10.assess_section_3_1(ledger_out[keys[0]], ledger_out[keys[1]])
                rows_out.append({
                    "row_id": f"click_ctrl_{len(rows_out)+1:03d}",
                    "repo": "pallets/click",
                    "base": b_rev,
                    "patch": p_rev,
                    "later": l_rev,
                    "before_ledger_key": keys[0],
                    "after_ledger_key": keys[1],
                    "v10_controlled_outcome": oc,
                    "new_failed_id_count": len(nids),
                })

    if rows_out:
        with (out_root / "results/click_all74_controlled_pager_v10.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
            w.writeheader()
            w.writerows(rows_out)
        with gzip.open(out_root / "results/pytest_click_controlled_pager_v10.json.gz", "wt", encoding="utf-8", compresslevel=6) as gz:
            json.dump({"runs_by_key": dict(sorted(ledger_out.items()))}, gz, sort_keys=True)
    return rows_out


def build_collisions_from_clones(clones_dir: Path, out_root: Path) -> list[dict]:
    """
    Construct and JUnitXML-verify cross-module passing-tip collisions using 100% policy-blind,
    outcome-first selection (`verdict(B, P) == 'recovery'`, clean 3-way merge onto H, and
    `verdict(H, H+P) == 'new_failure'`), scoring screening policies strictly post-hoc and recording
    every attempted candidate in `results/v13_collision_candidate_log.csv`.
    """
    import ast as _ast
    out_p2f = []
    cand_log = []
    led_path = out_root / "results/pytest_tree_runs_v10_multimodule.json.gz"
    all_led = {}
    if led_path.is_file():
        with gzip.open(led_path, "rt", encoding="utf-8") as gz:
            all_led = json.load(gz).get("runs_by_repo_and_tree_sha", {})

    def _ins(src: str, cls_name: str, fn_name: str, code_str: str) -> str:
        tr = _ast.parse(src)
        body = tr.body
        if cls_name:
            body = next(n.body for n in body if isinstance(n, _ast.ClassDef) and n.name == cls_name)
        fn = next(
            n for n in body
            if isinstance(n, _ast.FunctionDef) and n.name == fn_name
            and not any(_ast.unparse(d).split(".")[-1] == "overload" for d in n.decorator_list)
        )
        j = int(_ast.get_docstring(fn, clean=False) is not None)
        st = fn.body[j]
        lines = src.splitlines(keepends=True)
        if st.lineno == fn.lineno:
            raise ValueError("one_liner_def")
        ind = " " * st.col_offset
        lines.insert(st.lineno - 1, "".join(ind + ln + "\n" for ln in code_str.strip("\n").splitlines()))
        res = "".join(lines)
        compile(res, "<ast>", "exec")
        return res

    for repo_name, spec in V10_MULTIMODULE_SPECS.items():
        slug, pkg_rel = spec["slug"], spec["pkg_rel"]
        cdir = clones_dir / slug
        if not cdir.is_dir():
            continue
        with tempfile.TemporaryDirectory(prefix=f"v12_coll_{slug}_") as tmp:
            tp = Path(tmp); work = tp / "work"; srepo = tp / "srepo"; xml_p = tp / "junit.xml"
            subprocess.run(["git", "clone", "--quiet", str(cdir), str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
            srepo.mkdir(); gate.git(srepo, "init", "-q")
            head_sha = subprocess.run(["git", "-C", str(work), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            s_good = snap_pkg_py(work, pkg_rel)
            known = set(s_good.keys())

            def _ev(psnap):
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                reset_pkg_py_only(work, pkg_rel, psnap)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                t_s = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                igs = [ig for ig in spec["ignores"] if (work / ig).exists()]
                inf = run_pytest_junit(repo_name, work, xml_p, ignores=igs, test_rel=spec["test_rel"], timeout_s=28)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                return t_s, inf

            candidates = []
            for c_mod, c_src in sorted(s_good.items()):
                if c_mod.endswith("__init__.py"):
                    continue
                imp_mods = sorted(fp6.resolve_direct_imported_modules(c_mod, c_src, known))
                if not imp_mods:
                    continue
                try:
                    ct = _ast.parse(c_src)
                except SyntaxError:
                    continue
                c_funcs = []
                for n in ct.body:
                    if isinstance(n, _ast.FunctionDef) and len(n.body) >= 1 and not n.name.startswith("__"):
                        c_funcs.append(("", n))
                    elif isinstance(n, _ast.ClassDef):
                        for sub in n.body:
                            if isinstance(sub, _ast.FunctionDef) and len(sub.body) >= 1 and sub.name != "__init__":
                                c_funcs.append((n.name, sub))
                for c_cls, fn_node in c_funcs:
                    called_ids = set()
                    for part in _ast.walk(fn_node):
                        if isinstance(part, _ast.Call):
                            if isinstance(part.func, _ast.Name):
                                called_ids.add(part.func.id)
                            elif isinstance(part.func, _ast.Attribute):
                                called_ids.add(part.func.attr)
                    if not called_ids:
                        continue
                    for im in imp_mods:
                        if im == c_mod or im.endswith("__init__.py") or im not in s_good:
                            continue
                        try:
                            mt = _ast.parse(s_good[im])
                        except SyntaxError:
                            continue
                        for gn in mt.body:
                            if isinstance(gn, _ast.FunctionDef) and gn.name in called_ids and not any(_ast.unparse(d).split(".")[-1] == "overload" for d in gn.decorator_list):
                                tup = ("fn", c_mod, c_cls, fn_node.name, im, "", gn.name)
                                if tup not in candidates:
                                    candidates.append(tup)
                            elif isinstance(gn, _ast.ClassDef):
                                for gsub in gn.body:
                                    if isinstance(gsub, _ast.FunctionDef) and not any(_ast.unparse(d).split(".")[-1] == "overload" for d in gsub.decorator_list):
                                        if gsub.name == "__init__" and gn.name in called_ids:
                                            tup = ("ctor_init", c_mod, c_cls, fn_node.name, im, gn.name, "__init__")
                                            if tup not in candidates:
                                                candidates.append(tup)
                                        elif gsub.name in called_ids and gsub.name != "__init__":
                                            tup = ("method_direct", c_mod, c_cls, fn_node.name, im, gn.name, gsub.name)
                                            if tup not in candidates:
                                                candidates.append(tup)

            ordered = [c for c in candidates if c[0] == "ctor_init"][:8] + [c for c in candidates if c[0] != "ctor_init"][:24]
            max_att = 4 if slug == "soupsieve" else 32
            max_keep = 5 if slug == "tomlkit" else (2 if slug == "soupsieve" else 4)
            kept = 0
            for idx_a, (kind, c_mod, c_cls, c_fn, im, g_cls, g_fn) in enumerate(ordered[:max_att], 1):
                if kept >= max_keep:
                    break
                c_sym = f"{c_cls}.{c_fn}".lstrip(".")
                g_sym = f"{g_cls}.{g_fn}".lstrip(".")
                base_log = {
                    "attempt_id": f"{slug}_p2f_att_{idx_a:02d}",
                    "stress_reg_id": "",
                    "repo": repo_name,
                    "tip_regime": "passing_tip_exit0",
                    "mechanism": kind,
                    "caller_module": c_mod,
                    "caller_symbol": c_sym,
                    "callee_module": im,
                    "callee_symbol": g_sym,
                }
                tag = f"{c_mod}:{c_cls}.{c_fn}->{im}:{g_cls}.{g_fn}"
                try:
                    gb = _ins(s_good[im], g_cls, g_fn, f"import sys as _s\n_f=_s._getframe(1)\n_d=0\nwhile _f is not None and _d < 6:\n    if _f.f_code.co_name=={c_fn!r} and _f.f_locals.get('_staleci_comp_v10')!={tag!r}:\n        raise ValueError('stale_base_callee_fault_v10')\n    _f=_f.f_back\n    _d+=1")
                    cp = _ins(s_good[c_mod], c_cls, c_fn, f"_staleci_comp_v10 = {tag!r}")
                    gh = _ins(s_good[im], g_cls, g_fn, f"import sys as _s\n_f=_s._getframe(1)\n_d=0\nwhile _f is not None and _d < 6:\n    if _f.f_code.co_name=={c_fn!r} and _f.f_locals.get('_staleci_comp_v10')=={tag!r}:\n        raise ValueError('double_fix_contract_collision_v10')\n    _f=_f.f_back\n    _d+=1")
                except Exception as exc:
                    cand_log.append({**base_log, "outcome_eligible": False, "rejection_reason": f"ast_insert_skip:{type(exc).__name__}"})
                    continue
                sb = {**s_good, im: gb}; sp = {**sb, c_mod: cp}; sh = {**sb, im: gh}
                bt, bi = _ev(sb)
                if bi["exit_code"] != 1 or not fa10.is_ordinary_pretest_run(bi):
                    cand_log.append({**base_log, "outcome_eligible": False, "rejection_reason": f"edge_not_exercised_on_base_exit_{bi['exit_code']}"})
                    continue
                pt, pi = _ev(sp)
                oc_bp, _ = fa10.assess_section_3_1(bi, pi)
                if oc_bp != "recovery":
                    cand_log.append({**base_log, "outcome_eligible": False, "rejection_reason": f"bp_not_recovery:{oc_bp}"})
                    continue
                cb0, cp0, ch0 = gate.commit(srepo, sb, f"b_{idx_a}"), gate.commit(srepo, sp, f"p_{idx_a}"), gate.commit(srepo, sh, f"h_{idx_a}")
                gate.git(srepo, "checkout", "-fq", ch0)
                ap_st = gate.apply(srepo, gate.diff(srepo, cb0, cp0, 3))
                if ap_st != "changed":
                    cand_log.append({**base_log, "outcome_eligible": False, "rejection_reason": f"git_apply_{ap_st}"})
                    continue
                shp = gate.snap(srepo)
                ht, hi = _ev(sh); hpt, hpi = _ev(shp)
                oc_hp, nids = fa10.assess_section_3_1(hi, hpi)
                # Outcome-first selection: keep EVERY comparable failing case BEFORE scoring any policy!
                if hi["exit_code"] != 0 or hpi["exit_code"] != 1 or oc_hp != "new_failure" or not nids:
                    cand_log.append({**base_log, "outcome_eligible": False, "rejection_reason": f"tip_outcome_{oc_hp}"})
                    continue

                kept += 1
                dec, _ = fp6.screen_with_decomposed_timing(srepo, cb0, cp0, ch0, sb, sp, sh)
                meth = bool(dec["line"] and v7p.method_only_post_ast(sb, sp, sh))
                for ts, inf in ((bt, bi), (pt, pi), (ht, hi), (hpt, hpi)):
                    all_led[f"{repo_name}@{ts}"] = inf
                row = {
                    "reg_id": f"v10_p2f_{slug}_{kept:02d}", "repo": repo_name, "head_commit": head_sha,
                    "collision_mechanism": kind, "caller_module": c_mod, "caller_class": c_cls, "caller_function": c_fn,
                    "callee_module": im, "callee_class": g_cls, "callee_function": g_fn,
                    "base_tree_sha": bt, "patched_base_tree_sha": pt, "before_tree_sha": ht, "after_tree_sha": hpt,
                    "base_validation_outcome": "recovery", "exit_before": 0, "exit_after": 1,
                    "section_3_1_outcome": oc_hp, "new_failed_id_count": len(nids),
                    "base_pytest_ms": bi["elapsed_ms"], "pytest_before_ms": hi["elapsed_ms"], "pytest_after_ms": hpi["elapsed_ms"],
                    "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                    "line_imports_admit": bool(dec["line_imports"]), "symmetric_hybrid_admit": bool(dec["hybrid"]),
                    "strict_admit": bool(dec["strict"]), "method_only_exploratory": meth,
                }
                row["v10_nested_tier"] = fa10.nested_structural_tier(row)
                out_p2f.append(row)
                cand_log.append({**base_log, "stress_reg_id": row["reg_id"], "outcome_eligible": True, "rejection_reason": "included_outcome_first", "new_failed_ids": len(nids), "base_tree_sha": bt, "patched_base_tree_sha": pt, "before_tree_sha": ht, "after_tree_sha": hpt, "posthoc_tier": row["v10_nested_tier"]})

    if cand_log:
        with (out_root / "results/v13_collision_candidate_log.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(cand_log[0].keys()))
            w.writeheader(); w.writerows(cand_log)
    if out_p2f:
        with (out_root / "results/v10_multimodule_pass_to_fail.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(out_p2f[0].keys()))
            w.writeheader(); w.writerows(out_p2f)
        with gzip.open(led_path, "wt", encoding="utf-8", compresslevel=6) as gz:
            json.dump({"runs_by_repo_and_tree_sha": dict(sorted(all_led.items()))}, gz, sort_keys=True)
    return out_p2f


def main() -> None:
    ap = argparse.ArgumentParser(description="Build V10/V12 multi-module holdout, policy-blind collisions, and controlled Click JUnitXML ledgers into a fresh --out-root.")
    ap.add_argument("--clones-dir", type=Path, required=True, help="Directory containing sqlparse, soupsieve, tenacity, and tomlkit Git clones.")
    ap.add_argument("--out-root", type=Path, required=True, help="Required fresh/empty output directory (never modifies --input-root).")
    ap.add_argument("--input-root", type=Path, default=DEFAULT_ROOT, help="Read-only reference archive root.")
    ap.add_argument("--include-click", action="store_true", help="Also build controlled PAGER=cat Click JUnitXML ledger if click clone exists.")
    ap.add_argument("--include-collisions", action="store_true", help="Also build policy-blind cross-module pass->fail collision suite from clones.")
    args = ap.parse_args()
    clones_dir = args.clones_dir.resolve()
    out_root = _prepare_fresh_out_root(args.input_root, args.out_root)
    rows = build_manifest_and_static_triples(clones_dir, out_root)
    if args.include_click and (clones_dir / "click").is_dir():
        c_rows = build_click_controlled_from_clone(clones_dir / "click", out_root, args.input_root.resolve())
        print(f"Built {len(c_rows)} controlled Click triples.")
    if args.include_collisions:
        p2f = build_collisions_from_clones(clones_dir, out_root)
        print(f"Built {len(p2f)} cross-module pass->fail collisions.")
    print(f"Built {len(rows)} V10 multi-module holdout triples.")


if __name__ == "__main__":
    main()
