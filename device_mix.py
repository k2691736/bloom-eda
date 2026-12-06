"""Wearable vs phone-only: who syncs data from a watch/ring/band, and who only from the phone itself.

A person counts as a wearable user if any of these is true:
- they have a data type a phone cannot measure (heart rate, HRV, SpO2, wrist temperature, ...)
- a record's source says watch (iPhone: source_type / sourceName text, never printed)
- a Health Connect record's device type is watch, ring, band or chest strap (Android)
- a sleep night has deep or REM stages
Everyone else with phone data is "phone only".

Then: the same split for people with phone sleep, and for the T1 phone sleep sample (5+ valid
nights in the 14 days after T1), which should all be wearable.

Prints aggregates only; writes nothing. Run in the TRE: python3 device_mix.py (takes a few minutes)
"""
import os, io, collections, contextlib
from common import BYOD, show, header, subdirs, load_json, bad_files

with contextlib.redirect_stdout(io.StringIO()):  # reuse phone nights and the T1 sample without reprinting them
    import garmin_sleep_eda as g

WEARABLE_TYPES = {"HeartRate", "HeartRateVariability", "HeartRateVariabilitySDNN", "HeartRateVariabilityRmssd",
                  "RestingHeartRate", "WalkingHeartRateAverage", "HeartRateRecoveryOneMinute", "OxygenSaturation",
                  "RespiratoryRate", "AppleSleepingWristTemperature", "AppleStandHour"}
HC_WEARABLE = {1: "watch", 4: "ring", 6: "fitness band", 7: "chest strap"}  # Health Connect device types
SLEEP = {"SleepAnalysis", "SleepSession"}


def evidence(p):
    """Set of reasons this person looks like a wearable user, and their platform."""
    why, kinds = set(), set()
    for d in subdirs(os.path.join(BYOD, p)):
        for f in os.listdir(os.path.join(BYOD, p, d)):
            t = os.path.splitext(f)[0]
            kinds.add(t)
            if t in WEARABLE_TYPES:
                why.add("wearable-only data type")
            if "source says watch" in why and "Health Connect device" in why:
                continue
            obj = load_json(os.path.join(BYOD, p, d, f))
            recs = obj.get("records", []) if isinstance(obj, dict) else []
            for r in recs[:20]:
                if not isinstance(r, dict):
                    continue
                txt = " ".join(str(r.get(k) or "") for k in ("source_type", "sourceName", "source")).lower()
                if "watch" in txt:
                    why.add("source says watch")
                dev = ((r.get("metadata") or {}).get("device") or {}) if isinstance(r.get("metadata"), dict) else {}
                try:
                    if int(dev.get("type", -1)) in HC_WEARABLE:
                        why.add("Health Connect device")
                except (TypeError, ValueError):
                    pass
    platform = "iPhone" if "StepCount" in kinds or "SleepAnalysis" in kinds else "Android" if "Steps" in kinds or "SleepSession" in kinds else "unknown"
    return why, platform, kinds


staged = {x["person"]: any(r["staged"] for r in x["rows"]) for x in g.phone.people}
sleepers = {x["person"] for x in g.phone.people if x["rows"]}
rows, types = [], {}
for p in subdirs(BYOD):
    if not subdirs(os.path.join(BYOD, p)):
        continue
    why, platform, kinds = evidence(p)
    if staged.get(p):
        why.add("staged sleep")
    rows.append((p, platform, why))
    types[p] = kinds

header("Wearable vs phone only (people with any phone data)")
print("people with phone data:", show(len(rows)))
for pf in ("iPhone", "Android", "unknown"):
    xs = [r for r in rows if r[1] == pf]
    w = [r for r in xs if r[2]]
    print("  [%s] %s | wearable %s | phone only %s" % (pf, show(len(xs)), show(len(w)), show(len(xs) - len(w))))
reasons = collections.Counter(k for _, _, why in rows for k in why)
print("wearable evidence (people; one person can have several):", ", ".join("%s %s" % (k, show(v)) for k, v in reasons.most_common()))
only_types = sum(why == {"wearable-only data type"} for _, _, why in rows)
print("wearable only on data type, no other evidence:", show(only_types))

header("Data types by group (people with each type)")
for pf in ("iPhone", "Android"):
    for label, keep in (("phone only", lambda w: not w), ("wearable", bool)):
        xs = [p for p, f, why in rows if f == pf and keep(why)]
        c = collections.Counter(t for p in xs for t in types[p])
        print("  [%s, %s] %s people: %s" % (pf, label, show(len(xs)), ", ".join("%s %s" % (t, show(n)) for t, n in c.most_common())))

header("People with phone sleep")
sl = [r for r in rows if r[0] in sleepers]
print("with phone sleep: %s | wearable %s | phone only %s" % (show(len(sl)), show(sum(bool(r[2]) for r in sl)), show(sum(not r[2] for r in sl))))
print("  of those, any staged night (deep/REM): %s" % show(sum(staged.get(r[0], False) for r in sl)))

header("T1 phone sleep sample (5+ valid nights in 14 days after T1)")
t1 = [r for r in rows if r[0] in g.phone_keep]
print("in sample: %s | wearable %s | phone only %s" % (show(len(t1)), show(sum(bool(r[2]) for r in t1)), show(sum(not r[2] for r in t1))))
print("  evidence:", ", ".join("%s %s" % (k, show(v)) for k, v in collections.Counter(k for _, _, why in t1 for k in why).most_common()))

print("\nfiles that could not be read:", bad_files[0])
