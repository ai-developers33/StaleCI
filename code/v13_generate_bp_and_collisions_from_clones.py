#!/usr/bin/env python3
"""
Non-destructive CLI producer (`code/v13_generate_bp_and_collisions_from_clones.py`) preserving the
complete 3-mechanism (`ctor_init`, `method_direct`, `fn`) outcome-first cross-module generator,
candidate orderings, per-project limits, and rejection-record logs for:
  - `results/v11_bp_validation_trace.csv` (paired B -> P base-repair validation + true B durations)
  - `results/v11_failing_tip_collisions.csv` + `results/v13_collision_candidate_log.csv` (6 paired
    failing-tip cases: `ctor_init[:10] + non_ctor[:20]`, `max_att=28`, `max_keep=3` on sqlparse/tomlkit)
  - `results/v13_disjoint_failing_tip_collisions.csv` + `results/v13_disjoint_candidate_log.csv`
    (when `--include-disjoint-f2f` is set: 6 non-overlapping failing-tip pairs with zero caller-callee
    overlap with passing-tip pairs)
  - `results/pytest_tree_runs_v11_additions.json.gz` (deduplicated additions JUnitXML ledger)

Requires a fresh/empty `--out-root` separate from read-only `--input-root` (zero in-place overwrites).
"""
from __future__ import annotations

import argparse
import ast
import csv
import gzip
import json
import subprocess
import sys
import tempfile
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import gate
import v7_large_untouched_prospective as v7p
import v10_generate_holdout_from_clones as v10g


def _insert_stmt(src: str, cls_name: str, fn_name: str, code_str: str) -> str:
    tr = ast.parse(src)
    body = tr.body
    if cls_name:
        body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls_name)
    fn = next(
        n for n in body
        if isinstance(n, ast.FunctionDef) and n.name == fn_name
        and not any(ast.unparse(d).split(".")[-1] == "overload" for d in n.decorator_list)
    )
    j = int(ast.get_docstring(fn, clean=False) is not None)
    st = fn.body[j]
    lines = src.splitlines(keepends=True)
    if st.lineno == fn.lineno:
        raise ValueError("one_liner_def")
    ind = " " * st.col_offset
    lines.insert(st.lineno - 1, "".join(ind + ln + "\n" for ln in code_str.strip("\n").splitlines()))
    out_s = "".join(lines)
    compile(out_s, "<ast>", "exec")
    return out_s


def enum_three_mechanism_edges(s_good: dict[str, str], known: set[str]) -> list[tuple]:
    """Enumerate cross-module 1-hop `fn`, `ctor_init`, and `method_direct` edges in deterministic order."""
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
            if isinstance(n, ast.FunctionDef) and len(n.body) >= 1 and not n.name.startswith("__"):
                c_funcs.append(("", n))
            elif isinstance(n, ast.ClassDef):
                for sub in n.body:
                    if isinstance(sub, ast.FunctionDef) and len(sub.body) >= 1 and sub.name != "__init__":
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
                        tup = ("fn", c_mod, c_cls, fn_node.name, im, "", gn.name)
                        if tup not in candidates:
                            candidates.append(tup)
                    elif isinstance(gn, ast.ClassDef):
                        for gsub in gn.body:
                            if isinstance(gsub, ast.FunctionDef) and not any(ast.unparse(d).split(".")[-1] == "overload" for d in gsub.decorator_list):
                                if gsub.name == "__init__" and gn.name in called_ids:
                                    tup = ("ctor_init", c_mod, c_cls, fn_node.name, im, gn.name, "__init__")
                                    if tup not in candidates:
                                        candidates.append(tup)
                                elif gsub.name in called_ids and gsub.name != "__init__":
                                    tup = ("method_direct", c_mod, c_cls, fn_node.name, im, gn.name, gsub.name)
                                    if tup not in candidates:
                                        candidates.append(tup)
    return candidates


def _run_f2f_sweep(
    repo_name: str,
    slug: str,
    pkg_rel: str,
    head_sha: str,
    work: Path,
    srepo: Path,
    xml_p: Path,
    spec: dict,
    s_good: dict[str, str],
    ordered_cands: list[tuple],
    unrelated_faults: list[tuple],
    new_runs: dict[str, dict],
    reg_prefix: str,
    att_prefix: str,
    tip_regime: str,
    tag_marker: str,
    max_att: int,
    max_keep: int,
) -> tuple[list[dict], list[dict]]:
    rows_out: list[dict] = []
    log_out: list[dict] = []

    def _ev(psnap: dict[str, str]) -> tuple[str, dict]:
        subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
        subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
        v10g.reset_pkg_py_only(work, pkg_rel, psnap)
        subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
        ts = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
        k = f"{repo_name}@{ts}"
        if k in new_runs:
            inf = new_runs[k]
        else:
            igs = [ig for ig in spec["ignores"] if (work / ig).exists()]
            inf = v10g.run_pytest_junit(repo_name, work, xml_p, ignores=igs, test_rel=spec["test_rel"], timeout_s=28)
        subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
        subprocess.run(["git", "-C", str(work), "checkout", "--", "."], check=False)
        return ts, inf

    kept = 0
    for idx_a, (kind, c_mod, c_cls, c_fn, g_mod, g_cls, g_fn) in enumerate(ordered_cands[:max_att], 1):
        if kept >= max_keep:
            break
        uf_match = next((uf for uf in unrelated_faults if uf[0] not in (c_mod, g_mod)), None)
        c_sym = f"{c_cls}.{c_fn}".lstrip(".")
        g_sym = f"{g_cls}.{g_fn}".lstrip(".")
        base_rec = {
            "attempt_id": f"{slug}_{att_prefix}_{idx_a:02d}",
            "stress_reg_id": "",
            "repo": repo_name,
            "tip_regime": tip_regime,
            "mechanism": kind,
            "caller_module": c_mod,
            "caller_symbol": c_sym,
            "callee_module": g_mod,
            "callee_symbol": g_sym,
            "unrelated_failing_module": uf_match[0] if uf_match else "",
        }
        if uf_match is None:
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": "no_disjoint_unrelated_fault", "new_failed_ids": 0, "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue
        u_mod, u_cls, u_fn, bad_u_src, u_failed_set = uf_match
        try:
            tag = f"{tag_marker}:{c_mod}:{c_cls}.{c_fn}->{g_mod}:{g_cls}.{g_fn}"
            loc_var = "_staleci_comp_v11" if tag_marker == "f2f" else "_staleci_disj_v13"
            err_b = "stale_base_callee_fault_v11" if tag_marker == "f2f" else "stale_base_disj_v13"
            err_h = "double_fix_failing_tip_collision_v11" if tag_marker == "f2f" else "double_fix_disj_v13"
            src_g_b = _insert_stmt(s_good[g_mod], g_cls, g_fn, (
                "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({loc_var!r}) != {tag!r}:\n"
                f"        raise ValueError({err_b!r})\n    _f = _f.f_back\n    _d += 1"
            ))
            src_c_p = _insert_stmt(s_good[c_mod], c_cls, c_fn, f"{loc_var} = {tag!r}")
            src_g_h = _insert_stmt(s_good[g_mod], g_cls, g_fn, (
                "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({loc_var!r}) == {tag!r}:\n"
                f"        raise ValueError({err_h!r})\n    _f = _f.f_back\n    _d += 1"
            ))
        except Exception as exc:
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"ast_insert_skip:{type(exc).__name__}", "new_failed_ids": 0, "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue

        snap_b = {**s_good, g_mod: src_g_b}
        snap_p = {**snap_b, c_mod: src_c_p}
        snap_h = {**s_good, g_mod: src_g_h, u_mod: bad_u_src}
        bt, bi = _ev(snap_b)
        if bi["exit_code"] != 1 or not fa10.is_ordinary_pretest_run(bi):
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"edge_not_exercised_on_base_exit_{bi['exit_code']}", "new_failed_ids": 0, "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue
        if not (set(bi["failed_call_ids"]) - u_failed_set):
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": "unrelated_fault_masks_all_base_failures", "new_failed_ids": 0, "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue
        pt, pi = _ev(snap_p)
        oc_bp, _ = fa10.assess_section_3_1(bi, pi)
        if oc_bp != "recovery":
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"bp_not_recovery:{oc_bp}", "new_failed_ids": 0, "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue

        cb0 = gate.commit(srepo, snap_b, f"b_{att_prefix}_{idx_a}")
        cp0 = gate.commit(srepo, snap_p, f"p_{att_prefix}_{idx_a}")
        ch0 = gate.commit(srepo, snap_h, f"h_{att_prefix}_{idx_a}")
        gate.git(srepo, "checkout", "-fq", ch0)
        ap_st = gate.apply(srepo, gate.diff(srepo, cb0, cp0, 3))
        if ap_st != "changed":
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"git_apply_{ap_st}", "new_failed_ids": 0, "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue
        snap_hp = gate.snap(srepo)
        ht, hi = _ev(snap_h)
        hpt, hpi = _ev(snap_hp)
        oc_hhp, nids = fa10.assess_section_3_1(hi, hpi)
        # Policy-blind outcome-first eligibility check BEFORE scoring any screening policy!
        if hi["exit_code"] != 1 or hpi["exit_code"] != 1 or oc_hhp != "new_failure" or not nids:
            log_out.append({**base_rec, "outcome_eligible": False, "rejection_reason": f"tip_outcome_{oc_hhp}", "new_failed_ids": len(nids), "base_tree_sha": "", "patched_base_tree_sha": "", "before_tree_sha": "", "after_tree_sha": "", "posthoc_tier": ""})
            continue

        kept += 1
        reg_id = f"{reg_prefix}_{slug}_{kept:02d}"
        for ts_i, inf_i in ((bt, bi), (pt, pi), (ht, hi), (hpt, hpi)):
            new_runs[f"{repo_name}@{ts_i}"] = inf_i
        dec, _ = fp6.screen_with_decomposed_timing(srepo, cb0, cp0, ch0, snap_b, snap_p, snap_h)
        meth = bool(dec["line"] and v7p.method_only_post_ast(snap_b, snap_p, snap_h))
        u_fn_lbl = f"{u_cls}.{u_fn}".lstrip(".")
        row = {
            "reg_id": reg_id, "repo": repo_name, "head_commit": head_sha,
            "collision_mechanism": kind, "caller_module": c_mod, "caller_class": c_cls, "caller_function": c_fn,
            "callee_module": g_mod, "callee_class": g_cls, "callee_function": g_fn,
            "unrelated_failing_module": u_mod, "unrelated_failing_function": u_fn_lbl,
            "base_tree_sha": bt, "patched_base_tree_sha": pt, "before_tree_sha": ht, "after_tree_sha": hpt,
            "base_validation_outcome": "recovery", "exit_before": 1, "exit_after": 1,
            "preexisting_failed_id_count": len(hi["failed_call_ids"]),
            "new_failed_id_count": len(nids), "sample_new_failed_id": nids[0],
            "executed_test_count": len(hi["executed_ids"]),
            "section_3_1_outcome": oc_hhp,
            "base_pytest_ms": bi["elapsed_ms"], "pytest_before_ms": hi["elapsed_ms"], "pytest_after_ms": hpi["elapsed_ms"],
            "file_admit": bool(dec["file"]), "line_admit": bool(dec["line"]),
            "line_imports_admit": bool(dec["line_imports"]), "symmetric_hybrid_admit": bool(dec["hybrid"]),
            "strict_admit": bool(dec["strict"]), "method_only_exploratory": meth,
        }
        row["v10_nested_tier"] = fa10.nested_structural_tier(row)
        rows_out.append(row)
        log_out.append({
            **base_rec, "stress_reg_id": reg_id, "outcome_eligible": True, "rejection_reason": "included_outcome_first",
            "new_failed_ids": len(nids), "base_tree_sha": bt, "patched_base_tree_sha": pt,
            "before_tree_sha": ht, "after_tree_sha": hpt, "posthoc_tier": row["v10_nested_tier"],
        })
    return rows_out, log_out


def build_bp_trace_and_failing_tip_from_clones(
    clones_dir: Path,
    input_root: Path,
    out_root: Path,
    include_disjoint_f2f: bool = False,
) -> tuple[int, int, int]:
    out_r = v10g._prepare_fresh_out_root(input_root, out_root)
    new_runs: dict[str, dict] = {}
    bp_rows: list[dict] = []
    f2f_rows: list[dict] = []
    f2f_log: list[dict] = []
    disj_rows: list[dict] = []
    disj_log: list[dict] = []

    p2f_ref_pairs = set()
    p2f_ref = input_root / "results/v10_multimodule_pass_to_fail.csv"
    if p2f_ref.is_file():
        with p2f_ref.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                p2f_ref_pairs.add((
                    r["repo"], r["caller_module"], f"{r['caller_class']}.{r['caller_function']}".lstrip("."),
                    r["callee_module"], f"{r['callee_class']}.{r['callee_function']}".lstrip("."),
                ))

    um_path = input_root / "oss/v10_multimodule_manifest.json"
    um = json.loads(um_path.read_text(encoding="utf-8")) if um_path.is_file() else {"repos": {}}

    for repo_name, spec in v10g.V10_MULTIMODULE_SPECS.items():
        slug, pkg_rel = spec["slug"], spec["pkg_rel"]
        cdir = clones_dir / slug
        if not cdir.is_dir():
            continue
        with tempfile.TemporaryDirectory(prefix=f"v13_bp_{slug}_") as tmp:
            tp = Path(tmp); work = tp / "work"; srepo = tp / "srepo"; xml_p = tp / "junit.xml"
            subprocess.run(["git", "clone", "--quiet", str(cdir), str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "CI"], check=True)
            srepo.mkdir(); gate.git(srepo, "init", "-q")

            raw = subprocess.run(
                ["git", "-C", str(work), "log", "--first-parent", "-n", "40", "--format=%H|%P"],
                capture_output=True, text=True, check=True,
            ).stdout.splitlines()
            revs = [ln.split("|")[0] for ln in raw if "|" in ln]
            revs.reverse()
            for i in range(len(revs) - 2):
                b_sha, p_sha, l_sha = revs[i], revs[i + 1], revs[i + 2]
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", b_sha], check=True)
                s_base = v10g.snap_pkg_py(work, pkg_rel)
                subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", p_sha], check=True)
                s_patch = v10g.snap_pkg_py(work, pkg_rel)
                if s_base == s_patch:
                    continue
                igs = [ig for ig in spec["ignores"] if (work / ig).exists()]
                v10g.reset_pkg_py_only(work, pkg_rel, s_base)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                b_wt = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                ib = v10g.run_pytest_junit(repo_name, work, xml_p, ignores=igs, test_rel=spec["test_rel"], timeout_s=28)
                new_runs[f"{repo_name}@{b_wt}"] = ib

                v10g.reset_pkg_py_only(work, pkg_rel, s_patch)
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                p_wt = subprocess.run(["git", "-C", str(work), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                ip = v10g.run_pytest_junit(repo_name, work, xml_p, ignores=igs, test_rel=spec["test_rel"], timeout_s=28)
                new_runs[f"{repo_name}@{p_wt}"] = ip
                oc_bp, _ = fa10.assess_section_3_1(ib, ip)
                bp_rows.append({
                    "split": "v10_4repo_multimodule",
                    "row_id": f"bp_{slug}_{len(bp_rows)+1:03d}",
                    "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha,
                    "rebuild_stage": "changed", "base_tree_sha": b_wt, "p_base_tree_sha": p_wt,
                    "exit_B": ib["exit_code"], "exit_P": ip["exit_code"], "true_base_ms": ib["elapsed_ms"],
                    "bp_section_3_1_outcome": oc_bp,
                    "bp_validated_repair": bool(ib["exit_code"] == 1 and ip["exit_code"] == 0 and oc_bp == "recovery"),
                })

            # Failing-tip 3-mechanism outcome-first sweep (preserving exact generator, limits, and rejection records!)
            pinned_head = um.get("repos", {}).get(repo_name, {}).get("head_commit", "")
            head_sha = pinned_head if (pinned_head and v10g._commit_exists(work, pinned_head)) else revs[-1]
            subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
            subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
            s_good = v10g.snap_pkg_py(work, pkg_rel)
            known = set(s_good.keys())

            unrelated_faults = []
            for u_mod, u_src in sorted(s_good.items()):
                if u_mod.endswith("__init__.py"):
                    continue
                try:
                    utr = ast.parse(u_src)
                except SyntaxError:
                    continue
                ufns = []
                for n in utr.body:
                    if isinstance(n, ast.FunctionDef) and len(n.body) >= 1 and not n.name.startswith("__"):
                        ufns.append(("", n.name))
                    elif isinstance(n, ast.ClassDef):
                        for sub in n.body:
                            if isinstance(sub, ast.FunctionDef) and len(sub.body) >= 1 and not sub.name.startswith("__"):
                                ufns.append((n.name, sub.name))
                for u_cls, u_fn in ufns[:6]:
                    try:
                        bad_u = _insert_stmt(u_src, u_cls, u_fn, "raise ValueError('unrelated_active_tip_bug_v11')")
                    except Exception:
                        continue
                    subprocess.run(["git", "-C", str(work), "checkout", "--quiet", "--force", head_sha], check=True)
                    subprocess.run(["git", "-C", str(work), "clean", "-fdq"], check=True)
                    v10g.reset_pkg_py_only(work, pkg_rel, {**s_good, u_mod: bad_u})
                    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                    igs = [ig for ig in spec["ignores"] if (work / ig).exists()]
                    ui = v10g.run_pytest_junit(repo_name, work, xml_p, ignores=igs, test_rel=spec["test_rel"], timeout_s=28)
                    if ui["exit_code"] == 1 and fa10.is_ordinary_pretest_run(ui) and 1 <= len(ui["failed_call_ids"]) <= 30:
                        unrelated_faults.append((u_mod, u_cls, u_fn, bad_u, set(ui["failed_call_ids"])))
                        if len(unrelated_faults) >= 4:
                            break
                if len(unrelated_faults) >= 4:
                    break

            is_real_pinned = bool(pinned_head and head_sha == pinned_head)
            if is_real_pinned and repo_name not in ("andialbrecht/sqlparse", "sdispater/tomlkit"):
                continue

            candidates = enum_three_mechanism_edges(s_good, known)
            ordered_primary = [c for c in candidates if c[0] == "ctor_init"][:10] + [c for c in candidates if c[0] != "ctor_init"][:20]
            r_f2f, l_f2f = _run_f2f_sweep(
                repo_name, slug, pkg_rel, head_sha, work, srepo, xml_p, spec, s_good,
                ordered_primary, unrelated_faults, new_runs,
                reg_prefix="v11_f2f", att_prefix="f2f_att", tip_regime="failing_tip_exit1",
                tag_marker="f2f", max_att=28, max_keep=3,
            )
            f2f_rows.extend(r_f2f)
            f2f_log.extend(l_f2f)

            if include_disjoint_f2f:
                used = set(p2f_ref_pairs) | {
                    (r["repo"], r["caller_module"], f"{r['caller_class']}.{r['caller_function']}".lstrip("."), r["callee_module"], f"{r['callee_class']}.{r['callee_function']}".lstrip("."))
                    for r in r_f2f
                }
                disj_cands = [
                    c for c in candidates
                    if (repo_name, c[1], f"{c[2]}.{c[3]}".lstrip("."), c[4], f"{c[5]}.{c[6]}".lstrip(".")) not in used
                ]
                ordered_disj = (
                    [c for c in disj_cands if c[0] == "ctor_init"][:6]
                    + [c for c in disj_cands if c[0] == "method_direct"][:10]
                    + [c for c in disj_cands if c[0] == "fn"][:16]
                )
                r_disj, l_disj = _run_f2f_sweep(
                    repo_name, slug, pkg_rel, head_sha, work, srepo, xml_p, spec, s_good,
                    ordered_disj, unrelated_faults, new_runs,
                    reg_prefix="v13_disj_f2f", att_prefix="disj_f2f_att", tip_regime="disjoint_failing_tip_exit1",
                    tag_marker="disj", max_att=24, max_keep=3,
                )
                disj_rows.extend(r_disj)
                disj_log.extend(l_disj)

    if bp_rows:
        with (out_r / "results/v11_bp_validation_trace.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(bp_rows[0].keys()))
            w.writeheader(); w.writerows(bp_rows)
    if f2f_rows:
        with (out_r / "results/v11_failing_tip_collisions.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(f2f_rows[0].keys()))
            w.writeheader(); w.writerows(f2f_rows)
    if f2f_log:
        with (out_r / "results/v13_collision_candidate_log.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(f2f_log[0].keys()))
            w.writeheader(); w.writerows(f2f_log)
    if disj_rows:
        with (out_r / "results/v13_disjoint_failing_tip_collisions.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(disj_rows[0].keys()))
            w.writeheader(); w.writerows(disj_rows)
    if disj_log:
        with (out_r / "results/v13_disjoint_candidate_log.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(disj_log[0].keys()))
            w.writeheader(); w.writerows(disj_log)
    with gzip.open(out_r / "results/pytest_tree_runs_v11_additions.json.gz", "wt", encoding="utf-8", compresslevel=6) as gz:
        json.dump({"runs_by_repo_and_tree_sha": dict(sorted(new_runs.items()))}, gz, sort_keys=True)
    v10g.verify_frozen_protocol(out_r)
    return len(bp_rows), len(f2f_rows), len(disj_rows)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build paired B->P validation trace and 3-mechanism failing-tip collisions (ctor_init, method_direct, fn) from local clones into a fresh --out-root.")
    ap.add_argument("--clones-dir", type=Path, required=True, help="Directory containing local repository Git clones.")
    ap.add_argument("--out-root", type=Path, required=True, help="Required fresh/empty output directory (never modifies --input-root).")
    ap.add_argument("--input-root", type=Path, default=DEFAULT_INPUT_ROOT, help="Read-only reference archive root.")
    ap.add_argument("--include-disjoint-f2f", action="store_true", help="Also construct non-overlapping failing-tip interaction pairs.")
    args = ap.parse_args()
    n_bp, n_f2f, n_disj = build_bp_trace_and_failing_tip_from_clones(
        args.clones_dir.resolve(), args.input_root.resolve(), args.out_root.resolve(), args.include_disjoint_f2f
    )
    print(f"Built {n_bp} paired B->P validation rows, {n_f2f} primary failing-tip collisions, and {n_disj} disjoint failing-tip collisions.")


if __name__ == "__main__":
    main()
