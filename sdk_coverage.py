"""Garmin SDK coverage (BLOOM/Garmin/<id>/garmin/): how much raw data there is per signal.

For each signal (accelerometer, heart rate, beat-to-beat, ...):
  people, person-days, hours with data per day, share of days with night data (00-06),
  typical gap between readings, and the inner layout of the files (key names only).
Aggregates only; counts under 5 print as "<5". Times are as stored (probably UTC).

Run in the TRE: python3 sdk_coverage.py
"""
import os, re, json, collections
from datetime import datetime, timezone
from common import ROOT, show, summ, header, mask, subdirs, load_json, shape, bad_files

BASE = os.path.join(ROOT, "Garmin")
TIME_KEYS = ("timestamp", "startTimestamp", "time", "startTime", "startTimeInSeconds")
SIGNAL_FROM_NAME = re.compile(r"_([A-Za-z]+)\.json$")


def to_dt(v):
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            v = float(v)
            for limit, div in ((1e17, 1e9), (1e14, 1e6), (1e11, 1e3)):  # ns, us, ms
                if v > limit:
                    v /= div
                    break
            return datetime.fromtimestamp(v, tz=timezone.utc)
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00")[:25])
        except ValueError:
            return datetime.fromisoformat(str(v)[:19])  # drop long fractions and zone
    except (ValueError, OSError, OverflowError):
        return None


def unwrap(v):
    """Inner json that was saved as text."""
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            pass
    return v


def series(obj, label):
    """Yield (signal, list of record dicts with a time key) found anywhere in the json."""
    if isinstance(obj, dict):
        name = obj.get("biomarker") if isinstance(obj.get("biomarker"), str) else label
        for k, v in obj.items():
            yield from series(unwrap(v), name if k in ("records", "data", "garmin") else k)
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
bad_time = collections.defaultdict(collections.Counter)  # signal -> masked format of unparseable times
inner = collections.Counter()           # layout of data.garmin in top-level files
sig_info = collections.defaultdict(collections.Counter)  # signal under data.garmin.data -> "type | empty | item keys"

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
            obj = load_json(os.path.join(root, f))
            if isinstance(obj, dict) and isinstance(obj.get("data"), dict) and "garmin" in obj["data"]:
                g = obj["data"]["garmin"]
                inner[(type(g).__name__, shape(unwrap(g))[:300])] += 1
                gd = unwrap(g)
                gd = unwrap(gd.get("data")) if isinstance(gd, dict) and "data" in gd else gd
                for k, v in (gd.items() if isinstance(gd, dict) else []):
                    v = unwrap(v)
                    if isinstance(v, list):
                        first = v[0] if v else None
                        desc = "list | %s | %s" % ("empty" if not v else "filled",
                               ", ".join(first.keys()) if isinstance(first, dict) else type(first).__name__)
                    elif isinstance(v, dict):
                        desc = "dict | %s | %s" % ("empty" if not v else "filled", shape(v)[:150])
                    else:
                        desc = "%s | - | -" % type(v).__name__
                    sig_info[k][desc[:220]] += 1
            for sig, tk, recs in series(obj, default):
                layout[sig].update(recs[0].keys())
                ts = []
                for r in recs:
                    t = to_dt(r.get(tk))
                    if t:
                        ts.append(t)
                    else:
                        bad_time[sig][mask(r.get(tk))[:40]] += 1
                ts.sort()
                for t in ts:
                    per[sig][p][t.date()].add(t.hour)
                    months[sig].add(t.strftime("%Y-%m"))
                diffs = sorted((b - a).total_seconds() for a, b in zip(ts, ts[1:]) if b > a)
                if diffs:
                    gaps[sig].append(diffs[len(diffs) // 2])

header("Garmin SDK coverage (people with garmin/ folder: %s)" % show(sum(os.path.isdir(os.path.join(BASE, p, "garmin")) for p in people)))
print("layout of data.garmin in top-level files (stored type | keys):")
for (typ, lay), n in inner.most_common(5):
    print("  %s | %s (%s files)" % (typ, lay, show(n)))
print("signals inside data.garmin.data (type | empty or filled | item keys) and file counts:")
for k in sorted(sig_info):
    for desc, n in sig_info[k].most_common(3):
        print("  %s: %s (%s files)" % (k, desc, show(n)))
for sig, c in bad_time.items():
    print("unparseable times in [%s]: %s" % (sig, ", ".join("%s (%s)" % (k, show(v)) for k, v in c.most_common(3))))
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
