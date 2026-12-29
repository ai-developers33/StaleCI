#!/usr/bin/env python3
"""
Non-destructive CLI producer (`code/v19_generate_28pkg_ctor_leaf_audit.py`) that evaluates
`frozen_v19_policies.ctor_leaf_production_ast_clean` across all 28 prior open-source Python packages
(`2,166` candidate triples) and all 44 prior constructed cross-module collisions purely from pinned
Git blobs in `--input-root/oss/`, writing `--out-root/results/v19_28pkg_ctor_leaf_audit.csv`.
Requires an explicit `--out-root` separate from `--input-root` (zero in-place overwrites).
"""
from __future__ import annotations

import argparse
import ast
import csv
import functools
import json
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_v19_policies as fv19
import gate
import v13_generate_bp_and_collisions_from_clones as v13g


def _insert_stmt_any(src: str, cls_name: str, fn_name: str, code_str: str) -> str:
    try:
        return v13g._insert_stmt(src, cls_name, fn_name, code_str)
    except Exception:
        tr = ast.parse(src)
        body = tr.body
        if cls_name:
            body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls_name)
        fn = next(
            n for n in body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == fn_name
            and not any(ast.unparse(d).split(".")[-1] == "overload" for d in n.decorator_list)
        )
        skip = int(ast.get_docstring(fn, clean=False) is not None)
        for off, st in enumerate(ast.parse(code_str).body):
            fn.body.insert(skip + off, st)
        ast.fix_missing_locations(tr)
        out_s = ast.unparse(tr) + "\n"
        compile(out_s, "<ast>", "exec")
        return out_s


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-root", type=Path, default=DEFAULT_INPUT_ROOT)
    ap.add_argument("--out-root", type=Path, required=True)
    args = ap.parse_args()
    in_root = args.input_root.resolve()
    out_root = args.out_root.resolve()
    if out_root == in_root or out_root.exists():
        raise SystemExit("--out-root must be a non-existent fresh directory separate from --input-root")
    shutil.copytree(in_root, out_root)

    manifests: dict[str, dict[str, str]] = {}
    obj_dirs = [
        in_root / "oss/objects",
        in_root / "oss/untouched_objects",
        in_root / "oss/v9_unseen_objects",
        in_root / "oss/v10_multimodule_objects",
        in_root / "oss/v15_holdout_objects",
        in_root / "oss/v18_holdout_objects",
    ]
    for mf_rel in (
        "oss/manifest.json",
        "oss/untouched_manifest.json",
        "oss/v9_unseen_manifest.json",
        "oss/v10_multimodule_manifest.json",
        "oss/v15_holdout_manifest.json",
        "oss/v18_holdout_manifest.json",
    ):
        mf = json.loads((in_root / mf_rel).read_text(encoding="utf-8"))
        for rev, td in mf["trees"].items():
            manifests[rev] = td["blobs"]

    blob_cache: dict[str, str] = {}
    def read_blob(h: str) -> str:
        if h not in blob_cache:
            for d in obj_dirs:
                p = d / h
                if p.is_file():
                    blob_cache[h] = p.read_bytes().decode("utf-8", errors="surrogateescape")
                    break
        return blob_cache[h]

    def load_tree_py(rev: str) -> dict[str, str]:
        return {f: read_blob(h) for f, h in manifests[rev].items() if f.endswith(".py")}

    orig_parse = fv19.parse_ctor_leaf_module
    fv19.parse_ctor_leaf_module = functools.lru_cache(maxsize=32768)(orig_parse)
    audit_rows: list[dict] = []
    repo_revs: dict[str, list[str]] = defaultdict(list)

    try:
        with tempfile.TemporaryDirectory(prefix="v19_audit28_cli_") as tmp:
            srepo = Path(tmp) / "r"
            srepo.mkdir()
            gate.git(srepo, "init", "-q")
            for src_tag, csv_rel in [
                ("v8_12pkg", "results/oss_test_id_audit_v8.csv"),
                ("v9_4pkg", "results/v9_unseen_holdout_triples.csv"),
                ("v10_4pkg", "results/v10_multimodule_holdout_triples.csv"),
                ("v15_cohort_a", "results/v15_unseen_holdout_triples.csv"),
                ("v18_cohort_b", "results/v18_unseen_holdout_triples.csv"),
            ]:
                for r in csv.DictReader((in_root / csv_rel).open(encoding="utf-8")):
                    for c in ("later", "patch", "base"):
                        if r.get(c) in manifests and r[c] not in repo_revs[r["repo"]]:
                            repo_revs[r["repo"]].append(r[c])
                    line_ok = fa10.yes(r.get("line_admit", False))
                    cfg_ok = fa10.yes(r.get("cfg_clean", True))
                    imp_ok = fa10.yes(r.get("line_imports_admit", False))
                    if r.get("rebuild_stage") != "changed" or not line_ok or not cfg_ok:
                        ast_ok = False
                    elif imp_ok:
                        ast_ok = True
                    else:
                        sb, sp, sl = load_tree_py(r["base"]), load_tree_py(r["patch"]), load_tree_py(r["later"])
                        pfiles = {k for k in (set(sb) | set(sp)) if sb.get(k) != sp.get(k)}
                        changed_pl = {k for k in (set(sp) | set(sl)) if sp.get(k) != sl.get(k)}
                        scf = dict(sl)
                        same = pfiles & changed_pl
                        if not same:
                            for pf in pfiles:
                                if pf in sb:
                                    scf[pf] = sb[pf]
                                else:
                                    scf.pop(pf, None)
                        else:
                            sb_s = {f: sb[f] for f in same if f in sb}
                            sp_s = {f: sp[f] for f in same if f in sp}
                            sl_s = {f: sl[f] for f in same if f in sl}
                            br = gate.commit(srepo, sb_s, "b")
                            pr = gate.commit(srepo, sp_s, "p")
                            lr = gate.commit(srepo, sl_s, "l")
                            d_int = gate.diff(srepo, pr, lr, 3)
                            gate.git(srepo, "checkout", "-q", "--detach", br)
                            ap_res = gate.apply(srepo, d_int)
                            sub_cf = gate.snap(srepo) if ap_res in ("changed", "noop") else sl_s
                            for pf in pfiles:
                                if pf in same:
                                    if pf in sub_cf:
                                        scf[pf] = sub_cf[pf]
                                    else:
                                        scf.pop(pf, None)
                                elif pf in sb:
                                    scf[pf] = sb[pf]
                                else:
                                    scf.pop(pf, None)
                        ast_ok = fv19.ctor_leaf_production_ast_clean(sb, sp, scf)
                    audit_rows.append({
                        "record_type": "triple",
                        "source_split": src_tag,
                        "record_id": r["row_id"],
                        "repo": r["repo"],
                        "ctor_leaf_ast_admit": bool(ast_ok),
                        "ctor_leaf_selective_hybrid_admit": bool(ast_ok),
                    })

            for src_tag, coll_rel in [
                ("v9_coll18", "results/patch_induced_regressions_v9.csv"),
                ("v10_coll9", "results/v10_multimodule_pass_to_fail.csv"),
                ("v11_coll6", "results/v11_failing_tip_collisions.csv"),
                ("v13_coll6", "results/v13_disjoint_failing_tip_collisions.csv"),
                ("v18_coll5", "results/v18_cohort_b_failing_tip_collisions.csv"),
            ]:
                for cr in csv.DictReader((in_root / coll_rel).open(encoding="utf-8")):
                    c_mod, g_mod = cr["caller_module"], cr["callee_module"]
                    c_cls, c_fn = cr.get("caller_class", ""), cr["caller_function"]
                    g_cls, g_fn = cr.get("callee_class", ""), cr["callee_function"]
                    if "." in c_fn and not c_cls:
                        c_cls, c_fn = c_fn.split(".", 1)
                    if "." in g_fn and not g_cls:
                        g_cls, g_fn = g_fn.split(".", 1)
                    cand_revs = ([cr["head_commit"]] if cr.get("head_commit") in manifests else []) + repo_revs[cr["repo"]]
                    ast_ok = False
                    for rev in cand_revs:
                        s_good = load_tree_py(rev)
                        if c_mod not in s_good or g_mod not in s_good:
                            continue
                        try:
                            src_c_p = _insert_stmt_any(s_good[c_mod], c_cls, c_fn, "_x_p = 1")
                            src_g_b = _insert_stmt_any(s_good[g_mod], g_cls, g_fn, "_x_b = 1")
                            src_g_h = _insert_stmt_any(s_good[g_mod], g_cls, g_fn, "_x_h = 2")
                        except Exception:
                            continue
                        ast_ok = fv19.ctor_leaf_production_ast_clean(
                            {**s_good, g_mod: src_g_b},
                            {**s_good, g_mod: src_g_b, c_mod: src_c_p},
                            {**s_good, g_mod: src_g_h},
                        )
                        break
                    audit_rows.append({
                        "record_type": "collision",
                        "source_split": src_tag,
                        "record_id": cr["reg_id"],
                        "repo": cr["repo"],
                        "ctor_leaf_ast_admit": bool(ast_ok),
                        "ctor_leaf_selective_hybrid_admit": bool(ast_ok),
                    })
    finally:
        fv19.parse_ctor_leaf_module = orig_parse

    with (out_root / "results/v19_28pkg_ctor_leaf_audit.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(audit_rows[0].keys()))
        w.writeheader()
        w.writerows(audit_rows)


if __name__ == "__main__":
    main()
