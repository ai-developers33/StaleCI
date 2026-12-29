# Experimental protocol

## Candidate generation

The December 26, 2026 collection used three separately initialized, parallel OpenAI Codex sessions from the GPT-6 family. Session labels A, B and C refer to different runs of one family. No claim is made about a specific checkpoint, temperature or independently seeded inference. Only task order is seeded. The task prompt is preserved in agents/prompt.txt with the machine-specific path replaced by {DIR}. The candidates, agent reports, initial failure logs with directory paths masked and Git diffs are the available generation records. No private reasoning, provider token trace, checkpoint identifier or exact inference cost is part of the data.

Each session worked on 36 tasks, with 24 seeded defects in four small systems and the same selection of 12 public Python programs. The task directories contained source, a unittest suite and an initial failing log. The sessions were instructed to work independently using those files only and to avoid other folders and the network. The batch organization allowed access to related files within a session and shared the underlying machine. The setting is instruction-based blinding, without filesystem isolation, and public tasks may have appeared in training.

To create new tasks in an empty location, run the following from the package root.

```sh
python3 -B code/cases.py new_batches/A A
python3 -B code/cases.py new_batches/B B
python3 -B code/cases.py new_batches/C C
```

Run one fresh coding agent per directory with the archived prompt and only the assigned task directory as research input. New generation is optional and may involve provider charges. Once each directory contains its agent_report.json and edits, run `python3 -B code/collect.py new_batches new_candidates`. Never overwrite the supplied candidates. To study new outputs, point a separate experimental copy at the new archive and retain both generations. Existing numerical assertions target this collection.

Task ordering uses Python's random.Random with 78100 plus the integer Unicode code of the session letter. For a case, code/cases.py reconstructs the exact starting Python files and converts the bundled JSON examples to tests. Validation requires the original suite to fail and the candidate to pass with the same collected test identifiers. We checked that all 108 outputs changed one production file and left all tests intact. Base checks reflect final submitted edits rather than every intermediate iteration.

Additional inputs are generated after patch collection. For each task k in the original bank order, random.Random uses 39000 + k. Twenty input constructions per task vary bounds, numerical values, order, or list structure. The evaluator compares JSON-serialized return values from the corrected reference and candidate at the old revision. The comparisons neither rank policies nor replace the visible test suite. For the task using a set of completed dependencies, its arguments column stores a sorted list for stable reporting.

## Scheduled edits

The profiles and fixed source templates are in code/fixtures.py. code/scenarios.py creates the schedules and the extra edits. Calibration, validation, variance, first evaluation and second evaluation use initial seeds 1100, 1200, 1300, 1400 and 1500. Add 1009 times the zero-based schedule number for random draws. The profile determines both lag and edit type. When R5 is incompatible with a selected task, an eligible task in the same system replaces it. The noise control uses its own schedule with seed 20270215 and an R3 fallback. All five noise styles use the same random sequence. Session here is a schedule identifier and has no relation to agent batch.

| Code | Final intervention |
|---|---|
| R1 | Append to config.py for a positive lag. At lag zero this is a placeholder for unchanged state |
| R2 | Restore the reference file at the tip |
| R3 | Modify a sibling definition in the same Python file |
| R4 | Insert a local marker adjacent to the defective statement |
| R5 | Change a called function in a different module |
| R6 | Add a comment on the defective line |

A mean over these rows describes a designed workload. Every schedule contains multiple tasks, and agents share schedules. Two sets of 18 evaluation schedules contribute the candidate comparisons. Terms such as primary_test and transport_test in data files identify historical strata only. The revision was informed by prior analysis. Neither stratum is a newly blinded prospective evaluation of the revised rule.

## Decision logic and outcome accounting

code/gate.py implements the unmerged-index check, old-coordinate hunk ranges and structural rules. The line comparison uses two U0 diffs. Insertion anchors are clipped at line 1 and padded by one on both sides. The mixed comparator uses a U3 patch and a U0 tip. The actual application diff always uses three lines of context. Python name resolution is deliberately approximate and ignores dynamic rebinding in the main rule. A class dump includes its methods. Direct calls to names or attribute leaves match all definitions with the same last component.

Each trial constructs a new Git repository with fixed author and timestamp metadata. A diagnostic check is run before a real three-way application. A nonzero diagnostic status is never used as a substitute for the observed index. Each suite uses a new Python interpreter with bytecode and site imports disabled. code/measure.py checks that test identities are unique and captures exception types and truncated messages. The harness checks collection equality across each tip comparison. It records every clean post suite, including no-ops. Application and post-suite counts in the analysis are hypothetical operational work if each policy screened first. They omit validation of the earlier candidate because this is common and already complete. No future edits are changed by a decision.

The balanced score assigns one point per recovery, subtracting 0.75 per conflict, 2 per newly failing application and 0.25 per unresolved or redundant attempt. It divides by all opportunities, including deferrals, and multiplies by 100. These are sensitivity weights, not monetary measures. Always inspect merge_calls, tip_suites and post_suites with the score. The trial screen evaluates the actual nonempty merge before an admission, so a rejected trial still incurs work.

Bootstrap calculations use NumPy default_rng(61026), 10,000 paired draws of observed clusters, pooled numerators and denominators, and percentile limits. The task analysis keeps every agent and schedule for a sampled task together. The separate schedule analysis keeps all sessions and tasks for a sampled schedule together. The historical analysis groups by source commit. No calculation treats the 3,006 repeated opportunities as independent draws.
