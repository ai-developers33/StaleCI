#!/usr/bin/env python3
"""
Pre-Frozen V10 Nested Structural Ranking, Pre-Test Cost-Rate Time Scheduler (`w_T / d_base`),
and Heuristic Tier 4-5 Spillover Stopping Module (`frozen_adaptive_v10.py`).

Locked prior to cloning, inspecting, or selecting any commits in the V10 unseen multi-module
open-source holdout packages.

Erratum & Design Notes Relative to `frozen_adaptive_v9.py` (preserved unmodified for provenance):
  1. Nested Structural Tiers (`T1 subset T1..T2 subset T1..T3 subset T1..T4 subset T1..T5`):
     In V9, `candidate_structural_tier` checked `line_imports_admit` (Tier 2) before
     `symmetric_hybrid_admit` (Tier 3), which placed single-file / intra-file 1-hop AST-dirty
     candidates into Tier 2 whenever no external module was imported. V10 enforces strict nesting:
       - Tier 1 (`Strict-2Hop-Bind`): `strict_admit == True`
       - Tier 2 (`Sym-Hybrid & Direct-Imports`): `symmetric_hybrid_admit and line_imports_admit` (not T1)
       - Tier 3 (`Sym-Hybrid Cross-Import Clean`): `symmetric_hybrid_admit and not line_imports_admit`
       - Tier 4 (`Method-Only Class-Shell Clean`): `method_only_exploratory and not symmetric_hybrid_admit`
       - Tier 5 (`Line-Only 1-Hop AST Dirty Spillover`): `line_admit and cfg_clean` (not T1..T4)
       - Tier 6 (`Ineligible`): `not line_admit or not cfg_clean`
  2. Consistent Heuristic Stopping Specification (Docstring == Executable Rule):
     V9's docstring mentioned a Laplace-smoothed `0.35` formula while its code executed an
     unsmoothed 4-trial `0.50` heuristic cutoff with charges `2.0` (`new_failure`) and `0.65`
     (other non-recoveries). V10 documents and executes that exact heuristic rule consistently:
       - Tiers 1..3 are always eligible when budget remains and never increment spillover counters.
       - Spillover Tiers 4..5 increment `t45_trials += 1` and accumulate heuristic penalty
         `+2.00` on `new_failure`, `+0.65` on non-recovery, and `+0.00` on `recovery`.
       - When `stop_enabled=True`, once `t45_trials >= 4` and `(t45_penalty / t45_trials) > 0.50`
         (strictly greater than `0.50`), subsequent Tier 4..5 candidates are skipped while any
         remaining Tier 1..3 candidates remain eligible.
       - Comparing `stop_enabled=True` (`v10_adaptive_stopped`) against `stop_enabled=False`
         (`v10_ranking_only`) on the identical ranked order isolates the exact marginal effect of
         stopping from the effect of 5-tier priority ranking.
  3. Dual Pre-Declared Resource Modes (`slot` vs. `time` via Smith's `w_T / d_base` Rule):
     - Under a retest-slot budget `B_slot`, `v10_ranking_only` and `v10_adaptive_stopped` order
       eligible (`T <= 5`) candidates by `(tier, lag, row_id)`, compared directly against
       `strict_first_lag_id` (`(tier != 1, lag, row_id)`).
     - Under a serial execution-time budget `B_sec` (evaluated in integer `0.01 ms` units with
       no lookahead skipping on overrun), `v10_costrate_stopped` and `v10_costrate_ranking` rank
       eligible candidates by descending expected structural value per pre-test base-suite second:
           score(c) = (TIER_PRIOR_WEIGHT[tier] / (1.0 + 0.03 * max(0, lag - 1))) / max(0.05, d_base_sec)
       where `d_base_sec` is observable on base commit `B` before any tip test on `H` or `H + P`.
"""
from __future__ import annotations

import numpy as np
import frozen_adaptive_v9 as fa9

yes = fa9.yes
normalize_test_id = fa9.normalize_test_id
assess_section_3_1 = fa9.assess_section_3_1

TIER_PRIOR_WEIGHT: dict[int, float] = {
    1: 1.00,
    2: 0.95,
    3: 0.90,
    4: 0.78,
    5: 0.65,
    6: 0.00,
}

STOP_MIN_TRIALS: int = 4
STOP_MEAN_PENALTY_THRESHOLD: float = 0.50
PENALTY_NEW_FAILURE: float = 2.00
PENALTY_NON_RECOVERY: float = 0.65


def is_ordinary_pretest_run(run: dict) -> bool:
    """
    Online pre-patch observability check on tip `H` alone (uses ZERO post-patch `H + P` info).
    True iff `H` completed an ordinary pytest run with exit code in {0, 1}, nonempty executed IDs,
    and zero setup/collection/duplicate errors.
    """
    return (
        run["exit_code"] in (0, 1)
        and run["error_status"] == "none"
        and not run["setup_or_error_ids"]
        and not run["duplicate_ids"]
        and bool(run["executed_ids"])
        and set(run["failed_call_ids"]) <= set(run["executed_ids"])
        and bool(run["exit_code"]) == bool(run["failed_call_ids"])
    )


def nested_structural_tier(row: dict) -> int:
    """
    Strictly nested 6-level structural tier assignment (`T1 subset ... subset T5`, `T6` ineligible).
    """
    line_ok = yes(row.get("line_admit", row.get("line_only_admit", row.get("line", False))))
    cfg_ok = yes(row.get("cfg_clean", True))
    if not line_ok or not cfg_ok:
        return 6
    if yes(row.get("strict_admit", row.get("strict", False))):
        return 1
    hyb_ok = yes(row.get("symmetric_hybrid_admit", row.get("hybrid", False)))
    imp_ok = yes(row.get("line_imports_admit", row.get("line_imports", False)))
    if hyb_ok and imp_ok:
        return 2
    if hyb_ok:
        return 3
    meth_ok = yes(row.get("method_only_exploratory", row.get("method_only_hybrid_exploratory", False)))
    if meth_ok:
        return 4
    return 5


def lag_discount(lag: int) -> float:
    return 1.0 / (1.0 + 0.03 * max(0, int(lag) - 1))


def base_duration_sec(row: dict) -> float:
    """
    Strictly pre-test observable base-commit suite duration `d_base` in seconds (measured on `B`),
    with a `0.05 s` floor to prevent division instability on micro-suites.
    """
    ms = float(row.get("base_pytest_ms", row.get("before_ms", 50.0)) or 50.0)
    return max(0.05, ms / 1000.0)


def after_duration_sec(row: dict) -> float:
    """
    Actual post-application test duration charged when a candidate is executed on `H + P`.
    """
    ms = float(row.get("pytest_after_ms", row.get("after_ms", 0.0)) or 0.0)
    return max(0.0, ms / 1000.0)


def slot_priority_key(row: dict) -> tuple:
    t = nested_structural_tier(row)
    lag = int(row.get("lag", row.get("k", 1)))
    rid = str(row.get("row_id", ""))
    return (t, lag, rid)


def strict_first_lag_id_key(row: dict) -> tuple:
    t = nested_structural_tier(row)
    not_strict = 0 if t == 1 else (1 if t <= 5 else 2)
    lag = int(row.get("lag", row.get("k", 1)))
    rid = str(row.get("row_id", ""))
    return (not_strict, lag, rid)


def costrate_priority_key(row: dict) -> tuple:
    t = nested_structural_tier(row)
    lag = int(row.get("lag", row.get("k", 1)))
    rid = str(row.get("row_id", ""))
    rate = (TIER_PRIOR_WEIGHT[t] * lag_discount(lag)) / base_duration_sec(row)
    return (-round(rate, 8), t, lag, rid)


def strict_first_costrate_key(row: dict) -> tuple:
    t = nested_structural_tier(row)
    lag = int(row.get("lag", row.get("k", 1)))
    rid = str(row.get("row_id", ""))
    w = 1.00 if t == 1 else (0.75 if t <= 5 else 0.0)
    rate = (w * lag_discount(lag)) / base_duration_sec(row)
    return (-round(rate, 8), 0 if t == 1 else 1, lag, rid)


def run_ordered_slot_schedule(
    ordered_eligible: list[dict],
    slot_cap: int,
    is_recovery_fn,
    is_new_fail_fn,
    stop_enabled: bool,
) -> dict:
    """
    Execute an ordered list of eligible (`tier <= 5`) candidates up to `slot_cap` retests,
    optionally applying the heuristic Tier 4-5 spillover stop rule.
    """
    tested = []
    t45_trials = 0
    t45_penalty = 0.0
    stopped_t45 = False

    for r in ordered_eligible:
        if len(tested) >= slot_cap:
            break
        t = nested_structural_tier(r)
        if t > 5:
            continue
        if t in (4, 5) and stop_enabled and t45_trials >= STOP_MIN_TRIALS and (t45_penalty / t45_trials) > STOP_MEAN_PENALTY_THRESHOLD:
            stopped_t45 = True
            continue
        tested.append(r)
        if t in (4, 5):
            t45_trials += 1
            if is_new_fail_fn(r):
                t45_penalty += PENALTY_NEW_FAILURE
            elif not is_recovery_fn(r):
                t45_penalty += PENALTY_NON_RECOVERY

    rec = sum(1 for r in tested if is_recovery_fn(r))
    harm = sum(1 for r in tested if is_new_fail_fn(r))
    sec = sum(after_duration_sec(r) for r in tested)
    return {
        "retests_used": len(tested),
        "expected_recoveries": round(float(rec), 4),
        "expected_nonrecoveries": round(float(len(tested) - rec), 4),
        "expected_new_failures": round(float(harm), 4),
        "expected_runner_sec": round(sec, 3),
        "t45_trials": t45_trials,
        "stopped_t45": int(stopped_t45),
    }


def evaluate_slot_budget_suite(rows: list[dict], slot_cap: int, is_recovery_fn, is_new_fail_fn) -> list[dict]:
    """
    Compare deterministic V10 schedulers (with & without stopping, plus deterministic Strict-First)
    against expected uniform-tie baselines at identical slot capacity `slot_cap`.
    """
    eligible = [r for r in rows if nested_structural_tier(r) <= 5]

    ord_v10 = sorted(eligible, key=slot_priority_key)
    ord_strict_lag = sorted(eligible, key=strict_first_lag_id_key)
    ord_costrate = sorted(eligible, key=costrate_priority_key)

    res = []
    for pname, ordered, stop_flag in [
        ("v10_adaptive_stopped", ord_v10, True),
        ("v10_ranking_only", ord_v10, False),
        ("strict_first_lag_id", ord_strict_lag, False),
        ("v10_costrate_stopped", ord_costrate, True),
        ("v10_costrate_ranking", ord_costrate, False),
    ]:
        m = run_ordered_slot_schedule(ordered, slot_cap, is_recovery_fn, is_new_fail_fn, stop_enabled=stop_flag)
        res.append({"policy": pname, "budget_slots": slot_cap, **m})

    # Uniform-within-block expectations for random/block comparators
    p_strict = [r for r in rows if yes(r.get("strict_admit", r.get("strict", False))) and nested_structural_tier(r) <= 5]
    p_file = [r for r in rows if yes(r.get("file_admit", r.get("file", False))) and yes(r.get("cfg_clean", True))]
    p_imp = [r for r in rows if yes(r.get("line_imports_admit", r.get("line_imports", False))) and nested_structural_tier(r) <= 5]
    p_hyb = [r for r in rows if yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False))) and nested_structural_tier(r) <= 5]
    p_line = eligible

    block_defs = [
        ("random_all", [rows]),
        ("strict_hard", [p_strict]),
        ("file_hard", [p_file]),
        ("direct_imports_hard", [p_imp]),
        ("hybrid_hard", [p_hyb]),
        ("line_only", [p_line]),
        ("strict_first_uniform", [p_strict, [r for r in p_line if r not in p_strict]]),
        ("imports_first_then_line", [p_imp, [r for r in p_line if r not in p_imp]]),
        ("hybrid_first_then_line", [p_hyb, [r for r in p_line if r not in p_hyb]]),
    ]
    for pname, blocks in block_defs:
        tests = 0
        exp_rec = 0.0
        exp_harm = 0.0
        exp_sec = 0.0
        for blk in blocks:
            n = len(blk)
            if not n or tests >= slot_cap:
                continue
            take = min(n, slot_cap - tests)
            tests += take
            frac = take / n
            exp_rec += frac * sum(1 for r in blk if is_recovery_fn(r))
            exp_harm += frac * sum(1 for r in blk if is_new_fail_fn(r))
            exp_sec += frac * sum(after_duration_sec(r) for r in blk)
        res.append({
            "policy": pname,
            "budget_slots": slot_cap,
            "retests_used": tests,
            "expected_recoveries": round(exp_rec, 4),
            "expected_nonrecoveries": round(tests - exp_rec, 4),
            "expected_new_failures": round(exp_harm, 4),
            "expected_runner_sec": round(exp_sec, 3),
            "t45_trials": -1,
            "stopped_t45": 0,
        })
    return res


def run_serial_time_schedule(
    ordered_eligible: list[dict],
    budget_units_01ms: int,
    is_recovery_fn,
    is_new_fail_fn,
    stop_enabled: bool,
) -> dict:
    """
    Serial execution-time replay up to `budget_units_01ms` (integer 0.01 ms units).
    Matches the reviewer's exact serial protocol: accumulate actual post-test time in queue order
    until the next candidate's completion would exceed the deadline (no lookahead skipping on overrun;
    skipping occurs strictly BEFORE execution when `stop_enabled` has already tripped the Tier 4-5 stop).
    """
    elapsed = 0
    tested = 0
    rec = 0
    harm = 0
    t45_trials = 0
    t45_penalty = 0.0
    stopped_t45 = False

    for r in ordered_eligible:
        t = nested_structural_tier(r)
        if t > 5:
            continue
        if t in (4, 5) and stop_enabled and t45_trials >= STOP_MIN_TRIALS and (t45_penalty / t45_trials) > STOP_MEAN_PENALTY_THRESHOLD:
            stopped_t45 = True
            continue
        dur_u = round(after_duration_sec(r) * 100000)
        if elapsed + dur_u > budget_units_01ms:
            break
        elapsed += dur_u
        tested += 1
        is_rec = bool(is_recovery_fn(r))
        is_hm = bool(is_new_fail_fn(r))
        if is_rec:
            rec += 1
        if is_hm:
            harm += 1
        if t in (4, 5):
            t45_trials += 1
            if is_hm:
                t45_penalty += PENALTY_NEW_FAILURE
            elif not is_rec:
                t45_penalty += PENALTY_NON_RECOVERY

    return {
        "mean_tests": float(tested),
        "mean_fixes": float(rec),
        "mean_new_failures": float(harm),
        "mean_elapsed_sec": round(elapsed / 100000.0, 3),
        "stopped_rate": float(int(stopped_t45)),
        "q025_fixes": float(rec),
        "q975_fixes": float(rec),
    }


def evaluate_serial_time_budget_suite(
    rows: list[dict],
    budgets_sec: list[float],
    is_recovery_fn,
    is_new_fail_fn,
    n_perm: int = 5000,
    seed: int = 61026,
) -> list[dict]:
    """
    Evaluate deterministic cost-rate & slot-order policies plus Monte Carlo random-tie comparators
    under identical serial wall-clock execution-time budgets (in seconds).
    """
    eligible = [r for r in rows if nested_structural_tier(r) <= 5]
    out = []
    if not eligible:
        return out

    det_orders = [
        ("v10_costrate_stopped", sorted(eligible, key=costrate_priority_key), True),
        ("v10_costrate_ranking", sorted(eligible, key=costrate_priority_key), False),
        ("strict_first_costrate", sorted(eligible, key=strict_first_costrate_key), False),
        ("v10_slot_order_stopped", sorted(eligible, key=slot_priority_key), True),
        ("v10_slot_order_ranking", sorted(eligible, key=slot_priority_key), False),
        ("strict_first_lag_id", sorted(eligible, key=strict_first_lag_id_key), False),
    ]

    for b_sec in budgets_sec:
        b_u = round(b_sec * 100000)
        for pname, order_list, stop_flag in det_orders:
            m = run_serial_time_schedule(order_list, b_u, is_recovery_fn, is_new_fail_fn, stop_enabled=stop_flag)
            out.append({"budget_sec": b_sec, "policy": pname, "orders": 1, **m})

    # Vectorized Monte Carlo permutations for uniform random-tie baselines (`line_only`, `imports_first`, `strict_first_uniform`)
    secs_u = np.array([round(after_duration_sec(r) * 100000) for r in eligible], dtype=np.int64)
    hits = np.array([int(bool(is_recovery_fn(r))) for r in eligible], dtype=np.int32)
    harms = np.array([int(bool(is_new_fail_fn(r))) for r in eligible], dtype=np.int32)
    imp_pen = np.array([0 if yes(r.get("line_imports_admit", r.get("line_imports", False))) else 1 for r in eligible], dtype=np.float64)
    str_pen = np.array([0 if nested_structural_tier(r) == 1 else 1 for r in eligible], dtype=np.float64)
    hyb_pen = np.array([0 if nested_structural_tier(r) <= 3 else 1 for r in eligible], dtype=np.float64)

    rng = np.random.default_rng(seed)
    for pname, block_offset in [
        ("line_only_random", None),
        ("imports_first_random", imp_pen),
        ("hybrid_first_random", hyb_pen),
        ("strict_first_random", str_pen),
    ]:
        z = rng.random((n_perm, len(eligible)))
        if block_offset is not None:
            z = z + block_offset[None, :] * 2.0
        ix = np.argsort(z, axis=1)
        cum_t = np.cumsum(secs_u[ix], axis=1)
        h_ord = hits[ix]
        hm_ord = harms[ix]
        for b_sec in budgets_sec:
            b_u = round(b_sec * 100000)
            done = cum_t <= b_u
            fx = (done * h_ord).sum(axis=1)
            nf = (done * hm_ord).sum(axis=1)
            nt = done.sum(axis=1)
            # Elapsed time is last `cum_t` where `done` is True
            el_u = np.where(done, cum_t, 0).max(axis=1)
            out.append({
                "budget_sec": b_sec,
                "policy": pname,
                "orders": n_perm,
                "mean_tests": round(float(nt.mean()), 3),
                "mean_fixes": round(float(fx.mean()), 3),
                "mean_new_failures": round(float(nf.mean()), 3),
                "mean_elapsed_sec": round(float(el_u.mean() / 100000.0), 3),
                "stopped_rate": 0.0,
                "q025_fixes": round(float(np.quantile(fx, 0.025)), 3),
                "q975_fixes": round(float(np.quantile(fx, 0.975)), 3),
            })
    return out
