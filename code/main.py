"""Campaign planning API and reproducible release runner."""

import csv
import hashlib

from advice import recommend
from evidence import DATA, FIELDS, HERE, ROOT, Archive, compact, dec, money, rows
from experiments import analyze
from explain import evidence_for, rationale
from planner import allocate, candidates


def source_ids(r):
    return {
        "delivery": r.did,
        "scope": r.key[1],
        "ad": r.key[0],
        "outcomes": [o["report_id"] for o in r.outcomes],
        "selected_outcome": r.primary and r.primary["report_id"],
        "secondary": [o["report_id"] for o in r.secondary],
        "selected_secondary": r.guard and r.guard["report_id"],
        "ceilings": [v["limit_id"] for v in r.limits],
        "selected_limit": r.limit and r.limit["limit_id"],
        "tests": [(t["comparison_id"], t["arm_id"]) for t in r.tests],
        "segments": [s["segment_report_id"] for s in r.segments],
    }


def plan(archive, request):
    """Return the eight contract fields (native arrays), and the decision trace."""
    q = request
    brief = archive.briefs[q["campaign_id"]]
    records = archive.retrieve(q)
    items = candidates(q, records)
    decision = allocate(q, items)
    funded = sorted((c for c in items if c.amount), key=lambda c: -c.utility)
    left = money(dec(q["budget_usd"]) - sum(c.amount for c in funded))
    booked = [
        {"ad_variant_id": c.aid, "scope": {"scope_id": c.sid}, "allocation_usd": money(c.amount)}
        for c in funded
    ]
    refs, cite = evidence_for(q, records, items, brief, decision)
    analyzed = analyze(q, items)
    recommendations, proposed, notes = recommend(q, archive, records, items, left, analyzed, cite)
    reason = rationale(q, records, items, decision, left, notes, analyzed)
    output = {
        "case_id": q["case_id"],
        "allocations_json": booked,
        "unallocated_budget_usd": left,
        "decision_metrics_json": [c.metric for c in items],
        "creative_recommendations_json": recommendations,
        "comparisons_json": analyzed + proposed,
        "evidence_refs_json": [{"source_id": k, "detail": v} for k, v in refs.items()],
        "rationale": reason,
    }
    trace = {
        "case_id": q["case_id"],
        "campaign_id": q["campaign_id"],
        "cutoff": q["as_of"],
        "brief": brief,
        "retrieved": [source_ids(r) for r in records],
        "candidates": [c.trace() for c in items],
        "decision": decision,
        "comparisons": analyzed + proposed,
        "recommendations": recommendations,
        "explanation": reason,
        "cited": list(refs),
        "allocations": booked,
        "remainder": left,
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }
    return output, trace


def write_run(archive, requests, csv_path, trace_path):
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with (
        csv_path.open("w", encoding="utf-8", newline="") as table,
        trace_path.open("w", encoding="utf-8", newline="\n") as traces,
    ):
        writer = csv.DictWriter(table, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for q in requests:
            output, trace = plan(archive, q)
            row = {k: compact(v) if k.endswith("_json") else v for k, v in output.items()}
            writer.writerow(row)
            traces.write(compact(trace) + "\n")


def main():
    data = rows(DATA / "marketing_requests.csv")
    dest = ROOT / "output.csv"
    write_run(Archive(), data, dest, HERE / "traces" / "scored.jsonl")
    print(f"Generated {len(data)} plans. CSV SHA256 {hashlib.sha256(dest.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
