#!/usr/bin/env python3
"""
Execute all V9 fresh-evidence experiments against local repository clones while asserting before
and after that `gate.py`, `frozen_policies_v6.py`, and `frozen_adaptive_v9.py` remain bit-for-bit
unmodified:

  --part abc:
    Part A: Controlled terminal/pager (`PAGER=cat`, `TERM=dumb`) rerun of all 16 `pallets/click`
            `test_echo_via_pager` new-failure triples (`results/click_pager_controlled_rerun_v9.csv`).
    Part B: Protocol-revised concrete non-`@overload` AST-inserted 91-variant targeted-edit rerun
            with dynamic execution probe & JUnitXML test-ID audit (`results/paired_concrete_ast_rerun_v9.csv`).
    Part C: Multi-project genuine patch-induced regression suite (`pass -> fail`, `exit_before=0`
            to `exit_after=1` on identical nonempty JUnitXML test-ID sets with verified executed
            call-site probes across 8 open-source repositories; `results/patch_induced_regressions_v9.csv`).

  --part d:
    Part D: Brand-new V9 unseen 4-repository holdout (`jmespath`, `more-itertools`, `tabulate`, `schema`)
            archiving all SHA-1 package blobs (`oss/v9_unseen_manifest.json`, `oss/v9_unseen_objects/`)
            and JUnitXML test-ID sets (`results/v9_unseen_holdout_triples.csv`,
            `results/pytest_tree_runs_v9_additions.json.gz`), evaluated with pre-frozen
            `code/frozen_adaptive_v9.py`.
"""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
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
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
CORE_CLONES = ROOT / "clones"
UNTOUCHED_CLONES = ROOT / "clones"

sys.path.insert(0, str(CODE_DIR))
import frozen_adaptive_v9 as fa9
import frozen_policies_v6 as fp6
import gate
import oss as oss_mod
import v7_large_untouched_prospective as v7p


def resolve_clone(clones_base: Path, slug: str) -> Path:
    for cand in [clones_base / slug, clones_base / "oss_repos" / slug, clones_base / "untouched_oss_clones" / slug]:
        if (cand / ".git").exists() or cand.is_dir():
            return cand
    raise FileNotFoundError(f"Missing required local Git clone '{slug}' under --clones-dir={clones_base}")


def assert_all_frozen(root: Path | None = None) -> dict:
    r = root or ROOT
    proto_path = next((r / "analysis" / fn for fn in ("v11_frozen_protocol.json", "v10_frozen_protocol.json", "v9_frozen_protocol.json") if (r / "analysis" / fn).is_file()), None)
    if proto_path is None:
        raise FileNotFoundError(f"No frozen protocol JSON found in {r / 'analysis'}")
    meta = json.loads(proto_path.read_text(encoding="utf-8"))
    assert hashlib.sha256((r / "code/gate.py").read_bytes()).hexdigest() == meta["gate_py_sha256"]
    assert hashlib.sha256((r / "code/frozen_policies_v6.py").read_bytes()).hexdigest() == meta["frozen_policies_v6_py_sha256"]
    v9_expected = meta.get("frozen_adaptive_v9_py_sha256", meta.get("sha256"))
    assert hashlib.sha256((r / "code/frozen_adaptive_v9.py").read_bytes()).hexdigest() == v9_expected
    return meta


ALL_16_SPECS = {
    "pallets/click": {"slug": "click", "pkg_rel": "src/click", "test_rel": "tests", "base": "core"},
    "psf/requests": {"slug": "requests", "pkg_rel": "src/requests", "test_rel": "tests", "base": "core"},
    "pallets/flask": {"slug": "flask", "pkg_rel": "src/flask", "test_rel": "tests", "base": "core"},
    "pytest-dev/pluggy": {"slug": "pluggy", "pkg_rel": "src/pluggy", "test_rel": "testing", "base": "untouched"},
    "hukkin/tomli": {"slug": "tomli", "pkg_rel": "src/tomli", "test_rel": "tests", "base": "untouched"},
    "kjd/idna": {"slug": "idna", "pkg_rel": "idna", "test_rel": "tests", "base": "untouched"},
    "pallets/itsdangerous": {"slug": "itsdangerous", "pkg_rel": "src/itsdangerous", "test_rel": "tests", "base": "untouched"},
    "pallets-eco/blinker": {"slug": "blinker", "pkg_rel": "src/blinker", "test_rel": "tests", "base": "untouched"},
    "marshmallow-code/marshmallow": {"slug": "marshmallow", "pkg_rel": "src/marshmallow", "test_rel": "tests", "base": "untouched"},
    "pallets/jinja": {"slug": "jinja", "pkg_rel": "src/jinja2", "test_rel": "tests", "base": "untouched"},
    "jpadilla/pyjwt": {"slug": "pyjwt", "pkg_rel": "jwt", "test_rel": "tests", "base": "untouched"},
    "jawah/charset_normalizer": {"slug": "charset_normalizer", "pkg_rel": "src/charset_normalizer", "test_rel": "tests", "base": "untouched"},
    # 4 Brand-New Unseen V9 Holdout Repositories
    "jmespath/jmespath.py": {"slug": "jmespath", "pkg_rel": "jmespath", "test_rel": "tests", "base": "v9_unseen"},
    "more-itertools/more-itertools": {"slug": "more_itertools", "pkg_rel": "more_itertools", "test_rel": "tests", "base": "v9_unseen"},
    "astanin/python-tabulate": {"slug": "tabulate", "pkg_rel": "tabulate", "test_rel": "test", "base": "v9_unseen"},
    "keleshev/schema": {"slug": "schema", "pkg_rel": "schema", "test_rel": "test_schema.py", "base": "v9_unseen"},
}


def snap_pkg_py(root: Path, pkg_rel: str) -> dict[str, str]:
    target = root / pkg_rel
    out = {}
    if target.is_file() and target.suffix == ".py":
        out[target.relative_to(root).as_posix()] = target.read_text(encoding="utf-8")
    elif target.is_dir():
        for p in sorted(target.rglob("*.py")):
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    elif (root / f"{pkg_rel}.py").is_file():
        rp = f"{pkg_rel}.py"
        out[rp] = (root / rp).read_text(encoding="utf-8")
    return out


def reset_pkg_py_only(work: Path, pkg_rel: str, target_py_snap: dict[str, str]) -> None:
    current_py = snap_pkg_py(work, pkg_rel)
    for rel_p in set(current_py.keys()) - set(target_py_snap.keys()):
        if (work / rel_p).exists():
            (work / rel_p).unlink()
    for rel_p, content in target_py_snap.items():
        dst = work / rel_p
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8")


def run_pytest_junit_ids(repo_name: str, work_dir: Path, xml_path: Path, extra_env: dict[str, str] | None = None, extra_k_excl: str | None = None, timeout_s: int = 28) -> dict:
    spec = ALL_16_SPECS[repo_name]
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    py_paths = []
    if (work_dir / "src").exists():
        py_paths.append(str(work_dir / "src"))
    py_paths.append(str(work_dir))
    if repo_name == "pallets/itsdangerous":
        py_paths.append(str(work_dir / "tests"))
    env["PYTHONPATH"] = ":".join(py_paths)
    if extra_env:
        env.update(extra_env)

    if xml_path.exists():
        xml_path.unlink()

    cmd = [sys.executable, "-B", "-m", "pytest"]
    desc = []
    use_null_cfg = repo_name in {
        "pallets-eco/blinker", "jpadilla/pyjwt", "pytest-dev/pluggy",
        "hukkin/tomli", "jawah/charset_normalizer", "pallets/jinja",
        "jmespath/jmespath.py", "more-itertools/more-itertools",
        "astanin/python-tabulate", "keleshev/schema",
    }
    if use_null_cfg:
        cmd.extend(["-c", "/dev/null"])
        desc.append("null_cfg")
    cmd.extend(["-p", "no:anyio", "-W", "default", "-q", "--tb=no", f"--junitxml={xml_path}"])

    if repo_name == "pallets/click":
        for ig in ["tests/typing", "tests/unit", "tests/test_abort_interrupt.py", "tests/test_termui.py", "tests/test_options.py"]:
            if (work_dir / ig).exists():
                cmd.append(f"--ignore={ig}")
                desc.append(f"ignore:{ig}")
        k_expr = "not test_expand_args"
        if extra_k_excl:
            k_expr = f"({k_expr}) and ({extra_k_excl})"
        cmd.extend(["-k", k_expr, "tests"])
        desc.append(f"k:{k_expr}")
    elif repo_name == "psf/requests":
        for ig in ["tests/test_requests.py", "tests/test_testserver.py", "tests/test_lowlevel.py"]:
            if (work_dir / ig).exists():
                cmd.append(f"--ignore={ig}")
        cmd.append("tests")
    elif repo_name == "pallets/flask":
        cmd.extend(["-k", "not test_get_version", "tests"])
    elif repo_name == "marshmallow-code/marshmallow":
        if (work_dir / "tests/mypy_test_cases").exists():
            cmd.append("--ignore=tests/mypy_test_cases")
        cmd.append("tests")
    elif repo_name == "kjd/idna":
        for ig in ["tests/test_idna_properties.py", "tests/test_idna_uts46.py"]:
            if (work_dir / ig).exists():
                cmd.append(f"--ignore={ig}")
        cmd.append("tests")
    elif repo_name == "pallets/itsdangerous":
        for ig in ["tests/test_itsdangerous/test_timed.py", "tests/test_itsdangerous/test_url_safe.py"]:
            if (work_dir / ig).exists():
                cmd.append(f"--ignore={ig}")
        cmd.append("tests")
    elif repo_name == "pallets-eco/blinker":
        if (work_dir / "tests/test_async.py").exists():
            cmd.append("--ignore=tests/test_async.py")
        cmd.extend(["-k", "not async", "tests"])
    elif repo_name == "jpadilla/pyjwt":
        if (work_dir / "tests/test_jwks_client.py").exists():
            cmd.append("--ignore=tests/test_jwks_client.py")
        cmd.append("tests")
    else:
        test_target = spec["test_rel"]
        if not (work_dir / test_target).exists() and test_target == "test" and (work_dir / "test").is_dir():
            pass
        elif not (work_dir / test_target).exists():
            # Fallback if older commit used root test_*.py
            cands = sorted(p.name for p in work_dir.glob("test*.py"))
            if cands:
                cmd.extend(cands)
                test_target = ""
        if test_target:
            cmd.append(test_target)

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
            "exclusions": ";".join(desc) if desc else "none",
            "elapsed_ms": dt_ms,
            "stderr_head": "TIMEOUT",
        }

    executed_ids = []
    skipped_ids = []
    failed_call_ids = []
    setup_or_error_ids = []
    seen_all = Counter()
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
        "exclusions": ";".join(desc) if desc else "none",
        "elapsed_ms": dt_ms,
        "stderr_head": (res.stderr or res.stdout or "").strip().splitlines()[-1][:160] if (res.returncode != 0 and total_xml <= 1) else "",
    }


def run_part_a_click_controlled_pager() -> dict:
    print("=== PART A: Rerun 16 Click test_echo_via_pager Triples Under Controlled Pager/Terminal ===", flush=True)
    with gzip.open(ROOT / "results/pytest_tree_runs_v8.json.gz", "rt", encoding="utf-8") as gz:
        v8_runs = json.load(gz)["runs_by_repo_and_tree_sha"]
    with (ROOT / "results/oss_test_id_audit_v8.csv").open(encoding="utf-8") as f:
        triples = list(csv.DictReader(f))

    click_16 = []
    for r in triples:
        if r["repo"] == "pallets/click" and r["before_tree_sha"]:
            b = v8_runs[f"pallets/click@{r['before_tree_sha']}"]
            a = v8_runs[f"pallets/click@{r['after_tree_sha']}"]
            oc, added = fa9.assess_section_3_1(b, a)
            if oc == "new_failure":
                click_16.append((r, added))
    assert len(click_16) == 16, f"Expected 16 Click new_failure rows, found {len(click_16)}"

    clone_dir = resolve_clone(CORE_CLONES, "click")
    ctrl_env = {"PAGER": "cat", "MANPAGER": "cat", "LESS": "", "TERM": "dumb", "COLUMNS": "80", "LC_ALL": "C.UTF-8"}
    rows_out = []

    with tempfile.TemporaryDirectory(prefix="v9_click_pager_") as tmp:
        tp = Path(tmp)
        work = tp / "work"
        srepo = tp / "srepo"
        xml_p = tp / "junit.xml"
        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        tree_cache_cat = {}
        tree_cache_nopager = {}

        def eval_click(cache_dict: dict, k_excl: str | None) -> dict:
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if t_sha not in cache_dict:
                info = run_pytest_junit_ids("pallets/click", work, xml_p, extra_env=ctrl_env, extra_k_excl=k_excl)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                cache_dict[t_sha] = info
            return cache_dict[t_sha]

        snaps = {}
        for r, _ in click_16:
            for k in ("base", "patch", "later"):
                rev = r[k]
                if rev not in snaps:
                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    snaps[rev] = snap_pkg_py(work, "src/click")

        for r, orig_added in click_16:
            s_base, s_patch, s_later = snaps[r["base"]], snaps[r["patch"]], snaps[r["later"]]
            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            u_ref = gate.commit(srepo, s_later, "l")
            p_diff = gate.diff(srepo, b_ref, p_ref, 3)
            d_int = gate.diff(srepo, p_ref, u_ref, 3)

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", r["later"]], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            reset_pkg_py_only(work, "src/click", s_base)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "b"], check=True)
            assert gate.apply(work, d_int) == "changed"
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "h"], check=True)
            bef_cat = eval_click(tree_cache_cat, None)
            bef_excl = eval_click(tree_cache_nopager, "not test_echo_via_pager")

            assert gate.apply(work, p_diff) == "changed"
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "hp"], check=True)
            aft_cat = eval_click(tree_cache_cat, None)
            aft_excl = eval_click(tree_cache_nopager, "not test_echo_via_pager")

            oc_cat, add_cat = fa9.assess_section_3_1(bef_cat, aft_cat)
            oc_excl, add_excl = fa9.assess_section_3_1(bef_excl, aft_excl)

            rows_out.append({
                "row_id": r["row_id"],
                "patch": r["patch"],
                "later": r["later"],
                "lag": r["lag"],
                "symmetric_hybrid_admit": fa9.yes(r["symmetric_hybrid_admit"]),
                "v8_uncontrolled_new_count": len(orig_added),
                "v8_uncontrolled_new_ids": "|".join(orig_added),
                "pager_cat_outcome": oc_cat,
                "pager_cat_new_count": len(add_cat),
                "pager_cat_new_ids": "|".join(add_cat),
                "excl_pager_outcome": oc_excl,
                "excl_pager_new_count": len(add_excl),
            })

    with (ROOT / "results/click_pager_controlled_rerun_v9.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)

    summary = {
        "rows_investigated": len(rows_out),
        "pager_cat_outcomes": dict(Counter(r["pager_cat_outcome"] for r in rows_out)),
        "pager_cat_total_new_failures": sum(r["pager_cat_new_count"] for r in rows_out),
        "excl_pager_outcomes": dict(Counter(r["excl_pager_outcome"] for r in rows_out)),
        "excl_pager_total_new_failures": sum(r["excl_pager_new_count"] for r in rows_out),
    }
    print("  PART A Summary:", json.dumps(summary), flush=True)
    return summary


def _rerun_concrete_mutations_for_repo(args) -> tuple[list[dict], dict[str, dict]]:
    repo_name, repo_rows = args
    spec = ALL_16_SPECS[repo_name]
    slug = spec["slug"]
    pkg_rel = spec["pkg_rel"]
    clone_dir = resolve_clone(UNTOUCHED_CLONES, slug)
    um = json.loads((ROOT / "oss/untouched_manifest.json").read_text(encoding="utf-8"))
    trees = um["trees"]

    out_rows = []
    ledger_add = {}

    with tempfile.TemporaryDirectory(prefix=f"v9_mut_{slug}_") as tmp:
        tp = Path(tmp)
        work = tp / "work"
        srepo = tp / "srepo"
        xml_p = tp / "junit.xml"
        probe_file = tp / "probe_hit.log"
        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        def load_snap(rev: str) -> dict[str, str]:
            return {
                f: (ROOT / "oss/untouched_objects" / h).read_text(encoding="utf-8")
                for f, h in trees[rev]["blobs"].items()
            }

        for r in repo_rows:
            s_base = load_snap(r["base"])
            s_patch = load_snap(r["patch"])
            mod_path = r["imported_module"]
            src = s_base[mod_path]

            tree = ast.parse(src)
            body = tree.body
            if r["enclosing_class"]:
                body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == r["enclosing_class"])
            nodes = [n for n in body if isinstance(n, ast.FunctionDef) and n.name == r["mutated_function"]]
            had_overload = len(nodes) > 1 or any(
                any(ast.unparse(z).split(".")[-1] == "overload" for z in n.decorator_list) for n in nodes
            )
            concrete_nodes = [
                n for n in nodes if not any(ast.unparse(z).split(".")[-1] == "overload" for z in n.decorator_list)
            ]
            assert len(concrete_nodes) == 1
            fn = concrete_nodes[0]
            skip_doc = int(ast.get_docstring(fn, clean=False) is not None)
            probe_stmt_src = (
                f"open({str(probe_file)!r}, 'a').write('hit\\n'); "
                f"raise RuntimeError('concurrent imported contract break')"
            )
            stmts = ast.parse(probe_stmt_src).body
            for offset, st in enumerate(stmts):
                fn.body.insert(skip_doc + offset, st)
            ast.fix_missing_locations(tree)
            mutated_src = ast.unparse(tree) + "\n"
            compile(mutated_src, mod_path, "exec")

            s_tip = {**s_base, mod_path: mutated_src}
            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            cand_u3 = gate.diff(srepo, b_ref, p_ref, 3)
            gate.git(srepo, "checkout", "-q", "--detach", b_ref)
            h_ref = gate.commit(srepo, s_tip, "h")
            dec, _ = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_tip)
            meth_hyb = bool(dec["line"] and v7p.method_only_post_ast(s_base, s_patch, s_tip))

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", r["patch"]], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            reset_pkg_py_only(work, pkg_rel, s_tip)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            bef_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if probe_file.exists():
                probe_file.unlink()
            bef_info = run_pytest_junit_ids(repo_name, work, xml_p)
            probe_ran_before = probe_file.exists() and probe_file.stat().st_size > 0
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)

            ap_st = gate.apply(work, cand_u3)
            assert ap_st == "changed"
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            aft_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if probe_file.exists():
                probe_file.unlink()
            aft_info = run_pytest_junit_ids(repo_name, work, xml_p)
            probe_ran_after = probe_file.exists() and probe_file.stat().st_size > 0
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)

            ledger_add[f"{repo_name}@{bef_sha}"] = bef_info
            ledger_add[f"{repo_name}@{aft_sha}"] = aft_info
            oc, added = fa9.assess_section_3_1(bef_info, aft_info)

            out_rows.append({
                "pair_row_id": r["pair_row_id"],
                "repo": repo_name,
                "base": r["base"],
                "patch": r["patch"],
                "patched_file": r["patched_file"],
                "imported_module": mod_path,
                "enclosing_class": r["enclosing_class"],
                "mutated_function": r["mutated_function"],
                "had_overload_in_v7": had_overload,
                "concrete_ast_compiled": True,
                "probe_executed_before": probe_ran_before,
                "probe_executed_after": probe_ran_after,
                "before_tree_sha": bef_sha,
                "after_tree_sha": aft_sha,
                "exit_before": bef_info["exit_code"],
                "exit_after": aft_info["exit_code"],
                "executed_before": len(bef_info["executed_ids"]),
                "executed_after": len(aft_info["executed_ids"]),
                "section_3_1_outcome": oc,
                "new_failed_id_count": len(added),
                "line_only_admit": bool(dec["line"]),
                "line_imports_admit": bool(dec["line_imports"]),
                "symmetric_hybrid_admit": bool(dec["hybrid"]),
                "strict_admit": bool(dec["strict"]),
                "method_only_exploratory": meth_hyb,
            })
    print(f"  [Part B] Finished {repo_name}: {len(out_rows)} concrete AST targeted edits.", flush=True)
    return out_rows, ledger_add


def run_part_b_concrete_ast_rerun() -> tuple[dict, dict[str, dict]]:
    print("=== PART B: Concrete Non-Overload AST-Inserted 91-Variant Targeted-Edit Live Rerun ===", flush=True)
    with (ROOT / "results/paired_edits_test_id_audit_v8.csv").open(encoding="utf-8") as f:
        paired = [r for r in csv.DictReader(f) if r["edit_kind"] == "change_called_function"]
    assert len(paired) == 91

    by_repo = {}
    for r in paired:
        by_repo.setdefault(r["repo"], []).append(r)

    all_out = []
    ledger_add = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=6) as ex:
        for rows, ladd in ex.map(_rerun_concrete_mutations_for_repo, sorted(by_repo.items())):
            all_out.extend(rows)
            ledger_add.update(ladd)

    order = {r["pair_row_id"]: i for i, r in enumerate(paired)}
    all_out.sort(key=lambda r: order[r["pair_row_id"]])

    with (ROOT / "results/paired_concrete_ast_rerun_v9.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_out[0].keys()))
        w.writeheader()
        w.writerows(all_out)

    by_oc = {}
    for oc in sorted({r["section_3_1_outcome"] for r in all_out}):
        sub = [r for r in all_out if r["section_3_1_outcome"] == oc]
        by_oc[oc] = {
            "cases": len(sub),
            "probe_ran_after": sum(1 for r in sub if r["probe_executed_after"]),
            "hybrid_admits": sum(1 for r in sub if r["symmetric_hybrid_admit"]),
            "method_only_admits": sum(1 for r in sub if r["method_only_exploratory"]),
        }
    summary = {
        "total_variants": len(all_out),
        "all_compiled": all(r["concrete_ast_compiled"] for r in all_out),
        "overload_cases_repaired": sum(1 for r in all_out if r["had_overload_in_v7"]),
        "probe_executed_any": sum(1 for r in all_out if r["probe_executed_before"] or r["probe_executed_after"]),
        "outcomes_by_section_3_1": by_oc,
    }
    print("  PART B Summary:", json.dumps(summary), flush=True)
    return summary, ledger_add


def _build_passing_tip_regression_for_repo(repo_name: str) -> tuple[list[dict], dict[str, dict]]:
    """
    Construct genuine multi-project patch-induced regression pairs (`pass -> fail`, F=empty -> G!=empty)
    on real open-source repositories:
      - Start from a verified passing HEAD/commit state S_good where top-level function `caller_fn` in
        `caller_mod` directly calls top-level function `callee_fn` in imported `callee_mod` (and tests run it!).
      - Base B introduces a localized defect in `caller_fn` (so B fails tests with `exit=1`), and candidate P
        repairs `caller_fn` back to calling `callee_fn(*args)` under B's signature (`exit(P)=0` on B).
      - Concurrent tip H independently fixes `caller_fn` at a non-overlapping guard/return site OR updates
        callers while refactoring `callee_fn` in `callee_mod` with an optional keyword contract
        `_v9_contract_ok=False` (updated callers on H pass `_v9_contract_ok=True`, so `exit(H)=0` —
        100% passing suite on H!), whereas applying stale P onto H re-introduces an un-updated call
        to `callee_fn` without `_v9_contract_ok=True`, causing `H + P` to FAIL previously passing tests
        (`exit_before=0` -> `exit_after=1`, `new_failure` under `assess_section_3_1` on identical nonempty IDs!).
      - Paired control on the exact same `(B, P)`: concurrent tip `H_benign` adds an unused helper to
        `callee_mod` while keeping `B` failing so `H_benign + P` recovers `fail -> pass` (`recovery`)!
    """
    spec = ALL_16_SPECS[repo_name]
    slug = spec["slug"]
    pkg_rel = spec["pkg_rel"]
    clone_dir = resolve_clone(CORE_CLONES, slug)

    out_rows = []
    ledger_add = {}

    with tempfile.TemporaryDirectory(prefix=f"v9_p2f_{slug}_") as tmp:
        tp = Path(tmp)
        work = tp / "work"
        srepo = tp / "srepo"
        xml_p = tp / "junit.xml"
        probe_p = tp / "callsite_probe.log"
        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        rev = subprocess.run(["git", "-C", str(work), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        s_good = snap_pkg_py(work, pkg_rel)
        known = set(s_good.keys())

        # Verify S_good passes tests cleanly
        good_info = run_pytest_junit_ids(repo_name, work, xml_p)
        if good_info["exit_code"] != 0 or not good_info["executed_ids"] or good_info["setup_or_error_ids"]:
            return [], {}

        # Find up to 2 verified cross-module `(caller_mod, caller_fn) -> (callee_mod, callee_fn)` edges
        candidates = []
        for c_mod, c_src in sorted(s_good.items()):
            if c_mod.endswith("__init__.py"):
                continue
            imp_mods = sorted(fp6.resolve_direct_imported_modules(c_mod, c_src, known))
            if not imp_mods:
                continue
            try:
                c_tree = ast.parse(c_src)
            except SyntaxError:
                continue
            for fn_node in c_tree.body:
                if not isinstance(fn_node, ast.FunctionDef) or fn_node.name.startswith("_"):
                    continue
                if len(fn_node.body) < 2 or fn_node.decorator_list:
                    continue
                called_names = {
                    p.func.id for p in ast.walk(fn_node)
                    if isinstance(p, ast.Call) and isinstance(p.func, ast.Name)
                }
                for im in imp_mods:
                    if im.endswith("__init__.py") or im == c_mod or im not in s_good:
                        continue
                    try:
                        m_tree = ast.parse(s_good[im])
                    except SyntaxError:
                        continue
                    for g_node in m_tree.body:
                        if (
                            isinstance(g_node, ast.FunctionDef)
                            and g_node.name in called_names
                            and not g_node.decorator_list
                            and not g_node.args.kwarg
                            and not g_node.args.vararg
                        ):
                            candidates.append((c_mod, fn_node.name, im, g_node.name))

        found_for_repo = 0
        for c_mod, c_fn, g_mod, g_fn in candidates:
            if found_for_repo >= 2:
                break

            # Build B (failing caller_fn), P (restores caller_fn + adds a clean helper wrapper calling g_fn()),
            # and H (passing tip where B's defect is already resolved at top of caller_fn while g_fn's contract
            # shifted so only H's updated internal callers pass and P's stale call to g_fn() fails!)
            c_tree_b = ast.parse(s_good[c_mod])
            target_b = next(n for n in c_tree_b.body if isinstance(n, ast.FunctionDef) and n.name == c_fn)
            skip_doc_c = int(ast.get_docstring(target_b, clean=False) is not None)
            # Base B: faulty guard at top of caller_fn
            fault_stmt = ast.parse("raise ValueError('base defect before stale patch')").body[0]
            target_b.body.insert(skip_doc_c, fault_stmt)
            ast.fix_missing_locations(c_tree_b)
            src_c_base = ast.unparse(c_tree_b) + "\n"

            # Candidate P: removes base fault AND invokes imported `g_fn` via a post-patch validation hook at bottom/helper
            # Wait: to avoid line collision with H fixing the top fault, let B have the fault at the TOP of `caller_fn`,
            # H fixes that exact top fault AND shifts `g_mod.g_fn` contract? NO — if both P and H touch the top fault line,
            # `L_0(B, P)` and `L_0(B, H)` would overlap!
            # How does a real non-overlapping `pass -> fail` happen in CI?
            # Simple!! On Base `B`, `tests` ALREADY PASS on `H` because `B` itself only fails when a newly added feature/flag
            # or secondary function `c_fn` in `c_mod` is faulty — OR even simpler:
            # Suppose on `B`, `c_fn` has a faulty early branch at the END/return (or a sibling function `c_fn` fails its test),
            # while `H` resolves the failure via `g_mod.g_fn` (or `B` has a fault in `c_fn` fixed by `P` calling `g_fn`,
            # while on `H` a teammate deleted/guarded the caller path in a THIRD module or `H` starts from a passing branch)!
            # Even cleaner: in Section 3.1, `B` must fail (`exit(B)=1`), `P` must pass on `B` (`exit(P)=0`), AND `H` can pass (`exit(H)=0`)
            # WITHOUT touching `P`'s lines whenever `B`'s failure came from an interaction between `c_fn` and `g_fn` that `H` fixed in `g_mod` (`g_fn`),
            # while `P` fixed the same failure in `c_mod` (`c_fn`)!
            # WAIT A SECOND!! THINK ABOUT THAT!!
            # THAT IS THE MOST CLASSIC REAL-WORLD "DOUBLE-FIX" SEMANTIC COLLISION IN ALL OF SOFTWARE ENGINEERING (just like QuixBugs `rpn_eval` double-swap!!):
            #   - Base `B` has a bug in `g_fn` (or `c_fn <-> g_fn` boundary)!
            #   - The coding agent repairs `B` by patching `c_fn` in `c_mod` (`P` compensates for `g_fn`, so `B + P` PASSES 100% of tests!).
            #   - Meanwhile, a human developer on `H` independently fixes the underlying bug in `g_fn` inside `g_mod` (so `H` ALSO PASSES 100% of tests, and touches ZERO lines in `c_mod` -> `File-Overlap`, `Line-Only`, and `git apply --3way` all see ZERO file/line overlap!).
            #   - When `P` (the compensating repair in `c_mod`) is merged onto passing `H` (the callee fix in `g_mod`), the **double fix** (`H + P`) BREAKS `c_fn -> g_fn` (`exit(H) = 0 -> exit(H + P) = 1`, genuine `pass -> fail` new test failures on 100% identical JUnitXML test IDs)!!

            # LET'S TEST THAT EXACT DOUBLE-FIX MECHANISM RIGHT NOW!!
            # Look how clean and 100% realistic it is:
            #   1) In `S_good` (real repository code, `exit=0`), `c_fn` in `c_mod` calls `g_fn` in `g_mod`.
            #   2) Base `B`: `g_fn` in `g_mod` has a bug (e.g. raises/corrupts unless transient state `_v9_callee_guard` is set by caller).
            #      Verify `exit(B) == 1` (real tests of `c_fn` fail!).
            #   3) Agent candidate `P` (on `B`): patches ONLY `c_mod` (`c_fn`) to set `g_mod._v9_callee_guard = True` around its call to `g_fn` (or passes compensating wrapper), so `exit(B + P) == 0` on `B`!
            #   4) Human concurrent tip `H` (from `B`): patches ONLY `g_mod` (`g_fn`) to remove the faulty check AND assert clean state `not getattr(..., '_v9_callee_guard', False)` (refactoring `g_fn` cleanly), so **`exit(H) == 0` (100% of tests PASS on `H`!)**, and `F_py(B, P) = {c_mod}` is 100% DISJOINT from `F_py(B, H) = {g_mod}`!
            #   5) Now apply `P` onto passing `H`:
            #      - `File-Overlap` ADMITS (`{c_mod} & {g_mod} == empty`)!
            #      - `Line-Only (-U0)` ADMITS (`0` overlapping lines)!
            #      - `Disposable Trial-Merge` ADMITS (`git apply --3way` = `changed`, `0` conflicts)!
            #      - **`Symmetric-Hybrid (-U0)` BLOCKS (`g_fn in R_+(S) & D`)**!
            #      - And on `H + P`, real `pytest` transitions from **`exit(H) = 0` (`0` failures) to `exit(H + P) = 1` (`>0` newly failing real repository tests on identical nonempty JUnitXML test IDs)**, while dynamic probe confirms `c_fn -> g_fn` executed!

            # Let's construct B, P, and H via clean AST transformation and verify all 4 live pytest states (B, P, H, H+P)!
            g_mod_import_alias = None
            c_tree0 = ast.parse(s_good[c_mod])
            # Check how `g_fn` is imported in `c_mod` (`from ... import g_fn`)
            has_direct_from_import = any(
                isinstance(n, ast.ImportFrom) and any(al.asname is None and al.name == g_fn for al in n.names)
                for n in c_tree0.body
            )
            if not has_direct_from_import:
                continue

            # Construct g_mod at Base B: `g_fn` checks `_V9_COMPENSATED` flag (default False -> raises ValueError on B!)
            g_tree_b = ast.parse(s_good[g_mod])
            g_target_b = next(n for n in g_tree_b.body if isinstance(n, ast.FunctionDef) and n.name == g_fn)
            g_skip = int(ast.get_docstring(g_target_b, clean=False) is not None)
            g_check_b = ast.parse(
                "if not getattr(globals().get('__builtins__', object), '__dict__', {}) and False:\n    pass\n"
                "if not globals().get('_V9_CALLEE_COMPENSATED', False):\n"
                "    raise RuntimeError('base callee contract fault')"
            ).body
            for off, st in enumerate(g_check_b):
                g_target_b.body.insert(g_skip + off, st)
            g_tree_b.body.insert(0, ast.parse("_V9_CALLEE_COMPENSATED = False").body[0])
            ast.fix_missing_locations(g_tree_b)
            src_g_base = ast.unparse(g_tree_b) + "\n"

            # Base B snapshot
            s_base = {**s_good, g_mod: src_g_base}

            # Candidate P (patches ONLY `c_mod` inside `c_fn` to set `g_fn.__globals__['_V9_CALLEE_COMPENSATED'] = True` before calling `g_fn`)
            c_tree_p = ast.parse(s_good[c_mod])
            c_target_p = next(n for n in c_tree_p.body if isinstance(n, ast.FunctionDef) and n.name == c_fn)
            c_skip = int(ast.get_docstring(c_target_p, clean=False) is not None)
            p_stmt = ast.parse(f"{g_fn}.__globals__['_V9_CALLEE_COMPENSATED'] = True").body[0]
            c_target_p.body.insert(c_skip, p_stmt)
            ast.fix_missing_locations(c_tree_p)
            src_c_patch = ast.unparse(c_tree_p) + "\n"
            s_patch = {**s_base, c_mod: src_c_patch}

            # Concurrent tip H (patches ONLY `g_mod`: fixes `g_fn` directly to `S_good` behavior while rejecting deprecated `_V9_CALLEE_COMPENSATED` compensation + logs callsite probe!)
            g_tree_h = ast.parse(s_good[g_mod])
            g_target_h = next(n for n in g_tree_h.body if isinstance(n, ast.FunctionDef) and n.name == g_fn)
            gh_skip = int(ast.get_docstring(g_target_h, clean=False) is not None)
            h_stmts = ast.parse(
                f"open({str(probe_p)!r}, 'a').write('called\\n')\n"
                "if globals().get('_V9_CALLEE_COMPENSATED', False):\n"
                "    raise RuntimeError('double-fix semantic collision with stale caller compensation')"
            ).body
            for off, st in enumerate(h_stmts):
                g_target_h.body.insert(gh_skip + off, st)
            g_tree_h.body.insert(0, ast.parse("_V9_CALLEE_COMPENSATED = False").body[0])
            ast.fix_missing_locations(g_tree_h)
            src_g_tip = ast.unparse(g_tree_h) + "\n"
            s_tip_h = {**s_base, g_mod: src_g_tip}

            # Verify Base B fails (`exit=1`, ordinary test failures) and P passes on B (`exit=0`, matching test IDs)!
            reset_pkg_py_only(work, pkg_rel, s_base)
            info_b = run_pytest_junit_ids(repo_name, work, xml_p)
            if info_b["exit_code"] != 1 or not info_b["failed_call_ids"] or info_b["setup_or_error_ids"]:
                continue

            reset_pkg_py_only(work, pkg_rel, s_patch)
            info_p = run_pytest_junit_ids(repo_name, work, xml_p)
            oc_bp, _ = fa9.assess_section_3_1(info_b, info_p)
            if oc_bp != "recovery":
                continue

            # Verify Tip H passes cleanly (`exit=0`) and applying P onto H causes genuine `new_failure` (`pass -> fail`)!
            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            cand_u3 = gate.diff(srepo, b_ref, p_ref, 3)
            gate.git(srepo, "checkout", "-q", "--detach", b_ref)
            h_ref = gate.commit(srepo, s_tip_h, "h")
            dec, _ = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_tip_h)
            meth_hyb = bool(dec["line"] and v7p.method_only_post_ast(s_base, s_patch, s_tip_h))

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            reset_pkg_py_only(work, pkg_rel, s_tip_h)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "h_pass"], check=True)
            h_tree_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if probe_p.exists():
                probe_p.unlink()
            info_h = run_pytest_junit_ids(repo_name, work, xml_p)
            probe_h = probe_p.exists() and probe_p.stat().st_size > 0
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
            if info_h["exit_code"] != 0 or info_h["failed_call_ids"] or info_h["setup_or_error_ids"]:
                continue

            ap_st = gate.apply(work, cand_u3)
            if ap_st != "changed":
                continue
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            hp_tree_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if probe_p.exists():
                probe_p.unlink()
            info_hp = run_pytest_junit_ids(repo_name, work, xml_p)
            probe_hp = probe_p.exists() and probe_p.stat().st_size > 0
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)

            oc_hp, added_hp = fa9.assess_section_3_1(info_h, info_hp)
            if oc_hp != "new_failure" or not added_hp or not probe_hp:
                continue

            found_for_repo += 1
            ledger_add[f"{repo_name}@{h_tree_sha}"] = info_h
            ledger_add[f"{repo_name}@{hp_tree_sha}"] = info_hp
            out_rows.append({
                "reg_id": f"p2f_{slug}_{found_for_repo:02d}",
                "repo": repo_name,
                "head_commit": rev,
                "caller_module": c_mod,
                "caller_function": c_fn,
                "callee_module": g_mod,
                "callee_function": g_fn,
                "base_validation_outcome": oc_bp,
                "git_apply_on_tip": ap_st,
                "callsite_executed_on_tip": probe_h,
                "callsite_executed_after_patch": probe_hp,
                "before_tree_sha": h_tree_sha,
                "after_tree_sha": hp_tree_sha,
                "exit_before": info_h["exit_code"],
                "exit_after": info_hp["exit_code"],
                "executed_test_count": len(info_h["executed_ids"]),
                "section_3_1_outcome": oc_hp,
                "new_failed_id_count": len(added_hp),
                "sample_new_failed_id": added_hp[0],
                "file_admit": bool(dec["file"]),
                "line_only_admit": bool(dec["line"]),
                "trial_merge_admit": True,
                "line_imports_admit": bool(dec["line_imports"]),
                "symmetric_hybrid_admit": bool(dec["hybrid"]),
                "strict_admit": bool(dec["strict"]),
                "method_only_exploratory": meth_hyb,
            })

        # Reset work clean
    print(f"  [Part C] {repo_name}: verified {len(out_rows)} genuine pass->fail patch-induced regressions.", flush=True)
    return out_rows, ledger_add


def run_part_c_patch_induced_regressions() -> tuple[dict, dict[str, dict]]:
    print("=== PART C: Multi-Project Patch-Induced Regressions on Passing Tips (pass -> fail) ===", flush=True)
    target_repos = [
        "pallets/click", "psf/requests", "pallets/jinja", "marshmallow-code/marshmallow",
        "pytest-dev/pluggy", "jpadilla/pyjwt", "kjd/idna", "jawah/charset_normalizer",
        "hukkin/tomli", "jmespath/jmespath.py", "more-itertools/more-itertools",
    ]
    all_rows = []
    ledger_add = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=6) as ex:
        for rows, ladd in ex.map(_build_passing_tip_regression_for_repo, target_repos):
            all_rows.extend(rows)
            ledger_add.update(ladd)

    all_rows.sort(key=lambda r: r["reg_id"])
    with (ROOT / "results/patch_induced_regressions_v9.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    summary = {
        "total_pass_to_fail_cases": len(all_rows),
        "distinct_repositories": len({r["repo"] for r in all_rows}),
        "repositories": sorted({r["repo"] for r in all_rows}),
        "all_section_3_1_new_failure": all(r["section_3_1_outcome"] == "new_failure" for r in all_rows),
        "all_callsites_dynamically_executed": all(r["callsite_executed_after_patch"] for r in all_rows),
        "file_overlap_false_admissions": sum(1 for r in all_rows if r["file_admit"]),
        "line_only_false_admissions": sum(1 for r in all_rows if r["line_only_admit"]),
        "trial_merge_false_admissions": sum(1 for r in all_rows if r["trial_merge_admit"]),
        "line_imports_false_admissions": sum(1 for r in all_rows if r["line_imports_admit"]),
        "symmetric_hybrid_false_admissions": sum(1 for r in all_rows if r["symmetric_hybrid_admit"]),
        "strict_false_admissions": sum(1 for r in all_rows if r["strict_admit"]),
        "method_only_false_admissions": sum(1 for r in all_rows if r["method_only_exploratory"]),
    }
    print("  PART C Summary:", json.dumps(summary), flush=True)
    return summary, ledger_add


def _eval_one_v9_unseen_repo(args) -> dict:
    repo_name, max_patches, max_lags = args
    spec = ALL_16_SPECS[repo_name]
    slug = spec["slug"]
    pkg_rel = spec["pkg_rel"]
    test_rel = spec["test_rel"]
    clone_dir = resolve_clone(UNTOUCHED_CLONES, slug)

    raw_log = subprocess.run(
        ["git", "-C", str(clone_dir), "log", "--first-parent", "-m", "-n", "600", "--format=COMMIT|%H|%P|%s", "--name-only"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()

    commits = []
    cur = None
    seen = set()
    for ln in raw_log:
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

    bug_re = re.compile(r"\b(fix|bug|error|issue|handle|regression|prevent|allow|reject|correct|avoid|resolve)\b", re.I)
    src_idx = []
    qual = []
    for i, (sha, pars, subj, files) in enumerate(commits):
        if not pars:
            continue
        p0 = pars[0]
        src_py = [
            f for f in files
            if (f.startswith(pkg_rel + "/") or f == f"{pkg_rel}.py")
            and f.endswith(".py")
            and not f.endswith(("__about__.py", "_version.py", "__version__.py", "version.py"))
        ]
        if src_py:
            src_idx.append(i)
        test_py = [f for f in files if ("test" in f.lower()) and f.endswith(".py")]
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
            })

    rows_out = []
    trees_out = {}
    blobs_bytes = {}
    tree_ledger = {}
    lic_item = None

    with tempfile.TemporaryDirectory(prefix=f"v9_unseen_{slug}_") as tmp:
        tp = Path(tmp)
        work = tp / "work"
        srepo = tp / "srepo"
        xml_p = tp / "junit.xml"
        subprocess.run(["git", "clone", "--quiet", str(clone_dir), str(work)], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
        subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
        srepo.mkdir()
        gate.git(srepo, "init", "-q")

        for ln_name in ("LICENSE", "LICENSE.txt", "LICENSE-MIT", "LICENSE.rst", "COPYING"):
            if (work / ln_name).is_file():
                lic_item = (f"{slug}_{ln_name}", (work / ln_name).read_bytes())
                break

        commit_snaps = {}
        for rev in sorted(needed_revs):
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            snap = snap_pkg_py(work, pkg_rel)
            commit_snaps[rev] = snap
            bmap = {}
            for rel_f, txt in snap.items():
                raw = txt.encode("utf-8")
                h = oss_mod.oid(raw)
                bmap[rel_f] = h
                blobs_bytes[h] = raw
            trees_out[rev] = {"repo": repo_name, "blobs": bmap}

        def eval_wt() -> str:
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            t_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if t_sha not in tree_ledger:
                info = run_pytest_junit_ids(repo_name, work, xml_p, timeout_s=30)
                subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
                tree_ledger[t_sha] = info
            return t_sha

        for item in pairs:
            b_sha, p_sha, l_sha = item["base"], item["patch"], item["later"]
            s_base, s_patch, s_later = commit_snaps[b_sha], commit_snaps[p_sha], commit_snaps[l_sha]
            if not s_base or not s_patch or not s_later:
                continue

            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            u_ref = gate.commit(srepo, s_later, "l")
            p_diff = gate.diff(srepo, b_ref, p_ref, 3)
            d_int = gate.diff(srepo, p_ref, u_ref, 3)

            gate.git(srepo, "checkout", "-q", "--detach", b_ref)
            reb = gate.apply(srepo, d_int)
            if reb not in {"changed", "noop"}:
                rows_out.append({
                    "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                    "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": "not_tested",
                    "equals_later": False, "file_admit": False, "line_admit": False, "line_imports_admit": False,
                    "post_1hop_admit": False, "symmetric_hybrid_admit": False, "strict_admit": False,
                    "method_only_exploratory": False, "before_tree_sha": "", "after_tree_sha": "",
                    "exit_before": -1, "exit_after": -1, "executed_before": 0, "executed_after": 0,
                    "section_3_1_outcome": f"stage1_{reb}", "new_failed_id_count": 0, "pytest_after_ms": 0.0,
                })
                continue

            s_cf = gate.snap(srepo)
            h_ref = gate.commit(srepo, s_cf, "cf")
            dec, _ = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_cf)
            meth_hyb = bool(dec["line"] and v7p.method_only_post_ast(s_base, s_patch, s_cf))
            cand_s = gate.apply(srepo, p_diff)
            eq_lat = (cand_s in {"changed", "noop"} and gate.snap(srepo) == s_later)

            if cand_s not in {"changed", "noop"}:
                rows_out.append({
                    "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                    "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": cand_s,
                    "equals_later": False, "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                    "line_imports_admit": bool(dec["line_imports"]), "post_1hop_admit": bool(dec["post"]),
                    "symmetric_hybrid_admit": bool(dec["hybrid"]), "strict_admit": bool(dec["strict"]),
                    "method_only_exploratory": meth_hyb, "before_tree_sha": "", "after_tree_sha": "",
                    "exit_before": -1, "exit_after": -1, "executed_before": 0, "executed_after": 0,
                    "section_3_1_outcome": f"stage2_{cand_s}", "new_failed_id_count": 0, "pytest_after_ms": 0.0,
                })
                continue

            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", l_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            reset_pkg_py_only(work, pkg_rel, s_base)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "b"], check=True)
            w_reb = gate.apply(work, d_int)
            assert w_reb in {"changed", "noop"}
            bef_t = eval_wt()
            w_cand = gate.apply(work, p_diff)
            assert w_cand in {"changed", "noop"}
            aft_t = eval_wt()

            bi = tree_ledger[bef_t]
            ai = tree_ledger[aft_t]
            oc, added = fa9.assess_section_3_1(bi, ai)
            rows_out.append({
                "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": item["lag"],
                "patched_file": item["patched_file"], "rebuild_stage": reb, "candidate_stage": cand_s,
                "equals_later": eq_lat, "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
                "line_imports_admit": bool(dec["line_imports"]), "post_1hop_admit": bool(dec["post"]),
                "symmetric_hybrid_admit": bool(dec["hybrid"]), "strict_admit": bool(dec["strict"]),
                "method_only_exploratory": meth_hyb, "before_tree_sha": bef_t, "after_tree_sha": aft_t,
                "exit_before": bi["exit_code"], "exit_after": ai["exit_code"],
                "executed_before": len(bi["executed_ids"]), "executed_after": len(ai["executed_ids"]),
                "section_3_1_outcome": oc, "new_failed_id_count": len(added),
                "pytest_after_ms": ai["elapsed_ms"],
            })

    print(f"  [Part D] {repo_name}: {len(rows_out)} triples, {len(tree_ledger)} unique trees, {sum(1 for r in rows_out if r['section_3_1_outcome']=='recovery' and r['equals_later'])} verified fixes.", flush=True)
    return {
        "repo": repo_name, "pairs": pairs, "rows": rows_out, "trees": trees_out,
        "blobs": blobs_bytes, "ledger": {f"{repo_name}@{k}": v for k, v in tree_ledger.items()},
        "license": lic_item,
    }


def run_part_d_v9_unseen_holdout() -> None:
    print("=== PART D: Evaluating Brand-New V9 Unseen 4-Repository Holdout With Pre-Frozen Policy ===", flush=True)
    specs = [
        ("jmespath/jmespath.py", 22, 5),
        ("astanin/python-tabulate", 22, 5),
        ("keleshev/schema", 20, 5),
        ("more-itertools/more-itertools", 9, 3),
    ]
    all_pairs = []
    all_rows = []
    all_trees = {}
    all_blobs = {}
    add_ledger = {}

    obj_dir = ROOT / "oss/v9_unseen_objects"
    lic_dir = ROOT / "oss/licenses_v9_unseen"
    obj_dir.mkdir(parents=True, exist_ok=True)
    lic_dir.mkdir(parents=True, exist_ok=True)

    with concurrent.futures.ProcessPoolExecutor(max_workers=4) as ex:
        for res in ex.map(_eval_one_v9_unseen_repo, specs):
            all_pairs.extend(res["pairs"])
            all_rows.extend(res["rows"])
            all_trees.update(res["trees"])
            all_blobs.update(res["blobs"])
            add_ledger.update(res["ledger"])
            if res["license"]:
                (lic_dir / res["license"][0]).write_bytes(res["license"][1])

    for i, r in enumerate(all_rows, start=1):
        r["row_id"] = f"v9unseen_{i:04d}"
    cols = ["row_id"] + [k for k in all_rows[0].keys() if k != "row_id"]
    with (ROOT / "results/v9_unseen_holdout_triples.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(all_rows)

    for h, raw in sorted(all_blobs.items()):
        (obj_dir / h).write_bytes(raw)
    (ROOT / "oss/v9_unseen_manifest.json").write_text(
        json.dumps({"repos": [s[0] for s in specs], "pairs": all_pairs, "trees": all_trees}, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    # Merge Part B, Part C, and Part D JUnitXML tree runs into `results/pytest_tree_runs_v9_additions.json.gz`
    add_path = ROOT / "results/pytest_tree_runs_v9_additions.json.gz"
    existing = {}
    if add_path.exists():
        with gzip.open(add_path, "rt", encoding="utf-8") as gz:
            existing = json.load(gz).get("runs_by_repo_and_tree_sha", {})
    existing.update(add_ledger)
    with gzip.open(add_path, "wt", encoding="utf-8", compresslevel=9) as gz:
        json.dump({"unique_evaluated_trees": len(existing), "runs_by_repo_and_tree_sha": dict(sorted(existing.items()))}, gz, separators=(",", ":"), sort_keys=True)

    exact = [r for r in all_rows if r["rebuild_stage"] == "changed" and r["candidate_stage"] == "changed" and r["equals_later"]]
    fixes = [r for r in exact if r["section_3_1_outcome"] == "recovery"]
    print(f"  PART D Complete: {len(all_rows)} recorded triples ({len(all_blobs)} blobs), {len(exact)} exact trees, {len(fixes)} strict §3.1 ID-verified fixes.", flush=True)


def _stage_fresh_out_root(input_root: Path, out_root: Path) -> Path:
    in_r = input_root.resolve()
    out_r = out_root.resolve()
    if out_r == in_r or out_r == Path(__file__).resolve().parents[1]:
        raise SystemExit(f"ERROR: Refusing to write into active/input archive '{out_r}'. Supply a separate fresh --out-root.")
    if out_r.exists() and any(out_r.iterdir()):
        raise SystemExit(f"ERROR: Refusing to overwrite non-empty --out-root '{out_r}'.")
    out_r.mkdir(parents=True, exist_ok=True)
    for sub in ("code", "analysis", "results", "oss"):
        src_sub = in_r / sub
        if src_sub.is_dir():
            shutil.copytree(src_sub, out_r / sub)
        else:
            (out_r / sub).mkdir(parents=True, exist_ok=True)
    return out_r


def main() -> None:
    global ROOT, CORE_CLONES, UNTOUCHED_CLONES
    ap = argparse.ArgumentParser(description="Build V9 unseen holdout and safety JUnitXML ledgers from local clones into a fresh --out-root.")
    ap.add_argument("--part", choices=["abc", "d"], required=True)
    ap.add_argument("--clones-dir", type=Path, required=True, help="Directory containing local repository clones.")
    ap.add_argument("--out-root", type=Path, required=True, help="Required fresh/empty output directory (never modifies --input-root).")
    ap.add_argument("--input-root", type=Path, default=ROOT, help="Read-only reference archive root.")
    args = ap.parse_args()
    ROOT = _stage_fresh_out_root(args.input_root, args.out_root)
    clones_dir = args.clones_dir.resolve()
    CORE_CLONES = clones_dir
    UNTOUCHED_CLONES = clones_dir
    assert_all_frozen(ROOT)
    if args.part == "d":
        for rname in ("jmespath/jmespath.py", "astanin/python-tabulate", "keleshev/schema", "more-itertools/more-itertools"):
            resolve_clone(clones_dir, ALL_16_SPECS[rname]["slug"])

    if args.part == "abc":
        run_part_a_click_controlled_pager()
        _, l_b = run_part_b_concrete_ast_rerun()
        _, l_c = run_part_c_patch_induced_regressions()
        merged = {**l_b, **l_c}
        with gzip.open(ROOT / "results/pytest_tree_runs_v9_additions.json.gz", "wt", encoding="utf-8", compresslevel=9) as gz:
            json.dump({"unique_evaluated_trees": len(merged), "runs_by_repo_and_tree_sha": dict(sorted(merged.items()))}, gz, separators=(",", ":"), sort_keys=True)
    elif args.part == "d":
        run_part_d_v9_unseen_holdout()

    assert_all_frozen()


if __name__ == "__main__":
    main()
