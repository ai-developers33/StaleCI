#!/usr/bin/env python3
"""
Frozen V6 policy definitions locked prior to untouched-repository evaluation on 2026-12-26.
Wraps base `code/gate.py` without modifying a single byte of `code/gate.py`, and adds
the `Line + Direct-Imports` (`line_imports`) comparator requested in StaleCI_v5_Review.pdf
alongside explicit runtime-artifact vs. inert-documentation path classification (`M_cfg`).
"""
from __future__ import annotations

import ast
import time
from pathlib import Path

import gate

FROZEN_DATE_UTC = "2026-12-26"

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


def has_runtime_non_py_artifact(changed_paths: set[str]) -> bool:
    """Return True if any non-Python changed path is not an explicitly allowlisted inert doc."""
    non_py = {p for p in changed_paths if not p.endswith(".py")}
    return any(not is_inert_doc_path(p) for p in non_py)


def resolve_direct_imported_modules(
    file_rel: str,
    source: str,
    known_py_paths: set[str],
) -> set[str]:
    """
    Scan `source` (from base state B) for flat Python `import` and `from ... import ...`
    statements, resolving both absolute package imports and relative imports against
    `known_py_paths` in the repository snapshot.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set(known_py_paths)

    cur_parts = file_rel.strip("/").split("/")[:-1]
    imported: set[str] = set()

    def _match_candidates(mod_dotted: str, level: int = 0, names: list[str] | None = None) -> None:
        cands: list[str] = []
        if level > 0:
            up = max(0, len(cur_parts) - (level - 1))
            prefix = cur_parts[:up]
            if mod_dotted:
                rel_mod = "/".join(prefix + mod_dotted.split("."))
                cands.extend([rel_mod + ".py", rel_mod + "/__init__.py"])
            if names:
                base_pref = prefix + (mod_dotted.split(".") if mod_dotted else [])
                for nm in names:
                    if nm != "*":
                        sub = "/".join(base_pref + [nm])
                        cands.extend([sub + ".py", sub + "/__init__.py"])
        else:
            if mod_dotted:
                full = mod_dotted.replace(".", "/")
                top = mod_dotted.split(".")[0]
                cands.extend([full + ".py", full + "/__init__.py", top + ".py"])
                if names:
                    for nm in names:
                        if nm != "*":
                            sub = full + "/" + nm
                            cands.extend([sub + ".py", sub + "/__init__.py"])
        for c in cands:
            for kp in known_py_paths:
                if kp == c or kp.endswith("/" + c):
                    imported.add(kp)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _match_candidates(alias.name, level=0)
        elif isinstance(node, ast.ImportFrom):
            alias_names = [a.name for a in node.names]
            _match_candidates(node.module or "", level=node.level or 0, names=alias_names)

    imported.discard(file_rel)
    return imported


def direct_imports_clean(
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
) -> bool:
    """Return True iff no Python module directly imported by a patched file in B changed at H."""
    pfiles = {k for k in (set(base_py) | set(patched_py)) if base_py.get(k) != patched_py.get(k)}
    hfiles = {k for k in (set(base_py) | set(tip_py)) if base_py.get(k) != tip_py.get(k)}
    known = set(base_py) | set(patched_py) | set(tip_py)
    imported_union: set[str] = set()
    for pf in pfiles:
        src = base_py.get(pf)
        if src is None:
            src = patched_py.get(pf, "")
        imported_union |= resolve_direct_imported_modules(pf, src, known)
    return not bool(imported_union & hfiles)


def screen_with_decomposed_timing(
    root: Path,
    b_sha: str,
    p_sha: str,
    h_sha: str,
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
    changed_non_py: set[str] | None = None,
) -> tuple[dict, dict]:
    """
    Evaluate all static policies and return decomposed wall-clock timings (in ms) on the same worker:
      - line_only_ms: two `-U0` diffs + padded span overlap (`Line-Only (-U0)`)
      - direct_imports_extra_ms: incremental AST import scan over `Line-Only (-U0)`
      - post_ast_uncond_extra_ms: incremental uncached 1-hop post-patch AST closure over `Line-Only (-U0)`
      - post_ast_shortcircuit_extra_ms: `0.0` when `Line-Only (-U0)` already rejects, else `post_ast_uncond_extra_ms`
    """
    t0 = time.perf_counter_ns()
    lp0 = gate.hunks(gate.diff(root, b_sha, p_sha, 0))
    lh0 = gate.hunks(gate.diff(root, b_sha, h_sha, 0))
    h0 = not bool(lp0 & lh0)
    t1 = time.perf_counter_ns()

    imp_ok = direct_imports_clean(base_py, patched_py, tip_py)
    t2 = time.perf_counter_ns()

    st = gate.structure(base_py, patched_py, tip_py, cache=False)
    t3 = time.perf_counter_ns()

    pfiles = {k for k in (set(patched_py) | set(base_py)) if base_py.get(k) != patched_py.get(k)}
    hfiles = {k for k in (set(tip_py) | set(base_py)) if base_py.get(k) != tip_py.get(k)}
    old_u3 = not bool(gate.hunks(gate.diff(root, b_sha, p_sha, 3)) & lh0)
    cfg_blocked = has_runtime_non_py_artifact(changed_non_py or set())

    line_only_ms = (t1 - t0) / 1e6
    direct_imports_extra_ms = (t2 - t1) / 1e6
    post_ast_uncond_extra_ms = (t3 - t2) / 1e6
    post_ast_shortcircuit_extra_ms = post_ast_uncond_extra_ms if h0 else 0.0

    decisions = {
        "file": not bool(pfiles & hfiles) and not cfg_blocked,
        "line": h0 and not cfg_blocked,
        "line_imports": bool(h0 and imp_ok and not cfg_blocked),
        "pre": bool(st["pre"] and not cfg_blocked),
        "post": bool(st["post"] and not cfg_blocked),
        "two": bool(st["two"] and not cfg_blocked),
        "extended": bool(st["extended"] and not cfg_blocked),
        "legacy": bool(st["post"] and old_u3 and not cfg_blocked),
        "hybrid": bool(st["post"] and h0 and not cfg_blocked),
        "strict": bool(st["extended"] and h0 and not cfg_blocked),
        "parse_error": bool(st["parse_error"]),
    }
    timings = {
        "line_only_ms": round(line_only_ms, 4),
        "direct_imports_extra_ms": round(direct_imports_extra_ms, 4),
        " direct_imports_shortcircuit_extra_ms".strip(): round(direct_imports_extra_ms if h0 else 0.0, 4),
        "post_ast_uncond_extra_ms": round(post_ast_uncond_extra_ms, 4),
        "post_ast_shortcircuit_extra_ms": round(post_ast_shortcircuit_extra_ms, 4),
        "full_hybrid_shortcircuit_ms": round(line_only_ms + post_ast_shortcircuit_extra_ms, 4),
        "full_hybrid_uncond_ms": round(line_only_ms + post_ast_uncond_extra_ms, 4),
    }
    return decisions, timings
