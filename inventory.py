"""What BLOOM data is there: people, days and files per source. Aggregates only.

Run in the TRE: python3 inventory.py
"""
import os, re, collections
from datetime import datetime
from common import ROOT, show, summ, header, mask, subdirs, read_csv

EPOCH = re.compile(r"_(\d{12,13})\.json$")
DATE = re.compile(r"(\d{4})[-_](\d{2})[-_](\d{2})")


def month(d):
    return d.strftime("%b %Y")


def byod():
    base = os.path.join(ROOT, "BLOOM_BYOD", "BLOOM")
    header("Phone data (BLOOM_BYOD/BLOOM)")
    people = subdirs(base)
    days_pp, all_days = [], []
    type_people, type_days = collections.Counter(), collections.Counter()
    for p in people:
        days = subdirs(os.path.join(base, p))
        days_pp.append(len(days))
        seen = set()
        for d in days:
            m = DATE.match(d)
            if m:
                all_days.append(datetime(*map(int, m.groups())))
            for f in os.listdir(os.path.join(base, p, d)):
                t = os.path.splitext(f)[0]
                type_days[t] += 1
                seen.add(t)
        type_people.update(seen)
    print("people folders:", show(len(people)), "| with any day:", show(sum(n > 0 for n in days_pp)))
    print("participant-days:", show(sum(days_pp)))
    print("days per person:", summ(days_pp, 0))
    if all_days:
        print("day folders from", month(min(all_days)), "to", month(max(all_days)))
    print("data types (people | participant-days):")
    for t, n in type_people.most_common():
        print("  %s: %s | %s" % (t, show(n), show(type_days[t])))


def garmin():
    base = os.path.join(ROOT, "Garmin")
    header("Garmin (BLOOM/Garmin)")
    people = subdirs(base)
    print("people folders:", show(len(people)))
    for sub in ("api", "garmin"):
        tp, tf, pats = collections.Counter(), collections.Counter(), collections.Counter()
        dates = collections.defaultdict(list)
        n_sub = 0
        for p in people:
            d = os.path.join(base, p, sub)
            if not os.path.isdir(d):
                continue
            n_sub += 1
            seen = set()
            for root, _, files in os.walk(d):
                rel = os.path.relpath(root, d)
                t = "(top level)" if rel == "." else rel.split(os.sep)[0]
                for f in files:
                    tf[t] += 1
                    seen.add(t)
                    pats[mask(f)] += 1
                    m = EPOCH.search(f)
                    if m:
                        dates[t].append(datetime.utcfromtimestamp(int(m.group(1)) / 1000))
            tp.update(seen)
        print("\n%s/ folders: %s people" % (sub, show(n_sub)))
        print("  type: people | files | push dates")
        for t in sorted(tp):
            r = " | %s to %s" % (month(min(dates[t])), month(max(dates[t]))) if dates[t] else ""
            print("  %s: %s | %s%s" % (t, show(tp[t]), show(tf[t]), r))
        print("  file name patterns:", ", ".join("%s (%s)" % (k, show(v)) for k, v in pats.most_common(8)))


def surveys():
    d = os.path.join(ROOT, "Survey", "_csv")
    header("Survey tables (Survey/_csv): rows | columns")
    for f in sorted(os.listdir(d)):
        if f.endswith(".csv"):
            rows = read_csv(os.path.join(d, f))
            print("  %s: %s | %d" % (f, show(len(rows)), len(rows[0]) if rows else 0))


def dated_files(name):
    d = os.path.join(ROOT, name)
    header(name)
    n, dates = 0, []
    for root, _, files in os.walk(d):
        if "_csv" in root:
            continue
        for f in files:
            n += 1
            m = DATE.search(f) or DATE.search(os.path.basename(root))
            if m:
                dates.append(datetime(*map(int, m.groups())))
    print("files:", show(n), ("| dated %s to %s" % (month(min(dates)), month(max(dates)))) if dates else "")


for part in (byod, garmin, surveys,
             lambda: dated_files("APP_Analytics"), lambda: dated_files("Web_Analytics"), lambda: dated_files("Survey")):
    try:
        part()
    except (PermissionError, FileNotFoundError) as e:
        print("  not readable:", e.filename)
