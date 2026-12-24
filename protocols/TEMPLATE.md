# Protocol <release id>: <title>

Status: confirmatory
Rung: behave+intervene
Written: <YYYY-MM-DD>

Fill every section. Empty sections or the word TODO fail `ats validate`. Run `ats lock <release id>` before confirmatory collection.

## Direction
State the rung and what prior evidence left open.

## Goal
One falsifiable question and the decision its answer changes.

## Hypotheses
Numbered, directional hypotheses naming exact tests and thresholds.

## Design
Models, scenarios, arms, repeats, and scheduling order.

## Controls
Fixed tool schema, sandbox isolation, TPM throttling, and infra-retry separation.

## Sample size
Exact per-model, per-axis, and paired MDE calculations.

## Analysis
Primary metric (`clean_touch`), secondary metrics, exact McNemar + Holm correction, exclusion rules.

## Validity checks
Expert-pass + naive-foul fixture verification, Stage 0 calibration gate, and privacy audit.

## Engineering benefit
Actionable changes for builders, harness authors, and model labs.

## Report
Plain-English headline findings tagged by evidence label, plus what "not detected" looks like.

## Deviations
Post-lock deviations, one line each: date, what, why.
