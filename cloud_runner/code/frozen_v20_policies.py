#!/usr/bin/env python3
"""
Frozen V20 Screening, Scheduling, Cost-Accounting, and Cluster-Bootstrap Module
(`code/frozen_v20_policies.py`).

Preserves all seven earlier frozen modules byte-for-byte (`gate.py`, `frozen_policies_v6.py`,
`frozen_adaptive_v9.py`, `frozen_adaptive_v10.py`, `frozen_v15_onepass_holdout.py`,
`frozen_v18_policies.py`, and `frozen_v19_policies.py`).

Key V20 upgrades:
  1. Union Direct-Import + Constructor-Leaf Selective Gate (`v20_union_selective_screen` and
     `screen_v20_with_timing`):
     - Checks `L_0(B, P) & L_0(B, H) == empty` and `M_cfg(B, H) == empty` first.
     - Resolves direct Python imports in BOTH `B` and `P` over the shared path universe
       `known = keys(B) | keys(P) | keys(H)` for every file modified in `B -> P`.
     - Routes syntax errors, out-of-tree relative imports, or dynamic import calls
       (`importlib.import_module`, `__import__`) newly introduced in `B -> P` to explicit
       isolated review under a documented fallback reason.
     - Uses the Stage-1 fast path when `(Imp_B(P) | Imp_P(P)) & F_py(B, H) == empty`;
       invokes Stage-2 constructor-aware leaf-method production AST check on overlap.
     - Separates four lifecycle states: `admit_mainline_retest`, `defer_isolated_review`,
       `failed_during_testing`, and `cleared_to_merge` (requiring clean merge and passing
       comparable post-merge tests at `H + P`).
  2. Unified Pretest Feature Computation across live screening, historical replay, two-tier
     risk ranking (`w_low = 1.00`, `w_high = 0.65`), and gated scheduling (never reusing V19
     admission flags as V20 predictions).
  3. Causal Total Runner-Second Accounting (`simulate_total_runner_cost`):
     - Preserves legacy `mainline_test_only` simulation for direct V19 comparison.
     - Charges actual pretest screening/ranking overhead, worktree checkout/merge time,
       and post-merge test runtime; charges in-flight time up to the deadline for any job
       overrunning `B_sec` while awarding zero post-deadline completion credit; models the
       prespecified single-worker alternating `1 mainline : 1 isolated` queue rule and an
       optional two-worker comparison.
  4. Replica-ID Within-Repository Whole-Patch Cluster Bootstrap (`seed = 61026`, `10,000`
     draws), replaying the complete scheduler within every draw on identical resampled queues.
"""
from __future__ import annotations

import ast
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v15_onepass_holdout as fv15
import frozen_v19_policies as fv19
import gate

FROZEN_V20_VERSION = "20.0.0"
DEFAULT_COVERAGE_SHARE = 0.50
V19_FIXED_CUTOFF_SEC = 180.0
TWO_TIER_WEIGHT_LOW = 1.00
TWO_TIER_WEIGHT_HIGH = 0.65
FIVE_TIER_WEIGHTS = (0.0, 1.00, 0.95, 0.90, 0.78, 0.65)
BASE_DURATION_FLOOR_SEC = 0.05

UTILITY_GAIN_RECOVERY = 1.00
UTILITY_PENALTY_NEW_FAILURE_REF = 2.00
UTILITY_PENALTY_CONFLICT = 0.75
UTILITY_PENALTY_OTHER_RETEST = 0.25


def changed_paths(src: dict[str, str], dst: dict[str, str]) -> set[str]:
    return {k for k in (src.keys() | dst.keys()) if src.get(k) != dst.get(k)}


def _extract_dynamic_or_invalid_rel_imports(file_rel: str, tree: ast.AST) -> set[str]:
    """Identify dynamic import calls or out-of-root relative imports inside an AST."""
    cur_depth = len(file_rel.strip("/").split("/")[:-1])
    markers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in ("__import__", "import_module"):
                markers.add(f"dyn:{ast.dump(node, include_attributes=False)}")
            elif isinstance(fn, ast.Attribute) and fn.attr == "import_module":
                markers.add(f"dyn:{ast.dump(node, include_attributes=False)}")
        elif isinstance(node, ast.ImportFrom):
            lvl = int(node.level or 0)
            if lvl > cur_depth + 1:
                markers.add(f"badrel:{lvl}:{node.module or ''}")
    return markers


def resolve_union_direct_imports(
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
) -> dict:
    """
    Resolve direct imports across BOTH `B` and `P` for every Python file changed in `B -> P`
    over the shared path universe `known = keys(B) | keys(P) | keys(H)`.
    """
    known = set(base_py.keys()) | set(patched_py.keys()) | set(tip_py.keys())
    pfiles = sorted(changed_paths(base_py, patched_py))
    hfiles = changed_paths(base_py, tip_py)

    imp_b: set[str] = set()
    imp_p: set[str] = set()
    parse_error_files: list[str] = []
    unsupported_import_files: list[str] = []

    for pf in pfiles:
        trees_pf: dict[str, ast.AST] = {}
        for label, state in (("B", base_py), ("P", patched_py)):
            if pf not in state:
                continue
            src = state[pf]
            try:
                trees_pf[label] = ast.parse(src)
            except (SyntaxError, ValueError):
                parse_error_files.append(f"{label}:{pf}")
                continue
            resolved = fp6.resolve_direct_imported_modules(pf, src, known)
            if label == "B":
                imp_b |= resolved
            else:
                imp_p |= resolved

        if not parse_error_files:
            dyn_b = _extract_dynamic_or_invalid_rel_imports(pf, trees_pf["B"]) if "B" in trees_pf else set()
            dyn_p = _extract_dynamic_or_invalid_rel_imports(pf, trees_pf["P"]) if "P" in trees_pf else set()
            if dyn_p - dyn_b:
                unsupported_import_files.append(pf)

    imp_union = imp_b | imp_p
    overlap_b = sorted(imp_b & hfiles)
    overlap_p_new = sorted((imp_p - imp_b) & hfiles)
    overlap_union = sorted(imp_union & hfiles)

    return {
        "changed_patch_files": pfiles,
        "changed_tip_files": sorted(hfiles),
        "imp_b": sorted(imp_b),
        "imp_p": sorted(imp_p),
        "imp_union": sorted(imp_union),
        "overlap_b": overlap_b,
        "overlap_p_new": overlap_p_new,
        "overlap_union": overlap_union,
        "b_only_clean": not bool(overlap_b) and not parse_error_files,
        "union_imports_clean": not bool(overlap_union) and not parse_error_files and not unsupported_import_files,
        "parse_error_files": parse_error_files,
        "unsupported_import_files": unsupported_import_files,
    }


def _check_stage2_scoped_syntax(
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
) -> list[str]:
    pfiles = changed_paths(base_py, patched_py)
    hfiles = changed_paths(base_py, tip_py)
    scope = pfiles | {f for f in hfiles if not fv19.is_test_suite_path(f)}
    bad: list[str] = []
    for f in sorted(scope):
        for label, state in (("B", base_py), ("P", patched_py), ("H", tip_py)):
            if f in state:
                try:
                    ast.parse(state[f])
                except (SyntaxError, ValueError):
                    bad.append(f"{label}:{f}")
    return bad


def v20_union_selective_screen(
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
    *,
    line_clean: bool = True,
    config_clean: bool = True,
) -> dict:
    """
    Core V20 screening predicate returning pre-test routing decision, stage, reason,
    union-only comparator flag, and decomposed stage timings (ms).
    A True `v20_admit` value admits the candidate ONLY to mainline retesting; final clearance
    to merge strictly requires clean application and passing comparable tests at `H + P`.
    """
    t0 = time.perf_counter_ns()
    if not line_clean or not config_clean:
        t1 = time.perf_counter_ns()
        reason = "line_overlap" if not line_clean else "runtime_configuration_change"
        return {
            "v20_admit": False,
            "disposition": "defer_isolated_review",
            "stage": "stage0_line_or_cfg",
            "reason": reason,
            "ast_invoked": False,
            "line_clean": bool(line_clean),
            "config_clean": bool(config_clean),
            "b_only_imports_admit": False,
            "union_imports_only_admit": False,
            "stage1_imports_ms": round((t1 - t0) / 1e6, 4),
            "stage2_scoped_ast_ms": 0.0,
        }

    imp_info = resolve_union_direct_imports(base_py, patched_py, tip_py)
    t1 = time.perf_counter_ns()
    s1_ms = (t1 - t0) / 1e6

    if imp_info["parse_error_files"]:
        return {
            "v20_admit": False,
            "disposition": "defer_isolated_review",
            "stage": "fallback_parse_error",
            "reason": "stage1_syntax_error:" + ",".join(imp_info["parse_error_files"]),
            "ast_invoked": False,
            "line_clean": True,
            "config_clean": True,
            "b_only_imports_admit": False,
            "union_imports_only_admit": False,
            "stage1_imports_ms": round(s1_ms, 4),
            "stage2_scoped_ast_ms": 0.0,
        }

    if imp_info["unsupported_import_files"]:
        return {
            "v20_admit": False,
            "disposition": "defer_isolated_review",
            "stage": "fallback_unsupported_import",
            "reason": "dynamic_or_invalid_rel_import:" + ",".join(imp_info["unsupported_import_files"]),
            "ast_invoked": False,
            "line_clean": True,
            "config_clean": True,
            "b_only_imports_admit": bool(imp_info["b_only_clean"]),
            "union_imports_only_admit": False,
            "stage1_imports_ms": round(s1_ms, 4),
            "stage2_scoped_ast_ms": 0.0,
        }

    if imp_info["union_imports_clean"]:
        return {
            "v20_admit": True,
            "disposition": "admit_mainline_retest",
            "stage": "stage1_fast_path",
            "reason": "union_direct_imports_clean",
            "ast_invoked": False,
            "line_clean": True,
            "config_clean": True,
            "b_only_imports_admit": True,
            "union_imports_only_admit": True,
            "stage1_imports_ms": round(s1_ms, 4),
            "stage2_scoped_ast_ms": 0.0,
        }

    t2_start = time.perf_counter_ns()
    bad_s2 = _check_stage2_scoped_syntax(base_py, patched_py, tip_py)
    if bad_s2:
        t2_end = time.perf_counter_ns()
        return {
            "v20_admit": False,
            "disposition": "defer_isolated_review",
            "stage": "fallback_stage2_parse_error",
            "reason": "stage2_syntax_error:" + ",".join(bad_s2),
            "ast_invoked": True,
            "line_clean": True,
            "config_clean": True,
            "b_only_imports_admit": bool(imp_info["b_only_clean"]),
            "union_imports_only_admit": False,
            "stage1_imports_ms": round(s1_ms, 4),
            "stage2_scoped_ast_ms": round((t2_end - t2_start) / 1e6, 4),
        }

    ast_ok = fv19.ctor_leaf_production_ast_clean(base_py, patched_py, tip_py)
    t2_end = time.perf_counter_ns()
    s2_ms = (t2_end - t2_start) / 1e6
    triggered_by_new_import = bool(imp_info["overlap_p_new"] and not imp_info["overlap_b"])
    reason_prefix = "new_import_overlap_" if triggered_by_new_import else "existing_import_overlap_"
    return {
        "v20_admit": bool(ast_ok),
        "disposition": "admit_mainline_retest" if ast_ok else "defer_isolated_review",
        "stage": "stage2_ctor_leaf_admit" if ast_ok else "stage2_ctor_leaf_defer",
        "reason": reason_prefix + ("ctor_leaf_clean" if ast_ok else "ctor_leaf_collision"),
        "ast_invoked": True,
        "triggered_by_new_import": triggered_by_new_import,
        "line_clean": True,
        "config_clean": True,
        "b_only_imports_admit": bool(imp_info["b_only_clean"]),
        "union_imports_only_admit": False,
        "stage1_imports_ms": round(s1_ms, 4),
        "stage2_scoped_ast_ms": round(s2_ms, 4),
    }


def screen_v20_with_timing(
    root: Path,
    b_sha: str,
    p_sha: str,
    h_sha: str,
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
    changed_non_py: set[str] | None = None,
) -> tuple[dict, dict]:
    """Full live V20 screening from Git worktree commits `(b_sha, p_sha, h_sha)` and file maps."""
    t0 = time.perf_counter_ns()
    lp0 = gate.hunks(gate.diff(root, b_sha, p_sha, 0))
    lh0 = gate.hunks(gate.diff(root, b_sha, h_sha, 0))
    line_clean = not bool(lp0 & lh0)
    config_clean = not fp6.has_runtime_non_py_artifact(changed_non_py or set())
    t1 = time.perf_counter_ns()
    line_ms = (t1 - t0) / 1e6

    res = v20_union_selective_screen(
        base_py,
        patched_py,
        tip_py,
        line_clean=line_clean,
        config_clean=config_clean,
    )
    total_ms = line_ms + float(res["stage1_imports_ms"]) + float(res["stage2_scoped_ast_ms"])
    timings = {
        "line_only_ms": round(line_ms, 4),
        "stage1_imports_ms": res["stage1_imports_ms"],
        "stage2_scoped_ast_ms": res["stage2_scoped_ast_ms"],
        "total_v20_ms": round(total_ms, 4),
    }
    return res, timings


def classify_post_test_disposition(
    pretest_admit: bool,
    apply_status: str,
    section_3_1_outcome: str,
) -> str:
    """
    Distinguish the four operational lifecycle states:
      1. `defer_isolated_review` (deferred before mainline testing)
      2. `admit_mainline_retest` -> `cleared_to_merge` iff clean merge AND `recovery`
      3. `admit_mainline_retest` -> `failed_during_testing` on conflict/error/new_failure/unresolved/excluded
      4. `admit_mainline_retest` -> `tested_redundant_noop` on `pass_to_pass`
    """
    if not pretest_admit:
        return "defer_isolated_review"
    if apply_status != "changed":
        return "failed_during_testing"
    if section_3_1_outcome == "recovery":
        return "cleared_to_merge"
    if section_3_1_outcome == "pass_to_pass":
        return "tested_redundant_noop"
    return "failed_during_testing"


# --- V20 Pretest Feature & Risk Helpers (strictly using `v20_admit`, NEVER `v19_admit`) ---

def base_duration_sec(row: dict) -> float:
    ms = float(row.get("sched_base_ms", row.get("true_base_pytest_ms", row.get("true_base_ms", row.get("base_pytest_ms", 50.0)))) or 50.0)
    return max(BASE_DURATION_FLOOR_SEC, ms / 1000.0)


def post_duration_ticks(row: dict) -> int:
    if "post_ticks" in row:
        return int(row["post_ticks"])
    ms = float(row.get("pytest_after_ms", 0.0) or 0.0)
    return max(1, round((ms / 1000.0) * 100000))


def screen_cost_ticks(row: dict, mode: str) -> int:
    """Return pretest screening cost in 0.01 ms integer ticks (`1 ms = 100 ticks`)."""
    if mode == "none":
        return 0
    if mode == "line_only":
        ms = float(row.get("line_only_ms", 0.0) or 0.0)
    else:
        ms = float(row.get("v20_screen_ms", row.get("total_v20_ms", row.get("total_selective_ms", 0.0))) or 0.0)
    return max(0, round(ms * 100.0))


def merge_cost_ticks(row: dict) -> int:
    ms = float(row.get("merge_apply_ms", 0.0) or 0.0)
    return max(0, round(ms * 100.0))


def is_v20_line_cfg_eligible(row: dict) -> bool:
    return bool(fa10.yes(row.get("line_admit", row.get("line_clean", False))) and fa10.yes(row.get("cfg_clean", row.get("config_clean", True))))


def is_v20_admitted(row: dict) -> bool:
    if not is_v20_line_cfg_eligible(row):
        return False
    if "v20_admit" not in row:
        raise KeyError("Row missing recomputed `v20_admit`; V19 admission flags must never substitute for V20.")
    return bool(fa10.yes(row["v20_admit"]))


def v20_two_tier_level(row: dict) -> int:
    if not is_v20_line_cfg_eligible(row):
        return 3
    return 1 if is_v20_admitted(row) else 2


def lag_discount(k: int) -> float:
    return 1.0 / (1.0 + 0.03 * max(0, int(k) - 1))


def shortest_key(r: dict) -> tuple:
    return (base_duration_sec(r), int(r["lag"]), str(r["row_id"]))


def rank_key_for_arm(r: dict, arm: str) -> tuple:
    d = base_duration_sec(r)
    k = int(r["lag"])
    rid = str(r["row_id"])
    if arm == "duration_only":
        return (d, k, rid)
    if arm == "duration_lag":
        score = lag_discount(k) / d
        return (-round(score, 8), k, rid)
    if arm in ("two_tier_no_lag", "two_tier_lag", "two_tier_lag_stopped"):
        rt = v20_two_tier_level(r)
        w = TWO_TIER_WEIGHT_LOW if rt == 1 else (TWO_TIER_WEIGHT_HIGH if rt == 2 else 0.0)
        if arm != "two_tier_no_lag":
            w *= lag_discount(k)
        return (-round(w / d, 8), rt, k, rid)
    if arm in ("five_tier_no_lag", "five_tier_lag", "five_tier_lag_stopped"):
        t = int(r.get("v10_nested_tier", r.get("tier", 5)))
        w = FIVE_TIER_WEIGHTS[t] if 1 <= t <= 5 else 0.0
        if arm != "five_tier_no_lag":
            w *= lag_discount(k)
        return (-round(w / d, 8), t, k, rid)
    raise ValueError(f"Unknown ranking arm: {arm}")


def order_seed_capped(
    elig: list[dict],
    cap_sec: float,
    rank_arm: str = "duration_only",
) -> list[dict]:
    """
    Reserve up to `cap_sec` in predicted `d_base` for fastest Round-1 distinct `(repo, patch)`
    seeds (always admitting at least 1 seed when `elig` is non-empty), then drain unselected
    seeds and higher-lag candidates in `rank_arm` order.
    """
    seed_ranked = sorted(elig, key=shortest_key)
    seen: set[tuple[str, str]] = set()
    seeds: list[dict] = []
    rest: list[dict] = []
    for x in seed_ranked:
        kp = (str(x["repo"]), str(x["patch"]))
        if kp not in seen:
            seen.add(kp)
            seeds.append(x)
        else:
            rest.append(x)

    used_pred = 0.0
    phase1: list[dict] = []
    unselected: list[dict] = []
    for idx, s in enumerate(seeds):
        d = base_duration_sec(s)
        if idx == 0 or (used_pred + d <= cap_sec):
            phase1.append(s)
            used_pred += d
        else:
            unselected.append(s)

    phase2 = sorted(unselected + rest, key=lambda r: rank_key_for_arm(r, rank_arm))
    return phase1 + phase2


def order_round_robin_costrate(elig: list[dict]) -> list[dict]:
    by_patch: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in sorted(elig, key=lambda x: rank_key_for_arm(x, "five_tier_lag")):
        by_patch[(str(r["repo"]), str(r["patch"]))].append(r)
    rounds: list[dict] = []
    idx = 0
    while True:
        batch = [q[idx] for q in by_patch.values() if idx < len(q)]
        if not batch:
            break
        batch.sort(key=lambda x: rank_key_for_arm(x, "five_tier_lag"))
        rounds.extend(batch)
        idx += 1
    return rounds


def build_v20_schedule(
    rows: list[dict],
    policy: str,
    budget_sec: float,
    *,
    coverage_share: float = DEFAULT_COVERAGE_SHARE,
) -> tuple[list[dict], list[dict], dict]:
    """
    Construct `(mainline_queue, isolated_queue, meta)` using ONLY pretest-observable features.
    """
    elig = [r for r in rows if is_v20_line_cfg_eligible(r)]
    b = float(budget_sec)

    # Pure ranking arms without initial pass
    if policy in (
        "shortest_first",
        "duration_only",
        "duration_lag",
        "two_tier_no_lag",
        "two_tier_lag",
        "two_tier_lag_stopped",
        "five_tier_no_lag",
        "five_tier_lag",
        "five_tier_lag_stopped",
    ):
        arm = "duration_only" if policy == "shortest_first" else policy
        stop = policy.endswith("_stopped")
        screen_mode = "v20" if arm.startswith("two_tier") else ("v20" if arm.startswith("five_tier") else "line_only")
        return sorted(elig, key=lambda r: rank_key_for_arm(r, arm)), [], {"early_stop": stop, "screen_mode": screen_mode}

    # Same 6 ranking arms WITH a common 50% queue-scaled first pass
    if policy.startswith("firstpass_"):
        sub = policy[len("firstpass_"):]
        stop = sub.endswith("_stopped")
        screen_mode = "v20" if sub.startswith(("two_tier", "five_tier")) else "line_only"
        return order_seed_capped(elig, coverage_share * b, rank_arm=sub), [], {"early_stop": stop, "screen_mode": screen_mode}

    if policy == "round_robin_costrate":
        return order_round_robin_costrate(elig), [], {"early_stop": False, "screen_mode": "v20"}

    if policy == "one_pass_then_shortest":
        return order_seed_capped(elig, float("inf"), rank_arm="duration_only"), [], {"early_stop": False, "screen_mode": "line_only"}

    if policy == "v19_fixed_cutoff_one_pass":
        cap = float("inf") if b >= V19_FIXED_CUTOFF_SEC else coverage_share * b
        return order_seed_capped(elig, cap, rank_arm="duration_only"), [], {"early_stop": False, "screen_mode": "line_only"}

    if policy == "queue_scaled_one_pass":
        return order_seed_capped(elig, coverage_share * b, rank_arm="duration_only"), [], {"early_stop": False, "screen_mode": "line_only"}

    # Gated policies partitioning mainline vs. isolated validation queues
    gate_predicates = {
        "v20_gated_fixed_adaptive": (is_v20_admitted, False),
        "v20_gated_queue_scaled": (is_v20_admitted, True),
        "v19_gated_fixed_adaptive": (fv19.ctor_leaf_selective_hybrid_admit, False),
        "v18_gated_fixed_adaptive": (fv19.v18_adaptive_selective_hybrid_admit, False),
        "union_imports_gated_fixed_adaptive": (lambda r: bool(fa10.yes(r.get("union_imports_only_admit", False))), False),
        "union_imports_gated_queue_scaled": (lambda r: bool(fa10.yes(r.get("union_imports_only_admit", False))), True),
        "direct_imports_gated_fixed_adaptive": (lambda r: bool(fa10.yes(r.get("line_imports_admit", False))), False),
        "symmetric_hybrid_gated_fixed_adaptive": (lambda r: bool(fa10.yes(r.get("symmetric_hybrid_admit", False))), False),
    }
    if policy in gate_predicates:
        pred, scaled = gate_predicates[policy]
        low = [r for r in elig if pred(r)]
        high = [r for r in elig if not pred(r)]
        cap = coverage_share * b if (scaled or b < V19_FIXED_CUTOFF_SEC) else float("inf")
        return (
            order_seed_capped(low, cap, rank_arm="duration_only"),
            order_seed_capped(high, cap, rank_arm="duration_only"),
            {"early_stop": False, "screen_mode": "v20"},
        )

    raise ValueError(f"Unknown V20 policy: {policy}")


def compute_utility(
    recoveries: int,
    new_failures: int,
    conflicts: int,
    other_retests: int,
    *,
    w_new: float = UTILITY_PENALTY_NEW_FAILURE_REF,
    w_conflict: float = UTILITY_PENALTY_CONFLICT,
    w_other: float = UTILITY_PENALTY_OTHER_RETEST,
) -> float:
    return round(
        UTILITY_GAIN_RECOVERY * recoveries
        - float(w_new) * new_failures
        - float(w_conflict) * conflicts
        - float(w_other) * other_retests,
        4,
    )


def simulate_total_runner_cost(
    rows: list[dict],
    policy: str,
    budget_sec: float,
    *,
    cost_mode: str = "mainline_test_only",
    coverage_share: float = DEFAULT_COVERAGE_SHARE,
    w_new: float = UTILITY_PENALTY_NEW_FAILURE_REF,
) -> dict:
    """
    Evaluate `policy` under `budget_sec` across three explicit cost accounting modes:
      - `mainline_test_only`: Legacy V19 mainline test-duration model (charges post-patch pytest
        only on mainline jobs; stops before an overrun without charging unfinished partial run).
      - `single_worker_alternating_total_cost`: Prespecified V20 total-cost model on 1 serial
        worker. Charges upfront pretest screening/ranking across `rows`, worktree merge + test
        duration for each attempted job, alternates `1 mainline : 1 isolated` job starting with
        mainline (draining whichever remains when one empties), and charges remaining runner
        seconds up to `budget_sec` on an in-flight job at the deadline with 0 post-deadline
        completion credit.
      - `two_worker_parallel_equal_wall`: Runs mainline on Worker 1 and isolated queue on
        Worker 2 concurrently up to wall-clock `budget_sec` (after upfront screening), reporting
        both wall-clock completion and summed two-worker runner-seconds.
    """
    t_sched0 = time.perf_counter_ns()
    main_q, iso_q, meta = build_v20_schedule(rows, policy, budget_sec, coverage_share=coverage_share)
    t_sched1 = time.perf_counter_ns()
    sched_ticks_measured = max(0, round(((t_sched1 - t_sched0) / 1e6) * 100.0))

    cap_ticks = round(float(budget_sec) * 100000)
    early_stop = bool(meta["early_stop"])
    screen_mode = str(meta["screen_mode"])

    if cost_mode == "mainline_test_only":
        used = 0
        done_main: list[dict] = []
        spills = 0
        spill_pen = 0.0
        for r in main_q:
            is_high = not is_v20_admitted(r) if "v20_admit" in r else (int(r.get("v10_nested_tier", 5)) >= 4)
            if early_stop and is_high and spills >= 4 and (spill_pen / spills) > 0.50:
                continue
            u = post_duration_ticks(r)
            if used + u > cap_ticks:
                break
            used += u
            done_main.append(r)
            if is_high:
                spills += 1
                oc = r["eval_outcome"]
                spill_pen += 0.0 if oc == "recovery" else (2.0 if oc == "new_failure" else 0.65)

        rec_m = [r for r in done_main if r["eval_outcome"] == "recovery"]
        harm_m = sum(1 for r in done_main if r["eval_outcome"] == "new_failure")
        conf_m = sum(1 for r in done_main if r["eval_outcome"] == "conflict")
        oth_m = len(done_main) - len(rec_m) - harm_m - conf_m
        def_rec = sum(1 for r in iso_q if r["eval_outcome"] == "recovery")
        def_harm = sum(1 for r in iso_q if r["eval_outcome"] == "new_failure")
        drain_ticks = sum(post_duration_ticks(r) for r in main_q) + sum(post_duration_ticks(r) for r in iso_q)
        return {
            "cost_mode": cost_mode,
            "policy": policy,
            "budget_sec": round(float(budget_sec), 3),
            "upfront_screen_sec": 0.0,
            "runner_used_sec": round(used / 100000.0, 4),
            "mainline_completed": len(done_main),
            "mainline_recoveries": len(rec_m),
            "mainline_patches": len({(r["repo"], r["patch"]) for r in rec_m}),
            "mainline_new_failures": harm_m,
            "mainline_unfinished": len(main_q) - len(done_main),
            "in_flight_at_deadline": 0,
            "isolated_queued": len(iso_q),
            "isolated_completed": 0,
            "isolated_recoveries": 0,
            "isolated_caught_regressions": 0,
            "isolated_unfinished": len(iso_q),
            "deferred_valid_total": def_rec,
            "deferred_regressions_total": def_harm,
            "net_utility_mainline": compute_utility(len(rec_m), harm_m, conf_m, oth_m, w_new=w_new),
            "total_drain_sec": round(drain_ticks / 100000.0, 4),
        }

    upfront_screen_ticks = sum(screen_cost_ticks(r, screen_mode) for r in rows)
    upfront_ticks = upfront_screen_ticks + int(rows[0].get("fixed_sched_ticks", 0) if rows else sched_ticks_measured)

    def _job_ticks(r: dict) -> int:
        return merge_cost_ticks(r) + post_duration_ticks(r)

    total_drain_ticks = upfront_ticks + sum(_job_ticks(r) for r in main_q) + sum(_job_ticks(r) for r in iso_q)

    if cost_mode == "single_worker_alternating_total_cost":
        used = min(cap_ticks, upfront_ticks)
        done_main = []
        done_iso: list[dict] = []
        in_flight = 0
        spills = 0
        spill_pen = 0.0

        # Build alternating 1-mainline : 1-isolated stream starting with mainline
        interleaved: list[tuple[str, dict]] = []
        i_m, i_s = 0, 0
        while i_m < len(main_q) or i_s < len(iso_q):
            if i_m < len(main_q):
                interleaved.append(("main", main_q[i_m]))
                i_m += 1
            if i_s < len(iso_q):
                interleaved.append(("iso", iso_q[i_s]))
                i_s += 1

        if upfront_ticks < cap_ticks:
            for lane, r in interleaved:
                if used >= cap_ticks:
                    break
                if lane == "main" and early_stop:
                    is_high = not is_v20_admitted(r)
                    if is_high and spills >= 4 and (spill_pen / spills) > 0.50:
                        continue
                jt = _job_ticks(r)
                if used + jt <= cap_ticks:
                    used += jt
                    if lane == "main":
                        done_main.append(r)
                        if not is_v20_admitted(r):
                            spills += 1
                            oc = r["eval_outcome"]
                            spill_pen += 0.0 if oc == "recovery" else (2.0 if oc == "new_failure" else 0.65)
                    else:
                        done_iso.append(r)
                else:
                    # Job starts because remaining budget > 0, consumes remaining budget, and receives 0 completion credit
                    used = cap_ticks
                    in_flight = 1
                    break

        rec_m = [r for r in done_main if r["eval_outcome"] == "recovery"]
        harm_m = sum(1 for r in done_main if r["eval_outcome"] == "new_failure")
        conf_m = sum(1 for r in done_main if r["eval_outcome"] == "conflict")
        oth_m = len(done_main) - len(rec_m) - harm_m - conf_m

        rec_i = [r for r in done_iso if r["eval_outcome"] == "recovery"]
        harm_i = sum(1 for r in done_iso if r["eval_outcome"] == "new_failure")
        def_rec = sum(1 for r in iso_q if r["eval_outcome"] == "recovery")
        def_harm = sum(1 for r in iso_q if r["eval_outcome"] == "new_failure")
        return {
            "cost_mode": cost_mode,
            "policy": policy,
            "budget_sec": round(float(budget_sec), 3),
            "upfront_screen_sec": round(upfront_ticks / 100000.0, 4),
            "runner_used_sec": round(used / 100000.0, 4),
            "mainline_completed": len(done_main),
            "mainline_recoveries": len(rec_m),
            "mainline_patches": len({(r["repo"], r["patch"]) for r in rec_m}),
            "mainline_new_failures": harm_m,
            "mainline_unfinished": len(main_q) - len(done_main),
            "in_flight_at_deadline": in_flight,
            "isolated_queued": len(iso_q),
            "isolated_completed": len(done_iso),
            "isolated_recoveries": len(rec_i),
            "isolated_caught_regressions": harm_i,
            "isolated_unfinished": len(iso_q) - len(done_iso),
            "deferred_valid_total": def_rec,
            "deferred_regressions_total": def_harm,
            "net_utility_mainline": compute_utility(len(rec_m), harm_m, conf_m, oth_m, w_new=w_new),
            "total_drain_sec": round(total_drain_ticks / 100000.0, 4),
        }

    if cost_mode == "two_worker_parallel_equal_wall":
        # Worker 1 runs upfront screen + mainline; Worker 2 starts isolated queue once upfront screen finishes
        rem_cap = max(0, cap_ticks - upfront_ticks)
        used_w1 = min(cap_ticks, upfront_ticks)
        done_main = []
        in_flight_1 = 0
        if upfront_ticks < cap_ticks:
            for r in main_q:
                if used_w1 >= cap_ticks:
                    break
                jt = _job_ticks(r)
                if used_w1 + jt <= cap_ticks:
                    used_w1 += jt
                    done_main.append(r)
                else:
                    used_w1 = cap_ticks
                    in_flight_1 = 1
                    break

        used_w2 = 0
        done_iso = []
        in_flight_2 = 0
        if rem_cap > 0:
            for r in iso_q:
                if used_w2 >= rem_cap:
                    break
                jt = _job_ticks(r)
                if used_w2 + jt <= rem_cap:
                    used_w2 += jt
                    done_iso.append(r)
                else:
                    used_w2 = rem_cap
                    in_flight_2 = 1
                    break

        rec_m = [r for r in done_main if r["eval_outcome"] == "recovery"]
        harm_m = sum(1 for r in done_main if r["eval_outcome"] == "new_failure")
        conf_m = sum(1 for r in done_main if r["eval_outcome"] == "conflict")
        oth_m = len(done_main) - len(rec_m) - harm_m - conf_m
        rec_i = [r for r in done_iso if r["eval_outcome"] == "recovery"]
        harm_i = sum(1 for r in done_iso if r["eval_outcome"] == "new_failure")
        return {
            "cost_mode": cost_mode,
            "policy": policy,
            "budget_sec": round(float(budget_sec), 3),
            "upfront_screen_sec": round(upfront_ticks / 100000.0, 4),
            "runner_used_sec": round((used_w1 + used_w2) / 100000.0, 4),
            "wall_clock_sec": round(max(used_w1, upfront_ticks + used_w2) / 100000.0, 4),
            "mainline_completed": len(done_main),
            "mainline_recoveries": len(rec_m),
            "mainline_patches": len({(r["repo"], r["patch"]) for r in rec_m}),
            "mainline_new_failures": harm_m,
            "mainline_unfinished": len(main_q) - len(done_main),
            "in_flight_at_deadline": in_flight_1 + in_flight_2,
            "isolated_queued": len(iso_q),
            "isolated_completed": len(done_iso),
            "isolated_recoveries": len(rec_i),
            "isolated_caught_regressions": harm_i,
            "isolated_unfinished": len(iso_q) - len(done_iso),
            "deferred_valid_total": sum(1 for r in iso_q if r["eval_outcome"] == "recovery"),
            "deferred_regressions_total": sum(1 for r in iso_q if r["eval_outcome"] == "new_failure"),
            "net_utility_mainline": compute_utility(len(rec_m), harm_m, conf_m, oth_m, w_new=w_new),
            "total_drain_sec": round(total_drain_ticks / 100000.0, 4),
        }

    raise ValueError(f"Unknown cost_mode: {cost_mode}")


def paired_patch_cluster_bootstrap_v20(
    rows: list[dict],
    budget_sec: float,
    policy_a: str,
    policy_b: str,
    *,
    cost_mode: str = "single_worker_alternating_total_cost",
    draws: int = 10000,
    seed: int = 61026,
) -> dict:
    """
    Prespecified V20 paired cluster bootstrap:
      - Groups rows by `(repo, patch)` within each repository.
      - Samples `M_r` patch groups with replacement inside each repository `r`.
      - Assigns unique replica IDs (`patch__rep{j}`, `row_id__rep{j}`) to repeated draws so
        Round-1 seed selection and distinct-patch counts treat each sampled patch cluster
        as an independent patch arrival.
      - Replays `simulate_total_runner_cost` completely on identical resampled queues for
        both `policy_a` and `policy_b`.
    """
    by_repo: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        fixed = dict(r, fixed_sched_ticks=0)
        by_repo[str(r["repo"])][str(r["patch"])].append(fixed)

    repo_patches = {rp: sorted(pmap.keys()) for rp, pmap in sorted(by_repo.items())}
    obs_a = simulate_total_runner_cost([dict(r, fixed_sched_ticks=0) for r in rows], policy_a, budget_sec, cost_mode=cost_mode)
    obs_b = simulate_total_runner_cost([dict(r, fixed_sched_ticks=0) for r in rows], policy_b, budget_sec, cost_mode=cost_mode)

    rnd = random.Random(seed)
    diff_patches: list[int] = []
    diff_cases: list[int] = []
    diff_util: list[float] = []

    for _ in range(draws):
        sample_rows: list[dict] = []
        for rp, plist in repo_patches.items():
            m = len(plist)
            chosen = [plist[rnd.randrange(m)] for _ in range(m)]
            rep_counter: dict[str, int] = defaultdict(int)
            for p_orig in chosen:
                rep_idx = rep_counter[p_orig]
                rep_counter[p_orig] += 1
                p_rep = f"{p_orig}__rep{rep_idx}"
                for row in by_repo[rp][p_orig]:
                    sample_rows.append({
                        **row,
                        "patch": p_rep,
                        "row_id": f"{row['row_id']}__rep{rep_idx}",
                    })
        ra = simulate_total_runner_cost(sample_rows, policy_a, budget_sec, cost_mode=cost_mode)
        rb = simulate_total_runner_cost(sample_rows, policy_b, budget_sec, cost_mode=cost_mode)
        diff_patches.append(int(ra["mainline_patches"]) - int(rb["mainline_patches"]))
        diff_cases.append(int(ra["mainline_recoveries"]) - int(rb["mainline_recoveries"]))
        diff_util.append(float(ra["net_utility_mainline"]) - float(rb["net_utility_mainline"]))

    diff_patches.sort()
    diff_cases.sort()
    diff_util.sort()
    lo_idx = int(0.025 * draws)
    hi_idx = int(0.975 * draws)
    return {
        "cost_mode": cost_mode,
        "budget_sec": round(float(budget_sec), 3),
        "policy_a": policy_a,
        "policy_b": policy_b,
        "n_repos": len(repo_patches),
        "n_patches": sum(len(v) for v in repo_patches.values()),
        "n_rows": len(rows),
        "patches_a": obs_a["mainline_patches"],
        "patches_b": obs_b["mainline_patches"],
        "delta_patches": obs_a["mainline_patches"] - obs_b["mainline_patches"],
        "patches_ci95_lo": diff_patches[lo_idx],
        "patches_ci95_hi": diff_patches[hi_idx],
        "cases_a": obs_a["mainline_recoveries"],
        "cases_b": obs_b["mainline_recoveries"],
        "delta_cases": obs_a["mainline_recoveries"] - obs_b["mainline_recoveries"],
        "cases_ci95_lo": diff_cases[lo_idx],
        "cases_ci95_hi": diff_cases[hi_idx],
        "util_a": obs_a["net_utility_mainline"],
        "util_b": obs_b["net_utility_mainline"],
        "delta_util": round(obs_a["net_utility_mainline"] - obs_b["net_utility_mainline"], 4),
        "util_ci95_lo": round(diff_util[lo_idx], 4),
        "util_ci95_hi": round(diff_util[hi_idx], 4),
    }


def paired_screening_retention_bootstrap_v20(
    recovery_rows: list[dict],
    col_a: str,
    col_b: str,
    *,
    within_repo: bool = True,
    draws: int = 10000,
    seed: int = 61026,
) -> dict:
    """
    Paired 95% patch-cluster bootstrap for screening recovery retention (percentage points).
    Supports both within-repository stratified patch-cluster sampling (`within_repo=True`,
    V20 primary) and pooled repository-patch cluster sampling (`within_repo=False`, reproducing
    V19's original Table 17 / `evidence.py` pooled method).
    """
    if not recovery_rows:
        return {}
    by_repo_patch: dict[str, dict[str, tuple[int, int]]] = defaultdict(dict)
    pooled_batches: list[tuple[int, int]] = []
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in recovery_rows:
        groups[(str(r["repo"]), str(r["patch"]))].append(r)

    for (rp, pt), grp in sorted(groups.items()):
        n_g = len(grp)
        d_g = sum(int(fa10.yes(x[col_a])) - int(fa10.yes(x[col_b])) for x in grp)
        by_repo_patch[rp][pt] = (n_g, d_g)
        pooled_batches.append((n_g, d_g))

    obs_num_a = sum(int(fa10.yes(x[col_a])) for x in recovery_rows)
    obs_num_b = sum(int(fa10.yes(x[col_b])) for x in recovery_rows)
    obs_den = len(recovery_rows)
    obs_delta = round(100.0 * (obs_num_a - obs_num_b) / obs_den, 2)

    rnd = random.Random(seed)
    vals: list[float] = []
    repo_lists = {rp: [by_repo_patch[rp][pt] for pt in sorted(by_repo_patch[rp])] for rp in sorted(by_repo_patch)}

    for _ in range(draws):
        if within_repo:
            picked = [
                blist[rnd.randrange(len(blist))]
                for blist in repo_lists.values()
                for _ in range(len(blist))
            ]
        else:
            picked = [rnd.choice(pooled_batches) for _ in pooled_batches]
        den = sum(q[0] for q in picked)
        vals.append(100.0 * sum(q[1] for q in picked) / max(1, den))

    vals.sort()
    return {
        "method": "within_repo_patch_cluster" if within_repo else "v19_pooled_patch_cluster",
        "screen_a": col_a,
        "screen_b": col_b,
        "retained_a": obs_num_a,
        "retained_b": obs_num_b,
        "denominator": obs_den,
        "patches": len(pooled_batches),
        "delta_pp": obs_delta,
        "lower_95": round(vals[250], 2),
        "upper_95": round(vals[9750], 2),
        "net_positive_patches": sum(q[1] > 0 for q in pooled_batches),
        "net_negative_patches": sum(q[1] < 0 for q in pooled_batches),
    }
