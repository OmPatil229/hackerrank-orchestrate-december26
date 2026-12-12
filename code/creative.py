"""Match placement terms against inspected media and the served catalog entry.

Observations are indexed by content, never by request, performance or intended
winner. A master may contain cues that were outside a delivery's played edit.
"""

import json
import re

from evidence import HERE, clean, digest

OBS = json.loads((HERE / "observations.json").read_text(encoding="utf-8"))

# Positive identifying phrases in the inventory notes. Order matters when an
# exclusion in the second sentence mentions the alternative.
TERMS = {
    "maximum 4-second": "short",
    "visible working pickup-time": "selector",
    "working pickup-time choice": "selector",
    "confirmed a caption-only": "text",
    "cost ownership. artwork": "ownership",
    "provider-monitoring": "provider",
    "da hong pao with cap only": "oolong",
    "both matcha": "matcha",
    "exactly one image": "single",
    "swipe inventory": "gallery",
    "silent graphic": "graphic",
    "talent window": "booth",
    "consideration page uses": "generic",
    "direct-booking flight": "electric",
    "cast-led opening": "cast",
    "explicitly labeled quick share": "quick",
    "only the unpriced": "unpriced",
    "current price-led": "price",
    "original group-chat": "chat",
    "populated weekly": "schedule",
    "training-story": "training",
    "fit placement": "fit",
    "automation setup dialog": "setup",
    "output-verification": "draft",
    "test-flow explainer": "payment",
    "reminder placement": "purple",
    "dialogue teaser": "dialogue",
    "work-session": "laptop",
    "commuter-story": "commuter",
    "flavor-first retailer": "flavor",
    "general engineering pdf": "general",
    "only the financial-services": "finance",
    "model-check education": "safety",
    "demonstration inventory": "tilt",
    "dark device hero": "dark",
    "light silver device": "silver",
    "only the english": "english",
    "in telugu body": "telugu",
    "white sku display": "white",
    "black sku placement": "black",
    "meal-planning": "meal",
    "pantry-restock": "solo",
    "football-season": "football",
    "battle royale first": "battle",
    "views-without": "views",
    "sandbox publish walkthrough": "sandbox",
    "apple watch close": "watch",
    "airpods max 2": "airpods",
    "first app order browsing": "browse",
    "early-access drop": "early",
    "weekend retailer": "weekend",
    "festive get-together": "festive",
    "cost and capacity sizing": "sizing",
    "ai factory build": "build",
    "quietcomfort coastal": "headphones",
    "open-ear earbuds still": "earbuds",
    "scheduled-post preview": "checklist",
    "calendar-first": "calendar",
    "country home play": "country",
    "cozy cottage": "cottage",
    "parbhani participating": "parbhani",
    "panchvati, nashik": "nashik",
}


def requirement(q, r):
    note = (r.limit or {}).get("reason", "")
    text = q["question"]
    if "image must run in full" in text:
        return "correct_address"
    if "top 76%" in note + text:
        return "crop"
    if "Placement approval requires" in text:
        note = text.split("shipped creative to use ")[1].split(".")[0]
    return next((tag for p, tag in TERMS.items() if p in note.lower()), None)


def language(ad):
    copy = ad["ad_copy"] or ""
    for pattern, label in [
        (r"[\u0c00-\u0c7f]", "Telugu"),
        (r"[\u0900-\u097f]", "Marathi"),
        (r"Prueba el|en modo de prueba", "Spanish"),
    ]:
        if re.search(pattern, copy):
            return label
    return "English"


def stamp(ms):
    return f"{ms // 60000:02d}:{ms % 60000 / 1000:06.3f}"


def inspect(ad, segments=()):
    paths = (ad["media_path"] or "").splitlines()
    hashes = [digest(p) for p in paths]
    ranges = [(s["segment_start_ms"], s["segment_end_ms"]) for s in segments]
    tags, details = [], []
    for i, h in enumerate(hashes):
        for o in OBS.get(h, ()):
            ms = o["at_ms"]
            if ms is not None and ranges and not any(start <= ms < end for start, end in ranges):
                continue
            prefix = stamp(ms) + " " if ms is not None else (f"card {i + 1} " if len(paths) > 1 else "")
            tags.append(o["tag"])
            details.append(prefix + o["detail"])
    window = ""
    if ranges:
        window = f"{stamp(ranges[0][0])}–{stamp(ranges[-1][1])}"
        if ranges[-1][1] - ranges[0][0] <= 4000 and "order" in tags:
            tags.append("short")
    copy, cta = clean(ad["ad_copy"]), ad["cta"] or "none"
    if not paths:
        tags.append("text")
        if "Scheduling checklist" in copy:
            tags.append("checklist")
        elif "calendar" in copy:
            tags.append("calendar")
    if len(paths) == 1 and "hand" in tags:
        tags.append("single")
    if "nashik" in tags and ("Panchvati" in copy or "पंचवटी" in copy):
        tags.append("crop")
    tags.append(language(ad).lower())
    return {
        "hashes": hashes,
        "tags": tags,
        "window": window,
        "observations": details,
        "copy": copy,
        "cta": cta,
        "media_count": len(paths),
    }


def matches(req, view):
    if not req:
        return True
    tags, copy, cta = view["tags"], view["copy"].lower(), view["cta"].lower()
    if req not in tags:
        return False
    if req == "gallery":
        return "hand" in tags and view["media_count"] > 1
    buttons = {
        "ownership": "learn more",
        "provider": "request a demo",
        "electric": "book now",
        "generic": "learn more",
        "text": "install now",
        "selector": "install now",
    }
    if req in buttons and cta != buttons[req]:
        return False
    cue = {
        "nashik": "panchvati",
        "parbhani": "parbhani",
        "generic": "route",
        "electric": "dealer",
        "early": "early",
        "browse": "first app order",
        "safety": "model",
        "weekend": "weekend",
        "text": "pickup time",
    }.get(req)
    return not cue or cue in copy


def reference(view):
    parts = []
    if view["window"]:
        parts.append("Served " + view["window"])
    parts += view["observations"]
    if view["copy"]:
        parts.append("“" + view["copy"][:160] + ("…" if len(view["copy"]) > 160 else "") + "”")
    parts.append("CTA " + view["cta"])
    return ". ".join(parts)
