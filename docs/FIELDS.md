# Results dictionary

## Raw data

The files results/agents.csv and results/control.csv contain one row per branch comparison. There are no policy-specific reruns. All policies inspect the same case and are evaluated against a shared observed outcome. Binary decisions use 1 for admission. A 0 is deferral, not a failure label.

| Fields | Meaning |
|---|---|
| family | agent, external and stress are candidate replays. controlled, noise, boundary and probe are deterministic controls |
| split, session, index | Historical stratum, within-stratum schedule and zero-based case index. Interpret together with task, mode, style and agent |
| repo, task, style, churn | System, defect key, patch style and schedule regime |
| k, mode | Commit lag and final edit. The current-revision controls use k=0 |
| agent | Actual batch A, B or C. Empty for scripted controls |
| base, tip | Fixed-metadata commit IDs from the local temporary repository |
| patch_sha256 | Fingerprint of the exact Git application diff |
| check_exit | Return code from git apply --check --3way, recorded separately from the real result |
| git_result | changed, noop or conflict. The runner also detects non-index errors |
| label | green, new_failure, unresolved, redundant or conflict. New failures take precedence over partial successes |
| v3_label | Earlier suite-level coding solely for continuity. REGRESSION can include existing failures |
| tests | Number of collected tip tests |
| before, after | JSON objects mapping failing identifiers to exception type and message. Empty objects indicate passing suites. not_run indicates no post suite |
| new_ids, fixed_ids | Pipe-delimited differences between the two failing sets |
| target_removed | At least one pre-application failing identifier disappeared. Use analysis/targets.csv to test the narrower original-target criterion |
| tip_red | A failure was observed before applying the candidate |
| tip_ms, after_ms | Wall time for a test process, including process startup |
| screen_ms | Wall time for both zero-context diffs, old-side ranges and all structural variants, with source strings already in memory. Excludes the legacy diff, checkout, validation and tests |
| merge_ms | Wall time for actual application and index checks. Excludes diagnostic dry check, checkout and tests |

Files ending in _validation.csv hold one base check per submitted repair or distinct scripted pair. Schedule fields in those files identify the first occurrence only. The SHA, task and agent join the validation data to the main rows. results/additional.csv contains the post-generation input check and whether a candidate exactly matches the working file.

## Policy columns

| Column | Admission rule |
|---|---|
| all, current, lag1 | No filter, k zero only, or k at most one |
| file, line | No shared changed path, or no shared padded zero-context position |
| pre, post | No touched seed or direct callee at the base only, or in the union of base and patched states |
| two, extended | Two-hop expansion alone or with additional top-level and indirect-call checks |
| legacy | post plus candidate U3 and tip U0 line ranges |
| hybrid | post plus the symmetric U0 line rule |
| strict | extended plus the symmetric U0 line rule |
| test_tip | An observed failure at the current tip |
| trial | Actual application succeeds and changes the index |
| post_trial, test_trial | Apply the trial condition after the post rule or a failing tip check |
| parse_error | Diagnostic flag, separate from all policy decisions |

## Additional outputs

- results/oss.csv stores repository, full base, source patch and later revision IDs, selected lag, reconstruction result, candidate effect, check status, source equality, cached screening time and binary flags. Blank decisions are unevaluated. The historical gate_ms clock allows AST caching and is excluded from the local timing comparison.
- analysis/policies.csv includes counts, extra work, retention and five scoring profiles. A blank retained_pct means the stratum contains no observed red-to-green application. The group main is the stale set. The group main_including_current adds current-revision controls.
- analysis/contrasts.csv shows hybrid minus comparator differences per 100 opportunities. The green difference uses all opportunities as its denominator. The positive, tied and negative columns count clusters with each sign before resampling.
- analysis/targets.csv tracks identities still failing from the earlier revision. row_index is zero-based within the indicated source CSV. Missing values are inapplicable comparisons. all_pending_removed requires a nonempty pending set. It may be true even when unrelated failures persist.
- analysis/history.csv and analysis/timing.csv contain stage and interval summaries. analysis/signals.csv counts dispatch opportunities by time budget. A missing combination has count zero.
- data/events/out contains denominators, timing screens, event decisions and the full per-decision waiting table. In those files earlier means December 7–13 and timing means December 14–20, 2026. The status dispatch denotes an observable signal, not an executed agent call.
