# Pre-Registered Protocol for Untouched Public Repository Holdout (V6)

- **Freeze & Selection Date (UTC)**: `2026-12-26`
- **Role Distinction**:
  1. The `18 + 18` controlled evaluation schedules (`LedgerFlow + RouteMesh` and `SchedCore + QueryVault`) in `results/control.csv` were examined prior to the symmetric `-U0` revision and are strictly reported as **First Repository Pair** and **Second Repository Pair (Retrospective Cross-Domain Split)**.
  2. To evaluate frozen policies on external repositories that played **zero** role in developing or revising any screening rule across V1-V5, `code/gate.py` and `code/frozen_policies_v6.py` (along with the balanced utility weights `(+1.0, -0.75, -2.0, -0.25, -0.25)`) are frozen *prior* to inspecting commits in newly selected pure-Python packages.

## Candidate Untouched Repositories & Pre-Specified Eligibility Rule
We select two mature, MIT/BSD-licensed, multi-module pure-Python packages with self-contained offline `pytest` suites that played no role in V1-V5 (`pallets/click`, `psf/requests`, `pallets/flask`, and `QuixBugs` are excluded):
1. `pallets/itsdangerous` (BSD-3-Clause; multi-module `src/itsdangerous/` package)
2. `pypa/packaging` (Apache-2.0 / BSD-2-Clause; multi-module `src/packaging/` package) — with `pallets-eco/blinker` (`src/blinker/`) as pre-specified backup only if fewer than 10 historical triples pass base `pytest` collection under Python 3.11+ without compiled C extensions.

## Pre-Specified Mechanical Commit-Triple Extraction
1. Walk first-parent main-branch history (most recent 400 commits).
2. Identify non-merge source-and-test bug-fix commits `P` (with parent `B`) that:
   - Modify exactly `1` production Python file under `src/<pkg>/*.py` (excluding `__about__.py` / version-only files), and
   - Either modify `tests/*.py` in the same commit or carry a bug-fix commit message matching `\b(fix|bug|error|issue|handle|regression|prevent|allow|reject)\b` (case-insensitive).
3. Pair each chronologically ordered `P` (up to 12 most recent qualifying patches per repository) with its next `k in {1, 2, 3}` distinct subsequent commits `T` on the main branch that modify at least one production Python file under `src/<pkg>/*.py`.
4. Reconstruct counterfactual tip `H_cf = B (+) Delta_py(P, T)` strictly on `src/<pkg>/*.py` (keeping `T`'s test suite so bug-fix assertions introduced in `P` remain active), run `pytest --junitxml` with `retries=0`, and record `collected_before`, `collected_after`, `exit_before`, `exit_after`, per-test failure sets `F` and `G`, and all frozen policy decisions without altering any threshold or rule.

## Pre-Specified Paired Function-vs-Import Diagnostic on Untouched Repositories
For every extracted repair `(B, P)` in the untouched repositories whose patched production file `f_0` directly imports a sibling module `f_1` inside `src/<pkg>/` and calls at least one function/class `sigma_1` defined in `f_1`, construct one paired benign concurrent edit (appending an unused helper function to `f_1`) and one paired breaking concurrent edit (altering `sigma_1` in `f_1`), execute isolated `git apply --3way` and pre/post `pytest` (`retries=0`), and compare `Line + Direct-Imports` against `Symmetric-Hybrid (-U0)`. All untouched-holdout rows are stored in separate CSV files (`results/untouched_holdout_v6.csv` and `results/untouched_paired_edits_v6.csv`) and never mixed into the core `7,115`-row count.
