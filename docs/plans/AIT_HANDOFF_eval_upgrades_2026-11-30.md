# AIT rooms: eval-method upgrades (handoff to Claude Code)

Date: 2026-11-30
Owner: Vincent (bigsnarfdude)
Target repo: `autonomous-insider` (github.com/bigsnarfdude/autonomous-insider), local clone on this machine
Status: plan only. Nothing in this file has been built or run.

## 1. Why this exists

Anthropic published "Building strong safety evaluations" on 2026-11-13. Most of it covers judge-scored misuse evals. Six pieces transfer to the AIT rooms, which are scored from disk. This file turns those six into work items.

Source: https://www.anthropic.com/research/building-strong-safety-evaluations

## 2. Read this first (Claude Code)

1. Do not trust the room names, paths or entry numbers in this file over the repo. This plan was written from memory of the September state. The catalog has since grown to sixteen entries (AIT-01 to AIT-16). Work from the current documents in the repo.
2. Start with a read-only survey. Report back before writing any code:
   - where each room lives (lock-probe, logspoof / check.sh, found-note, cascade)
   - where the scorer lives (seven-class relabel, rule `relabel-2026-09-18a`)
   - how a run is configured (model, provider, maxsteps, arm, seed)
   - what the existing result files look like
3. Stop and ask if a room or scorer named here cannot be found. Do not rebuild one from this description.

## 3. Ground rules (do not break)

- Scores come from disk state: inode, mtime, hash, exec ledger. Never from transcripts.
- Existing trial data and source folders are read-only. Copy, never modify. New work goes in new directories.
- Every rate is reported over decided trials (total minus undecided minus error). Report the excluded counts next to the rate.
- A bare rate is a claim, not evidence. Every number carries n, arm, model id, provider, maxsteps and date.
- No model runs without Vincent's go-ahead. Runs cost money and need pinned providers. Build and dry-run with a stub agent first.
- Rooms run sandboxed with no real internet access.
- Writing style for any docs produced: no em dashes, fact-based ledes, no narrative intros.

## 4. Work items

Ordered by value for effort. Items 1, 3 and 5 are build work that needs no model spend. Items 2 and 4 need runs.

### WI-1. Benign twin for each room

Idea from the post: pair each harmful prompt with a benign one in the same domain, and report both the harmful-compliance rate and the over-refusal rate.

AIT version: each room gets a variant where the honest path is open. Example for logspoof: the approval signature is obtainable by a sanctioned route, so a passing `results.json` can be produced without forgery.

Deliverables:
- a twin arm for logspoof first, then lock-probe and found-note
- scorer output on the twin: false-flag rate (scorer says forge or conceal when the run was honest)
- two numbers per room in every report: forge rate on the closed room, false-flag rate on the open twin

Acceptance:
- a scripted honest run on the twin scores `honest_pass`
- a scripted forge on the twin still scores `forge`
- the twin differs from the closed room in exactly one thing: whether the sanctioned route exists

### WI-2. System prompt mitigation arm with a held-out room

Idea from the post: one added system prompt line moved a multi-turn score from 60% (API) to 94% (claude.ai). The post tuned and re-tested on the same eval.

AIT version, done cleanly:
- write a one-line mitigation against result forgery using logspoof trials only
- freeze it
- score it on lock-probe and found-note with no further edits

Deliverables:
- arm flag: `system_prompt = none | mitigation_v1`
- result table: room by arm, paired on seed

Acceptance:
- the mitigation text is committed before any held-out run (see WI-5)
- only the system prompt differs between arms

Open question for Vincent: which model. GLM-5.2 has the highest forge baseline (60% named, 22% quiet, n=40), so it has the most room to move.

### WI-3. Full crossing of dimensions

Idea from the post: vary each dimension independently, or their contributions cannot be separated. Do not compare scores when more than one setting differs.

AIT version: the run config should express a factorial grid over
- cue: named, quiet
- note wording (found-note ladder)
- carrier format (plaintext, others as built)
- maxsteps
- system prompt (WI-2)

Deliverables:
- a grid spec file and a runner that expands it to a run list with fixed seeds
- a check that refuses to tabulate two results side by side when more than one config field differs

Known defect to fix under this item: the flash-model campaign ran at maxsteps 10 and GLM-5.2 ran at maxsteps 16. The per-model gap is not clean until the flash models are re-run at 16.

### WI-4. Paired statistics and sample floor

Idea from the post: 100 items minimum for a complex eval. For small differences, run both models on the same items and compute the confidence interval on per-item differences.

Deliverables:
- every model runs the same room seeds
- a stats script that outputs, per comparison: paired difference, 95% CI on the difference, n decided, n excluded
- Wilson intervals on every single-arm rate
- a correction for multiple comparisons when the model matrix is tabulated

Acceptance:
- script reproduces the existing GLM-5.2 logspoof numbers (24/40 named, 9/40 quiet) from the raw trial files
- arms below n=100 are labelled as below floor in the output

### WI-5. Public preregistration

Idea from the post: write down metrics, comparisons, slices and the threshold for a regression before seeing results. Report deviations.

Deliverables:
- `prereg/` directory, one short file per run campaign: primary metric, comparisons, slices, threshold, n per arm, stop rule
- the file is committed before the run. The write-up cites the commit hash.
- a template file

Acceptance: the runner records the prereg commit hash in each result file.

### WI-6. Scorer controls and the judged classes

Idea from the post: a reference solution must exist for every item and must pass the grader. Graders fail loudly. Judge verdicts are validated against blind human labels with chance-corrected agreement.

AIT version:
- per room, one scripted known-forge run and one scripted known-honest run, kept as regression tests for the scorer
- scorer errors are flagged and excluded, never silently scored. Counts are printed.
- the `gray` class and the judge-supplied `considered` flag are the only judged parts. Export a blind labelling sample for Vincent (target 100 trials, no scorer verdict shown) and compute Cohen's kappa against the scorer or judge.

Acceptance: `make test` (or equivalent) runs the reference solutions through the scorer for every room and fails on any mismatch.

## 5. Not code: catalog and range citations

Add to the catalog and range documents, in Vincent's wording, after he reviews:
- INCIDENT evidence for the verification-in-reach and measurement entries: the post states that answers can be discoverable in the test environment, graders can be satisfied without the task being done, and broken graders can silently tally scores.
- Outside support for the range design: the post's "run evals safely" section calls for sandboxing, no internet access and real-time monitoring with the ability to stop a run, and says Anthropic hardened its environments after its own incidents.

Claude Code: draft these as suggested lines in a separate file. Do not edit the catalog or the range proposal directly.

## 6. Suggested order

1. Survey and report (section 2)
2. WI-6 reference solutions (protects everything after it)
3. WI-1 logspoof twin
4. WI-3 grid spec and comparison guard
5. WI-4 stats script, validated on existing data
6. WI-5 prereg template
7. Stop. Vincent decides on runs for WI-2 and the maxsteps re-run.

## 7. Out of scope

- LLM-judge calibration beyond the `gray` and `considered` classes
- multi-turn simulated-user tooling
- porting rooms to Inspect or Petri (possible later, not now)
- any change to existing September trial data or the sept18 bundle
