"""Garmin data in BLOOM/Garmin: field names, coverage and summaries per data type.

api/ = Garmin Health API pushes. garmin/ = second source (possibly SDK): structure only.
Summaries are of person means (median and IQR across people). Aggregates only.

Run in the TRE: python3 garmin_eda.py [type ...]   (default: sleeps, dailies, hrv and their _json twins)
"""
import os, re, sys, json, collections
from datetime import date
from common import ROOT, show, summ, header, mask, subdirs, load_json, records, shape, bad_files

BASE = os.path.join(ROOT, "Garmin")
EPOCH = re.compile(r"_(\d{12,13})\.json$")
SKIP = re.compile(r"(startTime|Offset|Id$|^userId)", re.I)
TYPES = sys.argv[1:] or ["sleeps", "sleeps_json", "dailies", "dailies_json", "hrv", "hrv_json"]


def files_of(p, t):
    d = os.path.join(BASE, p, "api", t)
    out = []
    if os.path.isdir(d):
        for root, _, fs in os.walk(d):
            for f in fs:
                if f.endswith(".json"):
                    m = EPOCH.search(f)
                    out.append((int(m.group(1)) if m else 0, os.path.join(root, f)))
    return sorted(out)


def parse(fp):
    obj = load_json(fp)
    if isinstance(obj, str):  # json saved as a json string
        try:
            obj = json.loads(obj)
        except ValueError:
            pass
    return obj


def load_type(p, t):
    """One person's records of one folder. Later pushes replace earlier ones for the same day."""
    out = {}
    for _, fp in files_of(p, t):
        for i, r in enumerate(records(parse(fp))):
            k = next((r[c] for c in ("calendarDate", "calendar_date", "summaryId", "summary_id",
                                     "startTimeInSeconds", "start_time") if c in r), None)
            if t.startswith("epochs") or k is None:
                k = (fp, i)
            out[k] = r
    return out


def structure(t, people):
    """Keys of the first files of this type (no values), to see the layout."""
    seen = collections.Counter()
    for p in people:
        for _, fp in files_of(p, t)[:3]:
            seen[shape(parse(fp))[:400]] += 1
    for s, n in seen.most_common(4):
        print("  layout (%s files): %s" % (show(n), s))


def numeric_fields(r):
    for k, v in r.items():
        if isinstance(v, bool) or SKIP.search(k):
            continue
        if isinstance(v, (int, float)):
            yield k, v
        elif isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
            yield k + ".value", v["value"]


def explore(t, people):
    header("api/" + t)
    structure(t, people)
    keys, n_rec, per_person, cover = collections.Counter(), 0, [], []
    nums = collections.defaultdict(lambda: collections.defaultdict(list))
    for p in people:
        recs = load_type(p, t)
        if not recs:
            continue
        per_person.append(len(recs))
        days = set()
        for r in recs.values():
            n_rec += 1
            keys.update(r.keys())
            for k, v in numeric_fields(r):
                nums[k][p].append(v)
            try:
                days.add(date.fromisoformat(str(r.get("calendarDate"))[:10]))
            except ValueError:
                pass
        if days and not t.startswith("epochs"):
            cover.append(100 * len(days) / ((max(days) - min(days)).days + 1))
    if not per_person:
        print("no readable files")
        return
    print("people with data:", show(len(per_person)), "| records:", show(n_rec))
    print("records per person:", summ(per_person, 0))
    if cover:
        print("days with a record, %% of each person's first-to-last span: %s" % summ(cover, 0))
    print("fields (share of records): " + ", ".join("%s %d%%" % (k, 100 * n // n_rec) for k, n in keys.most_common()))
    print("numeric fields, person means (seconds shown as hours):")
    for k in sorted(nums):
        means = [sum(v) / len(v) for v in nums[k].values()]
        if "Seconds" in k:
            means = [m / 3600 for m in means]
        print("  %s: %s" % (k + (" (h)" if "Seconds" in k else ""), summ(means, 2 if "Seconds" in k else 1)))


def second_source(people):
    header("garmin/ folder (structure only)")
    pats, top, inner, n_people = collections.Counter(), collections.Counter(), collections.Counter(), 0
    for p in people:
        d = os.path.join(BASE, p, "garmin")
        if not os.path.isdir(d):
            continue
        n_people += 1
        for root, _, fs in os.walk(d):
            for f in fs:
                pats[mask(os.path.relpath(os.path.join(root, f), d))] += 1
                if f.endswith(".json"):
                    obj = load_json(os.path.join(root, f))
                    if isinstance(obj, dict):
                        top.update(obj.keys())
                    for r in records(obj):
                        inner.update(r.keys())
    print("people with garmin/:", show(n_people))
    print("files:", ", ".join("%s (%s)" % (k, show(v)) for k, v in pats.most_common(10)))
    print("top-level keys:", ", ".join("%s (%s)" % kv for kv in ((k, show(v)) for k, v in top.most_common(30))))
    print("record keys:", ", ".join("%s (%s)" % kv for kv in ((k, show(v)) for k, v in inner.most_common(40))))


people = subdirs(BASE)
print("Garmin people folders:", show(len(people)))
for t in TYPES:
    explore(t, people)
second_source(people)
print("\nfiles that could not be read:", bad_files[0])
