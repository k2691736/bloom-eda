"""Garmin API sleep (BYOD Garmin owners) as nights, with the same rules as the phone sleep script.

- One summary per night from api/sleeps. Later pushes for the same calendarDate replace earlier ones.
- Asleep = deep + light + REM if present, else duration minus awake. Times are local (start + offset).
- Night date D = midpoint between D 18:00 and D+1 18:00. Valid night: 3 to 16 h asleep.
- Window: 14 days from the T1 survey date (and the 14 days before it), 5+ valid nights.
- T1 dates and participant/partner: Garmin folder names linked to the T1 survey tables.
- Phone sleep comes from byod_sleep_eda (its printout is hidden).
- Overlap: Garmin people also in the phone sample, and nights present in both sources.

Prints aggregates only; writes nothing. Run in the TRE: python3 garmin_sleep_eda.py
"""
import os, io, json, collections, contextlib
from datetime import datetime, timedelta
from common import (ROOT, BYOD, T1_PART, T1_PARTNER, MIN_SUMMARY, show, summ, header, subdirs, load_json, read_csv,
                    day, folder_index, link_table, date_col)

with contextlib.redirect_stdout(io.StringIO()):  # reuse phone nights and T1 dates without reprinting them
    import byod_sleep_eda as phone

BASE = os.path.join(ROOT, "Garmin")
MIN_H, MAX_H, WINDOW, MIN_NIGHTS = phone.MIN_H, phone.MAX_H, phone.WINDOW, phone.MIN_NIGHTS
fields, bad_records = collections.Counter(), [0]


def sleep_records(obj):
    """Night summaries from a push file: a list, a single summary, or wrapped in data / data.sleeps."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return []
    if isinstance(obj, list):
        return [r for x in obj for r in sleep_records(x)]
    if not isinstance(obj, dict):
        return []
    if "calendarDate" in obj or "summaryId" in obj:
        return [obj]
    for k in ("data", "sleeps"):
        if k in obj:
            return sleep_records(obj[k])
    return []


def night_of(r):
    g = lambda k: r.get(k) or 0
    start = datetime.utcfromtimestamp(g("startTimeInSeconds") + g("startTimeOffsetInSeconds"))
    staged = g("deepSleepDurationInSeconds") + g("lightSleepDurationInSeconds") + g("remSleepInSeconds")
    tst = (staged or g("durationInSeconds") - g("awakeDurationInSeconds")) / 3600
    span = max(g("durationInSeconds"), staged + g("awakeDurationInSeconds")) / 3600  # whole sleep period
    mid = start + timedelta(hours=span / 2)
    night = (mid - timedelta(hours=18)).date()
    return {"night": night, "tst_h": tst, "onset_h": phone.clock(start, night), "mid_h": phone.clock(mid, night),
            "wake_h": phone.clock(start + timedelta(hours=span), night),
            "staged": int(g("deepSleepDurationInSeconds") + g("remSleepInSeconds") > 0)}


def garmin_nights(p):
    by_date = {}
    d = os.path.join(BASE, p, "api", "sleeps")
    files = []
    for root, _, fs in os.walk(d):
        files += [os.path.join(root, f) for f in fs if f.endswith(".json")]
    for fp in sorted(files, key=lambda f: (len(os.path.basename(f)), os.path.basename(f))):  # push order (epoch in name)
        for r in sleep_records(load_json(fp)):
            fields.update(r.keys())
            by_date[r.get("calendarDate") or r.get("summaryId")] = r
    nights = {}
    for r in by_date.values():
        try:
            n = night_of(r)
        except (TypeError, ValueError, OverflowError):
            bad_records[0] += 1
            continue
        if n["night"] not in nights or n["tst_h"] > nights[n["night"]]["tst_h"]:
            nights[n["night"]] = n
    return [nights[k] for k in sorted(nights)]


def platform(p):
    """iPhone / Android from the phone data file types, if the person has phone data."""
    d = os.path.join(BYOD, p)
    if not os.path.isdir(d):
        return "no phone data"
    names = {f[:-5] for w in subdirs(d) for f in os.listdir(os.path.join(d, w)) if f.endswith(".json")}
    ios, android = names & {"SleepAnalysis", "StepCount"}, names & {"SleepSession", "Steps"}
    return "iPhone" if ios and not android else "Android" if android and not ios else "both" if ios else "unknown"


def window(rows, s):
    return [r for r in rows if s <= r["night"] < s + timedelta(days=WINDOW) and MIN_H <= r["tst_h"] <= MAX_H]


garmin_ids = subdirs(BASE) if os.path.isdir(BASE) else []
t1, group, index = {}, {}, folder_index(garmin_ids)
for fname, who in ((T1_PART, "participant"), (T1_PARTNER, "partner")):
    try:
        rows = read_csv(fname)
    except (PermissionError, FileNotFoundError):
        continue
    dc = date_col(rows)
    for p, r in link_table(rows, index)[2].items():
        group[p], t1[p] = who, day(r.get(dc)) if dc else None
phone_rows = {x["person"]: x["rows"] for x in phone.people}
phone_keep = set()
for x in phone.people:
    s = x["starts"]["T1 survey date"]
    if s and len(window(x["rows"], s)) >= MIN_NIGHTS:
        phone_keep.add(x["person"])

people = []
for p in garmin_ids:
    rows = garmin_nights(p)
    if rows:
        people.append({"person": p, "rows": rows, "group": group.get(p, "no T1 survey match")})

header("Garmin API sleep: coverage")
print("people with api/sleeps nights:", show(len(people)))
print("summary fields seen:", ", ".join(sorted(fields)) or "none")
valid = [r for x in people for r in x["rows"] if MIN_H <= r["tst_h"] <= MAX_H]
print("nights:", show(sum(len(x["rows"]) for x in people)), "| valid (%d-%d h):" % (MIN_H, MAX_H), show(len(valid)),
      "| staged (deep or REM present):", show(sum(r["staged"] for r in valid)))
print("by T1 survey match:", ", ".join("%s %s" % (k, show(v)) for k, v in collections.Counter(x["group"] for x in people).items()))

for label, shift in (("from", 0), ("before", -WINDOW)):
    header("Garmin window: %d days %s T1 survey date" % (WINDOW, label))
    bins, keep = collections.Counter(), []
    for x in people:
        s = t1.get(x["person"])
        if not s:
            bins["no start date"] += 1
            continue
        w = window(x["rows"], s + timedelta(days=shift))
        bins["0" if not w else str(len(w)) if len(w) < MIN_NIGHTS else "5-9" if len(w) < 10 else "10-14"] += 1
        if len(w) >= MIN_NIGHTS:
            keep.append((x, w))
    print("valid nights in window:", ", ".join("%s: %s" % (k, show(bins[k])) for k in ("0", "1", "2", "3", "4", "5-9", "10-14", "no start date") if bins[k]))
    print("people with %d+ valid nights: %s (participants %s, partners %s)" % (
        MIN_NIGHTS, show(len(keep)), show(sum(x["group"] == "participant" for x, _ in keep)),
        show(sum(x["group"] == "partner" for x, _ in keep))))
    print("valid nights in window, those people: %s" % show(sum(len(w) for _, w in keep)))
    if shift:
        continue
    print("phone type of those people:", ", ".join("%s %s" % (k, show(v)) for k, v in
                                                     collections.Counter(platform(x["person"]) for x, _ in keep).items()) or "none")

    header("Garmin vs phone overlap (T1 window)")
    ids = {x["person"] for x, _ in keep}
    print("Garmin 5+ people with any phone sleep:", show(len(ids & set(phone_rows))))
    print("Garmin 5+ people also in the phone 5+ sample:", show(len(ids & phone_keep)))
    shared = [(x["person"], g, next(r for r in phone_rows[x["person"]] if r["night"] == g["night"]))
              for x, w in keep if x["person"] in phone_rows for g in w
              if any(r["night"] == g["night"] for r in phone_rows[x["person"]])]
    print("Garmin window nights that also have a phone night: %s (people %s)" % (
        show(len(shared)), show(len({p_ for p_, _, _ in shared}))))
    if len({p_ for p_, _, _ in shared}) >= MIN_SUMMARY:  # same 10-person floor as other summaries
        print("  phone minus Garmin sleep, per shared night (h): %s" % summ([ph["tst_h"] - g["tst_h"] for _, g, ph in shared], 2))
    both = phone_keep | ids
    print("people with 5+ nights from phone or Garmin: %s (participants %s, partners %s)" % (
        show(len(both)), show(sum((phone.group.get(p) or group.get(p)) == "participant" for p in both)),
        show(sum((phone.group.get(p) or group.get(p)) == "partner" for p in both))))

    print("\n  Garmin 5+ people, person means:")
    for m, lab in (("tst_h", "sleep duration, h"), ("mid_h", "midpoint, h after midnight of night date"),
                   ("onset_h", "onset, same scale"), ("wake_h", "wake, same scale")):
        print("    %s: %s" % (lab, summ([sum(r[m] for r in w) / len(w) for _, w in keep], 2)))
    print("    regularity, SD of duration across nights (h): %s" % summ([phone.sd([r["tst_h"] for r in w]) for _, w in keep], 2))
    print("    regularity, SD of midpoint across nights (h): %s" % summ([phone.sd([r["mid_h"] for r in w]) for _, w in keep], 2))
    print("    share of nights staged (%%): %s" % summ([100 * sum(r["staged"] for r in w) / len(w) for _, w in keep], 0))
    print("    people with every window night staged: %s" % show(sum(all(r["staged"] for r in w) for _, w in keep)))

print("\nsummaries that could not be read:", bad_records[0])
