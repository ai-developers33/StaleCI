#!/usr/bin/env python3
"""
Pre-Frozen V15 Unseen-Repository One-Pass Scheduling Protocol (`code/frozen_v15_onepass_holdout.py`).

Locked by SHA-256 in `analysis/v15_frozen_protocol.json` BEFORE cloning, inspecting, or running
tests on any of the four V15 unseen open-source Python packages:
  1. `executablebooks/markdown-it-py` (`markdown_it`, `tests`)
  2. `Kozea/tinycss2` (`tinycss2`, `tests`)
  3. `python-hyper/h11` (`h11`, `h11/tests`)
  4. `Python-Markdown/markdown` (`markdown`, `tests`)

Pre-declared rules:
  - Eligibility: Paired B->P base-validated repairs (`exit(B)==1`, `exit(P)==0`, Section 3.1
    `recovery` on `(B, P)` before observing `H`), clean Stage-1 reconstruction (`rebuild_stage == "changed"`),
    and line/config-clean structural tier `T in {1..5}` (`nested_structural_tier(row) <= 5`).
  - Pre-test observable inputs only: `(repo, patch)` identity, base-commit duration `d_base` on `B`
    (`max(0.05 s, true_base_ms / 1000)`), lag `k`, row identifier `row_id`, and static structural tier `T`.
    Zero post-patch (`H` or `H + P`) test outcomes or timings are visible to any ordering function.
  - Pre-frozen schedules evaluated identically in `0.01 ms` integer ticks without overrun skipping:
      1. `shortest_first` (`pooled_short`): sort by `(d_base, k, row_id)`.
      2. `five_tier_costrate` (`pooled_weighted`): sort by `(-round(w_T * delta(k) / d_base, 8), T, k, row_id)`.
      3. `one_pass_then_shortest` (`pass_short`): sort by `(d_base, k, row_id)`; place the earliest
         entry for each `(repo, patch)` in Round 1 (preserving duration order), followed by all
         remaining entries in their original `(d_base, k, row_id)` order.
      4. `one_pass_then_costrate` (`pass_weighted`): Round 1 + remainder using `five_tier_costrate` order.
      5. `round_robin_costrate` (`rr_weighted`): repeated rounds of at most 1 entry per `(repo, patch)`
         ordered within each round by `five_tier_costrate`.
      6. `round_robin_shortest` (`rr_short`): repeated rounds of at most 1 entry per `(repo, patch)`
         ordered within each round by `shortest_first`.
      7. `strict_first_no_duration` (`strict`): sort by `(T != 1, k, row_id)`.
  - Pre-declared serial wall-clock budgets: fixed `[30, 60, 120, 180, 300, 480]` seconds plus
    proportional half-queue runtime `50%_total_time` (`0.50 * sum(d_after)` across eligible rows).
"""
from __future__ import annotations

from collections import Counter
import numpy as np
import frozen_adaptive_v10 as fa10

V15_UNSEEN_HOLDOUT_SPECS: dict[str, dict] = {
    "executablebooks/markdown-it-py": {
        "url": "https://github.com/executablebooks/markdown-it-py.git",
        "slug": "markdown_it_py",
        "pkg_rel": "markdown_it",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "Kozea/tinycss2": {
        "url": "https://github.com/Kozea/tinycss2.git",
        "slug": "tinycss2",
        "pkg_rel": "tinycss2",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "python-hyper/h11": {
        "url": "https://github.com/python-hyper/h11.git",
        "slug": "h11",
        "pkg_rel": "h11",
        "test_rel": "h11/tests",
        "max_patches": 15,
        "max_lags": 5,
    },
    "Python-Markdown/markdown": {
        "url": "https://github.com/Python-Markdown/markdown.git",
        "slug": "python_markdown",
        "pkg_rel": "markdown",
        "test_rel": "tests",
        "max_patches": 15,
        "max_lags": 5,
    },
}

PREFROZEN_V15_POLICIES: tuple[str, ...] = (
    "shortest_first",
    "five_tier_costrate",
    "one_pass_then_shortest",
    "one_pass_then_costrate",
    "round_robin_costrate",
    "round_robin_shortest",
    "strict_first_no_duration",
)

FIXED_BUDGETS_SEC: tuple[int, ...] = (30, 60, 120, 180, 300, 480)


def _base_sec(r: dict) -> float:
    ms = float(r.get("sched_base_ms", r.get("true_base_ms", r.get("base_pytest_ms", 50.0))) or 50.0)
    return max(0.05, ms / 1000.0)


def _post_ticks(r: dict) -> int:
    if "post_ticks" in r:
        return int(r["post_ticks"])
    ms = float(r.get("pytest_after_ms", 0.0) or 0.0)
    return round((ms / 1000.0) * 100000)


def _short_key(r: dict) -> tuple:
    return (_base_sec(r), int(r["lag"]), str(r["row_id"]))


def _costrate_key(r: dict) -> tuple:
    t = int(r["tier"])
    k = int(r["lag"])
    w = fa10.TIER_PRIOR_WEIGHT[t]
    disc = fa10.lag_discount(k)
    rate = (w * disc) / _base_sec(r)
    return (-round(rate, 8), t, k, str(r["row_id"]))


def _strict_key(r: dict) -> tuple:
    return (int(int(r["tier"]) != 1), int(r["lag"]), str(r["row_id"]))


def order_v15_policy(rows: list[dict], policy: str) -> list[dict]:
    elig = [r for r in rows if int(r["tier"]) <= 5]
    if policy == "shortest_first":
        return sorted(elig, key=_short_key)
    if policy == "five_tier_costrate":
        return sorted(elig, key=_costrate_key)
    if policy == "strict_first_no_duration":
        return sorted(elig, key=_strict_key)
    if policy in ("one_pass_then_shortest", "one_pass_then_costrate", "round_robin_costrate", "round_robin_shortest"):
        base_ranked = sorted(elig, key=_costrate_key if policy.endswith("costrate") else _short_key)
        seen_counts: Counter = Counter()
        staged = []
        is_rr = policy.startswith("round_robin_")
        for x in base_ranked:
            kp = (x["repo"], x["patch"])
            c = seen_counts[kp]
            seen_counts[kp] += 1
            rnd = c if is_rr else int(c > 0)
            staged.append((rnd, x))
        return [x for _, x in sorted(staged, key=lambda pair: pair[0])]
    raise ValueError(f"Unknown V15 pre-frozen policy: {policy}")


def run_v15_time_budget(ordered_seq: list[dict], budget_sec: float) -> dict:
    cap_ticks = round(float(budget_sec) * 100000)
    used_ticks = 0
    done = []
    for r in ordered_seq:
        if int(r["tier"]) > 5:
            continue
        u = _post_ticks(r)
        if used_ticks + u > cap_ticks:
            break
        used_ticks += u
        done.append(r)
    hits = [r for r in done if r["eval_outcome"] == "recovery"]
    harms = sum(1 for r in done if r["eval_outcome"] == "new_failure")
    others = len(done) - len(hits) - harms
    by_repo = Counter(r["repo"].split("/")[-1] for r in hits)
    return {
        "tests": len(done),
        "cases": len(hits),
        "patches": len({(r["repo"], r["patch"]) for r in hits}),
        "new_failures": harms,
        "elapsed_s": round(used_ticks / 100000.0, 3),
        "net_utility": round(len(hits) - 2.0 * harms - 0.25 * others, 4),
        "by_repo": dict(sorted(by_repo.items())),
    }


def within_repo_patch_bootstrap(rows: list[dict], budget_sec: float, n_boot: int = 10000, seed: int = 61026) -> list[dict]:
    elig = [r for r in rows if int(r["tier"]) <= 5]
    ids = sorted({(r["repo"], r["patch"]) for r in elig})
    if not ids:
        return []
    rng = np.random.default_rng(seed)
    counts = np.empty((n_boot, len(ids)), dtype=np.int32)
    for rp in sorted({k[0] for k in ids}):
        cols = [i for i, k in enumerate(ids) if k[0] == rp]
        counts[:, cols] = rng.multinomial(len(cols), np.full(len(cols), 1.0 / len(cols)), size=n_boot)

    cap_ticks = round(float(budget_sec) * 100000)

    def _sample(pol: str) -> tuple[np.ndarray, np.ndarray]:
        z = order_v15_policy(elig, pol)
        ix = np.asarray([ids.index((x["repo"], x["patch"])) for x in z])
        mult = counts[:, ix]
        d = np.asarray([_post_ticks(x) for x in z], dtype=np.int64)
        spent = d[None, :] * mult
        finish = np.cumsum(spent, axis=1)
        n_done = np.maximum(0, np.minimum(mult, (cap_ticks - finish + spent) // np.maximum(1, d[None, :])))
        n_done[:, [x["eval_outcome"] != "recovery" for x in z]] = 0
        uniq_p = sum(n_done[:, ix == j].max(axis=1) for j in range(len(ids)))
        return n_done.sum(axis=1), uniq_p

    samples = {p: _sample(p) for p in PREFROZEN_V15_POLICIES}
    out = []
    for a_p, b_p in [
        ("one_pass_then_shortest", "round_robin_costrate"),
        ("one_pass_then_shortest", "shortest_first"),
        ("one_pass_then_shortest", "strict_first_no_duration"),
        ("one_pass_then_shortest", "one_pass_then_costrate"),
        ("shortest_first", "five_tier_costrate"),
    ]:
        ra = run_v15_time_budget(order_v15_policy(elig, a_p), budget_sec)
        rb = run_v15_time_budget(order_v15_policy(elig, b_p), budget_sec)
        for idx_m, m_name in enumerate(("cases", "patches")):
            delta = samples[a_p][idx_m] - samples[b_p][idx_m]
            lo, hi = np.percentile(delta, [2.5, 97.5])
            out.append({
                "budget_sec": round(float(budget_sec), 3),
                "first_policy": a_p,
                "reference_policy": b_p,
                "metric": m_name,
                "difference": int(ra[m_name] - rb[m_name]),
                "ci95_lo": round(float(lo), 2),
                "ci95_hi": round(float(hi), 2),
                "win_frac": round(float(np.mean(delta > 0)), 4),
                "tie_frac": round(float(np.mean(delta == 0)), 4),
                "loss_frac": round(float(np.mean(delta < 0)), 4),
            })
    return out
