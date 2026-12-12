"""Evaluate the saved scored run and compare numeric fields on the worked set."""

import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit import audit, check, line_key
from evidence import DATA, FIELDS, ROOT, Archive, compact, rows
from main import plan

CODE = Path(__file__).resolve().parents[1]


def parse(path):
    check(b"\r" not in path.read_bytes(), "CSV requires LF")
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        check(tuple(reader.fieldnames) == FIELDS, "header differs")
        data = {}
        for r in reader:
            check(
                len(r) == len(FIELDS) and all(r.values()) and r["case_id"] not in data,
                "missing cell or duplicate",
            )
            r["unallocated_budget_usd"] = float(r["unallocated_budget_usd"])
            for key in FIELDS:
                if key.endswith("_json"):
                    cell = r[key]
                    arr = json.loads(cell)
                    check(
                        isinstance(arr, list)
                        and all(isinstance(v, dict) for v in arr)
                        and compact(arr) == cell,
                        "invalid " + key,
                    )
                    r[key] = arr
            data[r["case_id"]] = r
    return data


def samples(db):
    expected = {o["case_id"]: o for o in rows(DATA / "sample_output.csv")}
    correct = metrics = total = 0
    for q in rows(DATA / "sample_marketing_requests.csv"):
        answer, _ = plan(db, q)
        worked = expected[q["case_id"]]

        def amounts(arr):
            return {line_key(a): a["allocation_usd"] for a in arr}

        correct += int(
            amounts(answer["allocations_json"]) == amounts(json.loads(worked["allocations_json"]))
            and answer["unallocated_budget_usd"] == float(worked["unallocated_budget_usd"])
        )
        predicted = {line_key(m): m for m in answer["decision_metrics_json"]}
        for m in json.loads(worked["decision_metrics_json"]):
            total += 1
            actual = predicted.get(line_key(m), {})
            metrics += int(
                all(
                    actual.get(section, {}).get(k) == m[section][k]
                    for section in ("primary", "secondary")
                    for k in ("name", "unit", "value", "status", "meets_limit", "limit", "operator")
                    if k in m[section]
                )
            )
    return correct, len(expected), metrics, total


def main():
    db = Archive()
    out = ROOT / "output.csv"
    dest = CODE / "evaluation"
    data = parse(out)
    requests = rows(DATA / "marketing_requests.csv")
    ids = [q["case_id"] for q in requests]
    traces = [
        json.loads(line)
        for line in (CODE / "traces" / "scored.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    check(
        len(ids) == len(set(ids)) == 500
        and set(ids) == set(data)
        and [t["case_id"] for t in traces] == ids,
        "case coverage",
    )
    ok, all_samples, metrics, total = samples(db)
    verdicts = []
    failed = []
    for q, t in zip(requests, traces):
        cid = q["case_id"]
        row = data[cid]
        try:
            n = audit(db, q, row, t)
            status = "PASS"
            reason = f"{len(t['retrieved'])} deliveries by {q['as_of']}, {n} ad/scope checks. "
            used = [
                f"{a['ad_variant_id']}/{a['scope']['scope_id']} ${a['allocation_usd']:g}"
                for a in row["allocations_json"]
            ]
            reason += (
                (", ".join(used) if used else "Hold all")
                + " meets the "
                + q["objective"].replace("_", " ")
                + " rule. "
            )
            reason += f"${row['unallocated_budget_usd']:g} left. "
            reason += " ".join(
                "Checked " + (x["comparison_id"] or "proposed test") + "." for x in t["comparisons"]
            )
        except (ValueError, KeyError, TypeError, IndexError, ZeroDivisionError, StopIteration) as error:
            status = "FAIL"
            reason = f"{type(error).__name__} {error}"
            failed.append((cid, reason))
        verdicts.append(f"| {cid} | {status} | {reason.strip()} {row['rationale'].replace('|', '/')} |")
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    passed = len(ids) - len(failed)
    report = f"""# Scored run evaluation

**{passed} of {len(ids)} passed the local checks.** These are reproducibility and policy checks. The organizer's score and hidden labels are unavailable.

The 37 worked requests are separate. Allocation maps and balances match on {ok}/{all_samples}. The primary and secondary fields in the worked metrics match on {metrics}/{total} ad and scope pairs. Free text is evaluated for structure and evidence, with no exact-text target.

The evaluator reads the saved CSV and trace lines. It rebuilds the allowed record set from raw database indexes, checks the brief, timestamps, effective limits, selected reports and citation IDs, and verifies that every decision matches the saved trace. It recomputes counts, rates, settlement states, guardrails, signed economics and projections. It checks comparison membership, delivered cohorts, CTA changes, test controls, sample limits, prices and result dates where supplied.

For divisible buys it enumerates alternative filling orders. It checks full reservations against the other indivisible quotes and tests compatible portfolios against pooled limits. All budget checks use unrounded amounts. A pass means these checks found no discrepancy. Creative fit uses the same reviewed media annotations as the planner. It cannot independently certify the annotations, judge every prose claim or estimate future causal lift.

CSV SHA-256 `{sha}`. The trace is in `traces/scored.jsonl` in request order.

| Request | Verdict | Evidence, decision and explanation |
| --- | --- | --- |
"""
    (dest / "evaluation.md").write_text(
        report + "\n".join(verdicts) + "\n", encoding="utf-8", newline="\n"
    )
    calls, inputs, outputs = [
        sum(t[k] for t in traces) for k in ("calls", "input_tokens", "output_tokens")
    ]
    check(calls == inputs == outputs == 0, "unexpected model use")
    usage = f"""# Final scored run usage

The offline Python agent generated plans for {len(traces)} requests. Its runtime uses SQLite, verified media annotations, arithmetic, search and text templates. No provider, model or paid endpoint was invoked.

| Provider | Model | Calls | Input tokens | Output tokens | Total tokens | Estimated cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| None | None | {calls} | {inputs} | {outputs} | {inputs + outputs} | 0.00 |

Average per request across {len(traces)} scored cases is 0 input, 0 output and 0 total model tokens. Estimated inference cost is $0.00 total and $0.00 per request. This excludes development assistance, media review, local computing costs and sample validation. Usage comes from the trace for the final scored run.

CSV SHA-256 `{sha}`
"""
    (dest / "usage_report.md").write_text(usage, encoding="utf-8", newline="\n")
    print(
        f"Scored checks {passed}/{len(ids)}. Sample allocations {ok}/{all_samples}, metrics {metrics}/{total}."
    )
    for row in failed[:12]:
        print(*row)
    if failed or ok != all_samples or metrics != total:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
