"""Phone sleep (iPhone SleepAnalysis, Android SleepSession) as one table of nights.

- Asleep intervals per person are pooled across day files, duplicates and overlaps merged
  (phone + watch both write to HealthKit), then joined into episodes (gaps under 1 h).
- An episode belongs to the night of date D if its midpoint is between D 18:00 and D+1 18:00.
  The longest episode of a night is the main sleep; naps are left out.
- Valid night: 3 to 16 h asleep. Window: 14 days from a start date, 5+ valid nights.
  Three start dates are tried: T1 survey date, Participant Creation Date, first day of phone data.
  Participant vs partner comes from which T1 survey table the ID matches.

Writes the night table to ~/bloom_eda_work/nights.csv (individual-level: stays in the TRE).
Prints aggregates only. Run in the TRE: python3 byod_sleep_eda.py
"""
import os, re, csv, collections
from datetime import datetime, timedelta
from common import ROOT, show, summ, header, mask, subdirs, load_json, read_csv, safe_work_dir, bad_files

BYOD = os.path.join(ROOT, "BLOOM_BYOD", "BLOOM")
STUDY = os.path.join(ROOT, "Survey", "_csv", "study-data.csv")
T1_PART = os.path.join(ROOT, "Survey", "_csv", "T1 Survey Questionnaire.csv")
T1_PARTNER = os.path.join(ROOT, "Survey", "_csv", "T1 Survey Questionnaire - Partner.csv")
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


def day(s):
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(str(s).strip()[:10], f).date()
        except ValueError:
            pass
    return None


def keys(s):  # two ways to compare IDs: letters+digits, digits only
    s = str(s or "")
    return re.sub(r"[^0-9A-Za-z]", "", s).upper(), re.sub(r"\D", "", s)


def link(rows, label):
    """Find the column whose values match the phone folder names. Prints column names and counts only."""
    if not rows:
        return None, None
    best = (0, None, None)
    for c in rows[0]:
        if "mrn" in c.lower():
            continue
        vals = [keys(r[c]) for r in rows]
        for k in (0, 1):
            n = len({v[k] for v in vals if v[k]} & folder_keys[k].keys())
            best = max(best, (n, c, k), key=lambda b: b[0])
    n, c, k = best
    print("  %s: best ID column %r (%s), folders matched: %s" % (label, c, "digits only" if k else "full", show(n)))
    if not c:
        return None, None
    print("    ID patterns there:", ", ".join("%s (%s)" % (p, show(m)) for p, m in
                                          collections.Counter(mask(r[c]) for r in rows).most_common(3)))
    return c, k


def date_col(rows, label):
    """Date-like column with most parseable dates (name printed, values not)."""
    if not rows:
        return None
    cands = [c for c in rows[0] if re.search(r"date|completed|submitted|created|time", c, re.I)]
    scored = sorted(((sum(day(r[c]) is not None for r in rows), c) for c in cands), reverse=True)
    print("  %s date columns (parseable): %s" % (label, ", ".join("%s %s" % (c, show(n)) for n, c in scored)))
    return scored[0][1] if scored and scored[0][0] else None


folders = subdirs(BYOD)
folder_keys = ({keys(p)[0]: p for p in folders}, {keys(p)[1]: p for p in folders if keys(p)[1]})
header("Linking phone folders to survey tables")
print("  folder ID patterns:", ", ".join("%s (%s)" % (p, show(m)) for p, m in collections.Counter(mask(p) for p in folders).most_common(3)))
start, group = collections.defaultdict(dict), {}
for fname, label, who in ((STUDY, "study-data.csv", None),
                          (T1_PART, "T1 participants", "participant"), (T1_PARTNER, "T1 partners", "partner")):
    try:
        rows = read_csv(fname)
    except (PermissionError, FileNotFoundError):
        print("  %s not readable" % label)
        continue
    c, k = link(rows, label)
    dc = date_col(rows, label) if who else ("Participant Creation Date" if rows and "Participant Creation Date" in rows[0] else None)
    if not c:
        continue
    for r in rows:
        p = folder_keys[k].get(keys(r[c])[k])
        if not p:
            continue
        if who:
            group[p] = who
            if dc:
                start["T1 survey date"][p] = day(r[dc])
        elif dc:
            start["creation date"][p] = day(r[dc])

all_rows, people = [], []
n_people = 0
for p in subdirs(BYOD):
    days = subdirs(os.path.join(BYOD, p))
    if not days:
        continue
    n_people += 1
    ivs, kinds = [], set()
    for d in days:
        for k in ("SleepAnalysis", "SleepSession"):
            fp = os.path.join(BYOD, p, d, k + ".json")
            if os.path.exists(fp):
                kinds.add(k)
                ivs += intervals(fp)
    if not kinds:
        continue
    rows = nights_for(ivs)
    source = "iPhone" if kinds == {"SleepAnalysis"} else "Android" if kinds == {"SleepSession"} else "both"
    first_day = datetime.strptime(days[0][:10], "%Y_%m_%d").date()
    for r in rows:
        r.update(person=p, source=source)
    all_rows += rows
    people.append({"person": p, "source": source, "rows": rows, "group": group.get(p, "no T1 survey match"),
                   "starts": {"T1 survey date": start["T1 survey date"].get(p), "creation date": start["creation date"].get(p), "first phone data day": first_day}})

out = os.path.join(safe_work_dir(), "nights.csv")
cols = ["person", "source", "night", "tst_h", "onset_h", "mid_h", "wake_h", "waso_h", "staged", "light_h", "deep_h", "rem_h"]
with open(out, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    for r in all_rows:
        w.writerow({k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()})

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

for start_name in ("T1 survey date", "creation date", "first phone data day"):
    header("Window: %d days from %s" % (WINDOW, start_name))
    bins, keep = collections.Counter(), []
    for x in people:
        s = x["starts"][start_name]
        if not s:
            bins["no start date"] += 1
            continue
        w = [r for r in x["rows"] if s <= r["night"] < s + timedelta(days=WINDOW) and MIN_H <= r["tst_h"] <= MAX_H]
        bins["0" if not w else "1-4" if len(w) < MIN_NIGHTS else "5-9" if len(w) < 10 else "10-14"] += 1
        if len(w) >= MIN_NIGHTS:
            keep.append((x, w))
    print("valid nights in window:", ", ".join("%s: %s" % (k, show(bins[k])) for k in ("0", "1-4", "5-9", "10-14", "no start date") if bins[k]))
    print("people with %d+ valid nights: %s" % (MIN_NIGHTS, show(len(keep))))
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

print("\nnight table (individual-level, keep in the TRE):", out)
print("files that could not be read:", bad_files[0], "| records skipped:", bad_records[0])
