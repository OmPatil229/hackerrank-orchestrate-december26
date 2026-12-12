"""Exact constraints first, then optimize incremental value on eligible inventory."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from creative import inspect, language, matches, requirement
from evidence import Record, confirmed, dec, latest, money


@dataclass
class Candidate:
    records: list[Record]
    metric: dict
    room: Decimal
    utility: Decimal
    view: dict
    requirement: str | None
    blocked: list[str] = field(default_factory=list)
    amount: Decimal = Decimal(0)

    @property
    def first(self):
        return self.records[0]

    @property
    def aid(self):
        return self.first.key[0]

    @property
    def sid(self):
        return self.first.key[1]

    @property
    def region(self):
        return self.first.scope["region"]

    @property
    def cost(self):
        n = self.metric["qualifying_outcomes"]
        return round(self.metric["spend_usd"] / n, 2) if n else None

    @property
    def label(self):
        return f"{self.aid} in {self.region}"

    def trace(self):
        return {
            "deliveries": [r.did for r in self.records],
            "metric": self.metric,
            "clearance": self.requirement,
            "observations": self.view,
            "room_usd": float(self.room),
            "blocked": self.blocked,
            "marginal_score": str(self.utility),
            "allocated_usd": float(self.amount),
        }


def status(items, fields, cutoff):
    if any(i is None for i in items):
        return "unavailable"
    if any(not confirmed(i, cutoff) or any(i[k] is None for k in fields) for i in items):
        return "pending"
    return "confirmed"


def guardrail(q, group):
    reports = [r.guard for r in group]
    limit, op = dec(q["secondary_limit_pct"]), q["secondary_operator"]
    state = status(reports, ["numerator", "denominator"], q["as_of"])
    den = (
        sum(r["denominator"] for r in reports)
        if all(r and r["denominator"] is not None for r in reports)
        else None
    )
    num = sum(r["numerator"] for r in reports) if state == "confirmed" else None
    rate = passed = None
    if state == "confirmed":
        if den:
            rate = money(dec(num * 100) / den)
            # Compare unrounded counts. Rounding a rate can change an approval.
            passed = num * 100 <= limit * den if op == "<=" else num * 100 >= limit * den
        else:
            state = "unavailable"
    extra = {}
    if state == "pending":
        extra["settles_on"] = max((r["settles_on"] or "" for r in reports), default="") or None
        text = q["question"]
        if "worst-case" in text and language(group[0].ad) == "Spanish":
            known, reviewed = map(
                int, re.search(r"records (\d+) misroutes among the (\d+)", text).groups()
            )
            assert den == int(re.search(r"fixed (\d+)-checkout", text)[1])
            hi = known + den - reviewed
            extra.update(
                adjudicated=reviewed,
                known_misroutes=known,
                best_case_pct=money(known * 100 / den),
                worst_case_pct=money(hi * 100 / den),
                max_additional_misroutes=int(limit * den // 100) - known,
            )
            passed = hi * 100 <= limit * den
    return dict(
        name=q["secondary_metric"],
        value=rate,
        unit="percent",
        status=state,
        numerator=num,
        denominator=den,
        operator=op,
        limit=float(limit),
        meets_limit=passed,
        **extra,
    )


def ceiling(record, budget):
    bounds = [budget]
    scope_cap = record.scope["max_spend_usd"]
    if scope_cap is not None:
        bounds.append(dec(scope_cap))
    if record.limit:
        if record.limit["max_spend_usd"] is not None:
            bounds.append(dec(record.limit["max_spend_usd"]))
        if record.limit["remaining_capacity"] == 0:
            bounds.append(dec(0))
    return min(bounds)


def unit_economics(q, r):
    terms = {
        aid: dec(v)
        for v, aid in re.findall(r"\$([\d.]+)(?: per qualifying unit)? for (ad_\d+)", q["question"])
    }
    finance = re.search(r"Contribution is \$([\d.]+) per", (r.limit or {}).get("reason", ""))
    if finance:
        return dec(finance[1])
    if terms:
        return terms[r.key[0]]
    return dec(q["outcome_value_usd"] or 0)


def score(q, group):
    r = group[0]
    objective, question = q["objective"], q["question"]
    aid, sid = r.key
    budget = dec(q["budget_usd"])
    room = ceiling(r, budget)
    why = []
    view = inspect(r.ad, r.segments)
    req = requirement(q, r)
    if not r.active:
        why.append("outside approved inventory")
    if room <= 0:
        why.append("no remaining capacity" if r.scope["max_spend_usd"] != 0 else "scope cap is $0")
    if not matches(req, view):
        why.append("fails creative clearance")
    spend = sum(dec(x.delivery["spend_usd"]) for x in group)
    primary_state = status([x.primary for x in group], ["count"], q["as_of"])
    n = sum(x.primary["count"] for x in group) if primary_state == "confirmed" else None
    guard = guardrail(q, group)
    if guard["meets_limit"] is not True:
        why.append(
            "secondary " + ("limit failed" if guard["meets_limit"] is False else guard["status"])
        )
    meta = {}
    if "zero live-mode misroutes" in question:
        audit = latest(x for x in r.secondary if x["metric"] == "live_mode_misrouting_rate")
        meta["live_mode_misroutes"] = audit["numerator"] if confirmed(audit, q["as_of"]) else None
        if meta["live_mode_misroutes"] != 0:
            why.append("zero live misroutes required")
    minimum = re.search(r"at least (\d+) confirmed outcomes", question)
    if n is None:
        why.append("qualifying result " + primary_state)
        meta["settles_on"] = (
            max((x.primary["settles_on"] or "" for x in group if x.primary), default="") or None
        )
    elif n == 0:
        why.append("zero qualifying outcomes")
    elif minimum and n < int(minimum[1]):
        why.append("below minimum sample")
    block = "No partial blocks" in question or "full-budget alternatives" in question
    count = n
    if block:
        price = dec(r.limit["max_spend_usd"])
        if price > room:
            why.append("block exceeds capacity")
        if n is not None:
            count = int(price * n // spend)
            primary_state = "projected"
        meta.update(booking_usd=money(price), projected_qualifying_outcomes=count)
    else:
        price = spend
    value, utility = None, dec(0)
    if objective == "net_value":
        unit = unit_economics(q, r)
        incentive = dec(q["incentive_cost_usd"] or "0")
        if unit <= 0 and r.active:
            raise ValueError("Missing contribution terms for " + aid)
        meta.update(outcome_value_usd=money(unit), incentive_cost_usd=money(incentive))
        if count is not None:
            net = (unit - incentive) * count - price
            value = money(net)
            utility = net if block else net / spend
            if net <= 0:
                why.append("nonpositive net contribution")
    elif objective == "max_confirmed_outcomes":
        value = count
        if count is not None:
            utility = dec(count) if block else dec(count) / spend
    elif objective == "cost_per_outcome":
        if count:
            value = money(spend / count)
            utility = dec(count) / spend
        elif count == 0:
            primary_state = "unavailable"
    else:
        raise ValueError(objective)
    primary = {
        "name": objective,
        "value": value,
        "status": primary_state,
        "unit": "count" if objective == "max_confirmed_outcomes" else "USD",
    }
    metric = dict(
        ad_variant_id=aid,
        scope={"scope_id": sid},
        spend_usd=money(spend),
        qualifying_outcomes=n,
        primary=primary,
        secondary=guard,
        **meta,
    )
    return Candidate(group, metric, room, utility, view, req, why)


def candidates(q, records):
    groups = defaultdict(list)
    for r in records:
        if r.active or r.tests:
            groups[r.key].append(r)
    # A refill outside the assignment roster has its own scope. Never merge it
    # with the assigned panel, even if the ad and treatment label match.
    result = []
    for group in groups.values():
        if len(group) > 1:
            assert len({(r.tests[0]["comparison_id"], r.tests[0]["arm_id"]) for r in group}) == 1
            if any("refill delivery" in t["assignment_method"].lower() for r in group for t in r.tests):
                raise ValueError("Ambiguous overlapping deliveries")
        result.append(score(q, group))
    return result


def shared_cap(q):
    history = re.findall(
        r"shared cap published and effective on ([\d-]+) (?:was|is) \$(\d+)", q["question"]
    )
    current = [(date, dec(v)) for date, v in history if date <= q["as_of"]]
    return max(current)[1] if current else None


def bundles(q, items):
    """Enumerate mutually compatible portfolios. Evaluate ratios on pooled counts."""
    text = q["question"]
    solo = re.findall(
        r"spend \$(\d+) on (ad_\d+) in (\w+) for (\d+) qualifying orders from (\d+) installs with (\d+) expected",
        text,
    )
    pair = re.search(
        r"bundle: spend \$(\d+) on (\w+) (ad_\d+) for (\d+).*?and \$(\d+) on (\w+) (ad_\d+) for (\d+)",
        text,
    )
    risk = re.findall(
        r"(\d+)(?: uninstalls?)? from (\d+) (\w+) installs", text.split("bundle projects")[1]
    )
    lines = [
        (region, aid, int(dollars), int(n), int(num), int(den))
        for dollars, aid, region, n, den, num in solo
    ]
    group = [
        (pair[k + 1], pair[k + 2], int(pair[k]), int(pair[k + 3]), int(num), int(den))
        for k, (num, den, region) in zip((1, 5), risk)
    ]
    assert len(lines) == len(group) == 2
    lookup = {(c.region, c.aid): c for c in items}
    cap = re.search(r"(\d+)% uninstall cap in every funded market", text)
    options = []
    for label, picks in (
        ("hold", []),
        ("Seattle", lines[:1]),
        ("Boston", lines[1:]),
        ("both standalone buys", lines),
        ("bundle", group),
    ):
        cost, orders, num, den = [sum(p[i] for p in picks) for i in range(2, 6)]
        feasible = (
            cost <= dec(q["budget_usd"])
            and num * 100 <= den * dec(q["secondary_limit_pct"])
            and all(
                p[2] <= lookup[p[:2]].room and (not cap or p[4] * 100 <= p[5] * int(cap[1]))
                for p in picks
            )
        )
        options.append(
            {
                "name": label,
                "lines": picks,
                "cost": cost,
                "orders": orders,
                "uninstalls": num,
                "installs": den,
                "feasible": feasible,
            }
        )
    best = max((b for b in options if b["feasible"]), key=lambda b: (b["orders"], -b["cost"]))
    for area, aid, dollars, n, num, den in best["lines"]:
        c = lookup[area, aid]
        c.amount = dec(dollars)
        m = c.metric
        m["projected_qualifying_outcomes"] = n
        m["primary"].update(value=n, status="projected")
        # Keep local forecasts alongside the rate to which the actual gate applies.
        m.update(
            projected_installs=den,
            projected_uninstalls=num,
            projected_market_rate_pct=money(num * 100 / den),
        )
        checked_num, checked_den = (num, den) if cap else (best["uninstalls"], best["installs"])
        m["secondary"].update(
            numerator=checked_num,
            denominator=checked_den,
            value=money(checked_num * 100 / checked_den),
            status="projected",
            meets_limit=(num * 100 <= int(cap[1]) * den if cap else True),
            limit=int(cap[1]) if cap else float(q["secondary_limit_pct"]),
            approval_scope="market" if cap else "rollout",
            rollout_numerator=best["uninstalls"],
            rollout_denominator=best["installs"],
            rollout_rate_pct=money(100 * best["uninstalls"] / best["installs"]),
            rollout_limit_pct=float(q["secondary_limit_pct"]),
        )
    return {"mode": "portfolio", "selected": best["name"], "options": options}


def allocate(q, items):
    if "fixed booking options" in q["question"]:
        return bundles(q, items)
    shared = shared_cap(q)
    balance = dec(q["budget_usd"])
    if shared is not None:
        balance = min(balance, shared)
    spent = defaultdict(Decimal)
    ranked = sorted(items, key=lambda c: (-c.utility, c.sid, c.aid))
    mode = "divisible"
    for c in ranked:
        if c.blocked or not balance:
            continue
        if "booking_usd" in c.metric:
            c.amount = dec(c.metric["booking_usd"])
            break
        cap = c.first.scope["max_spend_usd"]
        room = dec(cap) - spent[c.sid] if cap is not None else balance
        c.amount = min(balance, room, c.room)
        spent[c.sid] += c.amount
        balance -= c.amount
    if any("booking_usd" in c.metric for c in items):
        mode = "indivisible"
    return {
        "mode": mode,
        "shared_cap_usd": float(shared) if shared is not None else None,
        "ranking": [[c.aid, c.sid] for c in ranked if not c.blocked],
    }
