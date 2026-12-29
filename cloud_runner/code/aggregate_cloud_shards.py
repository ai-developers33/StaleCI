#!/usr/bin/env python3
"""
Strict 15-VM cloud shard validator and aggregator.
Rejects partial or single-shard inputs by default so a lone local shard can never be reported
as cross-platform agreement. Pass `--single-local` only to inspect a single local shard diagnostic.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from pathlib import Path


def expected_matrix() -> dict[str, tuple[str, str, tuple[str, ...], str, str]]:
    plats = [
        ("linux_x64", "ubuntu-24.04", "Linux", ("x86_64", "amd64")),
        ("linux_arm64", "ubuntu-24.04-arm", "Linux", ("arm64", "aarch64")),
        ("macos_arm64", "macos-15", "Darwin", ("arm64", "aarch64")),
    ]
    m = {}
    for label, runner, osname, arch in plats:
        jobs = [(1, "warm"), (2, "warm"), (4, "cold")] if osname == "Darwin" else [(c, b) for c in (1, 2, 4) for b in ("cold", "warm")]
        for c, b in jobs:
            m[f"{len(m) + 1:02d}_{label}_{c}x_{b}"] = (runner, osname, arch, str(c), b)
    return m


DECISION_KEYS = (
    "repo", "task", "agent", "k", "mode",
    "git_apply_result", "passed_after",
    "file_admit", "line_admit", "line_imports_admit", "symmetric_hybrid_admit", "strict_admit", "v20_admit",
)
TIMING_KEYS = (
    "line_only_ms", "direct_imports_extra_ms", "post_ast_cached_extra_ms",
    "post_ast_uncached_extra_ms", "v20_screen_ms", "merge_ms", "unittest_ms",
)


def require(ok: bool, msg: str) -> None:
    if not ok:
        raise SystemExit(f"REJECTED: {msg}")


def load_and_validate_shard(cf: Path, matrix_spec: dict | None) -> tuple[str, dict, dict[str, dict]]:
    with cf.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    expected_ep_ids = {str(i) for i in range(1, 73)}
    require(len(rows) == 72, f"{cf.name}: expected 72 rows, found {len(rows)}")
    ep_ids = {r["episode_id"] for r in rows}
    require(ep_ids == expected_ep_ids, f"{cf.name}: expected unique episode IDs 1..72")

    sid = rows[0]["shard_id"]
    require(cf.name == f"shard_{sid}.csv", f"{cf.name}: filename must match shard_{sid}.csv")
    mf = cf.with_name(f"{cf.stem}_meta.json")
    require(mf.is_file(), f"{sid}: missing metadata file {mf.name}")
    meta = json.loads(mf.read_text(encoding="utf-8"))
    require(meta.get("episodes") == 72 and bool(meta.get("git_version")) and bool(meta.get("python_version")), f"{sid}: incomplete metadata")

    if matrix_spec is not None:
        require(sid in matrix_spec, f"{sid}: unexpected shard ID outside 15-VM matrix")
        runner, osname, archs, conc, cache = matrix_spec[sid]
        require(
            (meta["runner_label"], meta["os_system"], str(meta["concurrency"]), meta["cache_mode"]) == (runner, osname, conc, cache)
            and str(meta["isa"]).lower() in archs,
            f"{sid}: runner/OS/ISA/config mismatch against matrix specification",
        )

    by_ep: dict[str, dict] = {}
    for r in rows:
        for mk in ("shard_id", "runner_label", "os_system", "isa", "cpu_model", "concurrency", "cache_mode"):
            require(str(r[mk]) == str(meta[mk]), f"{sid}: row metadata mismatch on {mk}")
        for tk in TIMING_KEYS:
            val = float(r[tk])
            require(math.isfinite(val) and val >= 0.0, f"{sid}: invalid timing {tk}={r[tk]}")
        by_ep[r["episode_id"]] = r
    return sid, meta, by_ep


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shards-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--single-local", action="store_true", help="Validate a single local diagnostic shard without claiming cross-OS replication")
    args = ap.parse_args()

    csv_files = sorted(args.shards_dir.rglob("shard_*.csv"))
    meta_files = sorted(args.shards_dir.rglob("shard_*_meta.json"))

    if args.single_local:
        require(len(csv_files) == 1 and len(meta_files) == 1, f"--single-local requires exactly 1 shard CSV and 1 meta JSON (found {len(csv_files)}, {len(meta_files)})")
        sid, meta, by_ep = load_and_validate_shard(csv_files[0], None)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        diag = {
            "validation_scope": "single_local_shard_only_cross_platform_unverified",
            "shard_id": sid,
            "episodes_verified": len(by_ep),
            "meta": meta,
        }
        (args.out_dir / "local_single_shard_diagnostic.json").write_text(json.dumps(diag, indent=2), encoding="utf-8")
        print(f"Local single-shard diagnostic passed ({sid}, 72 episodes). Cross-platform 15-VM matrix not yet supplied.")
        return

    mat = expected_matrix()
    require(len(csv_files) == 15 and len(meta_files) == 15, f"Incomplete 15-VM matrix: found {len(csv_files)} CSV and {len(meta_files)} meta files (need 15 of each).")

    by_shard: dict[str, dict[str, dict]] = {}
    metas: list[dict] = []
    all_rows: list[dict] = []
    for cf in csv_files:
        sid, meta, by_ep = load_and_validate_shard(cf, mat)
        require(sid not in by_shard, f"Duplicate shard ID {sid}")
        by_shard[sid] = by_ep
        metas.append(meta)
        for ep_num in range(1, 73):
            all_rows.append(by_ep[str(ep_num)])

    require(set(by_shard.keys()) == set(mat.keys()), "Missing expected matrix shard IDs")

    ref_sid = sorted(by_shard.keys())[0]
    ref_ep = by_shard[ref_sid]
    total_drift = 0
    for sid, ep_map in sorted(by_shard.items()):
        require(set(ep_map.keys()) == set(ref_ep.keys()), f"{sid}: episode ID key mismatch")
        for eid in sorted(ref_ep.keys(), key=int):
            a = tuple(ref_ep[eid][k] for k in DECISION_KEYS)
            b = tuple(ep_map[eid][k] for k in DECISION_KEYS)
            if a != b:
                total_drift += 1
        require(total_drift == 0, f"Cross-OS decision drift detected in {sid}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    with (args.out_dir / "cloud_cross_os_observations.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    by_platform = {}
    for plat in sorted({(r["os_system"], r["isa"]) for r in all_rows}):
        sub = [r for r in all_rows if (r["os_system"], r["isa"]) == plat]
        key = f"{plat[0]}_{plat[1]}"
        lo_vals = sorted(float(r["line_only_ms"]) for r in sub)
        ca_vals = sorted(float(r["post_ast_cached_extra_ms"]) for r in sub)
        ua_vals = sorted(float(r["post_ast_uncached_extra_ms"]) for r in sub)
        ut_vals = sorted(float(r["unittest_ms"]) for r in sub if float(r["unittest_ms"]) > 0)
        by_platform[key] = {
            "observations": len(sub),
            "shards": len({r["shard_id"] for r in sub}),
            "cpu_models": sorted({r["cpu_model"] for r in sub}),
            "line_only_median_ms": round(statistics.median(lo_vals), 3),
            "line_only_p95_ms": round(lo_vals[int(0.95 * (len(lo_vals) - 1))], 3),
            "cached_ast_extra_mean_ms": round(sum(ca_vals) / len(ca_vals), 4),
            "cached_ast_extra_p95_ms": round(ca_vals[int(0.95 * (len(ca_vals) - 1))], 4),
            "uncached_ast_extra_mean_ms": round(sum(ua_vals) / len(ua_vals), 4),
            "unittest_median_ms": round(statistics.median(ut_vals), 3),
        }

    summary = {
        "validation_scope": "complete_15_vm_cross_os_matrix_verified",
        "total_shards": 15,
        "total_observations": 1080,
        "linux_observations": sum(1 for r in all_rows if r["os_system"] == "Linux"),
        "macos_observations": sum(1 for r in all_rows if r["os_system"] == "Darwin"),
        "cross_os_decision_drift": total_drift,
        "by_platform": by_platform,
        "shards": sorted(metas, key=lambda m: m["shard_id"]),
    }
    (args.out_dir / "cloud_cross_os_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("Verified complete 15-VM Cross-OS Summary:", json.dumps({k: v for k, v in summary.items() if k != "shards"}, indent=2))


if __name__ == "__main__":
    main()
