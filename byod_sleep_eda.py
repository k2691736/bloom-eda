"""Phone sleep (iPhone SleepAnalysis, Android SleepSession) as one table of nights.

- Asleep intervals per person are pooled across day files, duplicates and overlaps merged
  (phone + watch both write to HealthKit), then joined into episodes (gaps under 1 h).
- An episode belongs to the night of date D if its midpoint is between D 18:00 and D+1 18:00.
  The longest episode of a night is the main sleep; naps are left out.
- Valid night: 3 to 16 h asleep. Window: 14 days from a start date, 5+ valid nights.
  Three start dates are tried: T1 survey date, Participant Creation Date, first day of phone data.
  Participant vs partner comes from which T1 survey table the ID matches.

Prints aggregates only; writes nothing. Run in the TRE: python3 byod_sleep_eda.py
"""
import os, collections
from datetime import datetime, timedelta
from common import (BYOD, STUDY, T1_PART, T1_PARTNER, show, summ, header, subdirs, load_json, read_csv,
                    day, folder_index, link_table, date_col, bad_files)

IOS = {1: "unspecified", 3: "light", 4: "deep", 5: "rem"}      # HealthKit: 0 in bed, 2 awake, 3 core
ANDROID = {2: "unspecified", 4: "light", 5: "deep", 6: "rem"}  # Health Connect: 1 awake, 3 out of bed, 7 awake in bed
GAP = timedelta(hours=1)
MIN_H, MAX_H, WINDOW, MIN_NIGHTS = 3, 16, 14, 5
bad_records = [0]


def ts(s):
    return datetime.fromisoformat(str(s)[:19])


def intervals(path):
    out = []
    obj = load_json(path)
    for r in (obj or {}).get("records", []):
        try:
            if "value" in r:
                st = IOS.get(int(r["value"]))
                if st:
                    out.append((ts(r["startDate"]), ts(r["endDate"]), st))
            elif r.get("stages"):
                for s in r["stages"]:
                    st = ANDROID.get(int(s["stage"]))
                    if st:
                        out.append((ts(s["startTime"]), ts(s["endTime"]), st))
            else:
                out.append((ts(r["startTime"]), ts(r["endTime"]), "unspecified"))
        except (KeyError, ValueError, TypeError):
            bad_records[0] += 1
    return [i for i in out if i[1] > i[0]]


def source_kind(r):
    """Category of the app/device that wrote a record (names can be personal, so never printed)."""
    t = " ".join(str(r.get(k) or "") for k in ("source_type", "sourceName", "source")).lower()
    return "watch" if "watch" in t else "phone" if "phone" in t else "other app" if t.strip() else "not given"


def inbed_intervals(path, kinds):
    """iPhone 'in bed' records (HealthKit value 0). kinds: Counter of where they came from."""
    out = []
    for r in (load_json(path) or {}).get("records", []):
        try:
            if "value" in r and int(r["value"]) == 0:
                kinds[source_kind(r)] += 1
                out.append((ts(r["startDate"]), ts(r["endDate"]), "unspecified"))
        except (KeyError, ValueError, TypeError):
            bad_records[0] += 1
    return [i for i in out if i[1] > i[0]]


def union_hours(ivs):
    tot, cur_s, cur_e = 0.0, None, None
    for s, e in sorted(ivs):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                tot += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        tot += (cur_e - cur_s).total_seconds()
    return tot / 3600


def clock(t, night):  # hours after midnight at the start of the night's date (27 = 3am next day)
    return (t - datetime.combine(night, datetime.min.time())).total_seconds() / 3600


def nights_for(ivs):
    eps = []
    for s, e, st in sorted(set(ivs)):
        if eps and s <= eps[-1]["end"] + GAP:
            eps[-1]["end"] = max(eps[-1]["end"], e)
            eps[-1]["iv"].append((s, e, st))
        else:
            eps.append({"start": s, "end": e, "iv": [(s, e, st)]})
    by_night = {}
    for ep in eps:
        ep["tst"] = union_hours([(s, e) for s, e, _ in ep["iv"]])
        mid = ep["start"] + (ep["end"] - ep["start"]) / 2
        night = (mid - timedelta(hours=18)).date()
        if night not in by_night or ep["tst"] > by_night[night]["tst"]:
            by_night[night] = ep
    rows = []
    for night, ep in sorted(by_night.items()):
        stage = {k: union_hours([(s, e) for s, e, st in ep["iv"] if st == k]) for k in ("light", "deep", "rem")}
        span = (ep["end"] - ep["start"]).total_seconds() / 3600
        rows.append({"night": night, "tst_h": ep["tst"], "onset_h": clock(ep["start"], night),
                     "wake_h": clock(ep["end"], night), "mid_h": clock(ep["start"] + (ep["end"] - ep["start"]) / 2, night),
                     "waso_h": max(span - ep["tst"], 0), "staged": int(stage["deep"] + stage["rem"] > 0),
                     "light_h": stage["light"], "deep_h": stage["deep"], "rem_h": stage["rem"]})
    return rows


def sd(v):
    m = sum(v) / len(v)
    return (sum((x - m) ** 2 for x in v) / (len(v) - 1)) ** .5


start, group = collections.defaultdict(dict), {}
index = folder_index(subdirs(BYOD))
for fname, who in ((STUDY, None), (T1_PART, "participant"), (T1_PARTNER, "partner")):
    try:
        rows = read_csv(fname)
    except (PermissionError, FileNotFoundError):
        continue
    _, _, linked = link_table(rows, index)
    dc = date_col(rows) if who else "Participant Creation Date"
    for p, r in linked.items():
        if who:
            group[p] = who
            start["T1 survey date"][p] = day(r.get(dc)) if dc else None
        else:
            start["creation date"][p] = day(r.get(dc))

all_rows, people = [], []
inbed, bed_sources = {}, collections.Counter()  # person: (in-bed nights, has asleep nights)
n_people = 0
for p in subdirs(BYOD):
    days = subdirs(os.path.join(BYOD, p))
    if not days:
        continue
    n_people += 1
    ivs, kinds, bed = [], set(), []
    for d in days:
        for k in ("SleepAnalysis", "SleepSession"):
            fp = os.path.join(BYOD, p, d, k + ".json")
            if os.path.exists(fp):
                kinds.add(k)
                ivs += intervals(fp)
                if k == "SleepAnalysis":
                    bed += inbed_intervals(fp, bed_sources)
    if not kinds:
        continue
    rows = nights_for(ivs)
    if bed:
        inbed[p] = (nights_for(bed), bool(rows))
    source = "iPhone" if kinds == {"SleepAnalysis"} else "Android" if kinds == {"SleepSession"} else "both"
    first_day = datetime.strptime(days[0][:10], "%Y_%m_%d").date()
    for r in rows:
        r.update(person=p, source=source)
    all_rows += rows
    people.append({"person": p, "source": source, "rows": rows, "group": group.get(p, "no T1 survey match"),
                   "starts": {"T1 survey date": start["T1 survey date"].get(p), "creation date": start["creation date"].get(p), "first phone data day": first_day}})

header("Phone sleep: coverage")
print("people with phone data:", show(n_people), "| with any sleep file:", show(len(people)))
print("by source:", ", ".join("%s %s" % (k, show(v)) for k, v in collections.Counter(x["source"] for x in people).items()))
print("by T1 survey match:", ", ".join("%s %s" % (k, show(v)) for k, v in collections.Counter(x["group"] for x in people).items()))
valid = [r for r in all_rows if MIN_H <= r["tst_h"] <= MAX_H]
print("nights:", show(len(all_rows)), "| valid (%d-%d h):" % (MIN_H, MAX_H), show(len(valid)),
      "| staged (deep or REM present):", show(sum(r["staged"] for r in valid)))
print("valid nights per person (all time):", summ([sum(MIN_H <= r["tst_h"] <= MAX_H for r in x["rows"]) for x in people], 0))

METRICS = [("tst_h", "sleep duration, h"), ("mid_h", "midpoint, h after midnight of night date (27 = 3am)"),
           ("onset_h", "onset, same scale (23 = 11pm)"), ("wake_h", "wake, same scale"), ("waso_h", "awake within main sleep, h")]

# (start date, days shifted from it): -WINDOW = the 14 days before the start date
for start_name, shift in (("T1 survey date", 0), ("T1 survey date", -WINDOW), ("creation date", 0), ("first phone data day", 0)):
    header("Window: %d days %s %s" % (WINDOW, "before" if shift < 0 else "from", start_name))
    bins, keep = collections.Counter(), []
    for x in people:
        s = x["starts"][start_name]
        if not s:
            bins["no start date"] += 1
            continue
        s += timedelta(days=shift)
        w = [r for r in x["rows"] if s <= r["night"] < s + timedelta(days=WINDOW) and MIN_H <= r["tst_h"] <= MAX_H]
        bins["0" if not w else str(len(w)) if len(w) < MIN_NIGHTS else "5-9" if len(w) < 10 else "10-14"] += 1
        if len(w) >= MIN_NIGHTS:
            keep.append((x, w))
    print("valid nights in window:", ", ".join("%s: %s" % (k, show(bins[k])) for k in ("0", "1", "2", "3", "4", "5-9", "10-14", "no start date") if bins[k]))
    print("  1-4 combined: %s | 3-4 combined (added if minimum were 3): %s" % (
        show(sum(bins[k] for k in "1234")), show(bins["3"] + bins["4"])))
    print("people with %d+ valid nights: %s" % (MIN_NIGHTS, show(len(keep))))
    print("valid nights in window, those people: %s (participants %s, partners %s)" % (
        show(sum(len(w) for _, w in keep)),
        show(sum(len(w) for x, w in keep if x["group"] == "participant")),
        show(sum(len(w) for x, w in keep if x["group"] == "partner"))))
    groups = [("all", keep)] + [(g, [k for k in keep if k[0]["group"] == g]) for g in sorted({k[0]["group"] for k in keep})] \
        + [(s, [k for k in keep if k[0]["source"] == s]) for s in ("iPhone", "Android")]
    for g, ks in groups:
        print("\n  [%s] people: %s" % (g, show(len(ks))))
        if len(ks) < 5:
            continue
        for m, label in METRICS:
            print("    mean %s: %s" % (label, summ([sum(r[m] for r in w) / len(w) for _, w in ks], 2)))
        print("    regularity, SD of duration across nights (h): %s" % summ([sd([r["tst_h"] for r in w]) for _, w in ks], 2))
        print("    regularity, SD of midpoint across nights (h): %s" % summ([sd([r["mid_h"] for r in w]) for _, w in ks], 2))
        print("    share of nights staged (%%): %s" % summ([100 * sum(r["staged"] for r in w) / len(w) for _, w in ks], 0))

header("Phone 'in bed' records (iPhone, value 0): not sleep, time in bed")
only = {p: v[0] for p, v in inbed.items() if not v[1]}
print("people with in-bed records: %s | of those, no asleep records (in-bed only): %s" % (show(len(inbed)), show(len(only))))
print("in-bed records by source: %s" % ", ".join("%s %s" % (k, show(v)) for k, v in bed_sources.most_common()))
t1 = start["T1 survey date"]
keep = []
for p, rows in only.items():
    w = [r for r in rows if t1.get(p) and t1[p] <= r["night"] < t1[p] + timedelta(days=WINDOW) and MIN_H <= r["tst_h"] <= MAX_H]
    if len(w) >= MIN_NIGHTS:
        keep.append((p, w))
print("in-bed only, %d+ nights (3-16 h in bed) in the %d days after T1: %s (participants %s, partners %s)" % (
    MIN_NIGHTS, WINDOW, show(len(keep)), show(sum(group.get(p) == "participant" for p, _ in keep)),
    show(sum(group.get(p) == "partner" for p, _ in keep))))
# a fixed bedtime schedule writes the same times every night: near-zero spread means schedule, not behaviour
print("  of those, bedtime SD under 5 min (looks like a fixed schedule): %s" % show(sum(sd([r["onset_h"] for r in w]) < 5 / 60 for _, w in keep)))
print("  SD of in-bed start across nights (h): %s" % summ([sd([r["onset_h"] for r in w]) for _, w in keep], 2))
print("  mean time in bed (h): %s" % summ([sum(r["tst_h"] for r in w) / len(w) for _, w in keep], 2))

print("files that could not be read:", bad_files[0], "| records skipped:", bad_records[0])
