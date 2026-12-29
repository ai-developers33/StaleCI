# Provenance and third-party notices

## Agent and control inputs

The four small seeded Python systems, mutation operators and historical schedule probabilities were retained from the earlier StaleCI controlled design. Their relevant source definitions appear in code/fixtures.py. data/controlled_baseline.csv retains the earlier 1,728 rows without wall-clock columns. The scheduled replay is new. The original flags named overlap use the opposite polarity from admission. The diagnostic v3_label stores the old outcome mapping for comparison only.

The final agent diffs, updated file contents and the additional branch perturbations are archived here. Scripted controls start from a known working implementation. Names such as synthesize_agent_patch and inject_llm_patch_noise appear only in that deterministic control path.

## QuixBugs

The frozen input archive is drawn from [jkoppel/QuixBugs at revision 4257f44b0ff1181dedaedee6a447e133219fcebf](https://github.com/jkoppel/QuixBugs/tree/4257f44b0ff1181dedaedee6a447e133219fcebf). Copyright 2017–2019 James Koppel. See data/quix/LICENSE for the MIT terms. data/quix/manifest.json records source identities and data/quix/sources.json preserves the original texts. code/cases.py selects 12 tasks. The agent changes, JSON-to-unittest conversion and later edits are experimental derivatives. They are separate from the upstream source texts.

## Historical comparisons

The selection manifest pins 181 triples from three repositories. The older selection procedure considered the last 32 eligible non-merge, first-parent commits touching package Python sources per repository, used source changes with modified definitions and paired them with subsequent distinct package changes at lags one to three in that filtered history. Use oss/manifest.json for the exact fixed sample. No mutable branch tip or current clone is needed. Each Python file path maps to its verified Git blob in oss/objects. The replay does not load these files as executable modules.

| Package | Upstream | Preserved distribution terms |
|---|---|---|
| Click | [pallets/click](https://github.com/pallets/click) | oss/licenses/click/LICENSE.txt |
| Flask | [pallets/flask](https://github.com/pallets/flask) | oss/licenses/flask/LICENSE.rst |
| Requests | [psf/requests](https://github.com/psf/requests) | oss/licenses/requests/LICENSE and NOTICE |

The license source revision for each repository is recorded in its source.txt. The 319 content-addressed objects preserve the retrieved bytes. Synthetic reconstructions occur only in temporary repositories. No project endorsement is implied.

## Earlier workflow timing study

The earlier timing analysis used a GitHub Actions export. The public V20
release includes its aggregate historical context only. Raw workflow
records and the legacy timing replay are outside this release. The V20
tables use the pinned package inputs and the archived test measurements.
See the repository README for the public rebuild instructions.
