# Campaign planner for HackerRank Orchestrate, December 2026

This offline Python agent turns a dated request into a rollout, evidence ledger, and, where appropriate, an experiment. It reads the supplied SQLite archive and the original creative assets. The worked output is used only by the evaluator.

## Reproduce the run

Use Python 3.11 or later with SQLite support. The release was tested with Python 3.12.10. There are no third-party runtime dependencies, model endpoints, API keys or environment variables. If starting from the ZIP, extract its contents directly into `code/` next to the original `dataset/` directory from release `44cc3a7`. Keep `dataset/media/` intact. Run from the repository root.

```sh
python -B code/main.py
```

This produces `output.csv` at the repository root and `code/traces/scored.jsonl` in request order. The data files remain read-only. Run the following checks from the same directory.

```sh
python -B code/evaluation/main.py
python -B code/test_planner.py
```

On systems where Python is installed as `python3`, use that name in all three commands. The evaluator writes `code/evaluation/evaluation.md` and `code/evaluation/usage_report.md`. A failed check returns a nonzero exit code. The two reports include the CSV digest.

## How decisions are made

1. **Retrieve the applicable evidence.** `evidence.py` reads the campaign brief, resolves the request's scope and delivery IDs, joins the served ad and selects reports published by the cutoff. Signed qualifying reconciliations take precedence over operational exports. For a spending limit to count, both its publication and effective date must have arrived. An explicit reference delivery can cross the client boundary for benchmarking only.
2. **Check the creative.** During development I inspected supplied stills and frames at the original video timestamps. `observations.json` is a content-addressed index of those observations. It contains descriptions, timestamps and tags, with no case answers, performance data or allocations. `creative.py` hashes the actual media, intersects timed observations with the served playback segments and checks the catalog copy, CTA, gallery order, language and applicable approval terms. Ad copy and the audience language setting are separate attributes.
3. **Reconstruct mature outcomes.** `planner.py` filters by the exact requested event and secondary metric. An unsettled count remains null. Zero confirmed outcomes gives an undefined unit cost. A measured zero numerator with a positive denominator gives a real 0%. Inclusive guardrails are checked against counts before rounding. A fixed-denominator audit uses the stated worst case only when the request allows that decision.
4. **Optimize the buy.** For divisible inventory, rank by qualifying outcomes per dollar or net contribution per dollar. For a fixed budget these are the marginal gains under the assumption that observed efficiency holds within each approved cap. Allocate the best positive feasible line first, respecting its own cap, the remaining scope cap and any shared ceiling. With disjoint scopes under a common budget, exchanging a lower-ranked dollar for an available higher-ranked one cannot hurt the objective. Ties break by scope and ad ID. Compare full reservations using projected whole outcomes, signed margins and incentives. Enumerate the compatible standalone and bundled bookings for portfolio requests and weight approval rates by their denominators. Leave unsupported funds unallocated.
5. **Explain the evidence.** `experiments.py` checks the delivered versions and assignment audits. It aggregates compatible deliveries with summed spend, outcomes, numerators and denominators. A refill in a separate, unapproved population stays separate. Simultaneous changes support only a full-version comparison. `advice.py` selects a scoped single-change proposal with a switching rule, prices both arms and any setup, and checks sample inventory plus delivery and reporting days when quoted. Test estimates never reduce the rollout balance. `explain.py` records source IDs, counts and client-facing reasons.
6. **Serialize.** `main.plan(archive, request)` returns native arrays and the corresponding trace. The CSV writer uses UTF-8, LF and compact JSON. All plans come through this API. No generated rows are manually patched.

## Verification and limitations

The evaluator reads the saved run, rebuilds the available evidence from the underlying indexes, checks metric and trace consistency and tries alternate feasible booking orders. It also reviews control and treatment membership, secondary checks, media references, proposed tests, prices and dates. The worked-set comparison covers allocation maps, balances and the primary and secondary metric fields supplied for each worked ad/scope pair. The regression suite includes deliberate trace, metric, creative, cost and allocation errors.

The parser and editorial library target the supplied English request and handoff formats. A novel brief or unrecognized asset needs review before reuse on another campaign. The checks share the reviewed creative index, so they cannot independently prove a visual interpretation. The results describe observed efficiency or explicit projections. They are not estimates of statistical significance. The challenge's private grader is separate.

There is no stochastic inference or sampling at runtime. The policy, language templates and local media index are shipped in the archive. Model-call count and inference cost for the scored run are zero. Development assistance is excluded from those figures.
