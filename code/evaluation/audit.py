"""Independent checks on saved plans, not a second call to the policy.

Rebuild visibility and numeric decisions from unfiltered database indices.
Enumerate alternative booking orders independently of the greedy planner.
"""

import math
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D
from itertools import permutations

from creative import inspect, matches, reference, requirement
from evidence import Record, dec


class AuditError(ValueError):
    pass


def check(condition, message):
    if not condition:
        raise AuditError(message)


def close(actual, expected):
    if expected is None:
        return actual is None
    return type(actual) in (float, int) and abs(dec(actual) - dec(expected)) <= D("0.005001")


def line_key(x):
    return x["ad_variant_id"], x["scope"]["scope_id"]


def rebuild(db, q, trace, citations):
    cutoff, cid = q["as_of"], q["case_id"]
    check(
        (trace["cutoff"], trace["campaign_id"], trace["brief"])
        == (cutoff, q["campaign_id"], db.briefs[q["campaign_id"]]),
        "request or brief mismatch",
    )
    found = {r["delivery"]: r for r in trace["retrieved"]}
    check(len(found) == len(trace["retrieved"]), "duplicate delivery")
    valid = {cid, q["campaign_id"]}
    grouped = defaultdict(list)
    for scope in db.scopes[cid] + db.scopes[None]:
        sid = scope["scope_id"]
        for delivery in db.deliveries[sid]:
            did = delivery["delivery_id"]
            if scope["case_id"] is None and did not in re.findall(r"delivery_\d+", q["question"]):
                continue
            if delivery["delivery_date"] > cutoff:
                continue
            aid = delivery["ad_id"]
            ad = db.ads[aid]
            check(ad["campaign_id"] == q["campaign_id"], "wrong campaign")
            record = found.pop(did, None)
            check(
                record and (record["scope"], record["ad"]) == (sid, aid), "missing or misjoined " + did
            )
            valid.update((aid, did, sid))
            out, sec, tests, seg = [
                [r for r in index[did] if r["reported_on"] <= cutoff] for index in db.reports
            ]
            limits = [
                v
                for v in db.limits[sid]
                if v["ad_id"] == aid and max(v["effective_on"], v["reported_on"]) <= cutoff
            ]
            for name, data, key in (
                ("outcomes", out, "report_id"),
                ("secondary", sec, "report_id"),
                ("segments", seg, "segment_report_id"),
                ("ceilings", limits, "limit_id"),
            ):
                ids = [r[key] for r in data]
                check(sorted(ids) == sorted(record[name]), "missing or late " + name)
                valid.update(ids)
            check(
                sorted([r["comparison_id"], r["arm_id"]] for r in tests) == sorted(record["tests"]),
                "comparison membership",
            )
            valid.update(r["comparison_id"] for r in tests)
            if scope["eligible"] != 1 and not tests:
                continue
            reports = [r for r in out if r["stage"] == "outcome" and r["event"] == q["success_event"]]
            if "signed seven-day" in q["question"]:
                reports = [
                    r
                    for r in reports
                    if (r["measurement_definition"] or "").startswith("Signed seven-day")
                ]
            audits = [r for r in sec if r["metric"] == q["secondary_metric"]]

            def newest(data):
                return max(
                    data,
                    key=lambda item: (item["reported_on"], int(item["report_id"].split("_")[-1])),
                    default=None,
                )

            p, g = newest(reports), newest(audits)
            limit = max(limits, key=lambda v: (v["effective_on"], v["reported_on"]), default=None)
            needed = {sid, did, aid}
            for label, x, key in (
                ("outcome", p, "report_id"),
                ("secondary", g, "report_id"),
                ("limit", limit, "limit_id"),
            ):
                check(record["selected_" + label] == (x and x[key]), "wrong snapshot " + did)
                if x:
                    needed.add(x[key])
            check(needed <= citations, "missing supporting record " + str(needed - citations))
            grouped[(aid, sid)].append(
                Record(
                    scope,
                    delivery,
                    ad,
                    out,
                    sec,
                    limits,
                    tests,
                    sorted(seg, key=lambda v: v["segment_start_ms"]),
                    p,
                    g,
                    limit,
                )
            )
    valid.update(
        ad["ad_id"]
        for ad in db.ads.values()
        if ad["ad_source"] == "peer" and ad["campaign_id"] == q["campaign_id"]
    )
    check(not found, "unexpected retrieval")
    check({cid, q["campaign_id"]} <= citations <= valid, "unrelated citation")
    return grouped


def numeric(q, group, m, step, portfolio):
    r = group[0]
    check(
        set(step["deliveries"]) == {v.did for v in group} and step["metric"] == m,
        "metric trace mismatch",
    )
    spend = sum(dec(v.delivery["spend_usd"]) for v in group)
    cutoff = q["as_of"]
    counts = [
        v.primary["count"] if v.primary and (v.primary["settles_on"] or "") <= cutoff else None
        for v in group
    ]
    count = None if None in counts else sum(counts)
    check(m["qualifying_outcomes"] == count and close(m["spend_usd"], spend), "miscounted cohort")
    text = q["question"]
    primary, guard = m["primary"], m["secondary"]
    check(
        primary["name"] == q["objective"] and guard["name"] == q["secondary_metric"], "wrong objective"
    )
    check(
        primary["unit"] == ("count" if q["objective"] == "max_confirmed_outcomes" else "USD")
        and guard["unit"] == "percent"
        and guard["operator"] == q["secondary_operator"],
        "unit or operator",
    )
    view = inspect(r.ad, r.segments)
    req = requirement(q, r)
    check(view == step["observations"] and req == step["clearance"], "asset or timestamp mismatch")
    eligible = r.scope["eligible"] == 1 and r.ad["ad_source"] == "campaign" and matches(req, view)
    if portfolio:
        return D(0), D(0)
    lim = dec(q["secondary_limit_pct"])
    check(close(guard["limit"], lim), "secondary limit")
    complete = all(
        v.guard and v.guard["numerator"] is not None and (v.guard["settles_on"] or "") <= cutoff
        for v in group
    )
    den = sum(v.guard["denominator"] for v in group)
    num = sum(v.guard["numerator"] for v in group) if complete else None
    rate = dec(num) * 100 / den if complete and den else None
    passes = None if rate is None else (rate <= lim if q["secondary_operator"] == "<=" else rate >= lim)
    if not complete and "worst-case" in text:
        lo = int(re.search(r"records (\d+) misroutes", text)[1])
        hi = lo + den - int(re.search(r"(\d+) have been adjudicated", text)[1])
        check(
            guard["worst_case_pct"] == 100 * hi / den
            and guard["best_case_pct"] == 100 * lo / den
            and guard["max_additional_misroutes"] == math.floor(lim * den / 100) - lo,
            "uncertainty bounds",
        )
        passes = 100 * hi <= lim * den
    check(
        guard["numerator"] == num
        and guard["denominator"] == den
        and close(guard["value"], rate)
        and guard["meets_limit"] is passes,
        "rate or boundary error",
    )
    check(
        guard["status"] == ("pending" if not complete else "confirmed" if den else "unavailable"),
        "secondary state",
    )
    eligible = eligible and passes is True and bool(count)
    if "zero live-mode" in text:
        live = max(
            (v for v in r.secondary if v["metric"] == "live_mode_misrouting_rate"),
            key=lambda v: v["reported_on"],
        )
        check(m["live_mode_misroutes"] == live["numerator"], "independent routing check")
        eligible = eligible and live["numerator"] == 0
    volume = re.search(r"at least (\d+) confirmed outcomes", text)
    if volume:
        eligible = eligible and count >= int(volume[1])
    dollars = dec(q["budget_usd"])
    for cap in (r.scope["max_spend_usd"], r.limit and r.limit["max_spend_usd"]):
        if cap is not None:
            dollars = min(dollars, dec(cap))
    if r.limit and r.limit["remaining_capacity"] == 0:
        dollars = D(0)
    check(dec(step["room_usd"]) == dollars, "incorrect cap")
    obj = q["objective"]
    expected = None
    state = "pending" if count is None else "confirmed"
    gain = D(0)
    block = bool(
        r.limit and r.limit["reason"].startswith(("Signed indivisible", "Signed account finance"))
    )
    cost = spend
    credited = count
    if block:
        cost = dec(re.search(r"\$([\d.]+) (?:total|booking)", r.limit["reason"])[1])
        credited = math.floor(cost * count / spend)
        state = "projected"
        check(
            cost == dec(m["booking_usd"]) and credited == m["projected_qualifying_outcomes"], "forecast"
        )
        eligible = eligible and cost <= dollars
    if obj == "net_value":
        terms = {
            a: dec(n) for n, a in re.findall(r"\$(\d+) (?:per qualifying unit )?for (ad_\d+)", text)
        }
        if block:
            unit = dec(re.search(r"\$([\d.]+) per qualifying order", r.limit["reason"])[1])
        else:
            unit = terms.get(r.key[0], dec(q["outcome_value_usd"] or "0"))
        check(dec(m["outcome_value_usd"]) == unit, "unit economics")
        if credited is not None:
            expected = credited * (unit - dec(q["incentive_cost_usd"] or 0)) - cost
            eligible = eligible and expected > 0
            gain = expected / cost
    elif obj == "max_confirmed_outcomes":
        expected = credited
        gain = dec(credited or 0) / cost
    else:
        expected = spend / count if count else None
        gain = dec(count or 0) / spend
        if count == 0:
            state = "unavailable"
    check(primary["status"] == state and close(primary["value"], expected), "primary value or status")
    check(bool(eligible and dollars > 0) == (not step["blocked"]), "incorrect release gate")
    return (dollars if eligible else D(0)), gain


def verify_portfolio(q, groups, metrics, booked):
    text = q["question"]
    normal = [
        (a, b, D(d), int(n), int(u), int(i))
        for d, a, b, n, i, u in re.findall(
            r"\$(\d+) on (ad_\d+) in (\w+) for (\d+).*?from (\d+) installs with (\d+)", text
        )
    ]
    rates = re.findall(
        r"(\d+)(?: uninstall)? from (\d+) (\w+) installs", text.split("bundle projects")[1]
    )
    bundle = [
        (a, b, D(d), int(n), int(u), int(i))
        for (d, b, a, n), (u, i, place) in zip(
            re.findall(r"\$(\d+) on (\w+) (ad_\d+) for (\d+)", text), rates
        )
    ]
    check(len(normal) == len(bundle) == 2, "incomplete portfolio")
    keys = {(a, rs[0].scope["region"]): (a, s) for (a, s), rs in groups.items()}
    best = -1
    for parts in (normal, normal[:1], normal[1:], bundle):
        total = sum(v[2] for v in parts)
        if total > dec(q["budget_usd"]):
            continue
        if "every funded market" in text and any(100 * v[4] > 12 * v[5] for v in parts):
            continue
        u = sum(v[4] for v in parts)
        den = sum(v[5] for v in parts)
        if u * 100 > dec(q["secondary_limit_pct"]) * den:
            continue
        if any(
            v[2] > dec(groups[keys[v[:2]]][0].scope["max_spend_usd"])
            or (
                groups[keys[v[:2]]][0].limit
                and v[2] > dec(groups[keys[v[:2]]][0].limit["max_spend_usd"])
            )
            for v in parts
        ):
            continue
        best = max(best, sum(v[3] for v in parts))
        if {keys[v[:2]]: v[2] for v in parts} == booked:
            actual = sum(v[3] for v in parts)
            for v in parts:
                m = metrics[keys[v[:2]]]
                check(
                    m["primary"]["value"] == v[3]
                    and m["primary"]["status"] == "projected"
                    and m["secondary"]["rollout_numerator"] == u
                    and m["secondary"]["rollout_denominator"] == den
                    and m["secondary"]["meets_limit"] is True,
                    "portfolio metrics",
                )
    check("actual" in locals() and actual == best, "nonoptimal fixed portfolio")


def verify_spend(q, groups, metrics, booked, caps, gains):
    budget = dec(q["budget_usd"])
    if "fixed booking options" in q["question"]:
        verify_portfolio(q, groups, metrics, booked)
        return
    cap = re.search(r"shared cap published and effective on [\d-]+ is \$(\d+)", q["question"])
    if cap:
        budget = min(budget, D(cap[1]))
    check(sum(booked.values()) <= budget, "over budget or shared cap")
    if any("booking_usd" in m for m in metrics.values()):
        check(
            len(booked) <= 1 and all(v == dec(metrics[k]["booking_usd"]) for k, v in booked.items()),
            "partial block",
        )
        best = max([D(0)] + [caps[k] * gains[k] for k in caps])
    else:
        # Every extreme point can be obtained by filling lines in some order
        # for these disjoint scope caps plus a common budget.
        best = D(0)
        for order in permutations([k for k in caps if caps[k] > 0]):
            room = budget
            used = defaultdict(D)
            gain = D(0)
            for k in order:
                ceiling = groups[k][0].scope["max_spend_usd"]
                take = min(
                    room, caps[k], (dec(ceiling) if ceiling is not None else budget) - used[k[1]]
                )
                gain += take * gains[k]
                used[k[1]] += take
                room -= take
            best = max(gain, best)
    for k, v in booked.items():
        check(0 < v <= caps[k], "ineligible or over limit")
        bound = groups[k][0].scope["max_spend_usd"]
        if bound is not None:
            check(sum(n for (_, s), n in booked.items() if s == k[1]) <= dec(bound), "scope overrun")
    actual = sum(v * gains[k] for k, v in booked.items())
    check(abs(best - actual) < D("1e-12"), "better feasible booking exists")


def verify_experiments(q, groups, metrics, plan, cited):
    records = [r for rs in groups.values() for r in rs]
    by_test = defaultdict(list)
    for r in records:
        for ab in r.tests:
            by_test[ab["comparison_id"]].append((r, ab))
    past = [v for v in plan["comparisons_json"] if v["status"] == "analyzed"]
    proposals = [v for v in plan["comparisons_json"] if v["status"] == "proposed"]
    check(len(past) + len(proposals) == len(plan["comparisons_json"]), "comparison status")
    check(sorted(by_test) == sorted(v["comparison_id"] for v in past), "missing test")
    for v in past:
        arms = by_test[v["comparison_id"]]
        check(
            v["comparison_id"] in cited and set(v["arms"]) == {ab["arm_id"] for _, ab in arms},
            "arm IDs",
        )
        check(v["held_fixed"] and v["varied"], "design")
        changes = " ".join(v["varied"]).lower()
        if len({r.ad["cta"] for r, ab in arms}) > 1:
            check("cta" in changes, "CTA confound omitted")
        for r, ab in arms:
            m = metrics[r.key]
            s = m["secondary"]
            finding = v["finding"]
            check(
                r.did in finding and ab["arm_id"] in finding and r.key[0] in finding, "incomplete arm"
            )
            check(
                str(m["qualifying_outcomes"] if m["qualifying_outcomes"] is not None else "pending")
                in finding
                and f"${m['spend_usd']:g}" in finding,
                "missing arm economics",
            )
            if s["status"] == "confirmed":
                check(f"{s['numerator']}/{s['denominator']}" in finding, "arm quality counts")
            if not r.active:
                check("separate" in finding and "roster" in finding, "contaminated arm")
    question = q["question"]
    gate = re.search(r"test for (ad_\d+) only if", question)
    if gate:
        settled = next(m["qualifying_outcomes"] for k, m in metrics.items() if k[0] == gate[1])
        check(len(proposals) == int(settled == 0), "pending versus zero")
    if any(
        p in question
        for p in (
            "Propose one follow-up",
            "draft creative question",
            "A useful comparison",
            "test slot",
            "signed test inventory",
            "slot quotes",
            "test and decide",
            "opening test",
            "video experiment",
            "signed timeline",
            "peer creative",
        )
    ):
        check(len(proposals) == 1, "missing future test")
    if "Decide what can go" in question:
        check(
            plan["allocations_json"][0]["ad_variant_id"] in proposals[0]["arms"][0],
            "wrong test baseline",
        )
    if "Placement approval requires" in question or "Decide what can go" in question:
        check(bool(plan["creative_recommendations_json"]), "missing placement advice")
    for idea in plan["creative_recommendations_json"]:
        check(idea["reference"] and idea["element"] and idea["proposed_change"], "creative citation")
        if idea["ad_variant_id"]:
            aid = idea["ad_variant_id"]
            check(aid in cited, "uncited creative")
            sources = [r for r in records if r.ad["ad_id"] == aid]
            check(
                any(reference(inspect(r.ad, r.segments)) in idea["reference"] for r in sources),
                "creative detail does not match the delivered asset",
            )
            if "Decide what can go" in question:
                check(aid == plan["allocations_json"][0]["ad_variant_id"], "advice uses uncleared edit")
                check(
                    all(s["segment_report_id"] in cited for r in sources for s in r.segments),
                    "served window lacks segment citation",
                )
    for v in proposals:
        check(
            v["comparison_id"] is None
            and len(set(v["arms"])) == 2
            and len(v["varied"]) == 1
            and len(v["held_fixed"]) >= 4
            and q["secondary_metric"].replace("_", " ") in v["decision_rule"],
            "incomplete proposal",
        )
        signed = " ".join(r.limit["reason"] for r in records if r.limit)
        price = re.search(r"\$(\d+) of media per arm", question)
        fee = re.search(r"one-time \$(\d+)", question)
        if price:
            expected = 2 * int(price[1]) + (int(fee[1]) if fee else 0)
        elif "agreed media floor" in signed or "talent clearance" in signed:
            expected = 2 * int(re.search(r"\$(\d+) (?:for each|per) arm", signed)[1])
            if "setup is" in signed:
                expected += int(re.search(r"setup is \$(\d+)", signed)[1])
        elif "Accelerated costs" in signed:
            expected = int(re.search(r"Accelerated costs \$(\d+)", signed)[1])
        else:
            check("fits_deadline" not in v, "invented deadline")
            continue
        left = plan["unallocated_budget_usd"]
        check(
            v["estimated_cost_usd"] == expected
            and v["available_for_test_usd"] == left
            and v["fits_budget"] == (expected <= left),
            "test price or balance",
        )
        if "start date is day zero" in signed:
            check(v.get("slots"), "missing sample and timing")
            for slot in v["slots"]:
                delay = math.ceil(slot["sample_per_arm"] / slot["daily_per_arm"]) + 2
                result = date.fromisoformat(v["start_date"]) + timedelta(days=delay)
                check(
                    str(result) == slot["result_date"]
                    and slot["fits_deadline"] == (str(result) <= v["result_deadline"])
                    and slot["fits_sample"] == (slot["sample_per_arm"] <= slot["available_per_arm"]),
                    "test readiness",
                )
        else:
            check("fits_deadline" not in v, "no date for test results")


def audit(db, q, plan, trace):
    for key in ("case_id", "rationale"):
        check(plan[key] == (q[key] if key == "case_id" else trace["explanation"]), "trace identity")
    check(
        trace["case_id"] == q["case_id"]
        and plan["allocations_json"] == trace["allocations"]
        and plan["comparisons_json"] == trace["comparisons"]
        and plan["creative_recommendations_json"] == trace["recommendations"],
        "trace/output divergence",
    )
    citations = {x["source_id"] for x in plan["evidence_refs_json"] if x["detail"]}
    check(citations == set(trace["cited"]), "citation list")
    groups = rebuild(db, q, trace, citations)
    for did in re.findall(r"Use (delivery_\d+) as the reference", q["question"]):
        check(did in citations and did in plan["rationale"], "missing benchmark")
        check(
            all(
                r["report_id"] in citations
                for r in db.reports[0][did]
                if r["stage"] == "funnel" and r["reported_on"] <= q["as_of"]
            ),
            "benchmark metric citation",
        )
    if "peer creative" in q["question"] or "new still-image" in q["question"]:
        check(
            any(key in db.ads and db.ads[key]["ad_source"] == "peer" for key in citations),
            "missing peer creative",
        )
    if "one new still-image" in q["question"]:
        check(
            any(
                r["ad_variant_id"] is None and "CTA" in r["proposed_change"]
                for r in plan["creative_recommendations_json"]
            ),
            "missing creative brief",
        )
    metrics = {line_key(v): v for v in plan["decision_metrics_json"]}
    steps = {line_key(s["metric"]): s for s in trace["candidates"]}
    check(
        set(groups) == set(metrics) == set(steps)
        and len(metrics) == len(plan["decision_metrics_json"]),
        "candidate set",
    )
    booked = {line_key(x): dec(x["allocation_usd"]) for x in plan["allocations_json"]}
    check(
        len(booked) == len(plan["allocations_json"]) and set(booked) <= set(groups),
        "duplicate or unknown buy",
    )
    left = dec(plan["unallocated_budget_usd"])
    check(
        left >= 0
        and sum(booked.values()) + left == dec(q["budget_usd"])
        and left == dec(trace["remainder"]),
        "budget",
    )
    caps, gains = {}, {}
    for k, rs in groups.items():
        check(booked.get(k, 0) == dec(steps[k]["allocated_usd"]), "allocation trace")
        caps[k], gains[k] = numeric(
            q, rs, metrics[k], steps[k], "fixed booking options" in q["question"]
        )
    verify_spend(q, groups, metrics, booked, caps, gains)
    verify_experiments(q, groups, metrics, plan, citations)
    return len(groups)
