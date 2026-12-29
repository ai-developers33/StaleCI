#!/usr/bin/env python3
"""
Execute one isolated cloud hardware allocation shard (72 real Codex stale replay episodes)
on Hosted Linux (x86_64 or ARM64) or Apple Silicon macOS (macos-15).
Records hardware/OS metadata, decomposed screening latency, three-way merge time,
unittest time, and exact policy decisions to verify 0.0% cross-OS/ISA decision drift.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import frozen_policies_v6 as fp6
import frozen_v20_policies as fv20
import gate
import scenarios

EXPECTED_GATE_SHA256 = "55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a"
EXPECTED_FROZEN_V6_SHA256 = "e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b"
EXPECTED_FROZEN_V20_SHA256 = "5c094e89c9300a5b6d2bdebdd318dcdfb26ee5c1fb68bde37b45e47a2358ee64"


def _detect_cpu_model() -> str:
    sys_name = platform.system()
    try:
        if sys_name == "Linux" and Path("/proc/cpuinfo").is_file():
            for ln in Path("/proc/cpuinfo").read_text(errors="ignore").splitlines():
                if "model name" in ln.lower() or "cpu part" in ln.lower():
                    return ln.split(":", 1)[-1].strip()
        elif sys_name == "Darwin":
            r = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
    except Exception:
        pass
    return platform.processor() or platform.machine()


def _run_unittest_fast(folder: Path) -> tuple[bool, int]:
    code = (
        "import unittest\n"
        "s = unittest.defaultTestLoader.discover('.', pattern='test*.py')\n"
        "r = unittest.TestResult()\n"
        "s.run(r)\n"
        "print(r.testsRun, len(r.failures) + len(r.errors))\n"
    )
    p = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=str(folder), env=gate.ENV, capture_output=True, text=True, check=True, timeout=20,
    )
    n_run, n_bad = map(int, p.stdout.strip().splitlines()[-1].split())
    return (n_bad == 0), n_run


def _worker_run(args) -> list[dict]:
    cache_warm, episodes = args
    if not cache_warm:
        gate.cached_module.cache_clear()
    out = []
    with tempfile.TemporaryDirectory(prefix="staleci_cloud_") as tmp:
        tmp_p = Path(tmp)
        for idx, (ep_id, repo_name, task_id, ag, k, mode, base, tip, patched) in enumerate(episodes):
            if not cache_warm:
                gate.cached_module.cache_clear()
            rdir = tmp_p / f"e_{idx}"
            rdir.mkdir()
            gate.git(rdir, "init", "-q")
            b_ref = gate.commit(rdir, base, "b")
            p_ref = gate.commit(rdir, patched, "p")
            patch_u3 = gate.diff(rdir, b_ref, p_ref, 3)
            gate.git(rdir, "checkout", "-q", "--detach", b_ref)
            h_ref = gate.commit(rdir, tip, "h")

            if cache_warm:
                _ = gate.structure(base, patched, tip, cache=True)

            dec, tim = fp6.screen_with_decomposed_timing(rdir, b_ref, p_ref, h_ref, base, patched, tip)
            dec20, tim20 = fv20.screen_v20_with_timing(rdir, b_ref, p_ref, h_ref, base, patched, tip)
            t_c0 = time.perf_counter_ns()
            st_c = gate.structure(base, patched, tip, cache=True)
            cached_extra_ms = round((t_c0_end := time.perf_counter_ns() - t_c0) / 1e6, 4)
            assert bool(st_c["post"] and dec["line"]) == bool(dec["hybrid"])

            t_m0 = time.perf_counter_ns()
            ap_res = gate.apply(rdir, patch_u3)
            merge_ms = round((time.perf_counter_ns() - t_m0) / 1e6, 4)

            ut_ms = 0.0
            passed_after = -1
            if ap_res == "changed":
                t_u0 = time.perf_counter_ns()
                ok, _ = _run_unittest_fast(rdir)
                ut_ms = round((time.perf_counter_ns() - t_u0) / 1e6, 4)
                passed_after = int(ok)

            out.append({
                "episode_id": ep_id,
                "repo": repo_name,
                "task": task_id,
                "agent": ag,
                "k": k,
                "mode": mode,
                "git_apply_result": ap_res,
                "passed_after": passed_after,
                "file_admit": int(dec["file"]),
                "line_admit": int(dec["line"]),
                "line_imports_admit": int(dec["line_imports"]),
                "symmetric_hybrid_admit": int(dec["hybrid"]),
                "strict_admit": int(dec["strict"]),
                "v20_admit": int(dec20["v20_admit"]),
                "line_only_ms": tim["line_only_ms"],
                "direct_imports_extra_ms": tim["direct_imports_extra_ms"],
                "post_ast_cached_extra_ms": cached_extra_ms if dec["line"] else 0.0,
                "post_ast_uncached_extra_ms": tim["post_ast_shortcircuit_extra_ms"],
                "merge_ms": merge_ms,
                "v20_screen_ms": tim20["total_v20_ms"],
                "unittest_ms": ut_ms,
            })
            shutil.rmtree(rdir, ignore_errors=True)
    return out


def select_72_representative_stale_episodes() -> list[tuple]:
    """Deterministically select 72 real Codex stale replays (24 tasks x 3 sessions A/B/C)."""
    selected = []
    seen = set()
    for meta, base, steps, patched in scenarios.agent_cases():
        if meta["family"] == "agent" and meta["k"] > 0:
            key = (meta["task"], meta["agent"])
            if key not in seen:
                seen.add(key)
                ep_id = len(selected) + 1
                selected.append((
                    ep_id, meta["repo"], meta["task"], meta["agent"],
                    meta["k"], meta["mode"], base, steps[-1], patched,
                ))
            if len(selected) == 72:
                break
    assert len(selected) == 72
    return selected


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard-id", required=True)
    ap.add_argument("--runner-label", required=True)
    ap.add_argument("--concurrency", type=int, choices=[1, 2, 4], required=True)
    ap.add_argument("--cache-mode", choices=["cold", "warm"], required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()

    assert hashlib.sha256((CODE_DIR / "gate.py").read_bytes()).hexdigest() == EXPECTED_GATE_SHA256
    assert hashlib.sha256((CODE_DIR / "frozen_policies_v6.py").read_bytes()).hexdigest() == EXPECTED_FROZEN_V6_SHA256
    assert hashlib.sha256((CODE_DIR / "frozen_v20_policies.py").read_bytes()).hexdigest() == EXPECTED_FROZEN_V20_SHA256

    episodes = select_72_representative_stale_episodes()
    warm = (args.cache_mode == "warm")
    worker_inputs = [(warm, episodes) for _ in range(args.concurrency)]

    t0 = time.perf_counter()
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.concurrency) as ex:
        res_batches = list(ex.map(_worker_run, worker_inputs))
    wall_sec = round(time.perf_counter() - t0, 3)

    primary = res_batches[0]
    os_sys = platform.system()
    isa = platform.machine()
    cpu_model = _detect_cpu_model()
    py_ver = platform.python_version()
    git_ver = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip()

    for r in primary:
        r["shard_id"] = args.shard_id
        r["runner_label"] = args.runner_label
        r["os_system"] = os_sys
        r["isa"] = isa
        r["cpu_model"] = cpu_model
        r["concurrency"] = args.concurrency
        r["cache_mode"] = args.cache_mode

    args.out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.out_dir / f"shard_{args.shard_id}.csv"
    cols = [
        "shard_id", "runner_label", "os_system", "isa", "cpu_model", "concurrency", "cache_mode",
        "episode_id", "repo", "task", "agent", "k", "mode", "git_apply_result", "passed_after",
        "file_admit", "line_admit", "line_imports_admit", "symmetric_hybrid_admit", "strict_admit", "v20_admit",
        "line_only_ms", "direct_imports_extra_ms", "post_ast_cached_extra_ms",
        "post_ast_uncached_extra_ms", "v20_screen_ms", "merge_ms", "unittest_ms",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(primary)

    meta = {
        "shard_id": args.shard_id,
        "runner_label": args.runner_label,
        "os_system": os_sys,
        "isa": isa,
        "cpu_model": cpu_model,
        "python_version": py_ver,
        "git_version": git_ver,
        "concurrency": args.concurrency,
        "cache_mode": args.cache_mode,
        "episodes": len(primary),
        "wall_sec": wall_sec,
        "line_only_median_ms": round(statistics.median(r["line_only_ms"] for r in primary), 3),
        "cached_ast_extra_mean_ms": round(sum(r["post_ast_cached_extra_ms"] for r in primary) / len(primary), 4),
        "uncached_ast_extra_mean_ms": round(sum(r["post_ast_uncached_extra_ms"] for r in primary) / len(primary), 4),
        "v20_screen_median_ms": round(statistics.median(r["v20_screen_ms"] for r in primary), 3),
        "unittest_median_ms": round(statistics.median(r["unittest_ms"] for r in primary if r["unittest_ms"] > 0), 3),
    }
    (args.out_dir / f"shard_{args.shard_id}_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print("Completed shard:", json.dumps(meta), flush=True)


if __name__ == "__main__":
    main()
