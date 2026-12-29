# StaleCI

When a build fails, a coding agent may prepare a repair while other commits land. Which repairs should enter the main test queue, which need isolated review, and which should run first when CI time is limited? StaleCI evaluates those decisions on branch histories and controlled changes. Admission means **retest the candidate**. A separate decision is required before merging.

[Version 20.0.0 on Zenodo](https://doi.org/10.5281/zenodo.25767274) · [How to cite](CITATION.cff) · [Study protocol](docs/v20_plan/protocol.json) · [Results](analysis/v20_tables) · [Rights and attribution](THIRD_PARTY_NOTICES.md)

## Verify a clean copy

Use Git and CPython 3.12 on Linux. The public checks were tested on Linux x86-64 with CPython 3.12.16 and Git 2.56.1. The dependency file pins the direct packages used for this replication. `requirements_full_env.txt` records a historical environment for reference.

```bash
git clone https://github.com/ai-developers33/StaleCI.git
cd StaleCI
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -B reproduce.py
```

For the Zenodo ZIP, extract it and start at the virtual environment step inside the folder containing this README. After installing dependencies, both verification and the summary rebuild run offline. Neither step requires an API key, a hosted runner or new agent calls.

The verifier checks the SHA-256 inventory, verifies the 3,206 package objects and the QuixBugs inputs, runs **92 public tests**, checks the table inventories, generates four PDF figures in a temporary directory and checks the file hashes again. A successful run ends with `PASS`. The equivalent entry point is `python -B code/verify_v20.py`.

## Rebuild the results

```bash
python -B reproduce.py --rebuild
```

The rebuild copies the inputs to a temporary directory with all 63 target outputs omitted. It regenerates the 37 historical CSV tables, 22 V20 CSV tables, three JSON files and one decision CSV, then compares each SHA-256 digest with the release inventory. Expect `All 63 regenerated files match byte for byte.` Allow several minutes and space for a second copy of the inputs. The original checkout is left intact. Python may warn about escape sequences when parsing historical source files.

To keep the figures, run the generator separately.

```bash
python -B code/generate_v20_figures.py --v20-root . --out outputs/figures
```

The rebuild uses archived test outcomes and time measurements. It verifies the analysis and reruns the included local probes. The upstream pytest runs, live agent sessions and original latency measurements remain archived observations. PDF timestamps and timings from a new machine may differ.

## Find the evidence

| Question | Starting point |
| --- | --- |
| How does screening handle imports changed by a repair? | [Frozen policy](code/frozen_v20_policies.py) and [new-import cases](analysis/v20_tables/v20_new_import_regression.csv) |
| Which replays were comparable? | [Package flow](analysis/v20_tables/v20_36pkg_corpus_flow.csv) and [all decisions](analysis/v20_tables/v20_all_historical_and_fresh_decisions.csv) |
| How much does screening retain or defer? | [Seven-screen comparison](analysis/v20_tables/v20_7screen_comparison.csv) and [collision inventory](docs/v20_plan/collision_inventory.csv) |
| What happens at the prespecified budget? | [Cohort D contrast](analysis/v20_tables/v20_primary_cohort_d_contrast.csv), [budget sensitivity](analysis/v20_tables/v20_short_budget_matrix.csv) and [cluster bootstrap](analysis/v20_tables/v20_scheduler_bootstrap_10k.csv) |
| Where is the runner cost accounted for? | [Isolation and runner accounting](analysis/v20_tables/v20_isolation_and_runner_accounting.csv) and [mixed queues](analysis/v20_tables/v20_mixed_queue_sensitivity.csv) |
| What did the agents receive and produce? | [Prompt](agents/prompt.txt), [candidates](agents/candidates.json) and [agent and control audit](analysis/v20_tables/v20_archived_agent_control_audit.csv) |

The [audit summary](analysis/v20_audit_summary.json) covers 36 Python packages, 2,645 commit triples and 2,130 exact replays. Of these, 1,720 met the comparability criteria. The analysis records 1,104 recoveries across 276 patches. Nine compressed pytest outcome files under `results/` contain 4,672 records. See [source manifests and licenses](THIRD_PARTY_NOTICES.md) for the package snapshots.

Three Codex sessions each attempted the same 36 tasks, yielding 108 repair attempts. They measure repeatability within one model family. Repository replays, seeded conflicts and agent attempts are separate units. On the prespecified 180-second Cohort D comparison, both queue-scaled one-pass and shortest-first covered 10 patches and 32 recoveries. The queue drained before the deadline. The shorter budgets and injected-collision comparisons answer separate questions.

## Optional local diagnostic

Run this from the repository root to execute 72 repair episodes. Use a clean output directory for each diagnostic.

```bash
(
  cd cloud_runner
  python -B code/run_cloud_shard.py --shard-id local-cold --runner-label local-linux --concurrency 2 --cache-mode cold --out-dir ../outputs/shard
  python -B code/aggregate_cloud_shards.py --shards-dir ../outputs/shard --out-dir ../outputs/summary --single-local
)
```

The summary appears in `outputs/summary/local_single_shard_diagnostic.json`. The [standalone runner](cloud_runner/HOW_TO_RUN.md) also includes a manual 15-shard Linux and macOS workflow. No completed hosted matrix is claimed. The workflow is nested under `cloud_runner/` and does not run on a push to this repository.

## What this release covers

The public package contains code and supporting data. The original full audit counted 110 tests, including 18 tied to manuscript text, tables and layout. The public suite runs 10 base tests, 8 extension tests and 74 V20 checks. Original test numbers are preserved. The verifier checks all 59 summary CSVs separately. The unpublished manuscript, its source files and the earlier GitHub Actions history export are excluded. Older verification scripts document earlier archive layouts. Use the commands above for V20.

## Citation and reuse

Ravi Shanker Thadishetti, University of the Cumberlands. *StaleCI — Code and data for screening and scheduling repairs from earlier build failures*. Version 20.0.0, Zenodo, 2026. [doi:10.5281/zenodo.25767274](https://doi.org/10.5281/zenodo.25767274).

Original code is available under [MIT](LICENSE). Original study data are available under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Third-party inputs retain their [respective licenses](THIRD_PARTY_NOTICES.md).
