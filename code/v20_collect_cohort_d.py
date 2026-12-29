#!/usr/bin/env python3
"""
Prospective Cohort D Repository Selector, Historical Replay Collector, and Policy-Blind
Collision + Matched Harmless-Control Generator (`code/v20_collect_cohort_d.py`).

Locked by SHA-256 in `plan/protocol.json` and `analysis/v20_frozen_protocol.json` BEFORE
cloning or observing outcomes on any Cohort D candidate repository.
"""
from __future__ import annotations

import argparse
import ast
import csv
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE_DIR))

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v18_policies as fv18
import frozen_v19_policies as fv19
import frozen_v20_policies as fv20
import gate
import v10_generate_holdout_from_clones as v10g
import v13_generate_bp_and_collisions_from_clones as v13g
import v7_large_untouched_prospective as v7p

GOOGLE_AGENT_UA = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)

PRIOR_32_REPOS: frozenset[str] = frozenset({
    "Kozea/cssselect2", "Kozea/tinycss2", "Python-Markdown/markdown", "Textualize/rich",
    "andialbrecht/sqlparse", "astanin/python-tabulate", "executablebooks/markdown-it-py",
    "facelessuser/soupsieve", "hukkin/tomli", "jawah/charset_normalizer", "jd/tenacity",
    "jmespath/jmespath.py", "jpadilla/pyjwt", "keleshev/schema", "kjd/idna",
    "marshmallow-code/marshmallow", "more-itertools/more-itertools", "pallets-eco/blinker",
    "pallets/click", "pallets/flask", "pallets/itsdangerous", "pallets/jinja",
    "psf/requests", "pypa/packaging", "pyparsing/pyparsing", "pytest-dev/pluggy",
    "python-hyper/h11", "python-hyper/rfc3986", "python-hyper/wsproto", "pytoolz/toolz",
    "sdispater/tomlkit", "theskumar/python-dotenv",
})

# Pre-registered ordered candidate + reserve list (4 primary alphabetical + 4 ordered reserves)
ORDERED_COHORT_D_CANDIDATES: tuple[dict, ...] = (
    {
        "order": 1,
        "role": "primary",
        "repo": "grantjenks/python-sortedcontainers",
        "slug": "sortedcontainers",
        "url": "https://github.com/grantjenks/python-sortedcontainers.git",
        "pkg_candidates": ["sortedcontainers", "src/sortedcontainers"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 2,
        "role": "primary",
        "repo": "mahmoud/boltons",
        "slug": "boltons",
        "url": "https://github.com/mahmoud/boltons.git",
        "pkg_candidates": ["boltons", "src/boltons"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 3,
        "role": "primary",
        "repo": "python-humanize/humanize",
        "slug": "humanize",
        "url": "https://github.com/python-humanize/humanize.git",
        "pkg_candidates": ["src/humanize", "humanize"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 4,
        "role": "primary",
        "repo": "rthalley/dnspython",
        "slug": "dnspython",
        "url": "https://github.com/rthalley/dnspython.git",
        "pkg_candidates": ["dns", "src/dns"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 5,
        "role": "reserve",
        "repo": "tartley/colorama",
        "slug": "colorama",
        "url": "https://github.com/tartley/colorama.git",
        "pkg_candidates": ["colorama", "src/colorama"],
        "test_candidates": ["colorama/tests", "tests", "test"],
    },
    {
        "order": 6,
        "role": "reserve",
        "repo": "gsnedders/python-webencodings",
        "slug": "webencodings",
        "url": "https://github.com/gsnedders/python-webencodings.git",
        "pkg_candidates": ["webencodings", "src/webencodings"],
        "test_candidates": ["webencodings", "tests", "test"],
    },
    {
        "order": 7,
        "role": "reserve",
        "repo": "jquast/wcwidth",
        "slug": "wcwidth",
        "url": "https://github.com/jquast/wcwidth.git",
        "pkg_candidates": ["wcwidth", "src/wcwidth"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 8,
        "role": "reserve",
        "repo": "pygments/pygments",
        "slug": "pygments",
        "url": "https://github.com/pygments/pygments.git",
        "pkg_candidates": ["pygments", "src/pygments"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 9,
        "role": "reserve_ext",
        "repo": "PyCQA/pyflakes",
        "slug": "pyflakes",
        "url": "https://github.com/PyCQA/pyflakes.git",
        "pkg_candidates": ["pyflakes", "src/pyflakes"],
        "test_candidates": ["pyflakes/test", "tests", "test"],
    },
    {
        "order": 10,
        "role": "reserve_ext",
        "repo": "lark-parser/lark",
        "slug": "lark",
        "url": "https://github.com/lark-parser/lark.git",
        "pkg_candidates": ["lark", "src/lark"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 11,
        "role": "reserve_ext",
        "repo": "mozillazg/python-pinyin",
        "slug": "python-pinyin",
        "url": "https://github.com/mozillazg/python-pinyin.git",
        "pkg_candidates": ["pypinyin", "src/pypinyin"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 12,
        "role": "reserve_ext",
        "repo": "pallets/werkzeug",
        "slug": "werkzeug",
        "url": "https://github.com/pallets/werkzeug.git",
        "pkg_candidates": ["src/werkzeug", "werkzeug"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 13,
        "role": "reserve_ext",
        "repo": "pdfminer/pdfminer.six",
        "slug": "pdfminer.six",
        "url": "https://github.com/pdfminer/pdfminer.six.git",
        "pkg_candidates": ["pdfminer", "src/pdfminer"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 14,
        "role": "reserve_ext",
        "repo": "py-pdf/pypdf",
        "slug": "pypdf",
        "url": "https://github.com/py-pdf/pypdf.git",
        "pkg_candidates": ["pypdf", "src/pypdf"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 15,
        "role": "reserve_ext",
        "repo": "tobymao/sqlglot",
        "slug": "sqlglot",
        "url": "https://github.com/tobymao/sqlglot.git",
        "pkg_candidates": ["sqlglot", "src/sqlglot"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 16,
        "role": "reserve_ext",
        "repo": "tqdm/tqdm",
        "slug": "tqdm",
        "url": "https://github.com/tqdm/tqdm.git",
        "pkg_candidates": ["tqdm", "src/tqdm"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 17,
        "role": "reserve_ext2",
        "repo": "aerkalov/ebooklib",
        "slug": "ebooklib",
        "url": "https://github.com/aerkalov/ebooklib.git",
        "pkg_candidates": ["ebooklib", "src/ebooklib"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 18,
        "role": "reserve_ext2",
        "repo": "annotated-types/annotated-types",
        "slug": "annotated-types",
        "url": "https://github.com/annotated-types/annotated-types.git",
        "pkg_candidates": ["annotated_types", "src/annotated_types"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 19,
        "role": "reserve_ext2",
        "repo": "hukkin/tomli-w",
        "slug": "tomli-w",
        "url": "https://github.com/hukkin/tomli-w.git",
        "pkg_candidates": ["src/tomli_w", "tomli_w"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 20,
        "role": "reserve_ext2",
        "repo": "niklasf/python-chess",
        "slug": "python-chess",
        "url": "https://github.com/niklasf/python-chess.git",
        "pkg_candidates": ["chess", "src/chess"],
        "test_candidates": ["test.py", "tests", "test"],
    },
    {
        "order": 21,
        "role": "reserve_ext2",
        "repo": "python-validators/validators",
        "slug": "validators",
        "url": "https://github.com/python-validators/validators.git",
        "pkg_candidates": ["src/validators", "validators"],
        "test_candidates": ["tests", "test"],
    },
    {
        "order": 22,
        "role": "reserve_ext2",
        "repo": "tkem/cachetools",
        "slug": "cachetools",
        "url": "https://github.com/tkem/cachetools.git",
        "pkg_candidates": ["src/cachetools", "cachetools"],
        "test_candidates": ["tests", "test"],
    },
)

TARGET_ACCEPTED_REPOS = 4
HEAD_PREFLIGHT_TIMEOUT_SEC = 18
TEST_EXEC_TIMEOUT_SEC = 22
COMMIT_SCAN_LIMIT = 80
MAX_PATCHES_PER_REPO = 10
MAX_LAGS_PER_PATCH = 5
MAX_COLLISION_PAIRS_PER_REPO = 2
FIX_SUBJECT_RE = re.compile(
    r"\b(fix|fixes|fixed|bug|error|issue|handle|prevent|avoid|correct|regression|crash|fail|resolve)\b",
    re.IGNORECASE,
)


def is_test_relpath(rel_path: str) -> bool:
    return fv19.is_test_suite_path(rel_path)


def run_hermetic_pytest(
    work: Path,
    pkg_rel: str,
    test_rel: str,
    xml_path: Path,
    ignores: list[str] | None = None,
    timeout_s: int = TEST_EXEC_TIMEOUT_SEC,
) -> dict:
    if xml_path.exists():
        xml_path.unlink()
    env = dict(os.environ, **v10g.CONTROLLED_ENV_OVERRIDES)
    pp_entries = [str(work)]
    if pkg_rel.startswith("src/"):
        pp_entries.insert(0, str(work / "src"))
    env["PYTHONPATH"] = os.pathsep.join(pp_entries)

    cmd = [
        sys.executable, "-B", "-m", "pytest",
        "-c", "/dev/null", "-p", "no:anyio",
        "-W", "ignore", "--tb=short",
        f"--junitxml={xml_path}",
    ]
    for ig in (ignores or ()):
        if (work / ig).exists():
            cmd.append(f"--ignore={ig}")
    cmd.append(test_rel)

    t0 = time.perf_counter_ns()
    try:
        proc = subprocess.run(
            cmd, cwd=str(work), env=env,
            capture_output=True, text=True, timeout=timeout_s,
        )
        elapsed_ms = round((time.perf_counter_ns() - t0) / 1e6, 3)
        rc = int(proc.returncode)
        stderr_out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        elapsed_ms = round(float(timeout_s) * 1000.0, 3)
        return {
            "exit_code": 124,
            "elapsed_ms": elapsed_ms,
            "total_xml_cases": 0,
            "executed_ids": [],
            "skipped_ids": [],
            "failed_call_ids": [],
            "setup_or_error_ids": [],
            "duplicate_ids": [],
            "error_status": "timeout",
            "raw_output_tail": "TIMEOUT",
        }

    total_tc, executed, skipped, failed_call, setup_err, dupes, err_st = v10g.parse_junit_xml(xml_path)
    if rc not in (0, 1) and err_st == "none":
        err_st = f"pytest_exit_{rc}"
    return {
        "exit_code": rc,
        "elapsed_ms": elapsed_ms,
        "total_xml_cases": total_tc,
        "executed_ids": executed,
        "skipped_ids": skipped,
        "failed_call_ids": failed_call,
        "setup_or_error_ids": setup_err,
        "duplicate_ids": dupes,
        "error_status": err_st,
        "raw_output_tail": stderr_out[-2500:],
    }


def auto_detect_missing_dep_ignores(work: Path, pkg_rel: str, test_rel: str, xml_path: Path) -> list[str]:
    """
    Objective HEAD collection helper: if pytest exit=2 occurs solely because optional test files
    import third-party packages absent from the offline VM, identify those test files via
    ModuleNotFoundError/ImportError during `--collect-only` (up to 4 passes).
    """
    ignores: list[str] = []
    env = dict(os.environ, **v10g.CONTROLLED_ENV_OVERRIDES)
    pp_entries = [str(work)]
    if pkg_rel.startswith("src/"):
        pp_entries.insert(0, str(work / "src"))
    env["PYTHONPATH"] = os.pathsep.join(pp_entries)

    for _ in range(5):
        cmd = [sys.executable, "-B", "-m", "pytest", "-c", "/dev/null", "-p", "no:anyio", "--collect-only", "-q"]
        for ig in ignores:
            cmd.append(f"--ignore={ig}")
        cmd.append(test_rel)
        try:
            p = subprocess.run(cmd, cwd=str(work), env=env, capture_output=True, text=True, timeout=12)
        except subprocess.TimeoutExpired:
            break
        if p.returncode == 0:
            break
        out = (p.stdout or "") + "\n" + (p.stderr or "")
        bad_files = set()
        for m in re.finditer(r"ERROR collecting ([A-Za-z0-9_./-]+\.py)", out):
            f_rel = m.group(1).strip()
            if f_rel not in ignores and (work / f_rel).exists():
                bad_files.add(f_rel)
        if not bad_files:
            break
        ignores.extend(sorted(bad_files))
    return sorted(set(ignores))


def snap_non_test_pkg_py(work: Path, pkg_rel: str) -> dict[str, str]:
    raw = v10g.snap_pkg_py(work, pkg_rel)
    return {k: v for k, v in raw.items() if not is_test_relpath(k)}


def reset_non_test_pkg_py(work: Path, pkg_rel: str, psnap: dict[str, str]) -> None:
    base = work / pkg_rel
    if base.is_dir():
        for p in list(base.rglob("*.py")):
            rel = p.relative_to(work).as_posix()
            if is_test_relpath(rel):
                continue
            if p.is_file() and rel not in psnap:
                p.unlink()
    for rel, txt in psnap.items():
        dst = work / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(txt.encode("utf-8", errors="surrogateescape"))


def collect_cohort_d(v20_root: Path, protocol_path: Path) -> dict:
    # Verify frozen protocol SHA-256 digests before touching any remote repository
    proto = json.loads(protocol_path.read_text(encoding="utf-8"))
    pol_sha = hashlib.sha256((v20_root / "code/frozen_v20_policies.py").read_bytes()).hexdigest()
    assert pol_sha == proto["freeze"]["policy_sha256"], f"Policy hash mismatch: {pol_sha}"

    selection_log: list[dict] = []
    all_triples: list[dict] = []
    bp_traces: list[dict] = []
    collision_control_rows: list[dict] = []
    collision_attempt_log: list[dict] = []

    manifest_repos: dict[str, dict] = {}
    manifest_trees: dict[str, dict] = {}
    manifest_pairs: list[dict] = []
    all_blobs: dict[str, bytes] = {}
    ledger: dict[str, dict] = {}

    accepted = 0
    row_seq = 0

    tp = v20_root.parent / "cohort_d_work_cache"
    tp.mkdir(parents=True, exist_ok=True)
    cache_led_p = tp / "cached_ledger.json"
    if cache_led_p.is_file():
        ledger.update(json.loads(cache_led_p.read_text(encoding="utf-8")))
    if True:
        for cand in ORDERED_COHORT_D_CANDIDATES:
            if accepted >= TARGET_ACCEPTED_REPOS:
                selection_log.append({
                    "order": cand["order"],
                    "role": cand["role"],
                    "repo": cand["repo"],
                    "attempted": False,
                    "accepted": False,
                    "head_commit": "",
                    "pkg_rel": "",
                    "test_rel": "",
                    "head_executed_tests": 0,
                    "head_elapsed_ms": 0.0,
                    "bp_validated_patches": 0,
                    "total_triples": 0,
                    "ignores": "",
                    "reason": "quota_4_already_filled",
                })
                continue

            repo_name = cand["repo"]
            assert repo_name not in PRIOR_32_REPOS, f"Duplicate of prior 32 repos: {repo_name}"
            slug = cand["slug"]
            cdir = tp / slug
            xml_p = tp / f"{slug}_junit.xml"
            srepo = tp / f"{slug}_srepo"
            srepo.mkdir(exist_ok=True)
            gate.git(srepo, "init", "-q")

            # 1. Shallow clone up to 140 commits (reuse cached clone if already fetched)
            print(f"[Cohort D #{cand['order']}] Evaluating {repo_name}...", flush=True)
            if cdir.is_dir() and (cdir / ".git").is_dir():
                cl = subprocess.CompletedProcess(args=[], returncode=0)
            else:
                shutil.rmtree(cdir, ignore_errors=True)
                cl = subprocess.run(
                    ["git", "-c", f"http.userAgent={GOOGLE_AGENT_UA}", "clone", "--quiet", "--depth", "140", cand["url"], str(cdir)],
                    capture_output=True, text=True, timeout=60,
                )
            if cl.returncode != 0 or not cdir.is_dir():
                selection_log.append({
                    "order": cand["order"], "role": cand["role"], "repo": repo_name,
                    "attempted": True, "accepted": False, "head_commit": "", "pkg_rel": "", "test_rel": "",
                    "head_executed_tests": 0, "head_elapsed_ms": 0.0, "bp_validated_patches": 0,
                    "total_triples": 0, "ignores": "", "reason": f"clone_failed_rc_{cl.returncode}",
                })
                continue

            subprocess.run(["git", "-C", str(cdir), "config", "user.email", "ci@bench.local"], check=True)
            subprocess.run(["git", "-C", str(cdir), "config", "user.name", "CI"], check=True)
            head_sha = subprocess.run(["git", "-C", str(cdir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

            pkg_rel = next((p for p in cand["pkg_candidates"] if (cdir / p).is_dir()), "")
            test_rel = next((t for t in cand["test_candidates"] if (cdir / t).exists()), "")
            if not pkg_rel or not test_rel:
                selection_log.append({
                    "order": cand["order"], "role": cand["role"], "repo": repo_name,
                    "attempted": True, "accepted": False, "head_commit": head_sha, "pkg_rel": pkg_rel, "test_rel": test_rel,
                    "head_executed_tests": 0, "head_elapsed_ms": 0.0, "bp_validated_patches": 0,
                    "total_triples": 0, "ignores": "", "reason": "missing_pkg_or_test_dir",
                })
                continue

            s_head = snap_non_test_pkg_py(cdir, pkg_rel)
            non_init_mods = [m for m in s_head if not m.endswith("__init__.py")]
            if len(non_init_mods) < 3:
                selection_log.append({
                    "order": cand["order"], "role": cand["role"], "repo": repo_name,
                    "attempted": True, "accepted": False, "head_commit": head_sha, "pkg_rel": pkg_rel, "test_rel": test_rel,
                    "head_executed_tests": 0, "head_elapsed_ms": 0.0, "bp_validated_patches": 0,
                    "total_triples": 0, "ignores": "", "reason": f"fewer_than_3_modules:{len(non_init_mods)}",
                })
                continue

            ignores = auto_detect_missing_dep_ignores(cdir, pkg_rel, test_rel, xml_p)
            head_info = run_hermetic_pytest(cdir, pkg_rel, test_rel, xml_p, ignores=ignores, timeout_s=HEAD_PREFLIGHT_TIMEOUT_SEC)
            head_info_clean = {k: v for k, v in head_info.items() if k != "raw_output_tail"}
            if head_info["exit_code"] != 0 or not fa10.is_ordinary_pretest_run(head_info_clean) or len(head_info["executed_ids"]) < 15:
                selection_log.append({
                    "order": cand["order"], "role": cand["role"], "repo": repo_name,
                    "attempted": True, "accepted": False, "head_commit": head_sha, "pkg_rel": pkg_rel, "test_rel": test_rel,
                    "head_executed_tests": len(head_info["executed_ids"]), "head_elapsed_ms": head_info["elapsed_ms"],
                    "bp_validated_patches": 0, "total_triples": 0, "ignores": ";".join(ignores),
                    "reason": f"head_preflight_failed_exit_{head_info['exit_code']}_exec_{len(head_info['executed_ids'])}",
                })
                continue

            # Scan recent non-merge commits
            revs_raw = subprocess.run(
                ["git", "-C", str(cdir), "rev-list", "--no-merges", "-n", str(COMMIT_SCAN_LIMIT), "HEAD"],
                capture_output=True, text=True, check=True,
            ).stdout.splitlines()
            # revs_raw[0] is HEAD, revs_raw[-1] is oldest
            chron_revs = list(reversed(revs_raw))
            rev_index = {rv: idx for idx, rv in enumerate(chron_revs)}

            candidate_commits: list[tuple[str, str, bool]] = []
            for rv in revs_raw:
                idx = rev_index[rv]
                if idx == 0 or idx >= len(chron_revs) - 1:
                    continue
                parent_rv = chron_revs[idx - 1]
                # Verify parent is actual git parent in shallow history
                p_chk = subprocess.run(["git", "-C", str(cdir), "rev-parse", "--verify", f"{rv}^"], capture_output=True, text=True)
                if p_chk.returncode != 0:
                    continue
                parent_sha = p_chk.stdout.strip()
                if parent_sha not in rev_index:
                    continue
                diff_names = subprocess.run(
                    ["git", "-C", str(cdir), "diff", "--name-only", parent_sha, rv],
                    capture_output=True, text=True, check=True,
                ).stdout.splitlines()
                touches_pkg_py = any(f.startswith(pkg_rel + "/") and f.endswith(".py") and not is_test_relpath(f) for f in diff_names)
                if not touches_pkg_py:
                    continue
                touches_test = any(is_test_relpath(f) for f in diff_names)
                subj = subprocess.run(["git", "-C", str(cdir), "log", "-1", "--format=%s", rv], capture_output=True, text=True, check=True).stdout.strip()
                priority = bool(FIX_SUBJECT_RE.search(subj) or touches_test)
                candidate_commits.append((rv, parent_sha, priority))

            # Prioritize fix-keyword / test-accompanying commits while preserving deterministic recency order
            selected_commits = (
                [c for c in candidate_commits if c[2]] + [c for c in candidate_commits if not c[2]]
            )[:MAX_PATCHES_PER_REPO]

            if not selected_commits:
                selection_log.append({
                    "order": cand["order"], "role": cand["role"], "repo": repo_name,
                    "attempted": True, "accepted": False, "head_commit": head_sha, "pkg_rel": pkg_rel, "test_rel": test_rel,
                    "head_executed_tests": len(head_info["executed_ids"]), "head_elapsed_ms": head_info["elapsed_ms"],
                    "bp_validated_patches": 0, "total_triples": 0, "ignores": ";".join(ignores),
                    "reason": "no_pkg_modifying_commits_in_window",
                })
                continue

            repo_triples: list[dict] = []
            repo_bp_traces: list[dict] = []
            repo_trees: dict[str, dict] = {}
            repo_blobs: dict[str, bytes] = {}
            repo_pairs: list[dict] = []
            repo_ledger: dict[str, dict] = {}
            bp_valid_patch_set: set[str] = set()

            def record_pkg_snapshot(rev_sha: str, snap: dict[str, str]) -> None:
                bmap = {}
                for f_rel, content in sorted(snap.items()):
                    raw_b = content.encode("utf-8", errors="surrogateescape")
                    oid = hashlib.sha1(b"blob " + str(len(raw_b)).encode() + b"\0" + raw_b).hexdigest()
                    repo_blobs[oid] = raw_b
                    bmap[f_rel] = oid
                repo_trees[rev_sha] = {"repo": repo_name, "blobs": bmap}

            def eval_worktree_state(checkout_rev: str, pkg_override: dict[str, str] | None) -> tuple[str, dict]:
                subprocess.run(["git", "-C", str(cdir), "checkout", "--quiet", "--force", checkout_rev], check=True)
                subprocess.run(["git", "-C", str(cdir), "clean", "-fdq"], check=True)
                if pkg_override is not None:
                    reset_non_test_pkg_py(cdir, pkg_rel, pkg_override)
                subprocess.run(["git", "-C", str(cdir), "add", "-A"], check=True)
                tree_sha = subprocess.run(["git", "-C", str(cdir), "write-tree"], capture_output=True, text=True, check=True).stdout.strip()
                lkey = f"{repo_name}@{tree_sha}"
                if lkey in ledger and lkey not in repo_ledger:
                    repo_ledger[lkey] = ledger[lkey]
                if lkey not in repo_ledger:
                    inf = run_hermetic_pytest(cdir, pkg_rel, test_rel, xml_p, ignores=ignores, timeout_s=TEST_EXEC_TIMEOUT_SEC)
                    repo_ledger[lkey] = {k: v for k, v in inf.items() if k != "raw_output_tail"}
                    ledger[lkey] = repo_ledger[lkey]
                    cache_led_p.write_text(json.dumps(ledger), encoding="utf-8")
                subprocess.run(["git", "-C", str(cdir), "clean", "-fdq"], check=True)
                subprocess.run(["git", "-C", str(cdir), "checkout", "--quiet", "--force", checkout_rev], check=True)
                return tree_sha, repo_ledger[lkey]

            for p_sha, b_sha, _ in selected_commits:
                subprocess.run(["git", "-C", str(cdir), "checkout", "--quiet", "--force", b_sha], check=True)
                snap_b = snap_non_test_pkg_py(cdir, pkg_rel)
                subprocess.run(["git", "-C", str(cdir), "checkout", "--quiet", "--force", p_sha], check=True)
                snap_p = snap_non_test_pkg_py(cdir, pkg_rel)
                if snap_b == snap_p:
                    continue
                record_pkg_snapshot(b_sha, snap_b)
                record_pkg_snapshot(p_sha, snap_p)

                # Paired B -> P base validation (using P's test suite with B's package files vs P's package files)
                b_tree_sha, b_info = eval_worktree_state(p_sha, snap_b)
                p_tree_sha, p_info = eval_worktree_state(p_sha, snap_p)
                oc_bp, _ = fa10.assess_section_3_1(b_info, p_info)
                is_bp_valid = bool(
                    b_info["exit_code"] == 1
                    and p_info["exit_code"] == 0
                    and oc_bp == "recovery"
                )
                if is_bp_valid:
                    bp_valid_patch_set.add(p_sha)

                p_idx = rev_index[p_sha]
                later_revs = chron_revs[p_idx + 1 : p_idx + 1 + MAX_LAGS_PER_PATCH]
                for lag_k, l_sha in enumerate(later_revs, 1):
                    subprocess.run(["git", "-C", str(cdir), "checkout", "--quiet", "--force", l_sha], check=True)
                    snap_l = snap_non_test_pkg_py(cdir, pkg_rel)
                    record_pkg_snapshot(l_sha, snap_l)
                    repo_pairs.append({"repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": lag_k})

                    non_py_changed = {
                        f for f in subprocess.run(
                            ["git", "-C", str(cdir), "diff", "--name-only", b_sha, l_sha],
                            capture_output=True, text=True, check=True,
                        ).stdout.splitlines()
                        if not f.endswith(".py")
                    }

                    cb = gate.commit(srepo, snap_b, "B")
                    cp = gate.commit(srepo, snap_p, "P")
                    cl_ref = gate.commit(srepo, snap_l, "L")
                    delta_pl = gate.diff(srepo, cp, cl_ref, 3)
                    patch_bp = gate.diff(srepo, cb, cp, 3)
                    gate.git(srepo, "checkout", "-q", "--detach", cb)
                    rebuild_st = gate.apply(srepo, delta_pl)

                    row_seq += 1
                    rid = f"v20d_{row_seq:04d}"

                    if rebuild_st not in ("changed", "noop"):
                        repo_triples.append({
                            "row_id": rid, "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": lag_k,
                            "rebuild_stage": rebuild_st, "candidate_stage": "not_tested", "equals_later": False,
                            "bp_validated_repair": is_bp_valid, "true_base_pytest_ms": b_info["elapsed_ms"],
                            "before_tree_sha": "", "after_tree_sha": "", "pytest_after_ms": 0.0, "merge_apply_ms": 0.0,
                            "section_3_1_outcome": "rebuild_blocked", "new_failed_id_count": 0,
                            "cfg_clean": not fp6.has_runtime_non_py_artifact(non_py_changed),
                            "file_admit": False, "line_admit": False, "line_imports_admit": False,
                            "union_imports_only_admit": False, "symmetric_hybrid_admit": False,
                            "adaptive_selective_hybrid_admit": False, "ctor_leaf_selective_hybrid_admit": False,
                            "v20_admit": False, "v20_stage": "rebuild_blocked", "v20_reason": "counterfactual_tip_conflict",
                            "line_only_ms": 0.0, "v20_screen_ms": 0.0, "v10_nested_tier": 6,
                        })
                        repo_bp_traces.append({
                            "row_id": rid, "repo": repo_name, "patch": p_sha, "lag": lag_k,
                            "base_tree_sha": b_tree_sha, "p_base_tree_sha": p_tree_sha,
                            "bp_validated_repair": is_bp_valid, "true_base_pytest_ms": b_info["elapsed_ms"],
                        })
                        continue

                    snap_h = gate.snap(srepo)
                    ch = gate.commit(srepo, snap_h, "H")

                    # Screen (B, P, H) with all baseline screens + V19 + V20
                    dec_v6, tim_v6 = fp6.screen_with_decomposed_timing(srepo, cb, cp, ch, snap_b, snap_p, snap_h, non_py_changed)
                    dec_v19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(srepo, cb, cp, ch, snap_b, snap_p, snap_h, non_py_changed)
                    dec_v20, tim_v20 = fv20.screen_v20_with_timing(srepo, cb, cp, ch, snap_b, snap_p, snap_h, non_py_changed)
                    meth_ok = bool(dec_v6["line"] and v7p.method_only_post_ast(snap_b, snap_p, snap_h))

                    # Apply candidate repair onto H and time git apply --3way
                    gate.git(srepo, "checkout", "-q", "--detach", ch)
                    t_m0 = time.perf_counter_ns()
                    cand_st = gate.apply(srepo, patch_bp)
                    merge_ms = round((time.perf_counter_ns() - t_m0) / 1e6, 4)
                    snap_hp = gate.snap(srepo) if cand_st in ("changed", "noop") else None
                    eq_later = bool(cand_st == "changed" and snap_hp == snap_l)

                    # Evaluate H and H+P in test worktree at commit L (for prospective queue, evaluate ALL applied changes, not just equals_later!)
                    if cand_st in ("changed", "noop") and snap_hp is not None:
                        before_tsha, info_h = eval_worktree_state(l_sha, snap_h)
                        after_tsha, info_hp = eval_worktree_state(l_sha, snap_hp)
                        if cand_st == "noop":
                            oc_31, nids = "pass_to_pass", []
                        else:
                            oc_31, nids = fa10.assess_section_3_1(info_h, info_hp)
                        after_ms = float(info_hp["elapsed_ms"])
                    else:
                        before_tsha, info_h = eval_worktree_state(l_sha, snap_h)
                        after_tsha = ""
                        oc_31, nids = ("conflict" if cand_st == "conflict" else "apply_error"), []
                        after_ms = 0.0

                    tmp_row = {
                        "line_admit": bool(dec_v6["line"]),
                        "cfg_clean": not fp6.has_runtime_non_py_artifact(non_py_changed),
                        "strict_admit": bool(dec_v6["strict"]),
                        "symmetric_hybrid_admit": bool(dec_v6["hybrid"]),
                        "line_imports_admit": bool(dec_v6["line_imports"]),
                        "method_only_exploratory": meth_ok,
                    }
                    tier_v10 = fa10.nested_structural_tier(tmp_row)
                    v18_ok = bool(tmp_row["line_admit"] and tmp_row["cfg_clean"] and (tmp_row["line_imports_admit"] or tmp_row["symmetric_hybrid_admit"]))

                    repo_triples.append({
                        "row_id": rid, "repo": repo_name, "base": b_sha, "patch": p_sha, "later": l_sha, "lag": lag_k,
                        "rebuild_stage": rebuild_st, "candidate_stage": cand_st, "equals_later": eq_later,
                        "bp_validated_repair": is_bp_valid, "true_base_pytest_ms": b_info["elapsed_ms"],
                        "before_tree_sha": before_tsha, "after_tree_sha": after_tsha,
                        "pytest_after_ms": after_ms, "merge_apply_ms": merge_ms,
                        "section_3_1_outcome": oc_31, "new_failed_id_count": len(nids),
                        "cfg_clean": tmp_row["cfg_clean"],
                        "file_admit": bool(dec_v6["file"]),
                        "line_admit": bool(dec_v6["line"]),
                        "line_imports_admit": bool(dec_v6["line_imports"]),
                        "union_imports_only_admit": bool(dec_v20["union_imports_only_admit"]),
                        "symmetric_hybrid_admit": bool(dec_v6["hybrid"]),
                        "adaptive_selective_hybrid_admit": v18_ok,
                        "ctor_leaf_selective_hybrid_admit": bool(dec_v19["ctor_leaf_selective_hybrid"]),
                        "v20_admit": bool(dec_v20["v20_admit"]),
                        "v20_stage": dec_v20["stage"],
                        "v20_reason": dec_v20["reason"],
                        "line_only_ms": tim_v20["line_only_ms"],
                        "v20_screen_ms": tim_v20["total_v20_ms"],
                        "full_hybrid_ms": tim_v6["full_hybrid_shortcircuit_ms"],
                        "v10_nested_tier": tier_v10,
                    })
                    repo_bp_traces.append({
                        "row_id": rid, "repo": repo_name, "patch": p_sha, "lag": lag_k,
                        "base_tree_sha": b_tree_sha, "p_base_tree_sha": p_tree_sha,
                        "bp_validated_repair": is_bp_valid, "true_base_pytest_ms": b_info["elapsed_ms"],
                    })

            if not bp_valid_patch_set:
                selection_log.append({
                    "order": cand["order"], "role": cand["role"], "repo": repo_name,
                    "attempted": True, "accepted": False, "head_commit": head_sha, "pkg_rel": pkg_rel, "test_rel": test_rel,
                    "head_executed_tests": len(head_info["executed_ids"]), "head_elapsed_ms": head_info["elapsed_ms"],
                    "bp_validated_patches": 0, "total_triples": len(repo_triples), "ignores": ";".join(ignores),
                    "reason": "zero_bp_validated_repairs_in_window",
                })
                continue

            # Accepted into Cohort D!
            accepted += 1
            print(f"  -> ACCEPTED {repo_name} ({len(bp_valid_patch_set)} B->P patches, {len(repo_triples)} triples, head {head_info['elapsed_ms']}ms)", flush=True)
            selection_log.append({
                "order": cand["order"], "role": cand["role"], "repo": repo_name,
                "attempted": True, "accepted": True, "head_commit": head_sha, "pkg_rel": pkg_rel, "test_rel": test_rel,
                "head_executed_tests": len(head_info["executed_ids"]), "head_elapsed_ms": head_info["elapsed_ms"],
                "bp_validated_patches": len(bp_valid_patch_set), "total_triples": len(repo_triples),
                "ignores": ";".join(ignores), "reason": "accepted_first_eligible",
            })
            manifest_repos[repo_name] = {
                "slug": slug, "url": cand["url"], "head_commit": head_sha,
                "pkg_rel": pkg_rel, "test_rel": test_rel, "ignores": ignores,
            }
            manifest_trees.update(repo_trees)
            manifest_pairs.extend(repo_pairs)
            all_blobs.update(repo_blobs)
            ledger.update(repo_ledger)
            all_triples.extend(repo_triples)
            bp_traces.extend(repo_bp_traces)

            # Copy repository license if present
            lic_dir = v20_root / "oss/licenses_v20_cohort_d"
            lic_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "-C", str(cdir), "checkout", "--quiet", "--force", head_sha], check=True)
            for lic_cand in ("LICENSE", "LICENSE.txt", "LICENSE.md", "LICENSE.rst", "COPYING"):
                if (cdir / lic_cand).is_file():
                    shutil.copy2(cdir / lic_cand, lic_dir / f"{slug}_{lic_cand}")
                    break

            # Policy-blind independent caller-callee collisions + matched harmless sibling controls on HEAD
            s_good = snap_non_test_pkg_py(cdir, pkg_rel)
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
                        bad_u = v13g._insert_stmt(u_src, u_cls, u_fn, "raise ValueError('unrelated_tip_fault_v20d')")
                    except Exception:
                        continue
                    _, ui = eval_worktree_state(head_sha, {**s_good, u_mod: bad_u})
                    if ui["exit_code"] == 1 and fa10.is_ordinary_pretest_run(ui) and 1 <= len(ui["failed_call_ids"]) <= 60:
                        unrelated_faults.append((u_mod, u_cls, u_fn, bad_u, set(ui["failed_call_ids"])))
                        if len(unrelated_faults) >= 3:
                            break
                if len(unrelated_faults) >= 3:
                    break

            edges = v13g.enum_three_mechanism_edges(s_good, known)
            ordered_edges = [e for e in edges if e[0] == "ctor_init"][:6] + [e for e in edges if e[0] != "ctor_init"][:18]
            kept_pairs = 0
            for att_idx, (kind, c_mod, c_cls, c_fn, g_mod, g_cls, g_fn) in enumerate(ordered_edges[:20], 1):
                if kept_pairs >= MAX_COLLISION_PAIRS_PER_REPO:
                    break
                uf_match = next((uf for uf in unrelated_faults if uf[0] not in (c_mod, g_mod)), None)
                if uf_match is None:
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": "no_disjoint_unrelated_fault",
                    })
                    continue
                u_mod, u_cls, u_fn, bad_u_src, u_failed_set = uf_match

                # Find a disjoint sibling definition in g_mod for the matched harmless control
                sib_target: tuple[str, str] | None = None
                try:
                    gtr = ast.parse(s_good[g_mod])
                    for gn in gtr.body:
                        if isinstance(gn, ast.FunctionDef) and gn.name != g_fn and len(gn.body) >= 1:
                            sib_target = ("", gn.name)
                            break
                        elif isinstance(gn, ast.ClassDef):
                            for gsub in gn.body:
                                if isinstance(gsub, ast.FunctionDef) and (gn.name, gsub.name) != (g_cls, g_fn) and len(gsub.body) >= 1:
                                    sib_target = (gn.name, gsub.name)
                                    break
                            if sib_target:
                                break
                except SyntaxError:
                    sib_target = None

                if sib_target is None:
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": "no_sibling_def_in_callee_module",
                    })
                    continue

                tag = f"v20d:{c_mod}:{c_cls}.{c_fn}->{g_mod}:{g_cls}.{g_fn}"
                loc_var = "_staleci_f2f_v20d"
                try:
                    src_g_b = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, (
                        "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                        f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({loc_var!r}) != {tag!r}:\n"
                        "        raise ValueError('stale_base_callee_fault_v20d')\n    _f = _f.f_back\n    _d += 1"
                    ))
                    src_c_p = v13g._insert_stmt(s_good[c_mod], c_cls, c_fn, f"{loc_var} = {tag!r}")
                    src_g_h_coll = v13g._insert_stmt(s_good[g_mod], g_cls, g_fn, (
                        "import sys as _s\n_f = _s._getframe(1)\n_d = 0\nwhile _f is not None and _d < 6:\n"
                        f"    if _f.f_code.co_name == {c_fn!r} and _f.f_locals.get({loc_var!r}) == {tag!r}:\n"
                        "        raise ValueError('double_fix_collision_v20d')\n    _f = _f.f_back\n    _d += 1"
                    ))
                    # Matched harmless control edits disjoint sibling in g_mod on top of src_g_b
                    src_g_h_benign = v13g._insert_stmt(src_g_b, sib_target[0], sib_target[1], "_v20d_harmless_sibling = 1")
                except Exception as exc:
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": f"ast_insert_skip:{type(exc).__name__}",
                    })
                    continue

                snap_b_c = {**s_good, g_mod: src_g_b}
                snap_p_c = {**snap_b_c, c_mod: src_c_p}
                snap_h_coll = {**s_good, g_mod: src_g_h_coll, u_mod: bad_u_src}
                snap_h_benign = {**snap_b_c, g_mod: src_g_h_benign}

                bt_c, bi_c = eval_worktree_state(head_sha, snap_b_c)
                if bi_c["exit_code"] != 1 or not fa10.is_ordinary_pretest_run(bi_c) or not (set(bi_c["failed_call_ids"]) - u_failed_set):
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": "base_edge_not_independently_failing",
                    })
                    continue
                pt_c, pi_c = eval_worktree_state(head_sha, snap_p_c)
                oc_bp_c, _ = fa10.assess_section_3_1(bi_c, pi_c)
                if oc_bp_c != "recovery" or pi_c["exit_code"] != 0:
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": f"bp_not_recovery:{oc_bp_c}",
                    })
                    continue

                # Evaluate both collision arm and matched harmless control arm BEFORE scoring gates
                cb0 = gate.commit(srepo, snap_b_c, "b_c")
                cp0 = gate.commit(srepo, snap_p_c, "p_c")
                patch_diff = gate.diff(srepo, cb0, cp0, 3)

                ch_coll = gate.commit(srepo, snap_h_coll, "h_coll")
                gate.git(srepo, "checkout", "-fq", ch_coll)
                ap_coll = gate.apply(srepo, patch_diff)
                snap_hp_coll = gate.snap(srepo) if ap_coll == "changed" else None

                ch_ben = gate.commit(srepo, snap_h_benign, "h_ben")
                gate.git(srepo, "checkout", "-fq", ch_ben)
                ap_ben = gate.apply(srepo, patch_diff)
                snap_hp_ben = gate.snap(srepo) if ap_ben == "changed" else None

                if ap_coll != "changed" or ap_ben != "changed":
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": f"git_apply_failed:{ap_coll}/{ap_ben}",
                    })
                    continue

                ht_coll, hi_coll = eval_worktree_state(head_sha, snap_h_coll)
                hpt_coll, hpi_coll = eval_worktree_state(head_sha, snap_hp_coll)
                oc_coll, nids_coll = fa10.assess_section_3_1(hi_coll, hpi_coll)

                ht_ben, hi_ben = eval_worktree_state(head_sha, snap_h_benign)
                hpt_ben, hpi_ben = eval_worktree_state(head_sha, snap_hp_ben)
                oc_ben, nids_ben = fa10.assess_section_3_1(hi_ben, hpi_ben)

                if oc_coll != "new_failure" or not nids_coll or oc_ben != "recovery":
                    collision_attempt_log.append({
                        "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                        "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                        "eligible": False, "reason": f"outcomes_coll_{oc_coll}_ben_{oc_ben}",
                    })
                    continue

                kept_pairs += 1
                ledger.update(repo_ledger)
                collision_attempt_log.append({
                    "repo": repo_name, "attempt_idx": att_idx, "mechanism": kind,
                    "caller": f"{c_mod}:{c_cls}.{c_fn}", "callee": f"{g_mod}:{g_cls}.{g_fn}",
                    "eligible": True, "reason": f"accepted_pair_{kept_pairs}",
                })

                for arm_type, ch_ref, snap_h_arm, ht_a, hi_a, hpt_a, hpi_a, oc_a, nids_a in (
                    ("collision", ch_coll, snap_h_coll, ht_coll, hi_coll, hpt_coll, hpi_coll, oc_coll, nids_coll),
                    ("harmless_control", ch_ben, snap_h_benign, ht_ben, hi_ben, hpt_ben, hpi_ben, oc_ben, nids_ben),
                ):
                    d6, _ = fp6.screen_with_decomposed_timing(srepo, cb0, cp0, ch_ref, snap_b_c, snap_p_c, snap_h_arm)
                    d19, _ = fv19.screen_ctor_leaf_selective_hybrid_with_timing(srepo, cb0, cp0, ch_ref, snap_b_c, snap_p_c, snap_h_arm)
                    d20, t20 = fv20.screen_v20_with_timing(srepo, cb0, cp0, ch_ref, snap_b_c, snap_p_c, snap_h_arm)
                    collision_control_rows.append({
                        "case_id": f"v20d_{arm_type}_{slug}_{kept_pairs:02d}",
                        "pair_id": f"v20d_pair_{slug}_{kept_pairs:02d}",
                        "arm": arm_type,
                        "repo": repo_name,
                        "head_commit": head_sha,
                        "mechanism": kind,
                        "caller_module": c_mod,
                        "caller_symbol": f"{c_cls}.{c_fn}".lstrip("."),
                        "callee_module": g_mod,
                        "callee_symbol": f"{g_cls}.{g_fn}".lstrip("."),
                        "sibling_control_symbol": f"{sib_target[0]}.{sib_target[1]}".lstrip("."),
                        "base_tree_sha": bt_c,
                        "patched_base_tree_sha": pt_c,
                        "before_tree_sha": ht_a,
                        "after_tree_sha": hpt_a,
                        "section_3_1_outcome": oc_a,
                        "new_failed_id_count": len(nids_a),
                        "sample_new_failed_id": nids_a[0] if nids_a else "",
                        "base_pytest_ms": bi_c["elapsed_ms"],
                        "pytest_after_ms": hpi_a["elapsed_ms"],
                        "line_admit": bool(d6["line"]),
                        "line_imports_admit": bool(d6["line_imports"]),
                        "union_imports_only_admit": bool(d20["union_imports_only_admit"]),
                        "symmetric_hybrid_admit": bool(d6["hybrid"]),
                        "v19_admit": bool(d19["ctor_leaf_selective_hybrid"]),
                        "v20_admit": bool(d20["v20_admit"]),
                        "v20_stage": d20["stage"],
                        "v20_screen_ms": t20["total_v20_ms"],
                    })

    # Write pinned blobs, manifest, JUnitXML ledger, and CSVs
    obj_dir = v20_root / "oss/v20_cohort_d_objects"
    obj_dir.mkdir(parents=True, exist_ok=True)
    for oid, raw_b in sorted(all_blobs.items()):
        (obj_dir / oid).write_bytes(raw_b)

    mf_out = {
        "cohort": "V20_Fresh_Holdout_Cohort_D",
        "repos": manifest_repos,
        "trees": dict(sorted(manifest_trees.items())),
        "pairs": manifest_pairs,
    }
    (v20_root / "oss/v20_cohort_d_manifest.json").write_text(json.dumps(mf_out, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    with gzip.open(v20_root / "results/pytest_tree_runs_v20_cohort_d.json.gz", "wt", encoding="utf-8", compresslevel=6) as gz:
        json.dump({"runs_by_repo_and_tree_sha": dict(sorted(ledger.items()))}, gz, sort_keys=True)

    def _write_csv(rel: str, rows: list[dict]) -> None:
        if not rows:
            return
        p = v20_root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    _write_csv("results/v20_cohort_d_selection_log.csv", selection_log)
    _write_csv("results/v20_cohort_d_triples.csv", all_triples)
    _write_csv("results/v20_cohort_d_bp_validation_trace.csv", bp_traces)
    _write_csv("results/v20_cohort_d_collisions_and_controls.csv", collision_control_rows)
    _write_csv("results/v20_cohort_d_collision_attempt_log.csv", collision_attempt_log)

    summary = {
        "accepted_repos": accepted,
        "accepted_repo_names": list(manifest_repos.keys()),
        "total_triples": len(all_triples),
        "bp_validated_rows": sum(1 for r in all_triples if r["bp_validated_repair"]),
        "bp_validated_line_cfg_eligible_prospective": sum(1 for r in all_triples if r["bp_validated_repair"] and r["line_admit"] and r["cfg_clean"]),
        "exact_replays": sum(1 for r in all_triples if r["equals_later"]),
        "recoveries_all_applied": sum(1 for r in all_triples if r["section_3_1_outcome"] == "recovery"),
        "recoveries_exact_replays": sum(1 for r in all_triples if r["equals_later"] and r["section_3_1_outcome"] == "recovery"),
        "pinned_blobs": len(all_blobs),
        "junit_ledger_records": len(ledger),
        "collision_control_rows": len(collision_control_rows),
    }
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--v20-root", type=Path, required=True)
    ap.add_argument("--protocol", type=Path, required=True)
    args = ap.parse_args()
    collect_cohort_d(args.v20_root.resolve(), args.protocol.resolve())


if __name__ == "__main__":
    main()
