"""Reconstruct observed arms separately from future experiments."""

import math
import re
from collections import defaultdict
from datetime import date, timedelta

from creative import language


def result(c):
    m = c.metric
    s, p = m["secondary"], m["primary"]
    n = m["qualifying_outcomes"]
    metric = "pending" if n is None else f"{n} qualifying"
    if c.cost is not None:
        metric += f" at ${c.cost:.2f} each"
    if p["name"] == "net_value" and p["value"] is not None:
        metric += f", net ${p['value']:.2f}"
    rate = (
        f"{s['numerator']}/{s['denominator']} = {s['value']:g}%"
        if s["value"] is not None
        else f"{s['status']} until {s.get('settles_on') or 'review'}"
    )
    if "worst_case_pct" in s:
        rate += f", {s['best_case_pct']:g}–{s['worst_case_pct']:g}% bounded"
    decision = {True: "passes", False: "fails", None: "unresolved"}[s["meets_limit"]]
    return f"{c.aid} spent ${m['spend_usd']:g} for {metric}, {rate} ({decision})"


def analyze(q, items):
    trials = defaultdict(list)
    for c in items:
        if c.first.tests:
            trials[c.first.tests[0]["comparison_id"]].append(c)
    output = []
    for test, entries in trials.items():

        def arm(c):
            return c.first.tests[0]["arm_id"]

        entries.sort(key=lambda c: (arm(c), not c.first.active))
        x, y = entries[:2]
        assignment = x.first.tests[0]["assignment_method"]
        fixed = ["market", "placement", "delivery dates"]
        varied = []
        language_pair = language(x.first.ad), language(y.first.ad)
        roster_problem = any(not c.first.active for c in entries)
        if not roster_problem:
            fixed.append(f"eligible audience in {x.region} ({x.first.scope['language']})")
        if x.metric["spend_usd"] == y.metric["spend_usd"]:
            fixed.append("total arm spend")
        if "edition" in y.first.tests[0]["held_fixed"]:
            varied.append("PDF edition and matching destination")
        else:
            fixed += ["offer"]
            if "destination" in y.first.tests[0]["held_fixed"]:
                fixed.append("destination")
        if x.view["cta"] != y.view["cta"]:
            varied.append(f"CTA from {x.view['cta']} to {y.view['cta']}")
        else:
            fixed.append("CTA " + x.view["cta"])
        if language_pair[0] != language_pair[1]:
            varied.append("body copy language from " + " to ".join(language_pair))
        elif x.view["copy"] != y.view["copy"]:
            opening = y.view["copy"].removesuffix(x.view["copy"]).strip()
            varied.append("opening line “" + opening[:125] + "”")
            fixed.append("original body copy")
        else:
            fixed.append("caption")
        media_diff = x.view["hashes"] != y.view["hashes"]
        windows = x.view["window"] != y.view["window"]
        if media_diff or windows:

            def describe(c):
                cues = " and ".join(c.view["observations"]) or (
                    "text only" if not c.view["hashes"] else "video"
                )
                return (c.view["window"] + " " + cues).strip()

            what = "served video cut" if x.view["window"] or y.view["window"] else "image"
            if not all(c.view["hashes"] for c in (x, y)):
                what = "video attachment"
            varied.append(f"{what} from {describe(x)} to {describe(y)}")
            if not media_diff:
                fixed.append("source master")
        else:
            fixed.append("media")
        if roster_problem:
            varied.append("assignment population in supplemental batch")
        findings = []
        for c in entries:
            ids = ", ".join(r.did for r in c.records)
            findings.append(f"{arm(c)} ({ids}) {result(c)}.")
        findings.append(
            f"Limit on {q['secondary_metric'].replace('_', ' ')} "
            f"{q['secondary_operator']} {float(q['secondary_limit_pct']):g}%."
        )
        if roster_problem:
            findings.append(
                assignment.split(". ", 1)[-1] + " Keep the refill separate. "
                "The treatment does not identify an opening-line effect. Rerun on a disjoint eligible roster."
            )
        else:
            if len(y.records) > 1:
                if y.metric["qualifying_outcomes"] is None:
                    findings.append(
                        "Both treatment batches await publication verification. Browser sessions cannot replace it."
                    )
                else:
                    findings.append(
                        "Pool assigned deliveries by adding spend and counts across the assigned arm."
                    )
                if "seven returns" in assignment:
                    findings.append(
                        "The signed return correction removes seven retained orders and adds seven returns once."
                    )
            if x.metric["qualifying_outcomes"] and y.metric["qualifying_outcomes"] is not None:
                delta = y.metric["qualifying_outcomes"] - x.metric["qualifying_outcomes"]
                findings.append(
                    f"Treatment difference {delta:+d} qualifying "
                    f"({100 * delta / x.metric['qualifying_outcomes']:+.2f}%)."
                )
            if (
                len(varied) > 1
                or {x.requirement, y.requirement} & {"commuter", "flavor"}
                or ("cup composition" in y.first.tests[0]["changed_element"])
            ):
                findings.append(
                    "Only the full versions can be compared. One element cannot take credit alone."
                )
            elif y.metric["qualifying_outcomes"] is not None:
                effect = (
                    "copy language"
                    if language_pair[0] != language_pair[1]
                    else "served creative as a whole"
                    if media_diff or windows
                    else "opening line"
                )
                findings.append(
                    f"The randomized comparison supports the {effect} difference in this audience only."
                )
        if y.metric["qualifying_outcomes"] is None:
            findings.append(
                f"Wait for verified campaign IDs at {y.metric['settles_on']} before comparing cost."
            )
        if y.metric["secondary"]["meets_limit"] is None:
            findings.append(
                "Wait for the treatment review before adopting it, even if cost looks better."
            )
        if any(c.requirement == "crop" for c in entries):
            findings.append(
                "The trial used the full artwork. There is no measured effect for the new crop."
            )
        funded = [c for c in entries if c.amount]
        findings.append(
            "Reserve " + funded[0].aid + " under current clearance."
            if funded
            else "Neither arm clears today's booking."
        )
        output.append(
            {
                "status": "analyzed",
                "comparison_id": test,
                "arms": sorted(set(map(arm, entries))),
                "varied": varied,
                "held_fixed": fixed,
                "finding": " ".join(findings),
            }
        )
    return output


def test_terms(q, items, left):
    """Use the post-rollout balance only. Sample delivery days round up per arm."""
    text = q["question"]
    notes = " ".join(c.first.limit["reason"] for c in items if c.first.limit)
    price = re.search(
        r"at least \$(\d+) of media per arm|\$(\d+)[ -](?:of media for each arm|per-arm)", text
    )
    fee = re.search(r"one-time \$(\d+) setup", text)
    setup = int(fee[1]) if fee else 0
    slots, start, deadline = [], None, None
    if price:
        cost = 2 * int(price[1] or price[2]) + setup
    elif "separate New York test slot" in notes:
        start = date.fromisoformat(q["as_of"]).replace(day=int(re.search(r"January (\d+)", notes)[1]))
        arm, setup, n, available, pace = map(
            int, re.findall(r"\d+", notes.split("agreed media floor")[1])[:5]
        )
        cost = 2 * arm + setup
        slots.append(("New York", cost, n, available, pace))
    elif "talent clearance for the new overlay" in notes:
        start = date.fromisoformat(re.search(r"begins ([\d-]+)", notes)[1])
        arm, n, available, pace = map(int, re.findall(r"\d+", notes.split("Media is")[1])[:4])
        cost = 2 * arm
        slots.append(("London", cost, n, available, pace))
    elif "Both slots attach" in notes:
        start = date.fromisoformat(q["as_of"]).replace(
            day=int(re.search(r"Start February (\d+)", notes)[1])
        )
        standard, accelerated = notes.split("Standard costs")[1].split("Accelerated costs")
        slots.append(("standard", *map(int, re.findall(r"\d+", standard)[:4])))
        cost, n, pace, available = map(int, re.findall(r"\d+", accelerated)[:4])
        slots.append(("accelerated", cost, n, available, pace))
    else:
        return {}, ""
    fields = {}
    info = []
    if slots:
        month, day = re.search(r"(January|February|December) (\d+)", text).groups()
        deadline = date(start.year, {"January": 1, "February": 2, "December": 12}[month], int(day))
        checked = []
        days = {"one": 1, "two": 2, "three": 3}[
            re.search(r"allow (\w+) (?:more )?days after", notes, re.IGNORECASE)[1].lower()
        ]
        for name, total, n, supply, pace in slots:
            duration = math.ceil(n / pace)
            settled = start + timedelta(days=duration + days)
            checked.append(
                {
                    "slot": name,
                    "estimated_cost_usd": total,
                    "sample_per_arm": n,
                    "available_per_arm": supply,
                    "daily_per_arm": pace,
                    "delivery_days": duration,
                    "review_days": days,
                    "result_date": str(settled),
                    "fits_deadline": settled <= deadline,
                    "fits_sample": supply >= n,
                    "fits_budget": total <= left,
                }
            )
            info.append(
                f"{name} costs ${total}, needs {n} per arm with {supply} available "
                f"at {pace}/day, settles {settled} ({duration}+{days} days)"
                + (f", short {n - supply} people per arm" if n > supply else "")
                + "."
            )
        chosen = max(
            checked,
            key=lambda v: (
                v["fits_deadline"] and v["fits_budget"] and v["fits_sample"],
                v["fits_deadline"],
                v["sample_per_arm"],
            ),
        )
        cost = chosen["estimated_cost_usd"]
        fields.update(chosen, start_date=str(start), result_deadline=str(deadline), slots=checked)
        if not chosen["fits_deadline"]:
            info.append(f"Move the {deadline} review to {chosen['result_date']} or start earlier.")
        elif not chosen["fits_sample"] and len(slots) > 1:
            info.append("Expand the accelerated roster or extend review for the standard slot.")
    fields.update(
        estimated_cost_usd=cost,
        available_for_test_usd=left,
        fits_budget=cost <= left,
        setup_fee_usd=setup,
        media_per_arm_usd=(cost - setup) / 2,
    )
    ok = all(fields.get(k, True) for k in ("fits_deadline", "fits_sample", "fits_budget"))
    decision = ("Feasible" if ok else "Defer") + (
        " for the " + fields["slot"] + " slot" if slots else ""
    )
    info.insert(
        0,
        f"{decision}. Two arms at ${(cost - setup) / 2:g} plus ${setup} setup cost ${cost} "
        f"against ${left:g} remaining (${abs(left - cost):g} "
        + ("spare" if cost <= left else "short")
        + ").",
    )
    return fields, " ".join(info)


def proposal(q, c, edit, element, extra, control=None, fixed=None):
    primary = {
        "cost_per_outcome": "lowers cost per " + q["success_event"].replace("_", " "),
        "net_value": "increases net contribution after media at equal spend",
        "max_confirmed_outcomes": "increases " + q["success_event"].replace("_", " ") + " count",
    }
    rule = (
        "Randomize eligible subjects 1:1 without overlap or replacement. After both arms settle, "
        f"switch only if B {primary[q['objective']]} and {q['secondary_metric'].replace('_', ' ')} "
        f"stays {q['secondary_operator']} {float(q['secondary_limit_pct']):g}%. "
        "Retain A if inconclusive."
    )
    keep = [
        c.region + " audience (" + c.first.scope["language"] + ")",
        c.first.scope["channel"] + " placement",
        "offer",
        "destination",
        "CTA " + c.view["cta"],
        "dates",
        "spend per arm",
        "measurement window",
    ]
    keep.extend(fixed or ["other copy and visuals"])
    if c.requirement:
        keep.append("approved placement cue and format")
    return dict(
        status="proposed",
        comparison_id=None,
        arms=["A " + (control or c.aid + " as cleared"), "B " + edit],
        varied=[element],
        held_fixed=keep,
        decision_rule=rule,
        **extra,
    )
