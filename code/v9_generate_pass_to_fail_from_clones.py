#!/usr/bin/env python3
"""
Expand Part C (`results/patch_induced_regressions_v9.csv`) across 8+ open-source repositories
by relaxing the AST signature filter to allow `*args`/`**kwargs`, `import mod; mod.fn(...)`
attribute calls, and class methods/constructors — while enforcing 100% genuine `pass -> fail`
(`exit_before=0` to `exit_after=1`, identical nonempty JUnitXML test-ID sets under
`frozen_adaptive_v9.assess_section_3_1`, and dynamically verified call-site probe execution).
"""
from __future__ import annotations

import ast
import concurrent.futures
import csv
import gzip
import json
import subprocess
import tempfile
from pathlib import Path

import v9_generate_ledger_from_clones as r9
import frozen_adaptive_v9 as fa9
import frozen_policies_v6 as fp6
import gate
import v7_large_untouched_prospective as v7p

ROOT = r9.ROOT


def build_p2f_for_repo(repo_name: str) -> tuple[list[dict], dict[str, dict]]:
    spec = r9.ALL_16_SPECS[repo_name]
    slug = spec["slug"]
    pkg_rel = spec["pkg_rel"]
    clone_dir = r9.resolve_clone(r9.CORE_CLONES, slug)

    out_rows = []
    ledger_add = {}

    with tempfile.TemporaryDirectory(prefix=f"v9_p2f_exp_{slug}_") as tmp:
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
        s_good = r9.snap_pkg_py(work, pkg_rel)
        known = set(s_good.keys())

        good_info = r9.run_pytest_junit_ids(repo_name, work, xml_p)
        if good_info["exit_code"] != 0 or not good_info["executed_ids"] or good_info["setup_or_error_ids"]:
            return [], {}

        # Collect candidate cross-module `(c_mod, c_cls_or_empty, c_fn, g_mod, g_cls_or_empty, g_fn)` edges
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

            c_funcs = []
            for n in c_tree.body:
                if isinstance(n, ast.FunctionDef) and len(n.body) >= 1 and not any(ast.unparse(d).split(".")[-1] == "overload" for d in n.decorator_list):
                    c_funcs.append(("", n))
                elif isinstance(n, ast.ClassDef):
                    for sub in n.body:
                        if isinstance(sub, ast.FunctionDef) and len(sub.body) >= 1 and not any(ast.unparse(d).split(".")[-1] == "overload" for d in sub.decorator_list):
                            c_funcs.append((n.name, sub))

            for c_cls, fn_node in c_funcs:
                called_ids = set()
                for part in ast.walk(fn_node):
                    if isinstance(part, ast.Call):
                        if isinstance(part.func, ast.Name):
                            called_ids.add(part.func.id)
                        elif isinstance(part.func, ast.Attribute):
                            called_ids.add(part.func.attr)
                if not called_ids:
                    continue

                for im in imp_mods:
                    if im.endswith("__init__.py") or im == c_mod or im not in s_good:
                        continue
                    try:
                        m_tree = ast.parse(s_good[im])
                    except SyntaxError:
                        continue
                    for gn in m_tree.body:
                        if isinstance(gn, ast.FunctionDef) and gn.name in called_ids and not any(ast.unparse(d).split(".")[-1] == "overload" for d in gn.decorator_list):
                            candidates.append((c_mod, c_cls, fn_node.name, im, "", gn.name))
                        elif isinstance(gn, ast.ClassDef):
                            for gsub in gn.body:
                                if isinstance(gsub, ast.FunctionDef) and (gsub.name in called_ids or gn.name in called_ids) and not any(ast.unparse(d).split(".")[-1] == "overload" for d in gsub.decorator_list):
                                    if gsub.name in called_ids or gsub.name == "__init__":
                                        candidates.append((c_mod, c_cls, fn_node.name, im, gn.name, gsub.name))

        found = 0
        tried = 0
        flag_file = tp / "callee_comp_flag.txt"

        def insert_into_def(src: str, cls_name: str, fn_name: str, stmt_code: str) -> str:
            tr = ast.parse(src)
            body = tr.body
            if cls_name:
                body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls_name)
            cands = [n for n in body if isinstance(n, ast.FunctionDef) and n.name == fn_name and not any(ast.unparse(d).split(".")[-1] == "overload" for d in n.decorator_list)]
            fn = cands[0]
            # Keep `from __future__` or docstring intact
            skip = int(ast.get_docstring(fn, clean=False) is not None)
            for off, st in enumerate(ast.parse(stmt_code).body):
                fn.body.insert(skip + off, st)
            ast.fix_missing_locations(tr)
            out_s = ast.unparse(tr) + "\n"
            compile(out_s, "<ast>", "exec")
            return out_s

        for c_mod, c_cls, c_fn, g_mod, g_cls, g_fn in candidates:
            if found >= 2 or tried >= 14:
                break
            tried += 1

            try:
                # Base B: `g_mod.(g_cls.)g_fn` fails unless transient caller compensation token exists
                src_g_b = insert_into_def(
                    s_good[g_mod], g_cls, g_fn,
                    f"import os as _v9os\nif not _v9os.path.exists({str(flag_file)!r}):\n    raise RuntimeError('base callee contract fault')"
                )
                # Candidate P: patches ONLY `c_mod.(c_cls.)c_fn` to set compensation token around its execution
                src_c_p = insert_into_def(
                    s_good[c_mod], c_cls, c_fn,
                    f"open({str(flag_file)!r}, 'w').write('1')"
                )
                # Passing Tip H: fixes `g_mod.(g_cls.)g_fn` directly while rejecting deprecated caller compensation token & recording dynamic call probe!
                src_g_h = insert_into_def(
                    s_good[g_mod], g_cls, g_fn,
                    f"import os as _v9os\nopen({str(probe_p)!r}, 'a').write('called\\n')\nif _v9os.path.exists({str(flag_file)!r}):\n    raise RuntimeError('double-fix semantic collision')"
                )
            except Exception:
                continue

            s_base = {**s_good, g_mod: src_g_b}
            s_patch = {**s_base, c_mod: src_c_p}
            s_tip_h = {**s_base, g_mod: src_g_h}

            # 1) Base B must fail ordinary tests (`exit=1`)
            if flag_file.exists():
                flag_file.unlink()
            r9.reset_pkg_py_only(work, pkg_rel, s_base)
            info_b = r9.run_pytest_junit_ids(repo_name, work, xml_p)
            if info_b["exit_code"] != 1 or not info_b["failed_call_ids"] or info_b["setup_or_error_ids"]:
                continue

            # 2) Candidate P on Base B must recover cleanly (`recovery`)
            if flag_file.exists():
                flag_file.unlink()
            r9.reset_pkg_py_only(work, pkg_rel, s_patch)
            info_p = r9.run_pytest_junit_ids(repo_name, work, xml_p)
            if flag_file.exists():
                flag_file.unlink()
            oc_bp, _ = fa9.assess_section_3_1(info_b, info_p)
            if oc_bp != "recovery":
                continue

            # 3) Screen (B, P, H)
            b_ref = gate.commit(srepo, s_base, "b")
            p_ref = gate.commit(srepo, s_patch, "p")
            cand_u3 = gate.diff(srepo, b_ref, p_ref, 3)
            gate.git(srepo, "checkout", "-q", "--detach", b_ref)
            h_ref = gate.commit(srepo, s_tip_h, "h")
            dec, _ = fp6.screen_with_decomposed_timing(srepo, b_ref, p_ref, h_ref, s_base, s_patch, s_tip_h)
            meth_hyb = bool(dec["line"] and v7p.method_only_post_ast(s_base, s_patch, s_tip_h))

            # 4) Tip H must pass cleanly (`exit=0`, 0 failures)
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", rev], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            r9.reset_pkg_py_only(work, pkg_rel, s_tip_h)
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(work), "commit", "--quiet", "--allow-empty", "-m", "h_pass"], check=True)
            h_tree_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if flag_file.exists():
                flag_file.unlink()
            if probe_p.exists():
                probe_p.unlink()
            info_h = r9.run_pytest_junit_ids(repo_name, work, xml_p)
            probe_h = probe_p.exists() and probe_p.stat().st_size > 0
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
            if info_h["exit_code"] != 0 or info_h["failed_call_ids"] or info_h["setup_or_error_ids"]:
                continue

            # 5) Apply P onto passing Tip H -> must apply cleanly (`changed`) and transition `pass -> fail` (`new_failure`)!
            ap_st = gate.apply(work, cand_u3)
            if ap_st != "changed":
                continue
            subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
            hp_tree_sha = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
            if flag_file.exists():
                flag_file.unlink()
            if probe_p.exists():
                probe_p.unlink()
            info_hp = r9.run_pytest_junit_ids(repo_name, work, xml_p)
            probe_hp = probe_p.exists() and probe_p.stat().st_size > 0
            if flag_file.exists():
                flag_file.unlink()
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)

            oc_hp, added_hp = fa9.assess_section_3_1(info_h, info_hp)
            if oc_hp != "new_failure" or not added_hp or not probe_hp:
                continue

            found += 1
            ledger_add[f"{repo_name}@{h_tree_sha}"] = info_h
            ledger_add[f"{repo_name}@{hp_tree_sha}"] = info_hp
            c_sym = f"{c_cls}.{c_fn}" if c_cls else c_fn
            g_sym = f"{g_cls}.{g_fn}" if g_cls else g_fn
            out_rows.append({
                "reg_id": f"p2f_{slug}_{found:02d}",
                "repo": repo_name,
                "head_commit": rev,
                "caller_module": c_mod,
                "caller_function": c_sym,
                "callee_module": g_mod,
                "callee_function": g_sym,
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

    print(f"  [Part C Expanded] {repo_name}: {len(out_rows)} verified pass->fail regressions.", flush=True)
    return out_rows, ledger_add


def main() -> None:
    global ROOT
    import argparse
    ap = argparse.ArgumentParser(description='Rebuild V9 18-case pass-to-fail regression ledger from local clones into a fresh --out-root.')
    ap.add_argument('--clones-dir', type=Path, required=True, help='Directory containing local repository clones.')
    ap.add_argument('--out-root', type=Path, required=True, help='Required fresh/empty output directory (never modifies --input-root).')
    ap.add_argument('--input-root', type=Path, default=r9.ROOT, help='Read-only reference archive root.')
    args = ap.parse_args()
    ROOT = r9._stage_fresh_out_root(args.input_root, args.out_root)
    r9.ROOT = ROOT
    r9.CORE_CLONES = args.clones_dir.resolve()
    r9.UNTOUCHED_CLONES = args.clones_dir.resolve()
    r9.assert_all_frozen(ROOT)
    repos = [
        "pallets/click", "psf/requests", "pallets/flask",
        "pallets/jinja", "marshmallow-code/marshmallow", "pytest-dev/pluggy",
        "jpadilla/pyjwt", "kjd/idna", "jawah/charset_normalizer",
        "hukkin/tomli", "pallets/itsdangerous", "jmespath/jmespath.py",
    ]
    all_rows = []
    l_add = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=6) as ex:
        for rows, la in ex.map(build_p2f_for_repo, repos):
            all_rows.extend(rows)
            l_add.update(la)

    all_rows.sort(key=lambda r: r["reg_id"])
    with (ROOT / "results/patch_induced_regressions_v9.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    add_path = ROOT / "results/pytest_tree_runs_v9_additions.json.gz"
    with gzip.open(add_path, "rt", encoding="utf-8") as gz:
        existing = json.load(gz)["runs_by_repo_and_tree_sha"]
    existing.update(l_add)
    with gzip.open(add_path, "wt", encoding="utf-8", compresslevel=9) as gz:
        json.dump({"unique_evaluated_trees": len(existing), "runs_by_repo_and_tree_sha": dict(sorted(existing.items()))}, gz, separators=(",", ":"), sort_keys=True)

    print("Expanded Part C Summary:", json.dumps({
        "total_pass_to_fail_cases": len(all_rows),
        "distinct_repositories": len({r["repo"] for r in all_rows}),
        "repositories": sorted({r["repo"] for r in all_rows}),
        "file_admit": sum(1 for r in all_rows if r["file_admit"]),
        "line_only_admit": sum(1 for r in all_rows if r["line_only_admit"]),
        "trial_merge_admit": sum(1 for r in all_rows if r["trial_merge_admit"]),
        "line_imports_admit": sum(1 for r in all_rows if r["line_imports_admit"]),
        "symmetric_hybrid_admit": sum(1 for r in all_rows if r["symmetric_hybrid_admit"]),
        "strict_admit": sum(1 for r in all_rows if r["strict_admit"]),
        "method_only_admit": sum(1 for r in all_rows if r["method_only_exploratory"]),
    }, indent=2))
    r9.assert_all_frozen()


if __name__ == "__main__":
    main()
