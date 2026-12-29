# Pre-Registered 9-Repository Prospective Untouched Evaluation Protocol (V7)

- **Policy Freeze Timestamp & Unmodified Binary Checksums (`2026-12-26`)**:
  - `code/gate.py`: `55e9919a24c2be3efd648b44571135bd344c789cdc783ac944143ae090e8a14a`
  - `code/frozen_policies_v6.py`: `e20b1e888842955a334f86965f8c54de6673933a11853b1d113800666577b42b`
  - Zero bytes of `code/gate.py` or `code/frozen_policies_v6.py` were modified after freezing on December 26, 2026 prior to cloning or inspecting commits in any of the nine untouched repositories below.

## Pre-Specified Nine Untouched Public Python Repositories
All nine repositories are mature, permissively licensed (MIT, BSD-3-Clause, BSD-2-Clause, or Apache-2.0), multi-module pure-Python packages with self-contained offline `pytest` suites that played **zero** role in developing or revising any policy across V1-V5 (`click`, `requests`, `flask`, and `QuixBugs` are excluded):
1. `pallets/jinja` (`src/jinja2`, `tests`)
2. `marshmallow-code/marshmallow` (`src/marshmallow`, `tests`, `--ignore=tests/mypy_test_cases`)
3. `pytest-dev/pluggy` (`src/pluggy`, `testing`)
4. `jpadilla/pyjwt` (`jwt`, `tests`)
5. `hukkin/tomli` (`src/tomli`, `tests`)
6. `jawah/charset_normalizer` (`src/charset_normalizer`, `tests`)
7. `kjd/idna` (`idna`, `tests`, `--ignore=tests/test_idna_properties.py --ignore=tests/test_idna_uts46.py`)
8. `pallets/itsdangerous` (`src/itsdangerous`, `tests`, `--ignore=tests/test_itsdangerous/test_timed.py --ignore=tests/test_itsdangerous/test_url_safe.py`)
9. `pallets-eco/blinker` (`src/blinker`, `tests`, `--ignore=tests/test_async.py -k "not async"`)

## Mechanical Extraction & Evaluation Rules
1. Scan the most recent `500` first-parent main-branch landings (`git log --first-parent -m -n 500`), where each branch step diffs landing `P` against its first parent `B = first_parent(P)`.
2. Select up to `28` most recent single-module production bug-fix landings per repository (`1` `.py` file changed under `<pkg_dir>/`, excluding `__about__.py` / `_version.py`, accompanied by a `tests/` edit or bug-fix commit subject) that have `1..5` subsequent source-touching main-branch landings `T` (`lag k in {1, 2, 3, 4, 5}`).
3. Reconstruct `H_cf = B (+) Delta_py(P, T)` strictly on `<pkg_dir>/*.py`, apply `Delta_py(B, P)` via `git apply --3way`, run offline `pytest --junitxml` (`retries=0`), and evaluate all pre-frozen policies (`File-Overlap`, `Line-Only (-U0)`, `Line + Direct-Imports`, `Symmetric-Hybrid (-U0)`, `Strict-2Hop-Bind`). Alongside the pre-frozen policies, log an explicitly labeled exploratory diagnostic column (`method_only_hybrid_exploratory`, stripping enclosing `ClassDef` wrapper hashes while retaining `Class.method` hashes) without altering the primary pre-frozen policy decisions.
4. For every live red-to-green repair `(B, P)` whose patched file directly imports an internal package module `f_1` and invokes a top-level or class symbol in `f_1`, run one paired benign concurrent edit (adding an unused helper to `f_1`) and one paired breaking concurrent edit (raising inside the called function in `f_1`) with isolated `git apply --3way` and live `pytest` (`retries=0`).
5. Archive every content-addressed SHA-1 Git blob in `oss/untouched_objects/` and upstream license text in `oss/licenses_untouched/` so offline verification (`code/verify_v7.py`) requires zero network access.
