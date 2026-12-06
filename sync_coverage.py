"""Phone data by platform, data freshness and study stage: for the Health Connect (Android) question
and Liza's "how many have phone sleep" question (6 Dec).

- Platform per person from record keys: iPhone (HealthKit) records have startDate, Android
  (Health Connect) records have startTime or time. SleepAnalysis = iPhone, SleepSession = Android.
- For each platform: people with any data, with a sleep file, with sleep records (not empty),
  and which data types they have.
- Freshness: day folders and file modified dates by month, latest of each.
- Sleep fields: key names only (no values; source names can be personal).
- Stage: pregnant participants' current gestation from the T1 survey (weeks/days pregnant on
  the completion date + days since). Partners have no gestation, so they are shown as their own group.

Prints aggregates only; writes nothing. Run in the TRE: python3 sync_coverage.py
"""
import os, re, collections
from datetime import date, datetime
from common import (BYOD, STUDY, T1_PART, T1_PARTNER, show, summ, header, subdirs, load_json, read_csv,
                    day, folder_index, link_table, missing, mask, date_col, bad_files)

SLEEP = {"SleepAnalysis": "iPhone", "SleepSession": "Android"}
T2_WEEKS = 20  # T2 window opens at 20 weeks
today = date.today()


def platform_of(obj):
    recs = (obj or {}).get("records", []) if isinstance(obj, dict) else obj if isinstance(obj, list) else []
    for r in recs[:5]:
        if isinstance(r, dict):
            if "startDate" in r:
                return "iPhone"
            if "startTime" in r or "time" in r:
                return "Android"
    return None


def n_records(obj):
    if isinstance(obj, dict):
        return len(obj.get("records", []) or [])
    return len(obj) if isinstance(obj, list) else 0


def month(d):
    return d.strftime("%Y-%m")


people, sleep_keys, stage_keys = {}, collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
folder_months, mtime_months = collections.defaultdict(set), collections.Counter()
latest_folder, latest_mtime = None, None
for p in subdirs(BYOD):
    days = subdirs(os.path.join(BYOD, p))
    if not days:
        continue
    x = {"platform": None, "types": set(), "sleep_file": False, "sleep_records": False, "days": len(days)}
    votes = collections.Counter()
    for d in days:
        dd = day(d.replace("_", "-"))
        if dd:
            folder_months[month(dd)].add(p)
            latest_folder = max(latest_folder or dd, dd)
        for f in os.listdir(os.path.join(BYOD, p, d)):
            fp = os.path.join(BYOD, p, d, f)
            t = os.path.splitext(f)[0]
            x["types"].add(t)
            mt = datetime.fromtimestamp(os.path.getmtime(fp)).date()
            mtime_months[month(mt)] += 1
            latest_mtime = max(latest_mtime or mt, mt)
            if t in SLEEP:
                x["sleep_file"] = True
                votes[SLEEP[t]] += 3
                obj = load_json(fp)
                if n_records(obj):
                    x["sleep_records"] = True
                    for r in obj["records"][:3]:
                        if isinstance(r, dict):
                            sleep_keys[t].update(r.keys())
                            for s in r.get("stages") or []:
                                if isinstance(s, dict):
                                    stage_keys[t].update(s.keys())
            elif sum(votes.values()) < 3:  # a few non-sleep files are enough to tell the platform
                pf = platform_of(load_json(fp))
                if pf:
                    votes[pf] += 1
    x["platform"] = votes.most_common(1)[0][0] if votes else "unknown"
    people[p] = x

header("Phone data by platform")
print("people with any phone data:", show(len(people)))
for pf in ("iPhone", "Android", "unknown"):
    xs = [x for x in people.values() if x["platform"] == pf]
    print("\n  [%s] people: %s | with a sleep file: %s | with sleep records: %s | sleep files all empty: %s" % (
        pf, show(len(xs)), show(sum(x["sleep_file"] for x in xs)), show(sum(x["sleep_records"] for x in xs)),
        show(sum(x["sleep_file"] and not x["sleep_records"] for x in xs))))
    print("    days per person:", summ([x["days"] for x in xs], 0))
    types = collections.Counter(t for x in xs for t in x["types"])
    print("    data types (people):", ", ".join("%s %s" % (t, show(n)) for t, n in types.most_common()))

header("Sleep record fields (key names only)")
for t in SLEEP:
    print("  %s: %s" % (t, ", ".join(k for k, _ in sleep_keys[t].most_common()) or "(no records)"))
    if stage_keys[t]:
        print("    stage fields: %s" % ", ".join(k for k, _ in stage_keys[t].most_common()))

header("Freshness")
print("latest day folder:", latest_folder, "| latest file modified:", latest_mtime)
print("people with a day folder, by month and platform:")
for m in sorted(folder_months):
    c = collections.Counter(people[p]["platform"] for p in folder_months[m])
    print("  %s: iPhone %s, Android %s, unknown %s" % (m, show(c["iPhone"]), show(c["Android"]), show(c["unknown"])))
print("files by month modified (when written to the TRE):")
for m in sorted(mtime_months):
    print("  %s: %s" % (m, show(mtime_months[m])))

header("Phone sleep by group and current stage")
index = folder_index(sorted(people))
group = {}
for fname, who in ((T1_PART, "participant"), (T1_PARTNER, "partner")):
    try:
        _, _, linked = link_table(read_csv(fname), index)
        group.update({p: who for p in linked})
    except (PermissionError, FileNotFoundError):
        pass
stage = {}
# study_data.csv (6 Dec version) has few rows and no creation dates, so gestation comes from the
# participant T1 survey: weeks/days pregnant on the day it was completed + days since.
try:
    srows = read_csv(STUDY)
    print("study_data rows: %s | date-like columns: %s" % (show(len(srows)), ", ".join(
        c for c in (srows[0] if srows else []) if re.search(r"date|creat|complet", c, re.I)) or "-"))
except (PermissionError, FileNotFoundError):
    print("study_data.csv not readable")
try:
    rows = read_csv(T1_PART)
    cols = list(rows[0]) if rows else []
    gest = [c for c in cols if re.search(r"gest|preg", c, re.I)]
    wk = next((c for c in gest if re.search(r"week|wk", c, re.I)), None)
    dy = next((c for c in gest if re.search(r"day", c, re.I)), None)
    dc = date_col(rows)
    print("T1 survey gestation columns: weeks = %s | days = %s | date = %s | all gestation-like: %s" % (wk, dy, dc, ", ".join(gest[:8])))
    _, _, linked = link_table(rows, index)
    why, fmt = collections.Counter(), collections.Counter()
    for p, r in linked.items():
        fmt["date " + mask(r.get(dc))] += 1
        fmt["weeks " + mask(r.get(wk))] += 1
        done = day(r.get(dc)) if dc else None
        if not wk or missing(r.get(wk)):
            why["weeks missing"] += 1
            continue
        if not done:
            why["date not parsed"] += 1
            continue
        try:
            ga_days = float(r[wk]) * 7 + (0 if not dy or missing(r.get(dy)) else float(r[dy]))
        except ValueError:
            why["weeks not a number"] += 1
            continue
        weeks_now = (ga_days + (today - done).days) / 7
        stage[p] = "before T2 window (<%d wk)" % T2_WEEKS if weeks_now < T2_WEEKS else "T2 window or later (%d+ wk)" % T2_WEEKS
    print("participants linked: %s | staged: %s | no stage because: %s" % (
        show(len(linked)), show(len(stage)), ", ".join("%s %s" % (k, show(v)) for k, v in why.items()) or "-"))
    print("value shapes (digits as #): %s" % ", ".join("%s (%s)" % (k, show(v)) for k, v in fmt.most_common(6)))
except (PermissionError, FileNotFoundError):
    print("T1 survey not readable")

cells = collections.Counter()
for p, x in people.items():
    g = group.get(p, "no T1 survey match")
    s = stage.get(p, "no gestation") if g == "participant" else "-"
    cells[(g, s, "any data")] += 1
    if x["sleep_records"]:
        cells[(g, s, "sleep")] += 1
print("group | stage: people with phone data | with phone sleep")
for g, s in sorted({k[:2] for k in cells}):
    print("  %s | %s: %s | %s" % (g, s, show(cells[(g, s, "any data")]), show(cells[(g, s, "sleep")])))

print("\nfiles that could not be read:", bad_files[0])
