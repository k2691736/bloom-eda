"""Overnight rest from phone movement data: a possible sleep proxy for phone-only users (8 Dec).

Phone-only users share no sleep, but their phone writes movement records (steps, walking speed, ...)
whenever it is carried. The longest overnight stretch with no phone movement is "rest": it starts
when the phone was last carried and ends when it was first carried again. It is not sleep: time in bed
awake and a phone left on a table both count as rest.

- Movement records: the data types in MOVE, phone sources only. For iPhone, Apple's own sources
  (com.apple.health.<device>) minus any device that writes staged sleep (a Watch); other apps are left out.
  For Android, Health Connect records whose device type is not a wearable.
- Rest night: the longest gap between movement records with its midpoint between 21:00 and 11:00,
  assigned to the night date as in byod_sleep_eda.py. Valid: 3 to 16 h.
- Check against wearable sleep: wearable users have both phone movement and watch/ring sleep, so for
  nights with both, compare rest start/end/length with sleep onset/wake/duration.
- Mahalo app-use logs (APP_Analytics): structure only (key names), to see if they hold timestamps.

Prints aggregates only; writes nothing. Run in the TRE: python3 phone_rest.py (takes a few minutes)
"""
import os, io, collections, contextlib
from datetime import timedelta
from common import ROOT, BYOD, show, summ, header, subdirs, load_json, shape, bad_files

with contextlib.redirect_stdout(io.StringIO()):  # reuse T1 dates, groups, wearable sleep nights and the wearable split
    import garmin_sleep_eda as g
    import device_mix as dm
phone = g.phone

MOVE = {"StepCount", "DistanceWalkingRunning", "WalkingSpeed", "WalkingStepLength", "WalkingAsymmetryPercentage",
        "WalkingDoubleSupportPercentage", "FlightsClimbed", "Steps", "Distance", "FloorsClimbed"}
HC_WEARABLE = {1, 4, 6, 7}  # Health Connect device types: watch, ring, band, chest strap
MID_FROM, MID_TO = 21, 35   # rest midpoint between 21:00 on the night date and 11:00 next day
THRESH = (1, 3, 5, 7, 14)


def show0(n):
    return "0" if n == 0 else show(n)


def md(r):
    return r.get("metadata") if isinstance(r.get("metadata"), dict) else {}


def watch_ids(p):
    """Apple device IDs that write staged sleep (Watches) for this person."""
    ids = set()
    for d in subdirs(os.path.join(BYOD, p)):
        fp = os.path.join(BYOD, p, d, "SleepAnalysis.json")
        if os.path.exists(fp):
            for r in (load_json(fp) or {}).get("records", []):
                if isinstance(r, dict) and str(r.get("value")) in ("1", "2", "3", "4", "5"):
                    ids.add(str(md(r).get("sourceId") or r.get("sourceId") or "").lower())
    return ids


def phone_record(r, watches):
    m = md(r)
    if "startDate" in r:  # HealthKit
        sid = str(m.get("sourceId") or r.get("sourceId") or "").lower()
        return sid.startswith("com.apple.health") and sid not in watches
    dev = m.get("device")
    t = dev.get("type") if isinstance(dev, dict) else dev
    try:
        return int(t) not in HC_WEARABLE
    except (TypeError, ValueError):
        return True  # device type not given: keep (phone-only users' Android data)


def movement(p, watches):
    ivs = []
    for d in subdirs(os.path.join(BYOD, p)):
        for f in os.listdir(os.path.join(BYOD, p, d)):
            if os.path.splitext(f)[0] not in MOVE:
                continue
            for r in (load_json(os.path.join(BYOD, p, d, f)) or {}).get("records", []):
                if not isinstance(r, dict) or not phone_record(r, watches):
                    continue
                try:
                    s = phone.ts(r.get("startDate") or r.get("startTime") or r.get("time"))
                    e = phone.ts(r.get("endDate") or r.get("endTime") or r.get("time"))
                except (TypeError, ValueError):
                    phone.bad_records[0] += 1
                    continue
                ivs.append((s, max(s, e)))
    return ivs


def rest_nights(ivs):
    merged = []
    for s, e in sorted(ivs):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    best = {}
    for (_, a), (b, _) in zip(merged, merged[1:]):
        h = (b - a).total_seconds() / 3600
        mid = a + (b - a) / 2
        night = (mid - timedelta(hours=18)).date()
        if not (phone.MIN_H <= h <= phone.MAX_H and MID_FROM <= phone.clock(mid, night) <= MID_TO):
            continue
        if night not in best or h > best[night]["rest_h"]:
            best[night] = {"night": night, "rest_h": h, "start_h": phone.clock(a, night), "end_h": phone.clock(b, night)}
    return best


wear = {p: bool(why) for p, _, why in dm.rows}
sleep_rows = {x["person"]: {r["night"]: r for r in x["rows"] if phone.MIN_H <= r["tst_h"] <= phone.MAX_H} for x in phone.people}
people = {}
for p in subdirs(BYOD):
    if not subdirs(os.path.join(BYOD, p)) or p not in wear:
        continue
    ivs = movement(p, watch_ids(p) if wear[p] else set())
    people[p] = {"has_move": bool(ivs), "rest": rest_nights(ivs)}


def thresholds(label, xs):
    n = [len(people[p]["rest"]) for p in xs]
    print("  %-34s people %4s | %s" % (label, show0(len(n)), " | ".join("%d+: %s" % (t, show0(sum(k >= t for k in n))) for t in THRESH)))


groups = [("phone-only users", [p for p in people if not wear[p]]), ("wearable users", [p for p in people if wear[p]])]

header("1. Who has phone movement data")
for label, xs in groups:
    print("  [%s] %s | with phone movement records %s" % (label, show0(len(xs)), show0(sum(people[p]["has_move"] for p in xs))))

header("2. Rest nights (3-16 h, no phone movement), all time")
for label, xs in groups:
    thresholds(label, xs)
for label, xs in groups:
    rows = [r for p in xs for r in people[p]["rest"].values()]
    print("  [%s] per-person means: rest h %s | start (24 = midnight) %s | end %s" % (
        label, summ([sum(r["rest_h"] for r in people[p]["rest"].values()) / len(people[p]["rest"]) for p in xs if people[p]["rest"]], 2),
        summ([sum(r["start_h"] for r in people[p]["rest"].values()) / len(people[p]["rest"]) for p in xs if people[p]["rest"]], 2),
        summ([sum(r["end_h"] for r in people[p]["rest"].values()) / len(people[p]["rest"]) for p in xs if people[p]["rest"]], 2)))
    print("    nights pooled: %s" % show0(len(rows)))

header("3. Rest nights in the %d days after the T1 survey" % phone.WINDOW)
for label, xs in groups:
    w = {}
    for p in xs:
        s = phone.start["T1 survey date"].get(p)
        if s:
            w[p] = [r for r in people[p]["rest"].values() if s <= r["night"] < s + timedelta(days=phone.WINDOW)]
    five = [p for p, v in w.items() if len(v) >= phone.MIN_NIGHTS]
    print("  [%s] with T1 date %s | nights in window: %s" % (label, show0(len(w)), " | ".join(
        "%d+: %s" % (t, show0(sum(len(v) >= t for v in w.values()))) for t in THRESH)))
    print("    5+ nights: %s (participants %s, partners %s)" % (show0(len(five)),
        show0(sum(phone.group.get(p) == "participant" for p in five)), show0(sum(phone.group.get(p) == "partner" for p in five))))

header("4. Check: phone rest vs wearable sleep, same nights (wearable users)")
pairs = [(people[p]["rest"][n], sleep_rows[p][n], p) for p in people if wear[p] and p in sleep_rows
         for n in people[p]["rest"] if n in sleep_rows[p]]
pp = {p for _, _, p in pairs}
print("  nights with both: %s, people %s" % (show0(len(pairs)), show0(len(pp))))
if len(pp) >= 5:
    d_start = [60 * (a["start_h"] - b["onset_h"]) for a, b, _ in pairs]
    d_end = [60 * (a["end_h"] - b["wake_h"]) for a, b, _ in pairs]
    d_len = [60 * (a["rest_h"] - b["tst_h"]) for a, b, _ in pairs]
    print("  rest start minus sleep onset (min): %s" % summ(d_start, 0))
    print("  rest end minus wake (min): %s" % summ(d_end, 0))
    print("  rest length minus sleep duration (min): %s" % summ(d_len, 0))
    for m in (30, 60):
        print("  nights with start and end both within %d min: %d%%" % (m, round(100 * sum(abs(a) <= m and abs(b) <= m for a, b in zip(d_start, d_end)) / len(pairs))))
    # per-person mean rest vs mean sleep: does rest rank people the way sleep does?
    by = collections.defaultdict(list)
    for a, b, p in pairs:
        by[p].append((a["rest_h"], b["tst_h"], a["start_h"], b["onset_h"]))
    if len(by) >= 10:
        def r(k1, k2):
            xs = [(sum(v[k1] for v in vs) / len(vs), sum(v[k2] for v in vs) / len(vs)) for vs in by.values()]
            mx, my = sum(x for x, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)
            sxy = sum((x - mx) * (y - my) for x, y in xs)
            sx, sy = sum((x - mx) ** 2 for x, _ in xs) ** .5, sum((y - my) ** 2 for _, y in xs) ** .5
            return sxy / (sx * sy) if sx and sy else float("nan")
        print("  per-person correlation (n %d): length vs sleep duration r = %.2f | start vs sleep onset r = %.2f" % (len(by), r(0, 1), r(2, 3)))

header("5. Mahalo app-use logs (APP_Analytics): structure only")
base = os.path.join(ROOT, "APP_Analytics")
files = sorted(os.path.join(d, f) for d, _, fs in os.walk(base) for f in fs if f.endswith(".json"))
print("  json files: %d" % len(files))
for f in files[:1] + files[-1:]:
    print("  " + shape(load_json(f))[:600])

print("\nfiles that could not be read:", bad_files[0], "| records skipped:", phone.bad_records[0])
