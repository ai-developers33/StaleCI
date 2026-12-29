# StaleCI V20 Cross-OS 15-VM GitHub Actions & Local 72-Episode Diagnostic Harness

This standalone harness executes 72 fixed stale-repair episodes across 15 GitHub-hosted runner shards (1,080 planned observations) or validates a single local 72-episode shard when `--single-local` is passed.

## Supported Operating Systems, Architectures & Python Version

- **Hosted GitHub Actions Matrix (`15` Shards, Python `3.11`):**
  - **Linux x86_64 (`ubuntu-24.04`, 6 shards):** concurrency `1x`, `2x`, `4x` crossed with `cold` and `warm` AST cache modes (`01_linux_x64_1x_cold` through `06_linux_x64_4x_warm`).
  - **Linux ARM64 (`ubuntu-24.04-arm`, 6 shards):** concurrency `1x`, `2x`, `4x` crossed with `cold` and `warm` AST cache modes (`07_linux_arm64_1x_cold` through `12_linux_arm64_4x_warm`).
  - **Apple Silicon macOS ARM64 (`macos-15`, 3 shards):** `13_macos_arm64_1x_warm`, `14_macos_arm64_2x_warm`, and `15_macos_arm64_4x_cold`.
  - **Python Runtime:** **Python 3.11** (`actions/setup-python@v5.3.0` with `python-version: "3.11"` across all 15 shards and the aggregator job; verified locally on Linux `x86_64` with Python `3.11.2`). Windows runners and multi-version Python (`3.10`/`3.12`) matrices are not supported by the frozen 15-shard validator.
- **Local Single-Shard Diagnostic (`--single-local`):** Runs offline on Linux (`x86_64` or `ARM64`) or macOS (`ARM64`) with Python `3.11` and `git >= 2.39` using only the Python standard library:
  Run the commands from the cloud_runner directory.

  ```bash
  python3 -B code/run_cloud_shard.py --shard-id 01_linux_x64_1x_cold --runner-label ubuntu-24.04 --concurrency 1 --cache-mode cold --out-dir shard_out
  python3 -B code/aggregate_cloud_shards.py --shards-dir shard_out --out-dir local_summary --single-local
  ```
- **Trigger & Safeguards:** Manual `workflow_dispatch` only (no automatic `push` trigger; `$0` paid spend by default). `code/run_cloud_shard.py` verifies SHA-256 digests of `gate.py`, `frozen_policies_v6.py`, and `frozen_v20_policies.py` before running, and `code/aggregate_cloud_shards.py` rejects partial or single-shard directories unless `--single-local` is explicitly passed.
