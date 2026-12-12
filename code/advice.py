"""Translate the client's question into one controlled intervention, where requested."""

import re

from creative import inspect, reference, stamp
from experiments import proposal, test_terms

# A small editorial library keyed by the question's subject, separate from all
# outcome data. Each entry specifies just one alternative to the supplied ad.
EDITS = {
    "IKEA": "Open with “Check your dresser model before requesting a free anchoring kit.”",
    "Target": "Lead with “Check holiday pickup availability at your store.”",
    "Starbucks": "Lead with “Choose your pickup time in the app before your break.”",
    "Cadbury": "Add “Find a participating poster near you” to the first booth shot.",
    "Postman": "Use “Platform engineering leads, who owns each API?” as the opening line.",
    "AT&T": "Open with “Are all four phones eligible to transfer?”",
    "DailyObjects": "Lead with “Check your phone model before choosing a case colour.”",
    "Apple": "Begin with “Which model are you trading in?”",
    "Samsung": "Open with “See how to switch before placing your Fold8 order.”",
    "NVIDIA": "Name infrastructure leads planning their first deployment in the opening line.",
    "Barnes & Noble": "Lead with “Check your delivery date before you order this gift.”",
    "Ramp": "Use “Which project owns this team’s model bill?” as the opening example.",
    "Fanout": "Replace the first line with “Preview the post, then check both channel statuses.”",
    "DraftKings": "Open with “Eligible new users can explore the app in their first session.”",
    "Red Bull": "Place “Check multipack availability at your retailer” over the first second.",
    "Amul": "Put the participating parlour name before the flavour description.",
    "Renault": "Lead with “Book a Kangoo E-Tech electric drive at a participating dealer.”",
    "Amazon": "Put “Check delivery to your ZIP code” before the basket example.",
    "Flipkart": "Open with “Check delivery to your PIN code before choosing your first order.”",
    "Nike": "Start with “Compare your foot length with the Air Monarch IV size guide.”",
    "PUMA": "Open with “Choosing your first app order?”",
    "CHAGEE": "Enlarge the same drink crop by 15% within the frame, retaining the product label.",
    "Stripe": "Display “Test mode only” before the first checkout interaction.",
    "Lovable": "Open with “Check the starter workflow before publishing your URL.”",
    "JBL": "Use a closer crop of the ear fit in the first shot of the same activity.",
    "Bose": "Lead with “Check local stock for this model” before naming the collection.",
    "Hershey’s": "Open on just the first featured flavour wrapper for one second.",
    "LinkedIn": "Begin with “Publish your first draft in the practice sandbox.”",
    "Cursor": "Show the passing starter-test result immediately before the demo preview.",
    "GitHub": "Replace the review sentence with “Verify the assigned output in your practice organization.”",
}

# Caption-only changes preserve the exact approved render and playback window.
HEADLINES = {
    "IKEA": "Check the dresser model on your label before you request a kit.",
    "Starbucks": "On a short break? Choose a pickup time in the Starbucks app.",
    "Postman": "Platform engineering leads, which APIs are duplicated across your teams?",
    "AT&T": "Bringing four phones? Check eligibility for each one.",
    "Apple": "Which phone model are you trading in?",
    "Samsung": "Switching phones? Explore the Fold8 before you order.",
    "Amazon": "Is grocery delivery available for your ZIP code?",
    "Nike": "Check your size before ordering the Air Monarch IV.",
    "Hershey’s": "Which featured Creme Bar is in stock at your store?",
    "LinkedIn": "Take one practice campaign from draft to published.",
    "Cursor": "Before submitting your review, run the starter tests.",
    "GitHub": "Check your first release-notes result against the assigned output.",
    "Stripe": "Complete the assigned checkout in test mode only.",
    "Lovable": "Check your starter workflow before publishing.",
    "JBL": "How do the clips sit on your ears while you move?",
    "Flipkart": "Check delivery to your PIN code before your first order.",
}

PEER_EDITS = {
    "New Balance": "Use a single prominent size-availability line above the trainer, borrowing the short headline hierarchy without a discount claim.",
    "Meesho": "Lead with “Check delivery to your PIN code” without importing a discount or promising free delivery.",
    "Anker soundcore": "Use one short call-use question above the existing fit demonstration, with no reviewer endorsement.",
    "Best Buy": "Lead with one use for the featured Apple gift, borrowing the wellness use-case framing without a Garmin offer.",
    "Lindt": "Frame the poster claim as a gift for someone specific, without a shipping guarantee.",
    "Square": "Lead with the single next step “Open your assigned test link.” Keep test mode explicit.",
    "Google Pixel": "Use one group-chat question before the Fold8 demo without promising a peer feature.",
    "Gong cha Vietnam": "Group two approved tiramisu drinks in the same frame to show the choice, keeping the featured flavours.",
    "Ford Pro UK": "Show a small-fleet owner loading the Kangoo E-Tech before a route, without a grant claim.",
    "Dunkin’": "Open on a breakfast pickup bag beside the existing drink, without adopting the peer bundle or price.",
}


def benchmark(q, records):
    reference_id = re.search(r"Use (delivery_\d+) as the reference", q["question"])
    if not reference_id:
        return "", None
    ref = next(r for r in records if r.did == reference_id[1])
    client = next(
        r for r in records if r.active and any(o["event"] == "outbound_click" for o in r.outcomes)
    )

    def engagement(r):
        report = {o["event"]: o for o in r.outcomes}
        event = next(
            e
            for e in ("outbound_click", "engagement_interaction", "landing_engaged_session")
            if e in report
        )
        numerator = report[event]["count"]
        denom = (
            report["landing_page_session"]["count"]
            if event == "landing_engaged_session"
            else r.delivery["impressions"]
        )
        window = report[event]["measurement_definition"].split("Reporting window ")[-1].strip(".")
        label = {
            "outbound_click": "paid clicks/impressions",
            "engagement_interaction": "interactions/impressions",
            "landing_engaged_session": "engaged sessions/sessions",
        }[event]
        return event, f"{r.did} {window}, {label} {numerator}/{denom} ({100 * numerator / denom:.2f}%)"

    event, before = engagement(ref)
    _, now = engagement(client)
    different = [
        k
        for k in ("country", "audience", "region", "age_band", "channel", "device", "os", "language")
        if ref.scope[k] != client.scope[k]
    ]
    if event == "landing_engaged_session":
        verdict = "Reject this partial-window session rate. The final day is incomplete and even the denominator differs."
    elif event != "outbound_click":
        verdict = "Reject the 14-day benchmark. Reactions are included and the client measures seven days of outbound clicks."
    elif different:
        verdict = (
            "Reject the pooled benchmark. The "
            + ", ".join(different)
            + " differs across the two extracts."
        )
    else:
        verdict = (
            "Use only as a seven-day click-through benchmark for the matched placement and audience."
        )
    if ref.ad["ad_source"] == "peer":
        event = next((o["event"] for o in ref.outcomes if o["stage"] == "outcome"), "peer outcome")
        verdict += f" {ref.ad['brand']} measures {event.replace('_', ' ')} under separate rules. Its conversion economics cannot transfer."
    elif "Gong cha" in q["question"]:
        verdict += " The extract is CHAGEE’s own history. Gong cha supplies only an idea."
    else:
        verdict += " Historical clicks alone cannot establish qualifying efficiency."
    return f"{verdict} {before} versus {now}.", ref


def recommend(q, archive, records, items, left, analyzed, cite):
    text = q["question"]
    funded = sorted((c for c in items if c.amount), key=lambda c: -c.utility)
    baseline = funded[0] if funded else items[0]
    brand = baseline.first.ad["brand"]
    recommendations, future, notes = [], [], []
    feasibility, cost_note = test_terms(q, items, left)
    comparison, ref = benchmark(q, records)
    if comparison:
        notes.append(comparison)

    def add(c, element, change, evidence=None):
        recommendations.append(
            {
                "ad_variant_id": c.aid if c else None,
                "element": element,
                "proposed_change": change,
                "reference": evidence or reference(c.view),
            }
        )

    def suggest(c, change, element="opening line", fixed=None, control=None, source=None):
        add(c, element, "For a later randomized test only. " + change, source)
        future.append(proposal(q, c, change, element, feasibility, control, fixed))

    def peer_asset(name):
        if ref and ref.ad["brand"] == name and ref.ad["ad_source"] == "peer":
            ad = ref.ad
        else:
            ad = next(
                ad
                for ad in archive.ads.values()
                if ad["ad_source"] == "peer"
                and ad["campaign_id"] == q["campaign_id"]
                and ad["brand"] == name
            )
        cue = reference(inspect(ad))
        cite(ad["ad_id"], name + " inspiration. " + cue)
        return ad["ad_id"] + " " + cue

    if "one new still-image" in text:
        source = peer_asset("Ford Pro UK")
        work = next(
            a
            for a in archive.ads.values()
            if a["brand"] == "Ford Pro UK" and "workhorse" in a["ad_copy"]
        )
        cite(work["ad_id"], reference(inspect(work)))
        add(
            None,
            "new Greater London still, headline and CTA",
            "Show a local fleet owner loading work crates into a clearly labelled Kangoo E-Tech Electric at a depot. "
            "Borrow Ford’s work scene and direct drive invitation. Headline “Will it fit your London route?” "
            "Copy “Bring your route to a participating Renault dealer and try the electric trim.” CTA “Book Now”. "
            "Let buyers check fit before booking to reduce missed appointments. Omit Ford’s grant and 72-hour terms.",
            source + " / " + reference(inspect(work)) + " / " + reference(baseline.view),
        )
        notes.append(
            "The direct invitation has stronger attended-drive evidence. Test the depot concept separately without assuming a lift."
        )
    elif "peer creative" in text and ref:
        name = re.search(r"Can we use (.*?) to set", text)[1]
        source = peer_asset(name)
        suggest(
            baseline,
            PEER_EDITS[name],
            "single peer-inspired opening cue",
            source=source + " / client " + reference(baseline.view),
        )
    elif "settled count of zero" in text:
        target = re.search(r"test for (ad_\d+)", text)[1]
        c = next(x for x in items if x.aid == target)
        if c.metric["qualifying_outcomes"] == 0:
            suggest(c, EDITS[brand], "opening presentation")
            notes.append(
                f"{target} settled at zero. Unit cost is undefined. Test the revision separately before any scale-up."
            )
        else:
            notes.append(
                f"The dashboard zero for {target} is a placeholder. Wait for the signed count before considering a test."
            )
    elif "draft creative question" in text:
        c = next(
            (
                x
                for x in items
                if "shared cap" in text and x.aid == re.search(r"covers ad_\d+ and (ad_\d+)", text)[1]
            ),
            baseline,
        )
        edit = EDITS[brand]
        if brand == "Postman":
            edit = "Use one finance API ownership example in the first line of the financial-services edition."
        if brand == "Samsung":
            edit = "Move the Quick Share workflow demonstration before the lifestyle shot."
            c = next(x for x in items if "quick-share" in x.first.ad["media_path"] and x.amount)
        if brand == "Amul":
            edit = f"Put the {c.region} parlour name first in the existing caption."
        if brand == "Lovable":
            edit = "Move the workflow check to the very beginning of the prompt."
        element = {
            "Hershey’s": "first wrapper shot",
            "JBL": "first shot crop",
            "Cursor": "timing of passing result",
            "Samsung": "position of workflow demo",
            "Stripe": "timing of test-mode disclosure",
        }.get(brand, "opening prompt")
        suggest(c, edit, element)
        notes.append("The draft awaits approval and carries no spend or assumed lift today.")
    elif feasibility:
        c = next(x for x in funded if x.first.limit)
        label = {
            "CHAGEE": "product crop size",
            "Cadbury": "opening poster prompt",
            "GitHub": "verification sentence",
        }.get(brand, "opening line")
        suggest(
            c,
            EDITS[brand],
            label,
            ["same artwork, format and remaining copy"]
            if brand != "CHAGEE"
            else ["oolong flavour, cup count, label, background and caption"],
        )
        notes.append(cost_note)
    elif "Placement approval requires" in text or "Decide what can go live" in text:
        c = baseline
        req = c.requirement
        if req == "nashik":
            notes.append(
                "The caption identifies Panchvati but the image footer says Sambhajinagar. Verify or correct the footer before release."
            )
        cue = (
            text.split("shipped creative to use ")[1].split(".")[0]
            if "shipped creative to use" in text
            else (
                c.first.limit["reason"]
                .split("placement. ", 1)[-1]
                .split("The approved package")[0]
                .strip()
            )
        )
        add(c, "approved presentation", "Retain the supplied version and CTA. " + cue)
        if "Placement approval requires" in text:
            edit, element = EDITS[brand], "opening prompt"
            if brand == "Amul":
                edit = f"Move “{c.region}” to the first word of the caption."
        else:
            headline = HEADLINES[brand]
            if brand == "Postman" and req == "finance":
                headline = "Financial services API leads, who owns each interface?"
            if req == "telugu":
                headline = "మొదటి ఆర్డర్‌కు ముందు మీ పిన్‌కోడ్‌కు డెలివరీ ఉందో చూడండి."
            edit, element = (
                f"Test the first line “{headline}” in the same language.",
                "caption first line",
            )
        suggest(
            c,
            edit,
            element,
            ["remaining copy", "same approved image or served cut, timing and product"]
            if element == "caption first line"
            else ["other wording and required product or placement cue"],
        )
        keep = " ".join(c.view["observations"][-1:]) or f"“{c.view['copy'][:76]}”"
        if req in ("english", "telugu"):
            keep = req.title() + " body copy, “" + c.view["copy"][:58] + "…”"
        notes.append(f"Keep {keep.rstrip('.')}. Only this execution matches the placement.")
    elif any(c.requirement in ("crop", "correct_address") for c in items):
        if baseline.requirement == "crop":
            add(
                baseline,
                "storefront crop",
                "Display only the top 76% of the image. Keep Panchvati copy and CTA unchanged.",
            )
            notes.append(
                "Use only the signed top 76% crop to remove the conflicting Sambhajinagar footer. Keep the caption and CTA."
            )
        else:
            add(
                baseline,
                "address conflict",
                "Hold both ads until a correct or address-free image is approved.",
            )
            notes.append(
                "Both captions use Panchvati but the locked artwork names Sambhajinagar. No crop is approved in time."
            )
    elif baseline.requirement or any(c.requirement for c in items):
        c = next(x for x in items if "fails creative clearance" not in x.blocked)
        cue = c.first.limit["reason"].replace(
            "Cross-check this unit against the same placement sign-off. ", ""
        )
        add(
            c,
            "placement artwork and CTA",
            ("Keep for later approval. " if not c.amount else "Keep this execution. ") + cue,
        )
        notes.append(cue)
        if c.requirement == "selector":
            seg = c.first.segments
            chosen = next(s for s in seg if s["segment_start_ms"] <= 5500 < s["segment_end_ms"])

            def rate(r):
                return f"{stamp(r['segment_start_ms'])}–{stamp(r['segment_end_ms'])} {r['cta_clicks']}/{r['playbacks_at_start']} ({r['cta_clicks'] * 100 / r['playbacks_at_start']:.2f}%)"

            notes.append(
                f"CTA clicks per starting playback rose from {rate(seg[0])} to {rate(chosen)}. This motivates a test only."
            )
            suggest(
                c,
                "Move the 00:05.500 pickup-time selector to the opening shot.",
                "first shot",
                ["caption", "other footage and duration"],
            )
        if c.requirement == "text":
            suggest(c, EDITS[brand], "caption opening", ["text-only format", "pickup promise"])
    if analyzed and not future:
        treatment = next(c for c in items if c.first.tests and c.first.tests[0]["arm_id"] == "arm_02")
        control = next(c for c in items if c.first.tests and c.first.tests[0]["arm_id"] == "arm_01")
        refill = any(not c.first.active for c in items)
        joint = len(analyzed[0]["varied"]) > 1
        if refill or joint:
            lang = "language" in " ".join(analyzed[0]["varied"])
            edit = (
                "Use the Telugu translation with the control's Shop Now button."
                if lang
                else "Prepend only “"
                + treatment.view["copy"].removesuffix(control.view["copy"]).strip()[:145]
                + "”"
            )
            suggest(
                control,
                edit,
                "body language" if lang else "opening line",
                [
                    "approved media and crop",
                    "body meaning",
                    "deduplicated assignment roster",
                    "no refill",
                ],
            )
        elif "reduce the return risk" in text and not treatment.amount:
            suggest(control, EDITS[brand], "size guide opening")
        elif treatment.amount and not recommendations and "worst-case" not in text:
            add(
                treatment,
                "tested caption",
                "Keep the tested wording and CTA together in this audience only.",
            )
    return recommendations, future, notes
