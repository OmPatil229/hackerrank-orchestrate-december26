"""Read-only, cutoff-aware retrieval. No sample labels enter the planner."""

import csv
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = ROOT / "dataset"
FIELDS = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def dec(x):
    return Decimal(str(x))


def money(x):
    return float(round(dec(x), 2))


def clean(s):
    return " ".join((s or "").split())


def latest(items):
    return max(
        items,
        key=lambda r: (
            r.get("effective_on", ""),
            r["reported_on"],
            int((r.get("report_id") or r.get("limit_id")).split("_")[-1]),
        ),
        default=None,
    )


def confirmed(r, cutoff):
    return r is not None and (r["settles_on"] or "") <= cutoff


@dataclass
class Record:
    scope: dict
    delivery: dict
    ad: dict
    outcomes: list
    secondary: list
    limits: list
    tests: list
    segments: list
    primary: dict | None
    guard: dict | None
    limit: dict | None

    @property
    def did(self):
        return self.delivery["delivery_id"]

    @property
    def key(self):
        return self.ad["ad_id"], self.scope["scope_id"]

    @property
    def active(self):
        return self.scope["eligible"] == 1 and self.ad["ad_source"] == "campaign"


def index(table, key):
    result = defaultdict(list)
    with closing(sqlite3.connect((DATA / (table + ".sqlite")).as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
            result[row[key]].append(dict(row))
    return result


@lru_cache(None)
def digest(path):
    return hashlib.sha256((DATA / path).read_bytes()).hexdigest()


class Archive:
    def __init__(self):
        self.briefs = {}
        for path in sorted((DATA / "campaign_briefs").glob("*.md")):
            content = path.read_text(encoding="utf-8")
            cid = re.search(r"campaign_\d+", content)[0]
            self.briefs[cid] = {
                "file": path.name,
                "title": content.splitlines()[0][2:],
                "outcome": re.search(r"Qualifying outcome\*\*\s*(.*)", content)[1],
                "sha256": hashlib.sha256(content.encode()).hexdigest(),
            }
        self.scopes = index("case_scopes", "case_id")
        self.ads = {a: items[0] for a, items in index("ads", "ad_id").items()}
        self.deliveries = index("delivery_report", "scope_id")
        self.limits = index("ad_limits", "scope_id")
        self.reports = [
            index(t, "delivery_id")
            for t in ("outcome_reports", "secondary_reports", "ab_tests", "video_segment_metrics")
        ]
        self.external = {
            d["delivery_id"]: (s, d) for s in self.scopes[None] for d in self.deliveries[s["scope_id"]]
        }

    def retrieve(self, q):
        cutoff, case = q["as_of"], q["case_id"]
        pairs = [(s, d) for s in self.scopes[case] for d in self.deliveries[s["scope_id"]]]
        for did in re.findall(r"\bdelivery_\d+\b", q["question"]):
            if did in self.external:
                pairs.append(self.external[did])
        records = []
        for s, d in pairs:
            ad = self.ads[d["ad_id"]]
            if d["delivery_date"] > cutoff or ad["campaign_id"] != q["campaign_id"]:
                continue
            out, guard, tests, segments = [
                [r for r in table[d["delivery_id"]] if r["reported_on"] <= cutoff]
                for table in self.reports
            ]
            limits = [
                r
                for r in self.limits[s["scope_id"]]
                if r["ad_id"] == d["ad_id"]
                and r["reported_on"] <= cutoff
                and r["effective_on"] <= cutoff
            ]
            # An operational dashboard can share the event name with a signed count.
            primary = latest(
                r
                for r in out
                if r["event"] == q["success_event"]
                and r["stage"] == "outcome"
                and not (r["measurement_definition"] or "")
                .lower()
                .startswith(("operational dashboard", "provisional browser"))
            )
            check = latest(r for r in guard if r["metric"] == q["secondary_metric"])
            records.append(
                Record(
                    s,
                    d,
                    ad,
                    out,
                    guard,
                    limits,
                    tests,
                    sorted(segments, key=lambda r: r["segment_start_ms"]),
                    primary,
                    check,
                    latest(limits),
                )
            )
        return records
