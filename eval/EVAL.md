# Frozen eval: API-to-Browser Fallback Router

## Version 1 (current)

FROZEN by evalkit (see FROZEN.md for the hash and date). 100 cases:
70 dev, 30 holdout.

Do not edit after freezing: any change to the cases, the scorer, or
the pass thresholds invalidates the result. If a case is found broken
(ambiguous setup, wrong expected value), record a dated freeze
amendment in FROZEN.md BEFORE the holdout run, with the reason. The
holdout runs once, and a holdout failure is reported, not tuned away.
Dev is for tuning.

## What this proves

The router's whole loop, minus the live browser: fetch-leg
classification of every failure class and its precedence rules,
routing policy (fallback only on the defined trigger set, never on
success, retry cap, extendable and restrictable trigger sets,
validation), full routing against a localhost server with a fake
browser leg (every demo page, retry-then-success, factory failure,
honest failures after the cap, no-fallback kinds, lazy browser
creation), the unified result shape, per-run state records and the
append-only ledger, the browser-leg contract, and the CLI's exit
codes.

## What this does not prove

The live-browser path (real headless Chromium through the Node CDP
bridge) is exercised by the demo (`python demo/demo.py`, evidence in
`demo/evidence.txt`) and by tests/test_browser.py, not by this frozen
set: a live browser cannot be frozen. There is no model in this
project: every decision is classification and policy, in Python.

## Cases

100 cases in `eval_set.json`: 70 dev, 30 holdout. Each case names an
operation and the exact result the code must produce. `kind` names the
behavior the case proves.

| kind | dev | holdout | what it proves |
|---|---|---|---|
| classify | 26 | 10 | every failure class, precedence (404 before markers, 403/429 before markers, blocked marker before marker_missing, empty before marker_missing), title extraction, marker_found semantics, custom blocked markers |
| policy | 10 | 4 | fallback_reason per kind, custom trigger sets, empty set, validation errors, defaults and to_dict |
| router | 19 | 9 | full routing end to end on the local server: every page, retry cap, retry-then-success, factory failure, honest failures, no-fallback kinds, lazy browser, state records, unified shape |
| result | 6 | 3 | summary strings, fell_back, attempt rounding, to_dict with and without content |
| state | 5 | 2 | ledger events, state.json keys, read-back, content excerpt, JSONL lines, no temp files left |
| browser | 2 | 1 | fake-leg list consumption, missing-bridge error, EXTRACT_JS contents |
| cli | 2 | 1 | exit 0 on served fetch, exit 1 on honest failure, exit 2 on missing args |

## Pass threshold

100% dev, 100% holdout. A case that produces a different value, a
different error, or a different step outcome fails.
