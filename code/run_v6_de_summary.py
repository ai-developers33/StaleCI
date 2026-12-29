#!/usr/bin/env python3
"""Complete Parts D and E and write full `analysis/v6_reconciliation_summary.json`."""
from __future__ import annotations

import csv
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

sys.dont_write_bytecode = True
CODE_DIR = Path(__file__).resolve().parent
ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

import gate
import v6_finish_parts_cde as v6f
import v6_reconcile_and_imports as v6r

RESULTS_DIR = ROOT / "results"
ANALYSIS_DIR = ROOT / "analysis"


def main() -> None:
    t0 = time.perf_counter()
    v6r.verify_pre_frozen_hashes()

    # Patch line 260 bug: ensure `srepo.mkdir()` inside `run_part_d_fast_enriched`
    orig_tempdir = tempfile.TemporaryDirectory

    class AutoSubdirTemp:
        def __init__(self, *a, **kw):
            self._td = orig_tempdir(*a, **kw)

        def __enter__(self):
            p = self._td.__enter__()
            (Path(p) / "srepo").mkdir(exist_ok=True)
            return p

        def __exit__(self, *exc):
            return self._td.__exit__(*exc)

    v6f.tempfile.TemporaryDirectory = AutoSubdirTemp

    s_a = v6r.run_part_a_line_imports_and_tables()
    s_b = v6r.run_part_b_paired_60_diagnostic()

    # Read already-completed 3,006-row enhanced incremental latency CSV from Part C
    inc_rows = list(csv.DictReader((RESULTS_DIR / "incremental_screening_latency_v6.csv").open()))
    assert len(inc_rows) == 3006
    a_df = pd.read_csv(RESULTS_DIR / "agents.csv", keep_default_na=False)
    main_df = a_df[(a_df.family == "agent") & (a_df.k > 0)]
    skipped = main_df[(main_df.line == 1) & (main_df.hybrid == 0)]
    total_saved_ms = float(pd.to_numeric(skipped["merge_ms"]).sum() + pd.to_numeric(skipped["after_ms"]).sum())
    breakeven_ms = total_saved_ms / len(main_df)

    def stat_col(col: str) -> dict:
        vals = sorted(float(r[col]) for r in inc_rows)
        return {
            "mean_ms": round(sum(vals) / len(vals), 4),
            "median_ms": round(statistics.median(vals), 4),
            "p95_ms": round(vals[int(0.95 * (len(vals) - 1))], 4),
            "total_sec": round(sum(vals) / 1000.0, 3),
        }

    stats_c = {
        col: stat_col(col)
        for col in [
            "line_only_ms",
            "direct_imports_extra_ms",
            "direct_imports_shortcircuit_extra_ms",
            "post_ast_uncond_extra_ms",
            "post_ast_shortcircuit_extra_ms",
            "post_ast_cached_uncond_extra_ms",
            "post_ast_cached_shortcircuit_extra_ms",
        ]
    }
    s_c = {
        "skipped_doomed_trials_vs_line_only": 300,
        "recorded_saved_merge_plus_test_sec": round(total_saved_ms / 1000.0, 3),
        "breakeven_extra_ms_per_opportunity": round(breakeven_ms, 3),
        "same_worker_6x_3006": stats_c,
        "net_saved_sec_direct_imports_shortcircuit": round(total_saved_ms / 1000.0 - stats_c["direct_imports_shortcircuit_extra_ms"]["total_sec"], 3),
        "net_saved_sec_post_ast_cached_shortcircuit": round(total_saved_ms / 1000.0 - stats_c["post_ast_cached_shortcircuit_extra_ms"]["total_sec"], 3),
        "net_saved_sec_post_ast_uncached_shortcircuit": round(total_saved_ms / 1000.0 - stats_c["post_ast_shortcircuit_extra_ms"]["total_sec"], 3),
    }

    s_d = v6f.run_part_d_fast_enriched()
    s_e = v6f.run_part_e_safe()
    v6r.verify_pre_frozen_hashes()

    out = {
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "part_a_line_imports_and_tables": s_a,
        "part_b_paired_60_diagnostic": s_b,
        "part_c_incremental_latency": s_c,
        "part_d_oss_v6_and_row_reconciliation": s_d,
        "part_e_untouched_holdout": s_e,
    }
    dest = ANALYSIS_DIR / "v6_reconciliation_summary.json"
    dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"ALL V6 RECONCILIATIONS COMPLETED IN {out['elapsed_sec']}s -> {dest}", flush=True)


if __name__ == "__main__":
    main()
