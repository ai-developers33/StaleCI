#!/usr/bin/env python3
"""
Pre-Frozen V18 Policies Module (`code/frozen_v18_policies.py`).

Tuned exclusively on V6-V10 development repositories (20 packages) and locked by SHA-256 in
`analysis/v18_frozen_protocol.json` BEFORE cloning, inspecting, or executing tests on any of
the four fresh V18 unseen open-source Python packages (Holdout Cohort B):
  1. `Kozea/cssselect2` (`cssselect2`, `tests`)
  2. `pyparsing/pyparsing` (`pyparsing`, `tests`)
  3. `pytoolz/toolz` (`toolz`, `toolz/tests`)
  4. `Textualize/rich` (`rich`, `tests`)

Implements the four pre-declared V18 policies using strictly pre-test observable signals:
  1. Short-Budget Adaptive One-Pass Scheduler (`budget_adaptive_one_pass`):
     - At `budget_sec >= 180.0`, delegates verbatim to `one_pass_then_shortest` (100% identical).
     - At `budget_sec < 180.0`, reserves `0.50 * budget_sec` in predicted base duration `d_base`
       for fastest Round-1 distinct-patch seeds (`(d_base, k, row_id)` order, always admitting
       at least 1 seed when non-empty), then drains all remaining candidates (unselected slower
       seeds + additional lags) strictly by `Shortest-First` (`(d_base, k, row_id)`).
  2. Adaptive Risk-Based Screening (`adaptive_selective_hybrid_admit` and
     `screen_adaptive_selective_hybrid_with_timing`):
     - Requires `Line-Only (-U0)` and `M_cfg(B, H) == empty`.
     - Stage 1 (`Direct-Imports` Fast-Path): If no Python module directly imported by a patched
       file changed on `B -> H` (`line_imports_admit == True`), admit immediately without invoking
       full-package AST dependency analysis.
     - Stage 2 (Selective AST Dependency Analysis): Only when `Direct-Imports` flags a modified
       imported module (`line_imports_admit == False`), invoke 1-hop post-patch AST dependency
       analysis (`gate.structure['post']` / `symmetric_hybrid_admit`) to rescue benign edits in
       imported modules while blocking 1-hop cross-module caller-callee collisions.
  3. Simplified Two-Tier Risk-Aware Cost-Rate Scheduler (`two_tier_risk_costrate` and
     paired stop ablation `two_tier_risk_costrate_stopped`):
     - Uses predicted base duration `d_base = max(0.05 s, base_ms / 1000)`, binary dependency
       risk from `Adaptive-Selective-Hybrid` (`Tier 1 low-risk` weight `1.00` when admitted by
       `Adaptive-Selective-Hybrid`; `Tier 2 high-risk spillover` weight `0.65` when `Line-Only`
       and config-clean but rejected by `Adaptive-Selective-Hybrid`), and patch age discount
       `delta(k) = 1 / (1 + 0.03 * max(0, k - 1))`:
           score_2T(c) = (w_risk(c) * delta(k)) / d_base(c).
  4. Pre-Execution Collision-Aware One-Pass Scheduler (`collision_aware_one_pass`):
     - Gates eligible candidates through `Adaptive-Selective-Hybrid` BEFORE automated execution:
       low-risk candidates enter the mainline `budget_adaptive_one_pass` queue, while high-risk
       spillover candidates are deferred to an explicit `isolated_validation_queue` (ordered by
       `budget_adaptive_one_pass`) so mainline execution targets zero admitted cross-module
       regressions while quantifying exact mainline recovery retention and deferred recoveries.
"""
from __future__ import annotations

import time
from collections import Counter
from pathlib import Path

import numpy as np

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v15_onepass_holdout as fv15
import gate

V18_FRESH_UNSEEN_SPECS: dict[str, dict] = {
    "Kozea/cssselect2": {
        "url": "https://github.com/Kozea/cssselect2.git",
        "slug": "cssselect2",
        "pkg_rel": "cssselect2",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "pyparsing/pyparsing": {
        "url": "https://github.com/pyparsing/pyparsing.git",
        "slug": "pyparsing",
        "pkg_rel": "pyparsing",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "pytoolz/toolz": {
        "url": "https://github.com/pytoolz/toolz.git",
        "slug": "toolz",
        "pkg_rel": "toolz",
        "test_rel": "toolz/tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "Textualize/rich": {
        "url": "https://github.com/Textualize/rich.git",
        "slug": "rich",
        "pkg_rel": "rich",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
}

SHORT_BUDGET_CUTOFF_SEC: float = 180.0
SHORT_BUDGET_COVERAGE_FRACTION: float = 0.50
TWO_TIER_WEIGHT_LOW_RISK: float = 1.00
TWO_TIER_WEIGHT_HIGH_RISK: float = 0.65
FIXED_BUDGETS_SEC: tuple[int, ...] = (30, 60, 120, 180, 300, 480)

PREFROZEN_V18_POLICIES: tuple[str, ...] = (
    "shortest_first",
    "five_tier_costrate",
    "two_tier_risk_costrate",
    "two_tier_risk_costrate_stopped",
    "one_pass_then_shortest",
    "budget_adaptive_one_pass",
    "collision_aware_one_pass",
    "hard_hybrid_one_pass",
    "hard_direct_imports_one_pass",
    "round_robin_costrate",
    "strict_first_no_duration",
)


def base_sec(r: dict) -> float:
    ms = float(r.get("sched_base_ms", r.get("true_base_ms", r.get("base_pytest_ms", 50.0))) or 50.0)
    return max(0.05, ms / 1000.0)


def post_ticks(r: dict) -> int:
    if "post_ticks" in r:
        return int(r["post_ticks"])
    ms = float(r.get("pytest_after_ms", 0.0) or 0.0)
    return round((ms / 1000.0) * 100000)


def is_line_cfg_eligible(row: dict) -> bool:
    if "tier" in row:
        return int(row["tier"]) <= 5
    return int(fa10.nested_structural_tier(row)) <= 5


# --- Policy 2: Adaptive Risk-Based Screening (`Adaptive-Selective-Hybrid`) ---

def adaptive_selective_hybrid_admit(row: dict) -> bool:
    """
    Evaluate pre-frozen `Adaptive-Selective-Hybrid` admission on a candidate record:
      1. Reject if `Line-Only (-U0)` or `M_cfg` fails.
      2. Stage-1 Fast-Path: Admit immediately if `Direct-Imports` is clean (`line_imports_admit`).
      3. Stage-2 Selective AST: When `Direct-Imports` flags a modified imported module, invoke
         1-hop post-patch AST dependency analysis (`symmetric_hybrid_admit` / `post_1hop_admit`)
         and admit iff 1-hop post-patch callees are disjoint from modified symbols.
    """
    line_ok = fa10.yes(row.get("line_admit", row.get("line_only_admit", row.get("line", False))))
    cfg_ok = fa10.yes(row.get("cfg_clean", True))
    if not line_ok or not cfg_ok:
        return False
    imp_ok = fa10.yes(row.get("line_imports_admit", row.get("line_imports", False)))
    if imp_ok:
        return True
    if "symmetric_hybrid_admit" in row or "hybrid" in row:
        return fa10.yes(row.get("symmetric_hybrid_admit", row.get("hybrid", False)))
    return fa10.yes(row.get("post_1hop_admit", row.get("post", False)))


def screen_adaptive_selective_hybrid_with_timing(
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
    Execute live two-stage `Adaptive-Selective-Hybrid` screening with decomposed nanosecond timing,
    skipping Stage-2 AST completely whenever Stage-0 (`Line-Only`/`Config`) rejects or Stage-1
    (`Direct-Imports`) admits via the fast path.
    """
    t0 = time.perf_counter_ns()
    lp0 = gate.hunks(gate.diff(root, b_sha, p_sha, 0))
    lh0 = gate.hunks(gate.diff(root, b_sha, h_sha, 0))
    h0 = not bool(lp0 & lh0)
    cfg_blocked = fp6.has_runtime_non_py_artifact(changed_non_py or set())
    line_ok = bool(h0 and not cfg_blocked)
    t1 = time.perf_counter_ns()

    if not line_ok:
        line_ms = (t1 - t0) / 1e6
        return (
            {
                "adaptive_selective_hybrid": False,
                "stage": "rejected_line_or_cfg",
                "ast_invoked": False,
                "line_ok": False,
                "direct_imports_ok": False,
                "stage2_post_ast_ok": False,
            },
            {
                "line_only_ms": round(line_ms, 4),
                "stage1_imports_ms": 0.0,
                "stage2_ast_ms": 0.0,
                "total_selective_ms": round(line_ms, 4),
            },
        )

    t2_start = time.perf_counter_ns()
    imp_ok = fp6.direct_imports_clean(base_py, patched_py, tip_py)
    t2_end = time.perf_counter_ns()

    if imp_ok:
        line_ms = (t1 - t0) / 1e6
        imp_ms = (t2_end - t2_start) / 1e6
        return (
            {
                "adaptive_selective_hybrid": True,
                "stage": "admitted_stage1_direct_imports_fastpath",
                "ast_invoked": False,
                "line_ok": True,
                "direct_imports_ok": True,
                "stage2_post_ast_ok": True,
            },
            {
                "line_only_ms": round(line_ms, 4),
                "stage1_imports_ms": round(imp_ms, 4),
                "stage2_ast_ms": 0.0,
                "total_selective_ms": round(line_ms + imp_ms, 4),
            },
        )

    t3_start = time.perf_counter_ns()
    st = gate.structure(base_py, patched_py, tip_py, cache=False)
    t3_end = time.perf_counter_ns()
    post_ok = bool(st["post"])
    line_ms = (t1 - t0) / 1e6
    imp_ms = (t2_end - t2_start) / 1e6
    ast_ms = (t3_end - t3_start) / 1e6
    return (
        {
            "adaptive_selective_hybrid": post_ok,
            "stage": "admitted_stage2_selective_ast" if post_ok else "rejected_stage2_selective_ast",
            "ast_invoked": True,
            "line_ok": True,
            "direct_imports_ok": False,
            "stage2_post_ast_ok": post_ok,
        },
        {
            "line_only_ms": round(line_ms, 4),
            "stage1_imports_ms": round(imp_ms, 4),
            "stage2_ast_ms": round(ast_ms, 4),
            "total_selective_ms": round(line_ms + imp_ms + ast_ms, 4),
        },
    )


# --- Policy 3: Simplified Two-Tier Risk-Aware Cost-Rate (`two_tier_risk_costrate`) ---

def two_tier_risk_level(row: dict) -> int:
    """
    Simplified 2-tier dependency risk classification:
      - Tier 1 (low risk, weight 1.00): eligible and `adaptive_selective_hybrid_admit(row) == True`
      - Tier 2 (high risk spillover, weight 0.65): eligible (`Line-Only` + `cfg_clean`) but rejected by `Adaptive-Selective-Hybrid`
      - Tier 3 (ineligible, weight 0.00): `Line-Only` or `cfg_clean` failed
    """
    if not is_line_cfg_eligible(row):
        return 3
    return 1 if adaptive_selective_hybrid_admit(row) else 2


def short_key(r: dict) -> tuple:
    return (base_sec(r), int(r["lag"]), str(r["row_id"]))


def two_tier_risk_costrate_key(r: dict) -> tuple:
    rt = two_tier_risk_level(r)
    w = TWO_TIER_WEIGHT_LOW_RISK if rt == 1 else (TWO_TIER_WEIGHT_HIGH_RISK if rt == 2 else 0.0)
    k = int(r["lag"])
    rate = (w * fa10.lag_discount(k)) / base_sec(r)
    return (-round(rate, 8), rt, k, str(r["row_id"]))


# --- Policy 1: Budget-Aware Adaptive One-Pass (`budget_adaptive_one_pass`) ---

def order_budget_adaptive_one_pass(rows: list[dict], budget_sec: float) -> list[dict]:
    """
    Budget-aware short-budget adaptive one-pass scheduler:
      - If `budget_sec >= 180.0`: returns exact `fv15.order_v15_policy(elig, "one_pass_then_shortest")`.
      - If `budget_sec < 180.0`: reserves `0.50 * budget_sec` in predicted base duration `d_base`
        for fastest distinct-patch Round-1 seeds (always admitting at least 1 seed), then pools
        all remaining candidates (unselected slower seeds + additional lags) in `Shortest-First`
        (`d_base, lag, row_id`) order.
    """
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    if float(budget_sec) >= SHORT_BUDGET_CUTOFF_SEC:
        return fv15.order_v15_policy(elig, "one_pass_then_shortest")

    ranked = sorted(elig, key=short_key)
    seen_patches: set[tuple[str, str]] = set()
    seeds: list[dict] = []
    rest: list[dict] = []
    for x in ranked:
        kp = (x["repo"], x["patch"])
        if kp not in seen_patches:
            seen_patches.add(kp)
            seeds.append(x)
        else:
            rest.append(x)

    cov_cap_sec = SHORT_BUDGET_COVERAGE_FRACTION * float(budget_sec)
    pred_used_sec = 0.0
    phase1: list[dict] = []
    unselected_seeds: list[dict] = []
    for idx, s in enumerate(seeds):
        d = base_sec(s)
        if idx == 0 or (pred_used_sec + d <= cov_cap_sec):
            phase1.append(s)
            pred_used_sec += d
        else:
            unselected_seeds.append(s)

    phase2 = sorted(unselected_seeds + rest, key=short_key)
    return phase1 + phase2


# --- Policy 4: Pre-Execution Collision-Aware One-Pass (`collision_aware_one_pass`) ---

def partition_collision_aware_one_pass(rows: list[dict], budget_sec: float) -> tuple[list[dict], list[dict]]:
    """
    Integrate `Adaptive-Selective-Hybrid` before candidate execution in `Budget-Adaptive One-Pass`:
      - Returns `(mainline_queue, deferred_isolated_queue)`.
      - `mainline_queue`: low-risk candidates (`adaptive_selective_hybrid_admit == True`), ordered by
        `order_budget_adaptive_one_pass(..., budget_sec)`.
      - `deferred_isolated_queue`: high-risk spillover candidates (`eligible` and not low-risk),
        deferred off mainline for isolated validation and ordered by `order_budget_adaptive_one_pass`.
    """
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    low_risk = [r for r in elig if adaptive_selective_hybrid_admit(r)]
    high_risk = [r for r in elig if not adaptive_selective_hybrid_admit(r)]
    return (
        order_budget_adaptive_one_pass(low_risk, budget_sec),
        order_budget_adaptive_one_pass(high_risk, budget_sec),
    )


def order_v18_policy(rows: list[dict], policy: str, budget_sec: float) -> tuple[list[dict], list[dict], bool]:
    """
    Unified pre-frozen ordering & gating dispatcher returning `(mainline_ordered, deferred_isolated, use_2tier_stop)`.
    """
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    if policy in fv15.PREFROZEN_V15_POLICIES:
        return fv15.order_v15_policy(elig, policy), [], False
    if policy == "budget_adaptive_one_pass":
        return order_budget_adaptive_one_pass(elig, budget_sec), [], False
    if policy == "two_tier_risk_costrate":
        return sorted(elig, key=two_tier_risk_costrate_key), [], False
    if policy == "two_tier_risk_costrate_stopped":
        return sorted(elig, key=two_tier_risk_costrate_key), [], True
    if policy == "collision_aware_one_pass":
        main_q, def_q = partition_collision_aware_one_pass(elig, budget_sec)
        return main_q, def_q, False
    if policy == "hard_hybrid_one_pass":
        low = [r for r in elig if fa10.yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))]
        high = [r for r in elig if not fa10.yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))]
        return order_budget_adaptive_one_pass(low, budget_sec), order_budget_adaptive_one_pass(high, budget_sec), False
    if policy == "hard_direct_imports_one_pass":
        low = [r for r in elig if fa10.yes(r.get("line_imports_admit", r.get("line_imports", False)))]
        high = [r for r in elig if not fa10.yes(r.get("line_imports_admit", r.get("line_imports", False)))]
        return order_budget_adaptive_one_pass(low, budget_sec), order_budget_adaptive_one_pass(high, budget_sec), False
    raise ValueError(f"Unknown V18 pre-frozen policy: {policy}")


def run_v18_time_budget(rows: list[dict], policy: str, budget_sec: float) -> dict:
    """
    Execute pre-frozen V18 policy under serial wall-clock `budget_sec` in `0.01 ms` integer ticks
    with zero lookahead overrun skipping, tracking both mainline outcomes and deferred isolated items.
    """
    ordered_seq, deferred_seq, stop_2t = order_v18_policy(rows, policy, budget_sec)
    cap_ticks = round(float(budget_sec) * 100000)
    used_ticks = 0
    done = []
    high_trials = 0
    high_penalty = 0.0
    stopped_high = False

    for r in ordered_seq:
        if not is_line_cfg_eligible(r):
            continue
        rt = two_tier_risk_level(r)
        if rt == 2 and stop_2t and high_trials >= fa10.STOP_MIN_TRIALS and (high_penalty / high_trials) > fa10.STOP_MEAN_PENALTY_THRESHOLD:
            stopped_high = True
            continue
        u = post_ticks(r)
        if used_ticks + u > cap_ticks:
            break
        used_ticks += u
        done.append(r)
        if rt == 2:
            high_trials += 1
            if r["eval_outcome"] == "new_failure":
                high_penalty += fa10.PENALTY_NEW_FAILURE
            elif r["eval_outcome"] != "recovery":
                high_penalty += fa10.PENALTY_NON_RECOVERY

    hits = [r for r in done if r["eval_outcome"] == "recovery"]
    harms = sum(1 for r in done if r["eval_outcome"] == "new_failure")
    others = len(done) - len(hits) - harms
    by_repo = Counter(r["repo"].split("/")[-1] for r in hits)
    def_rec = sum(1 for r in deferred_seq if r["eval_outcome"] == "recovery")
    def_harm = sum(1 for r in deferred_seq if r["eval_outcome"] == "new_failure")

    return {
        "policy": policy,
        "budget_sec": round(float(budget_sec), 3),
        "tests": len(done),
        "cases": len(hits),
        "patches": len({(r["repo"], r["patch"]) for r in hits}),
        "new_failures": harms,
        "elapsed_s": round(used_ticks / 100000.0, 3),
        "net_utility": round(len(hits) - 2.0 * harms - 0.25 * others, 4),
        "stopped_high_risk": int(stopped_high),
        "deferred_candidates": len(deferred_seq),
        "deferred_recoveries": def_rec,
        "deferred_regressions": def_harm,
        "by_repo": dict(sorted(by_repo.items())),
    }


def within_repo_patch_bootstrap_v18(
    rows: list[dict],
    budget_sec: float,
    policy_pairs: list[tuple[str, str]],
    n_boot: int = 10000,
    seed: int = 61026,
) -> list[dict]:
    """
    10,000-draw within-repository patch-cluster bootstrap for paired policy differences on
    recovered cases and distinct recovered patches under fixed `budget_sec`.
    Note: For budget-adaptive policies whose Phase-1 seed count depends on resampled `d_base`
    multiplicity, evaluates exact resampled sequences when `policy` is budget-adaptive (`< 180 s`)
    or stop-enabled, and vectorized prefix sums for static orderings!
    """
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    ids = sorted({(r["repo"], r["patch"]) for r in elig})
    if not ids:
        return []
    rng = np.random.default_rng(seed)
    counts = np.empty((n_boot, len(ids)), dtype=np.int32)
    for rp in sorted({k[0] for k in ids}):
        cols = [i for i, k in enumerate(ids) if k[0] == rp]
        counts[:, cols] = rng.multinomial(len(cols), np.full(len(cols), 1.0 / len(cols)), size=n_boot)

    cap_ticks = round(float(budget_sec) * 100000)
    needed_pols = sorted({p for pair in policy_pairs for p in pair})

    def _sample_static_order(seq: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        if not seq:
            z0 = np.zeros(n_boot, dtype=np.int64)
            return z0, z0
        ix = np.asarray([ids.index((x["repo"], x["patch"])) for x in seq])
        mult = counts[:, ix]
        d = np.asarray([post_ticks(x) for x in seq], dtype=np.int64)
        spent = d[None, :] * mult
        finish = np.cumsum(spent, axis=1)
        n_done = np.maximum(0, np.minimum(mult, (cap_ticks - finish + spent) // np.maximum(1, d[None, :])))
        n_done[:, [x["eval_outcome"] != "recovery" for x in seq]] = 0
        uniq_p = sum(
            (n_done[:, ix == j].max(axis=1) if np.any(ix == j) else np.zeros(n_boot, dtype=np.int64))
            for j in range(len(ids))
        )
        return n_done.sum(axis=1), np.asarray(uniq_p, dtype=np.int64)

    # Note: In within-repo patch-cluster bootstrap, each draw resamples patches (clusters):
    # if a patch has multiplicity m > 0, its Round-1 seed represents `m` distinct resampled patch clusters
    # in Phase 1 under budget_adaptive_one_pass (`m * d_base` towards `0.50 * budget_sec`).
    # Let's evaluate `_sample_adaptive` accurately when `budget_sec < 180` for budget-adaptive policies!
    def _sample_adaptive(pool_rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
        if not pool_rows:
            z0 = np.zeros(n_boot, dtype=np.int64)
            return z0, z0
        if float(budget_sec) >= SHORT_BUDGET_CUTOFF_SEC:
            seq, _, _ = order_v18_policy(pool_rows, "budget_adaptive_one_pass", budget_sec)
            return _sample_static_order(seq)
        ranked = sorted(pool_rows, key=short_key)
        seen_p: set[tuple[str, str]] = set()
        is_seed = []
        for x in ranked:
            kp = (x["repo"], x["patch"])
            if kp not in seen_p:
                seen_p.add(kp)
                is_seed.append(True)
            else:
                is_seed.append(False)
        ix = np.asarray([ids.index((x["repo"], x["patch"])) for x in ranked], dtype=np.int32)
        is_seed_arr = np.asarray(is_seed, dtype=bool)
        d_pred = np.asarray([base_sec(x) for x in ranked], dtype=np.float64)
        d_ticks = np.asarray([post_ticks(x) for x in ranked], dtype=np.int64)
        is_rec = np.asarray([x["eval_outcome"] == "recovery" for x in ranked], dtype=bool)
        cov_cap = SHORT_BUDGET_COVERAGE_FRACTION * float(budget_sec)

        mult_all = counts[:, ix]  # (n_boot, M)
        # Seed indices in `ranked`
        seed_pos = np.where(is_seed_arr)[0]
        seed_mult = mult_all[:, seed_pos]  # (n_boot, S)
        seed_pred_cost = seed_mult * d_pred[None, seed_pos]
        cum_seed_pred = np.cumsum(seed_pred_cost, axis=1)
        # First active seed (where seed_mult > 0) is always admitted to Phase 1
        active_seed = seed_mult > 0
        first_active_idx = np.argmax(active_seed, axis=1)
        in_p1_seed = active_seed & (cum_seed_pred <= cov_cap)
        in_p1_seed[np.arange(n_boot), first_active_idx] = active_seed[np.arange(n_boot), first_active_idx]

        # Build Phase 1 + Phase 2 execution per bootstrap draw (fast vectorized two-pass!)
        p1_mask = np.zeros_like(mult_all, dtype=bool)
        p1_mask[:, seed_pos] = in_p1_seed
        p1_mult = np.where(p1_mask, mult_all, 0)
        p2_mult = np.where(~p1_mask, mult_all, 0)

        comb_mult = np.concatenate([p1_mult, p2_mult], axis=1)
        comb_d = np.concatenate([d_ticks, d_ticks])
        comb_rec = np.concatenate([is_rec, is_rec])
        comb_ix = np.concatenate([ix, ix])

        spent = comb_d[None, :] * comb_mult
        finish = np.cumsum(spent, axis=1)
        n_done = np.maximum(0, np.minimum(comb_mult, (cap_ticks - finish + spent) // np.maximum(1, comb_d[None, :])))
        n_done[:, ~comb_rec] = 0
        # Distinct resampled clusters recovered: for cluster j with multiplicity counts[:, j],
        # max copies recovered across any lag row of cluster j is `min(counts[:, j], max_{col: comb_ix==j} n_done[:, col])`
        uniq_p = np.zeros(n_boot, dtype=np.int64)
        for j in range(len(ids)):
            mask_j = comb_ix == j
            if np.any(mask_j):
                # In patch-cluster bootstrap, each resampled copy of cluster j is counted as recovered iff >=1 lag of copy succeeds;
                # matching fv15.within_repo_patch_bootstrap (`n_done[:, ix == j].max(axis=1)`):
                uniq_p += n_done[:, mask_j].max(axis=1)
        return n_done.sum(axis=1), uniq_p

    samples: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for p in needed_pols:
        if p == "budget_adaptive_one_pass":
            samples[p] = _sample_adaptive(elig)
        elif p == "collision_aware_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if adaptive_selective_hybrid_admit(r)])
        elif p == "hard_hybrid_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if fa10.yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))])
        elif p == "hard_direct_imports_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if fa10.yes(r.get("line_imports_admit", r.get("line_imports", False)))])
        else:
            seq, _, _ = order_v18_policy(elig, p, budget_sec)
            samples[p] = _sample_static_order(seq)

    out = []
    for a_p, b_p in policy_pairs:
        ra = run_v18_time_budget(elig, a_p, budget_sec)
        rb = run_v18_time_budget(elig, b_p, budget_sec)
        for idx_m, m_name in enumerate(("cases", "patches")):
            delta = samples[a_p][idx_m] - samples[b_p][idx_m]
            lo, hi = np.percentile(delta, [2.5, 97.5])
            out.append({
                "budget_sec": round(float(budget_sec), 3),
                "first_policy": a_p,
                "reference_policy": b_p,
                "metric": m_name,
                "first_val": int(ra[m_name]),
                "ref_val": int(rb[m_name]),
                "difference": int(ra[m_name] - rb[m_name]),
                "ci95_lo": round(float(lo), 2),
                "ci95_hi": round(float(hi), 2),
                "win_frac": round(float(np.mean(delta > 0)), 4),
                "tie_frac": round(float(np.mean(delta == 0)), 4),
                "loss_frac": round(float(np.mean(delta < 0)), 4),
            })
    return out
