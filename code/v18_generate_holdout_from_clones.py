#!/usr/bin/env python3
"""
Non-destructive portable CLI builder (`code/v18_generate_holdout_from_clones.py`) for the
V18 4-package fresh unseen open-source Python holdout (Cohort B):
  - `Kozea/cssselect2`
  - `pyparsing/pyparsing`
  - `pytoolz/toolz`
  - `Textualize/rich`

Verifies all 6 frozen SHA-256 digests (`gate.py`, `frozen_policies_v6.py`, `frozen_adaptive_v9.py`,
`frozen_adaptive_v10.py`, `frozen_v15_onepass_holdout.py`, and `frozen_v18_policies.py`) before
and after execution. Executes strictly serially (1 pytest worker at a time) for contention-free
timing measurements, with `--tree-cache-dir` and `--max-new-runs` checkpointing.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v18_policies as fv18
import gate
import oss as oss_mod
import v7_large_untouched_prospective as v7p
import v10_generate_holdout_from_clones as v10g

HEAD_COLLECTION_SETTINGS: dict[str, dict] = {
    "Kozea/cssselect2": {
        "ignores": [],
        "extra_pytest_args": [],
        "unset_env_keys": [],
    },
    "pyparsing/pyparsing": {
        "ignores": [
            "tests/test_diagram.py",
            "tests/test_examples.py",
        ],
        "extra_pytest_args": [
            "-k",
            "not Test04_WithPackrat and not Test06_WithBoundedPackrat and not Test08_WithUnboundedPackrat and not Test09_WithLeftRecursionParsing and not Test10_WithLeftRecursion",
        ],
        "unset_env_keys": [],
    },
    "pytoolz/toolz": {
        "ignores": [],
        "extra_pytest_args": [],
        "unset_env_keys": [],
    },
    "Textualize/rich": {
        "ignores": [
            "tests/test_card.py",
            "tests/test_markdown.py",
            "tests/test_syntax.py",
        ],
        "extra_pytest_args": [],
        "unset_env_keys": ["COLUMNS", "LINES"],
    },
}


class BudgetCheckpointReached(Exception):
    pass


def is_test_relpath(rel: str) -> bool:
    p = Path(rel)
    bn = p.name.lower()
    parts = [pt.lower() for pt in p.parts]
    return (
        "tests" in parts
        or "test" in parts
        or bn == "test.py"
        or bn.startswith("test_")
        or bn.endswith("_test.py")
        or bn == "conftest.py"
    )


def verify_all_six_frozen(root: Path) -> dict:
    p_froz = root / "analysis/v19_frozen_protocol.json", "analysis/v18_frozen_protocol.json"
    proto = json.loads(p_froz.read_text(encoding="utf-8"))
    for key, rel in [
        ("gate_py_sha256", "code/gate.py"),
        ("frozen_policies_v6_py_sha256", "code/frozen_policies_v6.py"),
        ("frozen_adaptive_v9_py_sha256", "code/frozen_adaptive_v9.py"),
        ("frozen_adaptive_v10_py_sha256", "code/frozen_adaptive_v10.py"),
        ("frozen_v15_onepass_holdout_py_sha256", "code/frozen_v15_onepass_holdout.py"),
        ("frozen_v18_policies_py_sha256", "code/frozen_v18_policies.py"),
    ]:
        act = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        assert act == proto[key], f"Frozen binary altered: {rel} ({act} != {proto[key]})"
    return proto


def resolve_test_target(work: Path, pkg_rel: str, test_rel: str) -> str:
    for cand in (test_rel, f"src/{test_rel}", "tests", f"{pkg_rel}/tests"):
        d = work / cand
        if d.is_file():
            return cand
        if d.is_dir() and (any(d.rglob("test_*.py")) or any(d.rglob("*_test.py"))):
            return cand
    for fallback in (
        f"{pkg_rel}/test_{pkg_rel}.py",
        f"{pkg_rel}/test.py",
        f"src/{pkg_rel}/test_{pkg_rel}.py",
        f"src/{pkg_rel}/test.py",
    ):
        if (work / fallback).is_file():
            return fallback
    return test_rel


def run_pytest_junit_v18(
    work: Path,
    xml_path: Path,
    test_rel: str,
    ignores: list[str],
    extra_args: list[str],
    unset_env_keys: list[str],
    timeout_s: int = 40,
) -> dict:
    if xml_path.exists():
        xml_path.unlink()
    cmd = [
        sys.executable, "-B", "-m", "pytest",
        "-c", "/dev/null", "-p", "no:anyio", "-W", "default",
        "-q", "--tb=no", f"--junitxml={xml_path}",
        *extra_args,
    ]
    for ig in ignores:
        cmd.append(f"--ignore={ig}")
    if (work / test_rel).exists():
        cmd.append(test_rel)

    env_ov = dict(v10g.CONTROLLED_ENV_OVERRIDES)
    for k in unset_env_keys:
        env_ov.pop(k, None)

    env = dict(os.environ)
    for k in unset_env_keys:
        env.pop(k, None)
    env.update(env_ov)
    py_paths = [str(work)]
    if (work / "src").is_dir():
        py_paths.insert(0, str(work / "src"))
    env["PYTHONPATH"] = os.pathsep.join(py_paths)

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd, cwd=str(work), env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout_s,
        )
        rc = int(proc.returncode)
    except subprocess.TimeoutExpired:
        rc = 124
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    extra_s = (" " + " ".join(repr(a) if " " in a else a for a in extra_args)) if extra_args else ""
    ig_s = "".join(f" --ignore={ig}" for ig in ignores)
    cmd_lbl = f"python3 -B -m pytest -c /dev/null -p no:anyio -W default -q --tb=no --junitxml=<junit.xml>{extra_s}{ig_s} {test_rel}"
    if rc == 124:
        return {
            "exit_code": 124, "elapsed_ms": dt_ms, "error_status": "timeout",
            "total_xml_cases": 0, "executed_ids": [], "skipped_ids": [],
            "failed_call_ids": [], "setup_or_error_ids": [], "duplicate_ids": [],
            "exclusions": list(ignores), "pytest_command": cmd_lbl,
            "env_overrides": env_ov,
        }
    tot_tc, ex, sk, fc, se, dp, est = v10g.parse_junit_xml(xml_path)
    if rc not in (0, 1) and est == "none":
        est = f"pytest_exit_{rc}"
    return {
        "exit_code": rc, "elapsed_ms": dt_ms, "error_status": est,
        "total_xml_cases": tot_tc, "executed_ids": ex, "skipped_ids": sk,
        "failed_call_ids": fc, "setup_or_error_ids": se, "duplicate_ids": dp,
        "exclusions": list(ignores), "pytest_command": cmd_lbl,
        "env_overrides": env_ov,
    }


def build_v18_holdout_from_clones(
    clones_dir: Path,
    input_root: Path,
    out_root: Path | None,
    only_slugs: set[str] | None = None,
    tree_cache_dir: Path | None = None,
    cache_only: bool = False,
    max_new_runs: int = 0,
) -> tuple[int, int, int]:
    verify_all_six_frozen(input_root)
    if tree_cache_dir is not None:
        tree_cache_dir.mkdir(parents=True, exist_ok=True)

    out_r: Path | None = None
    if not cache_only:
        assert out_root is not None
        out_r = v10g._prepare_fresh_out_root(input_root, out_root)
        (out_r / "oss/v18_holdout_objects").mkdir(parents=True, exist_ok=True)
        (out_r / "oss/licenses_v18_holdout").mkdir(parents=True, exist_ok=True)
        (out_r / "results").mkdir(parents=True, exist_ok=True)

    repos_meta = {}
    all_pairs = []
    all_rows = []
    bp_trace_rows = []
    latency_rows = []
    all_trees = {}
    all_blobs = {}
    all_ledger: dict[str, dict] = {}
    row_counter = 0
    total_new_runs = 0

    for repo_name, spec in fv18.V18_FRESH_UNSEEN_SPECS.items():
        slug = spec["slug"]
        if only_slugs and slug not in only_slugs:
            continue
        pkg_rel = spec["pkg_rel"]
        test_rel = spec["test_rel"]
        cdir = clones_dir / slug
        if not cdir.is_dir():
            continue

        cfg = HEAD_COLLECTION_SETTINGS.get(repo_name, {})
        ignores_cfg = cfg.get("ignores", [])
        extra_args = cfg.get("extra_pytest_args", [])
        unset_keys = cfg.get("unset_env_keys", [])

        head_sha = subprocess.run(["git", "-C", str(cdir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        raw = subprocess.run(
            ["git", "-C", str(cdir), "log", "--first-parent", "-m", "-n", "750", "--format=COMMIT|%H|%P|%s", "--name-only"],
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

        def _match_pkg(f: str) -> bool:
            return (f.startswith(pkg_rel + "/") or f.startswith("src/" + pkg_rel + "/") or f == f"{pkg_rel}.py") and f.endswith(".py")

        src_idx, qual = [], []
        for idx, (sha, pars, subj, files) in enumerate(commits):
            if not pars:
                continue
            p0 = pars[0]
            all_pkg_py = [f for f in files if _match_pkg(f) and not is_test_relpath(f)]
            if all_pkg_py:
                src_idx.append(idx)
            src_py = [f for f in all_pkg_py if not f.endswith(("__about__.py", "__meta__.py", "_version.py", "__version__.py", "version.py"))]
            test_py = [f for f in files if is_test_relpath(f) and f.endswith(".py")]
            if len(src_py) == 1 and bool(test_py):
                qual.append((idx, p0, sha, subj, src_py[0]))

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
        for _, p0, sha, _, src_f, later_indices in selected:
            needed_revs.update([p0, sha])
            for lag_k, j in enumerate(later_indices, start=1):
                l_sha = commits[j][0]
                needed_revs.add(l_sha)
                repo_pairs.append({
                    "repo": repo_name, "base": p0, "patch": sha, "later": l_sha,
                    "lag": lag_k, "patched_file": src_f,
                })
        all_pairs.extend(repo_pairs)
        print(f"[{slug}] Selected {len(selected)} patches -> {len(repo_pairs)} triples.", flush=True)

        cache_file = (tree_cache_dir / f"{slug}_cache.json.gz") if tree_cache_dir is not None else None
        tree_cache: dict[str, dict] = {}
        if cache_file is not None and cache_file.is_file():
            with gzip.open(cache_file, "rt", encoding="utf-8") as gz:
                tree_cache = json.load(gz)
            print(f"[{slug}] Loaded {len(tree_cache)} cached tree runs from {cache_file.name}.", flush=True)

        def _flush_cache() -> None:
            if cache_file is not None:
                tmp_cf = cache_file.with_suffix(".tmp.gz")
                with gzip.open(tmp_cf, "wt", encoding="utf-8", compresslevel=5) as gz:
                    json.dump(tree_cache, gz, sort_keys=True)
                tmp_cf.replace(cache_file)

        slug_new_runs = 0
        with tempfile.TemporaryDirectory(prefix=f"v18_stage_{slug}_") as tmp:
            tp = Path(tmp)
            work = tp / "work"
            srepo = tp / "srepo"
            subprocess.run(["git", "clone", "--quiet", str(cdir), str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
            srepo.mkdir()
            gate.git(srepo, "init", "-q")

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
            eff_pkg_rel = f"src/{pkg_rel}" if (work / "src" / pkg_rel).is_dir() and not (work / pkg_rel).is_dir() else pkg_rel
            repos_meta[repo_name] = {
                "slug": slug, "pkg_rel": eff_pkg_rel, "test_rel": test_rel,
                "head_commit": head_sha, "ignores": ignores_cfg,
                "extra_pytest_args": extra_args, "unset_env_keys": unset_keys,
            }

            if out_r is not None:
                lic_dir = out_r / "oss/licenses_v18_holdout"
                lic_copied = False
                for ln_name in ("LICENSE", "LICENSE.txt", "LICENSE-MIT", "LICENSE.md", "LICENSE.rst", "COPYING"):
                    if (work / ln_name).is_file():
                        (lic_dir / f"{slug}_{ln_name}").write_bytes((work / ln_name).read_bytes())
                        lic_copied = True
                        break
                if not lic_copied:
                    for cand_l in sorted(work.glob("LICENSE*")):
                        if cand_l.is_file():
                            (lic_dir / f"{slug}_{cand_l.name}").write_bytes(cand_l.read_bytes())
                            break

            def snap_non_test_pkg(w: Path, prel: str) -> dict[str, str]:
                raw_s = v10g.snap_pkg_py(w, prel)
                return {k: v for k, v in raw_s.items() if not is_test_relpath(k)}

            def reset_non_test_pkg(w: Path, prel: str, snap: dict[str, str]) -> None:
                base = w / prel
                if base.is_dir():
                    for p in list(base.rglob("*.py")):
                        rel = p.relative_to(w).as_posix()
                        if is_test_relpath(rel):
                            continue
                        if p.is_file() and rel not in snap:
                            p.unlink()
                for rel, txt in snap.items():
                    dst = work / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(txt.encode("utf-8", errors="surrogateescape"))

            commit_snaps = {}
            for rev in sorted(needed_revs):
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                cur_prel = f"src/{pkg_rel}" if (work / "src" / pkg_rel).is_dir() and not (work / pkg_rel).is_dir() else pkg_rel
                snap = snap_non_test_pkg(work, cur_prel)
                commit_snaps[rev] = (cur_prel, snap)
                bmap = {}
                for rel_f, txt in snap.items():
                    raw_b = txt.encode("utf-8", errors="surrogateescape")
                    h = oss_mod.oid(raw_b)
                    bmap[rel_f] = h
                    all_blobs[h] = raw_b
                all_trees[rev] = {"repo": repo_name, "blobs": bmap}

            xml_p = tp / "junit.xml"

            def eval_wt_at(checkout_rev: str, prel: str, pkg_snap: dict[str, str]) -> tuple[str, dict]:
                nonlocal slug_new_runs, total_new_runs
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", checkout_rev], check=True)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                reset_non_test_pkg(work, prel, pkg_snap)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                if t_sha not in tree_cache:
                    if max_new_runs > 0 and total_new_runs >= max_new_runs:
                        _flush_cache()
                        raise BudgetCheckpointReached(f"Checkpointed after {total_new_runs} new runs ({len(tree_cache)} cached for {slug}).")
                    igs = [ig for ig in ignores_cfg if (work / ig).exists()]
                    eff_trel = resolve_test_target(work, pkg_rel, test_rel)
                    info = run_pytest_junit_v18(work, xml_p, eff_trel, igs, extra_args, unset_keys, timeout_s=40)
                    tree_cache[t_sha] = info
                    slug_new_runs += 1
                    total_new_runs += 1
                    if slug_new_runs % 5 == 0:
                        _flush_cache()
                        print(f"  [{slug}] {slug_new_runs} new runs ({len(tree_cache)} cached, last={info['elapsed_ms']:.0f}ms exit={info['exit_code']})...", flush=True)
                all_ledger[f"{repo_name}@{t_sha}"] = tree_cache[t_sha]
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                return t_sha, tree_cache[t_sha]

            bp_cache = {}
            for item in repo_pairs:
                row_counter += 1
                rid = f"v18uh_{slug}_{row_counter:04d}"
                b_sha, p_sha, l_sha = item["base"], item["patch"], item["later"]
                prel_b, s_base = commit_snaps[b_sha]
                prel_p, s_patch = commit_snaps[p_sha]
                prel_l, s_later = commit_snaps[l_sha]

                if (p_sha, b_sha) not in bp_cache:
                    b_wt, b_info = eval_wt_at(p_sha, prel_p, s_base)
                    p_wt, p_info = eval_wt_at(p_sha, prel_p, s_patch)
                    bp_oc, _ = fa10.assess_section_3_1(b_info, p_info)
                    bp_ok = bool(b_info["exit_code"] == 1 and p_info["exit_code"] == 0 and bp_oc == "recovery")
                    bp_cache[(p_sha, b_sha)] = (b_wt, b_info, p_wt, p_info, bp_oc, bp_ok)
                b_wt_sha, b_info, p_wt_sha, p_info, bp_oc, bp_ok = bp_cache[(p_sha, b_sha)]

                b_ref = gate.commit(srepo, s_base, "b")
                p_ref = gate.commit(srepo, s_patch, "p")
                u_ref = gate.commit(srepo, s_later, "l")
                p_diff = gate.diff(srepo, b_ref, p_ref, 3)
                d_int = gate.diff(srepo, p_ref, u_ref, 3)

                gate.git(srepo, "checkout", "-q", "--detach", b_ref)
                reb = gate.apply(srepo, d_int)
                bp_trace_rows.append({
                    "split": "v18_4repo_fresh_unseen_holdout", "row_id": rid, "repo": repo_name,
                    "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                    "rebuild_stage": reb, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                    "exit_B": b_info["exit_code"], "exit_P": p_info["exit_code"],
                    "true_base_pytest_ms": b_info["elapsed_ms"],
                    "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bp_ok,
                })

                if reb != "changed":
                    row = {
                        "row_id": rid, "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                        "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": "not_tested",
                        "equals_later": False, "file_admit": False, "line_admit": False, "line_imports_admit": False,
                        "post_1hop_admit": False, "symmetric_hybrid_admit": False,
                        "adaptive_selective_hybrid_admit": False, "strict_admit": False,
                        "method_only_exploratory": False, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                        "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bp_ok,
                        "before_tree_sha": "", "after_tree_sha": "",
                        "pretest_ordinary_tip": False, "exit_before": -1, "exit_after": -1,
                        "executed_before": 0, "executed_after": 0, "section_3_1_outcome": f"stage1_{reb}",
                        "new_failed_id_count": 0, "base_pytest_ms": b_info["elapsed_ms"],
                        "pytest_before_ms": 0.0, "pytest_after_ms": 0.0, "v10_nested_tier": 6,
                        "v18_two_tier_risk": 3,
                    }
                    all_rows.append(row)
                    continue

                s_cf = gate.snap(srepo)
                cf_ref = gate.commit(srepo, s_cf, "cf")
                dec, tim_v6 = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, cf_ref, s_base, s_patch, s_cf)
                sel_dec, tim_sel = fv18.screen_adaptive_selective_hybrid_with_timing(
                    srepo, b_ref, p_ref, cf_ref, s_base, s_patch, s_cf,
                )
                assert bool(sel_dec["adaptive_selective_hybrid"]) == bool(dec["line"] and (dec["line_imports"] or dec["hybrid"]))
                latency_rows.append({
                    "row_id": rid,
                    "repo": repo_name,
                    "lag": item["lag"],
                    "stage": sel_dec["stage"],
                    "ast_invoked": int(sel_dec["ast_invoked"]),
                    "line_only_ms": tim_sel["line_only_ms"],
                    "stage1_imports_ms": tim_sel["stage1_imports_ms"],
                    "stage2_ast_ms": tim_sel["stage2_ast_ms"],
                    "total_selective_ms": tim_sel["total_selective_ms"],
                    "full_hybrid_shortcircuit_ms": tim_v6["full_hybrid_shortcircuit_ms"],
                    "full_hybrid_uncond_ms": tim_v6["full_hybrid_uncond_ms"],
                })

                meth_hyb = bool(dec["line"] and v7p.method_only_post_ast(s_base, s_patch, s_cf))
                bef_wt, bef_info = eval_wt_at(l_sha, prel_l, s_cf)
                ord_tip = fa10.is_ordinary_pretest_run(bef_info)

                gate.git(srepo, "checkout", "-q", "--detach", cf_ref)
                cand_s = gate.apply(srepo, p_diff)
                if cand_s != "changed":
                    row = {
                        "row_id": rid, "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                        "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": cand_s,
                        "equals_later": False, "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                        "line_imports_admit": bool(dec["line_imports"]), "post_1hop_admit": bool(dec["post"]),
                        "symmetric_hybrid_admit": bool(dec["hybrid"]),
                        "adaptive_selective_hybrid_admit": bool(sel_dec["adaptive_selective_hybrid"]),
                        "strict_admit": bool(dec["strict"]),
                        "method_only_exploratory": meth_hyb, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                        "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bp_ok,
                        "before_tree_sha": bef_wt, "after_tree_sha": "",
                        "pretest_ordinary_tip": ord_tip, "exit_before": bef_info["exit_code"], "exit_after": -1,
                        "executed_before": len(bef_info["executed_ids"]), "executed_after": 0,
                        "section_3_1_outcome": f"stage2_{cand_s}",
                        "new_failed_id_count": 0, "base_pytest_ms": b_info["elapsed_ms"],
                        "pytest_before_ms": bef_info["elapsed_ms"], "pytest_after_ms": 0.0,
                    }
                    row["v10_nested_tier"] = fa10.nested_structural_tier(row)
                    row["v18_two_tier_risk"] = fv18.two_tier_risk_level(row)
                    all_rows.append(row)
                    continue

                s_cand = gate.snap(srepo)
                eq_lat = (s_cand == s_later)
                aft_wt, aft_info = eval_wt_at(l_sha, prel_l, s_cand)
                oc_31, new_ids = fa10.assess_section_3_1(bef_info, aft_info)
                row = {
                    "row_id": rid, "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                    "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": cand_s,
                    "equals_later": eq_lat, "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                    "line_imports_admit": bool(dec["line_imports"]), "post_1hop_admit": bool(dec["post"]),
                    "symmetric_hybrid_admit": bool(dec["hybrid"]),
                    "adaptive_selective_hybrid_admit": bool(sel_dec["adaptive_selective_hybrid"]),
                    "strict_admit": bool(dec["strict"]),
                    "method_only_exploratory": meth_hyb, "base_tree_sha": b_wt_sha, "p_base_tree_sha": p_wt_sha,
                    "bp_section_3_1_outcome": bp_oc, "bp_validated_repair": bp_ok,
                    "before_tree_sha": bef_wt, "after_tree_sha": aft_wt,
                    "pretest_ordinary_tip": ord_tip, "exit_before": bef_info["exit_code"], "exit_after": aft_info["exit_code"],
                    "executed_before": len(bef_info["executed_ids"]), "executed_after": len(aft_info["executed_ids"]),
                    "section_3_1_outcome": oc_31, "new_failed_id_count": len(new_ids),
                    "base_pytest_ms": b_info["elapsed_ms"], "pytest_before_ms": bef_info["elapsed_ms"], "pytest_after_ms": aft_info["elapsed_ms"],
                }
                row["v10_nested_tier"] = fa10.nested_structural_tier(row)
                row["v18_two_tier_risk"] = fv18.two_tier_risk_level(row)
                all_rows.append(row)
            _flush_cache()
            print(f"[{slug}] Completed all linked tree runs (new={slug_new_runs}, cached={len(tree_cache)}).", flush=True)

    if out_r is not None:
        obj_dir = out_r / "oss/v18_holdout_objects"
        for h, raw_b in sorted(all_blobs.items()):
            (obj_dir / h).write_bytes(raw_b)
        manifest = {"repos": repos_meta, "pairs": all_pairs, "trees": all_trees}
        (out_r / "oss/v18_holdout_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        if all_rows:
            with (out_r / "results/v18_unseen_holdout_triples.csv").open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
                w.writeheader(); w.writerows(all_rows)
        if bp_trace_rows:
            with (out_r / "results/v18_bp_validation_trace.csv").open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(bp_trace_rows[0].keys()))
                w.writeheader(); w.writerows(bp_trace_rows)
        if latency_rows:
            with (out_r / "results/v18_selective_screening_latency.csv").open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(latency_rows[0].keys()))
                w.writeheader(); w.writerows(latency_rows)
        with gzip.open(out_r / "results/pytest_tree_runs_v18_holdout.json.gz", "wt", encoding="utf-8", compresslevel=6) as gz:
            json.dump({"runs_by_repo_and_tree_sha": dict(sorted(all_ledger.items()))}, gz, sort_keys=True)

    verify_all_six_frozen(input_root)
    n_bp = sum(1 for r in all_rows if r["bp_validated_repair"] and r["rebuild_stage"] == "changed")
    return len(all_rows), n_bp, len(all_ledger)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build V18 4-package fresh unseen holdout triples, paired B->P trace, pinned blobs, screening latency, and JUnitXML ledger.")
    ap.add_argument("--clones-dir", type=Path, required=True, help="Directory containing local Git clones of the 4 V18 unseen repositories.")
    ap.add_argument("--out-root", type=Path, default=None, help="Fresh output directory when not running --cache-only.")
    ap.add_argument("--input-root", type=Path, default=DEFAULT_INPUT_ROOT, help="Read-only reference archive root.")
    ap.add_argument("--only-slugs", type=str, default="", help="Optional comma-separated repo slugs for sharded execution.")
    ap.add_argument("--tree-cache-dir", type=Path, default=None, help="Optional cache directory for incremental tree-run checkpointing.")
    ap.add_argument("--cache-only", action="store_true", help="Populate --tree-cache-dir without copying --out-root.")
    ap.add_argument("--max-new-runs", type=int, default=0, help="Optional checkpoint cap on new pytest runs per invocation.")
    args = ap.parse_args()
    only = {s.strip() for s in args.only_slugs.split(",") if s.strip()} or None
    out_p = args.out_root.resolve() if args.out_root is not None else None
    try:
        n_tot, n_bp, n_led = build_v18_holdout_from_clones(
            args.clones_dir.resolve(),
            args.input_root.resolve(),
            out_p,
            only,
            args.tree_cache_dir.resolve() if args.tree_cache_dir else None,
            cache_only=args.cache_only,
            max_new_runs=args.max_new_runs,
        )
        print(f"Built {n_tot} V18 fresh unseen holdout triples ({n_bp} paired B->P validated rows) and {n_led} JUnitXML ledger records.")
    except BudgetCheckpointReached as chk:
        print(f"CHECKPOINT_SAVED: {chk}", flush=True)


if __name__ == "__main__":
    main()
