"""Garmin SDK coverage (BLOOM/Garmin/<id>/garmin/): how much raw data there is per signal.

For each signal (accelerometer, heart rate, beat-to-beat, ...):
  people, person-days, hours with data per day, share of days with night data (00-06),
  typical gap between readings, and the inner layout of the files (key names only).
Aggregates only; counts under 5 print as "<5". Times are as stored (probably UTC).

Run in the TRE: python3 sdk_coverage.py
"""
import os, re, collections
from datetime import datetime, timezone
from common import ROOT, show, summ, header, subdirs, load_json, bad_files

BASE = os.path.join(ROOT, "Garmin")
TIME_KEYS = ("timestamp", "startTimestamp", "time", "startTime", "startTimeInSeconds")
SIGNAL_FROM_NAME = re.compile(r"_([A-Za-z]+)\.json$")


def to_dt(v):
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            v = float(v)
            return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, tz=timezone.utc)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")[:25])
    except (ValueError, OSError, OverflowError):
        return None


def series(obj, label):
    """Yield (signal, list of record dicts with a time key) found anywhere in the json."""
    if isinstance(obj, dict):
        name = obj.get("biomarker") if isinstance(obj.get("biomarker"), str) else label
        for k, v in obj.items():
            yield from series(v, name if k in ("records", "data") else k)
    elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
        tk = next((k for k in TIME_KEYS if k in obj[0]), None)
        if tk:
            yield label, tk, obj
        else:
            for r in obj:
                yield from series(r, label)


per = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(set)))  # signal -> person -> day -> hours
gaps = collections.defaultdict(list)    # signal -> per-file median gap (s)
layout = collections.defaultdict(set)   # signal -> record keys
months = collections.defaultdict(set)

people = subdirs(BASE)
for p in people:
    d = os.path.join(BASE, p, "garmin")
    if not os.path.isdir(d):
        continue
    for root, _, files in os.walk(d):
        for f in files:
            if not f.endswith(".json"):
                continue
            m = SIGNAL_FROM_NAME.search(f)
            default = m.group(1) if m and not m.group(1).isdigit() else "(unnamed)"
            for sig, tk, recs in series(load_json(os.path.join(root, f)), default):
                layout[sig].update(recs[0].keys())
                ts = sorted(t for t in (to_dt(r.get(tk)) for r in recs) if t)
                for t in ts:
                    per[sig][p][t.date()].add(t.hour)
                    months[sig].add(t.strftime("%Y-%m"))
                diffs = sorted((b - a).total_seconds() for a, b in zip(ts, ts[1:]) if b > a)
                if diffs:
                    gaps[sig].append(diffs[len(diffs) // 2])

header("Garmin SDK coverage (people with garmin/ folder: %s)" % show(sum(os.path.isdir(os.path.join(BASE, p, "garmin")) for p in people)))
if not per:
    print("no timed records found")
for sig in sorted(per, key=lambda s: -len(per[s])):
    ppl = per[sig]
    days_pp = [len(v) for v in ppl.values()]
    hours_day = [sum(len(h) for h in v.values()) / len(v) for v in ppl.values()]
    night = [100 * sum(any(x < 6 for x in h) for h in v.values()) / len(v) for v in ppl.values()]
    ms = sorted(months[sig])
    print("\n  [%s] people: %s | person-days: %s | %s to %s" % (sig, show(len(ppl)), show(sum(days_pp)), ms[0], ms[-1]))
    print("    record keys:", ", ".join(sorted(layout[sig]))[:200])
    print("    days with data per person:", summ(days_pp, 0))
    print("    hours with data per day (person means):", summ(hours_day, 1))
    print("    %% of days with night data 00-06 (person means): %s" % summ(night, 0))
    print("    typical gap between readings, seconds (per file):", summ(gaps[sig], 1))
print("\nfiles that could not be read:", bad_files[0])
