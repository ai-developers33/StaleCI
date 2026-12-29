#!/usr/bin/env python3
"""
Pre-Frozen V19 Policies Module (`code/frozen_v19_policies.py`).

Tuned exclusively on V6-V10 development repositories (20 packages) and locked by SHA-256 in
`analysis/v19_frozen_protocol.json` BEFORE cloning, inspecting, or executing tests on any of
the four brand-new V19 unseen open-source Python packages (Fresh Holdout Cohort C):
  1. `pypa/packaging` (`src/packaging`, `tests`)
  2. `python-hyper/rfc3986` (`src/rfc3986`, `tests`)
  3. `python-hyper/wsproto` (`src/wsproto`, `test`)
  4. `theskumar/python-dotenv` (`src/dotenv`, `tests`)

Implements the four pre-declared V19 policies using strictly pre-test observable signals:
  1. Short-Budget Adaptive One-Pass Scheduler (`budget_adaptive_one_pass`) + Queue-Scaled
     Companion Ablation (`queue_scaled_adaptive_one_pass`):
     - `budget_adaptive_one_pass`: At `budget_sec >= 180.0`, delegates verbatim to
       `one_pass_then_shortest` (100% identical). At `budget_sec < 180.0`, reserves
       `0.50 * budget_sec` in predicted base duration `d_base` for fastest Round-1
       distinct-patch seeds (`(d_base, k, row_id)` order, always admitting at least 1 seed),
       then drains all remaining candidates strictly by `Shortest-First`.
     - `queue_scaled_adaptive_one_pass`: Applies the `0.50 * budget_sec` Round-1 seed cap
       at any budget where `sum_{seeds} d_base > 0.50 * budget_sec`, transitioning smoothly
       to full Round-1 patch coverage once `0.50 * budget_sec >= sum_{seeds} d_base`.
  2. Constructor-Aware Leaf-Method Selective Hybrid Screening (`ctor_leaf_selective_hybrid_admit`
     and `screen_ctor_leaf_selective_hybrid_with_timing`):
     - Requires `Line-Only (-U0)` and `M_cfg(B, H) == empty`.
     - Stage 1 (`Direct-Imports` Fast-Path): If no Python module directly imported by a patched
       file changed on `B -> H` (`line_imports_admit == True`), admit immediately without invoking
       AST call-graph parsing.
     - Stage 2 (`Constructor-Aware Leaf-Method Production AST`): Invoked selectively ONLY when
       `Direct-Imports` flags an edited imported module (`line_imports_admit == False`). Parses
       ONLY modified production files `F_scope = F_py(B, P) | (F_py(B, H) - F_test)` (isolating
       test suites outside `F_py(B, P)`), decomposes each `ClassDef` into its non-method class
       shell `Cls` plus leaf methods `Cls.m` so disjoint sibling/imported class methods do not
       self-collide on a monolithic `ClassDef`, explicitly links constructor calls `Cls(...)` to
       `Cls.{__init__, __new__, __call__}`, and propagates intra-class outgoing calls across
       module boundaries.
  3. Simplified Two-Tier Risk-Aware Cost-Rate Scheduler (`two_tier_risk_costrate` and paired
     stop ablation `two_tier_risk_costrate_stopped`):
     - Uses predicted base duration `d_base = max(0.05 s, base_ms / 1000)`, binary dependency
       risk from `ctor_leaf_selective_hybrid_admit` (`w_low = 1.00`, `w_high = 0.65`), and patch
       age discount `delta(k) = 1 / (1 + 0.03 * max(0, k - 1))`:
           score_2T(c) = (w_risk(c) * delta(k)) / d_base(c).
  4. Pre-Execution Collision-Aware One-Pass Scheduler (`collision_aware_one_pass`):
     - Gates eligible candidates through `ctor_leaf_selective_hybrid_admit` BEFORE execution:
       low-risk candidates enter the mainline `budget_adaptive_one_pass` queue, while high-risk
       spillover candidates are deferred to an explicit `isolated_validation_queue` so mainline
       CI targets zero admitted cross-module regressions while maximizing valid-recovery retention.
"""
from __future__ import annotations

import ast
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

import frozen_adaptive_v10 as fa10
import frozen_policies_v6 as fp6
import frozen_v15_onepass_holdout as fv15
import gate

V19_FRESH_COHORT_C_SPECS: dict[str, dict] = {
    "pypa/packaging": {
        "url": "https://github.com/pypa/packaging.git",
        "slug": "packaging",
        "pkg_rel": "src/packaging",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "python-hyper/rfc3986": {
        "url": "https://github.com/python-hyper/rfc3986.git",
        "slug": "rfc3986",
        "pkg_rel": "src/rfc3986",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "python-hyper/wsproto": {
        "url": "https://github.com/python-hyper/wsproto.git",
        "slug": "wsproto",
        "pkg_rel": "src/wsproto",
        "test_rel": "test",
        "max_patches": 15,
        "max_lags": 5,
    },
    "theskumar/python-dotenv": {
        "url": "https://github.com/theskumar/python-dotenv.git",
        "slug": "python-dotenv",
        "pkg_rel": "src/dotenv",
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

PREFROZEN_V19_POLICIES: tuple[str, ...] = (
    "shortest_first",
    "five_tier_costrate",
    "two_tier_risk_costrate",
    "two_tier_risk_costrate_stopped",
    "one_pass_then_shortest",
    "budget_adaptive_one_pass",
    "queue_scaled_adaptive_one_pass",
    "collision_aware_one_pass",
    "v18_collision_aware_one_pass",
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


def is_test_suite_path(rel_path: str) -> bool:
    parts = rel_path.replace("\\", "/").lower().split("/")
    base = parts[-1]
    return (
        any(seg in ("test", "tests", "testing_fixtures") for seg in parts[:-1])
        or base.startswith("test_")
        or base.endswith("_test.py")
        or base == "conftest.py"
    )


def parse_ctor_leaf_module(source: str) -> dict[str, tuple[str, frozenset[str]]]:
    """
    Decompose a Python module into top-level functions, non-method class shells `Cls`,
    and individual leaf methods `Cls.m`.
    """
    tree = ast.parse(source)
    defs: dict[str, tuple[str, frozenset[str]]] = {}
    fn_types = (ast.FunctionDef, ast.AsyncFunctionDef)

    def _calls_of(nodes: list[ast.AST]) -> frozenset[str]:
        cs: set[str] = set()
        for nd in nodes:
            for part in ast.walk(nd):
                if isinstance(part, ast.Call):
                    f = part.func
                    if isinstance(f, ast.Name):
                        cs.add(f.id)
                    elif isinstance(f, ast.Attribute):
                        cs.add(f.attr)
        return frozenset(cs)

    for node in tree.body:
        if isinstance(node, fn_types):
            defs[node.name] = (ast.dump(node, include_attributes=False), _calls_of([node]))
        elif isinstance(node, ast.ClassDef):
            non_methods = [m for m in node.body if not isinstance(m, fn_types)]
            shell = ast.ClassDef(
                name=node.name,
                bases=node.bases,
                keywords=node.keywords,
                body=non_methods,
                decorator_list=node.decorator_list,
            )
            defs[node.name] = (ast.dump(shell, include_attributes=False), _calls_of([node]))
            for m in node.body:
                if isinstance(m, fn_types):
                    defs[f"{node.name}.{m.name}"] = (ast.dump(m, include_attributes=False), _calls_of([m]))
    return defs


def ctor_leaf_production_ast_clean(
    base_py: dict[str, str],
    patched_py: dict[str, str],
    tip_py: dict[str, str],
) -> bool:
    """
    Stage-2 Constructor-Aware Leaf-Method Production AST Check:
      - Restricts AST parsing strictly to `scope = F_py(B, P) | (F_py(B, H) - F_test)`.
      - Uses leaf-method granularity (`Cls.m` separate from non-method shell `Cls`) so disjoint
        method edits do not collide on a monolithic `ClassDef`.
      - Explicitly indexes `Cls.{__init__, __new__, __call__}` under `Cls` so constructor/callable
        instantiations `Cls(...)` detect `Cls.__init__` changes, and propagates intra-class helper
        calls across module boundaries without false same-file sibling-method self-collisions.
    """
    pfiles = {k for k in (set(base_py) | set(patched_py)) if base_py.get(k) != patched_py.get(k)}
    hfiles = {k for k in (set(base_py) | set(tip_py)) if base_py.get(k) != tip_py.get(k)}
    scope = pfiles | {f for f in hfiles if not is_test_suite_path(f)}

    def _analyze_scoped(state: dict[str, str]) -> tuple[dict, dict]:
        syms: dict[tuple[str, str], tuple[str, frozenset[str]]] = {}
        idx: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for f in scope:
            if f not in state:
                continue
            for n, meta in parse_ctor_leaf_module(state[f]).items():
                syms[(f, n)] = meta
                idx[n.split(".")[-1]].add((f, n))
                if "." in n:
                    cls_nm, meth_nm = n.split(".", 1)
                    if meth_nm in ("__init__", "__new__", "__call__"):
                        idx[cls_nm].add((f, n))
        return syms, idx

    try:
        a, ia = _analyze_scoped(base_py)
        b, ib = _analyze_scoped(patched_py)
        h, _ = _analyze_scoped(tip_py)
    except (SyntaxError, ValueError):
        return False

    seeds = {k for k in (set(a) | set(b)) if a.get(k) != b.get(k) and k[0] in pfiles}
    changed = {k for k in (set(a) | set(h)) if a.get(k) != h.get(k) and k[0] in scope}
    if not seeds and bool(pfiles & hfiles):
        return False

    seed_expanded = set(seeds)
    for fs, sn in list(seeds):
        if "." in sn:
            seed_expanded.add((fs, sn.split(".", 1)[0]))

    r1 = set(seeds)
    for s in seed_expanded:
        for mp, ix in ((a, ia), (b, ib)):
            if s in mp:
                for nm in mp[s][1]:
                    for tgt in ix.get(nm, ()):
                        if s not in seeds and tgt[0] == s[0]:
                            continue
                        r1.add(tgt)
    return not bool(r1 & changed)


# --- Policy 2: Constructor-Aware Leaf-Method Selective Hybrid (`ctor_leaf_selective_hybrid_admit`) ---

def ctor_leaf_selective_hybrid_admit(row: dict) -> bool:
    """
    Evaluate pre-frozen V19 `Constructor-Aware Leaf-Method Selective Hybrid` admission on a record:
      1. Reject if `Line-Only (-U0)` or `M_cfg` fails.
      2. Stage-1 Fast-Path: Admit immediately if `Direct-Imports` is clean (`line_imports_admit`).
      3. Stage-2 Selective AST: Admit iff `ctor_leaf_ast_admit` (computed by `ctor_leaf_production_ast_clean`)
         is True (falling back to `symmetric_hybrid_admit` only on synthetic single-file records without blobs).
    """
    line_ok = fa10.yes(row.get("line_admit", row.get("line_only_admit", row.get("line", False))))
    cfg_ok = fa10.yes(row.get("cfg_clean", True))
    if not line_ok or not cfg_ok:
        return False
    imp_ok = fa10.yes(row.get("line_imports_admit", row.get("line_imports", False)))
    if imp_ok:
        return True
    if "ctor_leaf_ast_admit" in row:
        return fa10.yes(row["ctor_leaf_ast_admit"])
    if "symmetric_hybrid_admit" in row or "hybrid" in row:
        return fa10.yes(row.get("symmetric_hybrid_admit", row.get("hybrid", False)))
    return fa10.yes(row.get("post_1hop_admit", row.get("post", False)))


def v18_adaptive_selective_hybrid_admit(row: dict) -> bool:
    line_ok = fa10.yes(row.get("line_admit", row.get("line_only_admit", row.get("line", False))))
    cfg_ok = fa10.yes(row.get("cfg_clean", True))
    if not line_ok or not cfg_ok:
        return False
    if fa10.yes(row.get("line_imports_admit", row.get("line_imports", False))):
        return True
    return fa10.yes(row.get("symmetric_hybrid_admit", row.get("hybrid", False)))


def screen_ctor_leaf_selective_hybrid_with_timing(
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
    Execute live two-stage V19 `Constructor-Aware Leaf-Method Selective Hybrid` screening with
    decomposed nanosecond timing, skipping Stage-2 AST completely on Stage-0 rejections and Stage-1
    fast-path admissions, and parsing ONLY modified production files when Stage-2 AST runs.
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
                "ctor_leaf_selective_hybrid": False,
                "stage": "rejected_line_or_cfg",
                "ast_invoked": False,
                "line_ok": False,
                "direct_imports_ok": False,
                "stage2_ctor_leaf_ast_ok": False,
            },
            {
                "line_only_ms": round(line_ms, 4),
                "stage1_imports_ms": 0.0,
                "stage2_scoped_ast_ms": 0.0,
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
                "ctor_leaf_selective_hybrid": True,
                "stage": "admitted_stage1_direct_imports_fastpath",
                "ast_invoked": False,
                "line_ok": True,
                "direct_imports_ok": True,
                "stage2_ctor_leaf_ast_ok": True,
            },
            {
                "line_only_ms": round(line_ms, 4),
                "stage1_imports_ms": round(imp_ms, 4),
                "stage2_scoped_ast_ms": 0.0,
                "total_selective_ms": round(line_ms + imp_ms, 4),
            },
        )

    t3_start = time.perf_counter_ns()
    ast_ok = ctor_leaf_production_ast_clean(base_py, patched_py, tip_py)
    t3_end = time.perf_counter_ns()
    line_ms = (t1 - t0) / 1e6
    imp_ms = (t2_end - t2_start) / 1e6
    ast_ms = (t3_end - t3_start) / 1e6
    return (
        {
            "ctor_leaf_selective_hybrid": ast_ok,
            "stage": "admitted_stage2_ctor_leaf_ast" if ast_ok else "rejected_stage2_ctor_leaf_ast",
            "ast_invoked": True,
            "line_ok": True,
            "direct_imports_ok": False,
            "stage2_ctor_leaf_ast_ok": ast_ok,
        },
        {
            "line_only_ms": round(line_ms, 4),
            "stage1_imports_ms": round(imp_ms, 4),
            "stage2_scoped_ast_ms": round(ast_ms, 4),
            "total_selective_ms": round(line_ms + imp_ms + ast_ms, 4),
        },
    )


# --- Policy 3: Simplified Two-Tier Risk-Aware Cost-Rate (`two_tier_risk_costrate`) ---

def two_tier_risk_level(row: dict) -> int:
    if not is_line_cfg_eligible(row):
        return 3
    return 1 if ctor_leaf_selective_hybrid_admit(row) else 2


def short_key(r: dict) -> tuple:
    return (base_sec(r), int(r["lag"]), str(r["row_id"]))


def two_tier_risk_costrate_key(r: dict) -> tuple:
    rt = two_tier_risk_level(r)
    w = TWO_TIER_WEIGHT_LOW_RISK if rt == 1 else (TWO_TIER_WEIGHT_HIGH_RISK if rt == 2 else 0.0)
    k = int(r["lag"])
    rate = (w * fa10.lag_discount(k)) / base_sec(r)
    return (-round(rate, 8), rt, k, str(r["row_id"]))


# --- Policy 1: Budget-Aware Adaptive One-Pass (`budget_adaptive_one_pass` & `queue_scaled_adaptive_one_pass`) ---

def _order_seed_capped_one_pass(elig: list[dict], cov_cap_sec: float) -> list[dict]:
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


def order_budget_adaptive_one_pass(rows: list[dict], budget_sec: float) -> list[dict]:
    """
    Primary short-budget adaptive scheduler obeying Requirement 1 verbatim:
      - `budget_sec >= 180.0`: exact `one_pass_then_shortest` (100% identical).
      - `budget_sec < 180.0`: reserves `0.50 * budget_sec` in predicted `d_base` for fastest Round-1 seeds.
    """
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    if float(budget_sec) >= SHORT_BUDGET_CUTOFF_SEC:
        return fv15.order_v15_policy(elig, "one_pass_then_shortest")
    return _order_seed_capped_one_pass(elig, SHORT_BUDGET_COVERAGE_FRACTION * float(budget_sec))


def order_queue_scaled_adaptive_one_pass(rows: list[dict], budget_sec: float) -> list[dict]:
    """
    Queue-proportional adaptive one-pass ablation: reserves `0.50 * budget_sec` in predicted `d_base`
    for Round-1 distinct-patch seeds across all budgets, automatically completing full Round-1 once
    `0.50 * budget_sec >= sum_{seeds} d_base` without a fixed-second discontinuity on large queues.
    """
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    return _order_seed_capped_one_pass(elig, SHORT_BUDGET_COVERAGE_FRACTION * float(budget_sec))


# --- Policy 4: Pre-Execution Collision-Aware One-Pass (`collision_aware_one_pass`) ---

def partition_collision_aware_one_pass(rows: list[dict], budget_sec: float) -> tuple[list[dict], list[dict]]:
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    low_risk = [r for r in elig if ctor_leaf_selective_hybrid_admit(r)]
    high_risk = [r for r in elig if not ctor_leaf_selective_hybrid_admit(r)]
    return (
        order_budget_adaptive_one_pass(low_risk, budget_sec),
        order_budget_adaptive_one_pass(high_risk, budget_sec),
    )


def order_v19_policy(rows: list[dict], policy: str, budget_sec: float) -> tuple[list[dict], list[dict], bool]:
    elig = [r for r in rows if is_line_cfg_eligible(r)]
    if policy in fv15.PREFROZEN_V15_POLICIES:
        return fv15.order_v15_policy(elig, policy), [], False
    if policy == "budget_adaptive_one_pass":
        return order_budget_adaptive_one_pass(elig, budget_sec), [], False
    if policy == "queue_scaled_adaptive_one_pass":
        return order_queue_scaled_adaptive_one_pass(elig, budget_sec), [], False
    if policy == "two_tier_risk_costrate":
        return sorted(elig, key=two_tier_risk_costrate_key), [], False
    if policy == "two_tier_risk_costrate_stopped":
        return sorted(elig, key=two_tier_risk_costrate_key), [], True
    if policy == "collision_aware_one_pass":
        main_q, def_q = partition_collision_aware_one_pass(elig, budget_sec)
        return main_q, def_q, False
    if policy == "v18_collision_aware_one_pass":
        low = [r for r in elig if v18_adaptive_selective_hybrid_admit(r)]
        high = [r for r in elig if not v18_adaptive_selective_hybrid_admit(r)]
        return order_budget_adaptive_one_pass(low, budget_sec), order_budget_adaptive_one_pass(high, budget_sec), False
    if policy == "hard_hybrid_one_pass":
        low = [r for r in elig if fa10.yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))]
        high = [r for r in elig if not fa10.yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))]
        return order_budget_adaptive_one_pass(low, budget_sec), order_budget_adaptive_one_pass(high, budget_sec), False
    if policy == "hard_direct_imports_one_pass":
        low = [r for r in elig if fa10.yes(r.get("line_imports_admit", r.get("line_imports", False)))]
        high = [r for r in elig if not fa10.yes(r.get("line_imports_admit", r.get("line_imports", False)))]
        return order_budget_adaptive_one_pass(low, budget_sec), order_budget_adaptive_one_pass(high, budget_sec), False
    raise ValueError(f"Unknown V19 pre-frozen policy: {policy}")


def run_v19_time_budget(rows: list[dict], policy: str, budget_sec: float) -> dict:
    ordered_seq, deferred_seq, stop_2t = order_v19_policy(rows, policy, budget_sec)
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


def within_repo_patch_bootstrap_v19(
    rows: list[dict],
    budget_sec: float,
    policy_pairs: list[tuple[str, str]],
    n_boot: int = 10000,
    seed: int = 61026,
) -> list[dict]:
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

    def _sample_adaptive(pool_rows: list[dict], ignore_180_cutoff: bool = False) -> tuple[np.ndarray, np.ndarray]:
        if not pool_rows:
            z0 = np.zeros(n_boot, dtype=np.int64)
            return z0, z0
        if not ignore_180_cutoff and float(budget_sec) >= SHORT_BUDGET_CUTOFF_SEC:
            seq, _, _ = order_v19_policy(pool_rows, "budget_adaptive_one_pass", budget_sec)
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

        mult_all = counts[:, ix]
        seed_pos = np.where(is_seed_arr)[0]
        seed_mult = mult_all[:, seed_pos]
        seed_pred_cost = seed_mult * d_pred[None, seed_pos]
        cum_seed_pred = np.cumsum(seed_pred_cost, axis=1)
        active_seed = seed_mult > 0
        first_active_idx = np.argmax(active_seed, axis=1)
        in_p1_seed = active_seed & (cum_seed_pred <= cov_cap)
        in_p1_seed[np.arange(n_boot), first_active_idx] = active_seed[np.arange(n_boot), first_active_idx]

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
        uniq_p = np.zeros(n_boot, dtype=np.int64)
        for j in range(len(ids)):
            mask_j = comb_ix == j
            if np.any(mask_j):
                uniq_p += n_done[:, mask_j].max(axis=1)
        return n_done.sum(axis=1), uniq_p

    samples: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for p in needed_pols:
        if p == "budget_adaptive_one_pass":
            samples[p] = _sample_adaptive(elig, ignore_180_cutoff=False)
        elif p == "queue_scaled_adaptive_one_pass":
            samples[p] = _sample_adaptive(elig, ignore_180_cutoff=True)
        elif p == "collision_aware_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if ctor_leaf_selective_hybrid_admit(r)], ignore_180_cutoff=False)
        elif p == "v18_collision_aware_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if v18_adaptive_selective_hybrid_admit(r)], ignore_180_cutoff=False)
        elif p == "hard_hybrid_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if fa10.yes(r.get("symmetric_hybrid_admit", r.get("hybrid", False)))], ignore_180_cutoff=False)
        elif p == "hard_direct_imports_one_pass":
            samples[p] = _sample_adaptive([r for r in elig if fa10.yes(r.get("line_imports_admit", r.get("line_imports", False)))], ignore_180_cutoff=False)
        else:
            seq, _, _ = order_v19_policy(elig, p, budget_sec)
            samples[p] = _sample_static_order(seq)

    out = []
    for a_p, b_p in policy_pairs:
        ra = run_v19_time_budget(elig, a_p, budget_sec)
        rb = run_v19_time_budget(elig, b_p, budget_sec)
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
