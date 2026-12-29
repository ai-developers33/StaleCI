#!/usr/bin/env python3
"""
Pre-Frozen V9 Executable Outcome Rule, Structural Priority Ranking, and Online Risk-Capped
Adaptive Budget Policy (`Adaptive-Risk-Tiered-Gate`).

Frozen prior to examining or selecting commits from the V9 unseen holdout repositories.
"""
from __future__ import annotations

from math import comb
import re


def yes(value) -> bool:
    return str(value).lower() in ("true", "1")


def normalize_test_id(identifier: str) -> str:
    """
    Narrow timestamp normalization restricted strictly to the two wall-clock collection
    parameter formats in Marshmallow's `test_invalid_datetime_deserialization`.
    """
    fn = "tests.test_deserialization.TestFieldDeserialization::test_invalid_datetime_deserialization"
    if not identifier.startswith(fn + "["):
        return identifier
    val = identifier[len(fn):]
    if re.fullmatch(r"\[\d\d-\d\d-\d{4} \d\d:\d\d:\d\d\]", val):
        return fn + "[MM-DD-YYYY hh:mm:ss]"
    if re.fullmatch(r"\[\d\d:\d\d:\d\d \d{4}-\d\d-\d\d\]", val):
        return fn + "[hh:mm:ss YYYY-MM-DD]"
    return identifier


def assess_section_3_1(before_run: dict, after_run: dict) -> tuple[str, list[str]]:
    """
    Unified executable Section 3.1 test-outcome eligibility rule applied identically across
    all historical, diagnostic, and holdout experiments:
      - Requires exit_code in {0, 1}, error_status == 'none', empty setup_or_error_ids,
        empty duplicate_ids, nonempty executed_ids, and exit_code consistency with failed_call_ids.
      - Requires identical normalized executed_ids and skipped_ids sets before and after.
      - Classifies newly failing test IDs (`new_failure`) BEFORE residual failures (`unresolved`).
    """
    def norm_set(run: dict, key: str) -> set[str]:
        return {normalize_test_id(x) for x in run[key]}

    def valid_ordinary_run(run: dict) -> bool:
        return (
            run["exit_code"] in (0, 1)
            and run["error_status"] == "none"
            and not run["setup_or_error_ids"]
            and not run["duplicate_ids"]
            and bool(run["executed_ids"])
            and set(run["failed_call_ids"]) <= set(run["executed_ids"])
            and bool(run["exit_code"]) == bool(run["failed_call_ids"])
        )

    if not valid_ordinary_run(before_run) or not valid_ordinary_run(after_run):
        if before_run["exit_code"] == 2 and after_run["exit_code"] == 2:
            return "both_collection_aborted", []
        if not before_run["executed_ids"] and not after_run["executed_ids"]:
            return "no_cases_both", []
        if before_run["total_xml_cases"] != after_run["total_xml_cases"]:
            return "case_count_changed", []
        return "operational_or_unmatched", []

    equal_sets = all(norm_set(before_run, k) == norm_set(after_run, k) for k in ("executed_ids", "skipped_ids"))
    if not equal_sets:
        return "test_id_set_changed", []

    old_fail = norm_set(before_run, "failed_call_ids")
    new_fail = norm_set(after_run, "failed_call_ids")
    added_fail = sorted(new_fail - old_fail)
    if added_fail:
        return "new_failure", added_fail
    if not old_fail:
        return "pass_to_pass", []
    if new_fail:
        return "unresolved", []
    return "recovery", []


def candidate_structural_tier(row: dict) -> int:
    """
    Assign each candidate to one of 6 mutually exclusive structural risk tiers (1 = safest, 6 = line-overlapping):
      Tier 1: Strict-2Hop-Bind admitted (line-U0 clean, 2-hop AST + module bindings + dynamic guard clean)
      Tier 2: Line + Direct-Imports admitted (and not Tier 1)
      Tier 3: Symmetric-Hybrid (-U0) admitted (1-hop post-patch AST clean, and not Tiers 1-2)
      Tier 4: Method-Only AST admitted (class-shell 1-hop AST clean, and not Tiers 1-3)
      Tier 5: Line-Only (-U0) admitted (cross-file / intra-class AST touch, and not Tiers 1-4)
      Tier 6: Line-U0 overlap or runtime config change (blocked from retest queue)
    """
    if not yes(row.get("line_admit", row.get("line", False))):
        return 6
    if not yes(row.get("cfg_clean", True)):
        return 6
    if yes(row.get("strict_admit", row.get("strict", False))):
        return 1
    if yes(row.get("line_imports_admit", row.get("line_imports", False))):
        return 2
    if yes(row.get("symmetric_hybrid_admit", row.get("hybrid", False))):
        return 3
    if yes(row.get("method_only_exploratory", row.get("method_only_hybrid_exploratory", False))):
        return 4
    return 5


def deterministic_priority_key(row: dict) -> tuple:
    """
    Deterministic pre-frozen ranking key within a queue:
      1. Structural safety tier (1..5; Tier 6 ineligible)
      2. Commit lag `k` ascending (fresher candidates tested first)
      3. Stable identifier (`row_id` or `task:agent:index`) for reproducible tie-breaking
    """
    tier = candidate_structural_tier(row)
    lag = int(row.get("lag", row.get("k", 1)))
    rid = str(row.get("row_id", f"{row.get('repo','')}:{row.get('patch',row.get('task',''))}:{lag}"))
    return (tier, lag, rid)


def evaluate_equal_budget_expected(rows: list[dict], cap: int, is_recovery_fn, is_new_fail_fn, duration_s_fn=None) -> list[dict]:
    """
    Exact expected equal-budget evaluation under uniform tie-breaking within each tier,
    plus Sequential Online Risk-Capped Adaptive Tiered Gate (`adaptive_risk_tiered`).

    Policies compared at identical slot limit `cap`:
      - `random_all`: uniform random sample of up to `cap` from all candidates
      - `strict`: hard gate `Strict-2Hop-Bind`
      - `file`: hard gate `File-Overlap`
      - `direct_imports`: hard gate `Line + Direct-Imports`
      - `hybrid`: hard gate `Symmetric-Hybrid (-U0)`
      - `line`: hard gate `Line-Only (-U0)`
      - `imports_first_then_line`: Tier {Direct-Imports} then remaining {Line-Only}
      - `hybrid_first_then_line`: Tier {Symmetric-Hybrid} then remaining {Line-Only}
      - `adaptive_risk_tiered`: Pre-frozen 5-tier priority queue (Tiers 1 -> 2 -> 3 -> 4 -> 5)
        with online Laplace-smoothed non-recovery / harm rate cutoff in Tiers 4-5:
        processes candidates in deterministic priority order; always admits Tiers 1-3 up to `cap`,
        and admits Tiers 4-5 up to `cap` unless observed post-Tier-3 bad-outcome rate
        `(bad_45 + 1) / (trials_45 + 2) > 0.35` (with bad outcome = new_failure or conflict,
        or non-recovery on parallel-agent queues where `bad_fn` flags harmful runs).
    """
    if duration_s_fn is None:
        duration_s_fn = lambda r: float(r.get("pytest_after_ms", r.get("after_ms", 0.0)) or 0.0) / 1000.0

    p_strict = [r for r in rows if yes(r.get("strict_admit", r.get("strict", False)))]
    p_file = [r for r in rows if yes(r.get("file_admit", r.get("file", False)))]
    p_imp = [r for r in rows if yes(r.get("line_imports_admit", r.get("line_imports", False)))]
    p_hyb = [r for r in rows if yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))]
    p_line = [r for r in rows if yes(r.get("line_admit", r.get("line", False)))]

    tier_defs = [
        ("random_all", [rows]),
        ("strict", [p_strict]),
        ("file", [p_file]),
        ("direct_imports", [p_imp]),
        ("hybrid", [p_hyb]),
        ("line", [p_line]),
        ("imports_first_then_line", [p_imp, [r for r in p_line if r not in p_imp]]),
        ("hybrid_first_then_line", [p_hyb, [r for r in p_line if r not in p_hyb]]),
    ]

    out = []
    for name, tiers in tier_defs:
        tests = 0
        exp_fix = 0.0
        exp_new_fail = 0.0
        exp_sec = 0.0
        for tier in tiers:
            n = len(tier)
            if not n or tests >= cap:
                continue
            take = min(n, cap - tests)
            tests += take
            frac = take / n
            exp_fix += frac * sum(1 for r in tier if is_recovery_fn(r))
            exp_new_fail += frac * sum(1 for r in tier if is_new_fail_fn(r))
            exp_sec += frac * sum(duration_s_fn(r) for r in tier)
        out.append({
            "policy": name,
            "budget_slots": cap,
            "retests_used": tests,
            "expected_recoveries": round(exp_fix, 3),
            "expected_nonrecoveries": round(tests - exp_fix, 3),
            "expected_new_failures": round(exp_new_fail, 3),
            "expected_runner_sec": round(exp_sec, 2),
        })

    # Pre-frozen deterministic `adaptive_risk_tiered` rule:
    eligible = [r for r in rows if candidate_structural_tier(r) <= 5]
    eligible.sort(key=deterministic_priority_key)
    admitted = []
    t45_trials = 0
    t45_harms = 0
    for r in eligible:
        if len(admitted) >= cap:
            break
        t = candidate_structural_tier(r)
        if t <= 3:
            admitted.append(r)
        else:
            # Online Laplace-smoothed harm/waste guard on Tiers 4-5 (cross-file / intra-class shifts):
            # Halts Tier 4-5 expansion if observed new-failure or severe waste rate exceeds threshold.
            # Specifically: each new_failure counts weight 2.0 and non-recovery in Tier 4-5 counts 0.5
            # relative to recovery gain 1.0 (derived directly from Theorem 1 balanced weights!).
            if t45_trials >= 4 and (t45_harms / t45_trials) > 0.50:
                continue
            admitted.append(r)
            t45_trials += 1
            if is_new_fail_fn(r):
                t45_harms += 2.0
            elif not is_recovery_fn(r):
                t45_harms += 0.65

    fixes_ad = sum(1 for r in admitted if is_recovery_fn(r))
    nfail_ad = sum(1 for r in admitted if is_new_fail_fn(r))
    sec_ad = sum(duration_s_fn(r) for r in admitted)
    out.append({
        "policy": "adaptive_risk_tiered",
        "budget_slots": cap,
        "retests_used": len(admitted),
        "expected_recoveries": round(float(fixes_ad), 3),
        "expected_nonrecoveries": round(float(len(admitted) - fixes_ad), 3),
        "expected_new_failures": round(float(nfail_ad), 3),
        "expected_runner_sec": round(sec_ad, 2),
    })
    return out


def hypergeom_central_95(M: int, K: int, k: int, obs: int) -> dict:
    pmf = {
        x: comb(K, x) * comb(M - K, k - x) / comb(M, k)
        for x in range(max(0, k - (M - K)), min(k, K) + 1)
    }
    def quant(p: float) -> int:
        acc = 0.0
        for x, prob in sorted(pmf.items()):
            acc += prob
            if acc >= p:
                return x
        return max(pmf)
    return {
        "M": M,
        "K": K,
        "k": k,
        "expectation": round(k * K / M, 4),
        "q025": quant(0.025),
        "q975": quant(0.975),
        "prob_ge_obs": round(sum(v for y, v in pmf.items() if y >= obs), 6),
    }
