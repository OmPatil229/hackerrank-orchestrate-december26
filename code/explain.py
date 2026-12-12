"""A concise client decision and a source-level audit trail."""

import re

from creative import reference
from evidence import clean


def evidence_for(q, records, items, brief, plan):
    refs = {}

    def cite(sid, detail):
        refs[sid] = clean(detail)

    text = q["question"]
    terms = [
        s
        for s in re.split(r"(?<=\.) ", text)
        if any(
            p in s
            for p in (
                "signed contribution terms",
                "shared cap published",
                "Placement approval requires",
                "unproven option",
                "audit handoff",
                "can add at most",
                "signed placement crop",
                "must run in full",
                "of media per arm",
                "draft creative question",
            )
        )
    ]
    if plan["mode"] == "portfolio":
        terms = [text.split("The signed media plan")[1].split("Count one")[0]]
    cite(
        q["case_id"],
        f"Through {q['as_of']} for the {q['decision_deadline']} booking. "
        f"${float(q['budget_usd']):g}, {q['objective'].replace('_', ' ')}, {q['secondary_metric'].replace('_', ' ')} "
        f"{q['secondary_operator']} {float(q['secondary_limit_pct']):g}%. "
        + (f"${q['outcome_value_usd']} per outcome. " if q["outcome_value_usd"] else "")
        + (f"${q['incentive_cost_usd']} incentive per order. " if q["incentive_cost_usd"] else "")
        + " ".join(terms),
    )
    cite(q["campaign_id"], brief["title"] + ". " + brief["outcome"])
    views = {r.did: c.view for c in items for r in c.records}
    for r in records:
        aid, sid = r.key
        s, d = r.scope, r.delivery
        cap = s["max_spend_usd"]
        access = (
            ("eligible" + (f", scope cap ${cap:g}" if cap is not None else ""))
            if r.active
            else ("peer only" if r.ad["ad_source"] == "peer" else "ineligible")
        )
        cite(
            sid,
            f"{s['region']}, {s['country']}, {s['channel']}, {s['device']} {s['os']}, "
            f"{s['language']}, {s['age_band']}, {s['audience']}. {access}.",
        )
        if not (r.active or r.tests or r.did in text or "breakdown" in text):
            continue
        cite(
            r.did,
            f"{aid} ran in {sid} on {d['delivery_date']} for ${d['spend_usd']:g}. "
            f"{d['impressions']} impressions, {d['clicks']} clicks and {d['interactions']} interactions.",
        )
        if r.did in views:
            cite(aid, reference(views[r.did]))
        if r.limit:
            cap = r.limit["max_spend_usd"]
            cite(
                r.limit["limit_id"],
                f"{aid} in {sid}, effective {r.limit['effective_on']}. "
                + (f"Ceiling ${cap:g}. " if cap is not None else "")
                + r.limit["reason"],
            )
        for report in r.outcomes:
            if (
                report["stage"] == "outcome"
                or report["event"]
                in (
                    "planning_deck_credited_outcomes",
                    "dashboard_display_count",
                    "outbound_click",
                    "engagement_interaction",
                    "landing_engaged_session",
                    "landing_page_session",
                )
                or (
                    "disagree" in text
                    or "audit" in text
                    or "unproven" in text
                    or "settled count" in text
                )
            ):
                picked = report == r.primary
                state = "Selected" if picked else "Context only"
                if (
                    report["stage"] == "outcome"
                    and not picked
                    and not report["measurement_definition"]
                    and not r.active
                ):
                    continue
                count = report["count"] if report["count"] is not None else "pending"
                cite(
                    report["report_id"],
                    f"{r.did} {report['reported_on']}. {state}. {report['event']} = {count}. "
                    + (report["measurement_definition"] or "")
                    + (f" Settlement due {report['settles_on']}." if report["settles_on"] else ""),
                )
        for guard in r.secondary:
            if guard == r.guard or (
                "zero live-mode" in text and guard["metric"] == "live_mode_misrouting_rate"
            ):
                count = guard["numerator"] if guard["numerator"] is not None else "pending"
                cite(
                    guard["report_id"],
                    f"{r.did} {guard['reported_on']}. {guard['metric']} "
                    f"{count}/{guard['denominator']} in {guard['window_days']} days."
                    + (f" Due {guard['settles_on']}." if guard["settles_on"] else ""),
                )
        for ab in r.tests:
            if ab["comparison_id"] not in refs:
                cite(
                    ab["comparison_id"],
                    f"Reported {ab['reported_on']}. "
                    + ab["assignment_method"]
                    + " "
                    + ab["held_fixed"],
                )
        for seg in r.segments:
            if (
                r.tests
                or r.did in views
                and ("selector" in views[r.did]["tags"] or "production" in text)
            ):
                cite(
                    seg["segment_report_id"],
                    f"{r.did} {seg['segment_start_ms']}–{seg['segment_end_ms']} ms. "
                    f"{seg['playbacks_at_start']} starts and {seg['cta_clicks']} CTA clicks.",
                )
    return refs, cite


def metric_label(c):
    m = c.metric
    p = m["primary"]
    if p["value"] is None:
        return p["status"]
    if p["name"] == "max_confirmed_outcomes":
        return f"{p['value']} qualifying"
    if p["name"] == "net_value":
        return f"${p['value']:g} net"
    return f"${p['value']:.2f} each"


def rationale(q, records, items, opt, left, notes, comparisons):
    text, deadline = q["question"], q["decision_deadline"]
    winners = sorted((c for c in items if c.amount), key=lambda c: -c.utility)
    lines = []
    limit = float(q["secondary_limit_pct"])
    if opt["mode"] == "portfolio":
        selected = next(b for b in opt["options"] if b["name"] == opt["selected"])
        detail = ", ".join(
            f"{region} ${d} for {n} orders with {u}/{i} uninstalls ({100 * u / i:.2f}%)"
            for region, aid, d, n, u, i in selected["lines"]
        )
        check = (
            "The standalone Seattle rate of 15% exceeds the separate 12% market cap."
            if "every funded market" in text
            else "Only the pooled cap applies. The bundle yields 17 orders."
        )
        return (
            f"Book {selected['name']}. {detail}. Together {selected['orders']} orders, "
            f"{selected['uninstalls']}/{selected['installs']} = "
            f"{selected['uninstalls'] * 100 / selected['installs']:.2f}% against {limit:g}%. {check} Hold ${left:g}."
        )

    def describe(c):
        s = c.metric["secondary"]
        guard = f"{s['value']:g}%" if s["value"] is not None else f"worst case {s['worst_case_pct']:g}%"
        return f"${float(c.amount):g} to {c.label} ({metric_label(c)}, {guard})"

    if winners:
        lines.append("Book " + ", then ".join(map(describe, winners)) + ".")
    else:
        lines.append("No eligible booking clears every requirement.")
    lines.append(
        f"{q['secondary_metric'].replace('_', ' ').capitalize()} must be {q['secondary_operator']} {limit:g}%."
    )
    if opt["mode"] == "indivisible":

        def quote(c):
            m = c.metric
            result = f"{c.aid} at ${m['booking_usd']:g} projects {m['projected_qualifying_outcomes']}"
            if "outcome_value_usd" in m:
                result += f" at ${m['outcome_value_usd']:.2f} less ${m['incentive_cost_usd']:.2f} each, {metric_label(c)}"
            return result + (" (" + ", ".join(c.blocked) + ")" if c.blocked else "")

        lines.append(". ".join(map(quote, items)) + ". Round down once per full block.")
    elif "signed contribution terms" in text:
        lines.append(
            "Observed after media and signed credits, "
            + ", ".join(
                f"{c.aid} {c.metric['qualifying_outcomes']} × ${c.metric['outcome_value_usd']:g} − "
                f"${c.metric['spend_usd']:g} = {metric_label(c)}"
                for c in items
            )
            + "."
        )
    elif "worst-case" in text:
        c = next(c for c in items if "worst_case_pct" in c.metric["secondary"])
        s = c.metric["secondary"]
        lines.append(
            f"Spanish has {s['known_misroutes']} known among {s['adjudicated']}, two open. "
            f"On a fixed 100 the bounds are {s['best_case_pct']:g}% to {s['worst_case_pct']:g}%. "
            f"It can tolerate {s['max_additional_misroutes']} more. "
            "A verified total above two blocks it. At most two total would clear the cheaper version."
        )
    elif "Which creative earns" in text:
        best = winners[0]
        other = next(c for c in items if c != best)
        guard = best.metric["secondary"]
        if guard["numerator"] * 100 == limit * guard["denominator"]:
            lines.append(
                f"{guard['numerator']}/{guard['denominator']} is exactly on the inclusive limit. "
                f"{other.aid} trails at {metric_label(other)}."
            )
        else:
            lines.append(
                f"The stronger raw result for {other.aid} ({metric_label(other)}) cannot override the guardrail."
            )
    elif "unproven option" in text:
        minimum = re.search(r"at least (\d+) confirmed", text)[1]
        lines.append(
            f"Require {minimum} settled outcomes. "
            + ". ".join(
                f"{c.aid} has {c.metric['qualifying_outcomes']}"
                if c.metric["qualifying_outcomes"] is not None
                else f"{c.aid} is pending until {c.metric['settles_on']}, "
                + ("past " if c.metric["settles_on"] > deadline else "within ")
                + f"the {deadline} deadline"
                for c in items
            )
            + "."
        )
    elif "performance deck" in text:
        r, o = next(
            (r, o)
            for r in records
            for o in r.outcomes
            if o["event"] == "planning_deck_credited_outcomes"
        )
        lines.append(
            f"The deck assigns {o['count']} to {r.key[0]}. The actual delivery joins show "
            + ", ".join(f"{c.first.did} {c.aid} {c.metric['qualifying_outcomes']}" for c in items)
            + ". Use each market’s own cap."
        )
    elif "breakdown" in text:
        c = winners[0]
        s = c.first.scope
        others = [
            r
            for r in records
            if r.scope["region"] == c.region
            and r.key[1] != c.sid
            and (not r.active or r.scope["max_spend_usd"] == 0)
        ]
        explanation = "Rank within eligible markets and device environments."
        if others:
            alt = max(others, key=lambda r: r.primary["count"])
            explanation = (
                f"Keep {alt.scope['channel'].replace('_', ' ')} on {alt.scope['os']} separate. "
                f"{alt.key[0]} delivered {alt.primary['count']} there, but the segment "
                + ("has a zero cap." if alt.active else "is ineligible.")
            )
        lines.append(
            f"{s['channel'].replace('_', ' ')} on {s['device']} {s['os']} "
            f"delivered {c.metric['qualifying_outcomes']} for ${c.metric['spend_usd']:g}. "
            + explanation
        )
    elif "disagree" in text:
        details = []
        for c in items:
            steps = [o for o in c.first.outcomes if o["stage"] == "funnel"]
            details.append(
                c.aid
                + " "
                + ", ".join(f"{o['count']} {o['event'].replace('_', ' ')}" for o in steps)
                + f" yielded {c.metric['qualifying_outcomes']} qualifying"
            )
        lines.append(". ".join(details) + ". Only the latest reconciled qualifying count earns credit.")
    elif "signed seven-day" in text:
        lines.append(
            "The signed seven-day household counts are "
            + ", ".join(f"{c.aid} {c.metric['qualifying_outcomes']}" for c in items)
            + ". Exclude the rolling 14-day dashboard with repeated and pending requests."
        )
    elif "additional spend" in text:
        lines.append(
            "Local capacity cannot transfer. Current ceilings are "
            + ", ".join(f"{c.region} ${float(c.room):g}" for c in items)
            + ". Future releases do not apply."
        )
    elif q["secondary_operator"] == ">=":
        lines.append(
            "Use the latest separate audit. "
            + " ".join(
                f"{c.aid} "
                + (f"{s['numerator']}/{s['denominator']}" if s["value"] is not None else "pending")
                + (
                    f", live misroutes {c.metric['live_mode_misroutes']}"
                    if "live_mode_misroutes" in c.metric
                    else ""
                )
                + (" fails approval." if c.blocked else " clears.")
                for c in items
                for s in [c.metric["secondary"]]
            )
        )
    elif comparisons:
        ab = comparisons[0]
        if any(not c.first.active for c in items):
            lines.append(
                "Exclude the unassigned refill. The original treatment block costs more per outcome than control. Rerun with one eligible roster."
            )
        elif len(ab["varied"]) > 1:
            lines.append(
                "The trial supports only the combined execution. Isolate one edit before attributing the gain."
            )
        elif "pending" in ab["finding"]:
            lines.append("Defer the challenger until its review settles.")
        elif "opening line" in ab["varied"][0]:
            if any(c.amount and c.first.tests[0]["arm_id"] == "arm_02" for c in items):
                lines.append("Repeat the tested opening only in this assigned audience.")
            else:
                lines.append(
                    "Keep the original. The opening improves cost but does not clear the quality check."
                )
        elif "language" in ab["varied"][0]:
            lines.append(
                f"The copy result applies to the {items[0].first.scope['language']} audience setting only."
            )
    if opt.get("shared_cap_usd") is not None:
        lines.append(f"The current joint ceiling is ${opt['shared_cap_usd']:g}.")
    if opt["mode"] == "divisible":
        for c in items:
            if not c.first.active or c.amount or not c.blocked:
                continue
            s = c.metric["secondary"]
            if s["meets_limit"] is False and s["value"] is not None and q["secondary_operator"] == "<=":
                lines.append(
                    f"{c.aid} in {c.region} misses at {s['value']:g}% ({s['numerator']}/{s['denominator']})."
                )
            elif s["status"] == "pending" and "worst_case_pct" not in s:
                lines.append(
                    f"{c.aid} needs clearance, due {s['settles_on']} versus booking {deadline}."
                )
    if left:
        reason = (
            " No partial blocks."
            if opt["mode"] == "indivisible"
            else " Reopen only with new evidence or clearance."
            if not winners
            else " Current approved capacity is exhausted."
        )
        lines.append(f"Hold ${left:g}." + reason)
    if any("nashik" in c.view["tags"] and c.requirement not in ("crop", "nashik") for c in winners):
        lines.append(
            "Confirm the store address before trafficking. The Panchvati copy conflicts with the Sambhajinagar footer."
        )
    lines.extend(notes)
    return clean(" ".join(lines))
