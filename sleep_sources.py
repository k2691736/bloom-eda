"""Health-app sleep by what recorded it: the phone itself, a phone sleep app, a watch, a ring, ...
("watch" = Apple Watch, or an Android watch by Health Connect device type)
For Josip's question (8 Dec): how many have sleep data from the phone (phones also record sleep)?

What a phone can write without a wearable:
- iPhone: "in bed" records (HealthKit value 0) from Sleep Focus / bedtime schedule, if "Track time in
  bed with iPhone" is on. These are time in bed, not sleep. Apple's own asleep stages need a Watch.
- Phone sleep apps (Sleep Cycle, Pillow, Sleep as Android, ...): asleep or in-bed records.
- Android: Health Connect records with device type phone, or from Digital Wellbeing bedtime mode.
- Manual entry (HealthKit HKWasUserEntered, Health Connect recordingMethod 3).

Each sleep record is put in one source category from its source fields (metadata.sourceId,
dataOrigin, device type). In this export sourceName is a placeholder ("sourceproxy"), so Apple's own
devices (com.apple.health.<device UUID>) are told apart per person by what they write: a device that
only writes "in bed" is the iPhone itself; one that writes asleep, awake or stages is a Watch. Source names can be personal ("X's iPhone"): they are only pattern-matched,
never printed. App identifiers are printed only when 5+ people have them.

Nights: same rules as byod_sleep_eda.py (episodes, main sleep per night, 3-16 h valid), with in-bed
records counted as time asleep for the phone categories (so "nights" there means nights in bed).
Night thresholds (1+, 3+, 5+, 7+, 14+) are all time, to match Xiaoyu's 7 Dec table, then the T1 window.

Prints aggregates only; writes nothing. Run in the TRE: python3 sleep_sources.py (takes a few minutes)
"""
import os, re, io, collections, contextlib
from datetime import timedelta
from common import BYOD, show, summ, header, subdirs, load_json, bad_files

with contextlib.redirect_stdout(io.StringIO()):  # reuse T1 dates, groups, night rules and the wearable split
    import garmin_sleep_eda as g
    import device_mix as dm
phone = g.phone

# Category order = print order. The first four are "recorded by the phone".
PHONE_CATS = ["iPhone itself (in bed)", "phone sleep app", "Android phone", "manual entry"]
CATS = PHONE_CATS + ["watch", "ring", "other wearable app", "health platform, device not named", "other app", "not given"]
HK_VALUE = {0: "in bed", 1: "asleep unspecified", 2: "awake", 3: "core", 4: "deep", 5: "REM"}
HC_STAGE = {0: "unknown", 1: "awake", 2: "sleeping", 3: "out of bed", 4: "light", 5: "deep", 6: "REM", 7: "awake in bed"}
HC_DEVICE = {1: "watch", 2: "Android phone", 4: "ring", 6: "other wearable app", 7: "other wearable app"}  # 1 = watch
RING = ("oura", "ultrahuman", "ringconn", "circular", "movano", "evie")
WEARABLE_APP = ("fitbit", "garmin", "whoop", "withings", "polar", "zepp", "huami", "amazfit", "huawei", "xiaomi",
                "mifit", "coros", "suunto", "wear", "galaxy.watch", "pixel.watch")
PHONE_APP = ("sleepcycle", "sleep-cycle", "northcube", "goodmorning", "lexwarelabs", "pillow", "neybox", "urbandroid", "sleepasandroid", "shuteye",
             "sleepscore", "calm", "headspace", "risescience", "bettersleep", "ipnos", "snorelab", "sleepzy",
             "sleeptown", "wellbeing", "mobiletimer", "bedtime", "sleepmonitor", "sleeptracker")
PLATFORM = ("com.apple.health", "shealth", "samsung", "google.android.apps.fitness", "healthconnect", "healthdata")
THRESH = (1, 3, 5, 7, 14)
APPLE = "apple device"  # placeholder before the per-device decision
STAGED = {"core", "deep", "REM", "light"}


def source_id(r):
    """Full source identifier (HealthKit metadata.sourceId or Health Connect dataOrigin). Apple's own
    sources are com.apple.health.<device UUID>: one per device, so it tells a person's devices apart."""
    md = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
    o = r.get("sourceId") or md.get("sourceId") or md.get("dataOrigin") or r.get("dataOrigin") or ""
    if isinstance(o, dict):
        o = o.get("packageName") or ""
    o = str(o).strip().lower()
    return "" if o in ("none", "null") else o


def origin(r):
    """App identifier for printing (device UUIDs removed)."""
    o = source_id(r)
    o = "com.apple.health" if o.startswith("com.apple.health") else o
    return re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27,}", "#", o)


def category(r):
    md = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
    # sourceName is "sourceproxy" or "none" in this export (8 Dec), source_type only "healthkit"/"healthconnect"
    name = " ".join(str(v or "") for v in (r.get("sourceName"), md.get("sourceName"), r.get("source"))).lower()
    name = name.replace("sourceproxy", "").replace("none", "")
    app = origin(r)
    dev = md.get("device")
    dev_type = dev.get("type") if isinstance(dev, dict) else dev
    if str(md.get("HKWasUserEntered", "")).lower() in ("1", "true") or str(md.get("recordingMethod", "")) == "3":
        return "manual entry"
    try:
        if int(dev_type) in HC_DEVICE:
            return HC_DEVICE[int(dev_type)]
    except (TypeError, ValueError):
        pass
    if app == "com.apple.health":
        return APPLE  # decided per device from what it writes (see apple_device)
    txt = name + " " + app
    if "watch" in txt and not any(a in app for a in PHONE_APP + WEARABLE_APP):
        return "watch"
    if any(a in app for a in RING):
        return "ring"
    if any(a in app for a in PHONE_APP):
        return "phone sleep app"
    if any(a in app for a in WEARABLE_APP):
        return "other wearable app"
    if "iphone" in name or (app == "com.apple.health" and "phone" in name):
        return "iPhone itself (in bed)"
    if any(a in app for a in PLATFORM):
        return "health platform, device not named"
    return "other app" if app or name.strip() else "not given"


def parse(path):
    """Yield (category, source id, origin, kind label, start, end) for each sleep record / stage."""
    for r in (load_json(path) or {}).get("records", []):
        if not isinstance(r, dict):
            continue
        c, sid, o = category(r), source_id(r), origin(r)
        try:
            if "value" in r:
                yield c, sid, o, HK_VALUE.get(int(r["value"]), "other"), phone.ts(r["startDate"]), phone.ts(r["endDate"])
            elif r.get("stages"):
                for s in r["stages"]:
                    yield c, sid, o, HC_STAGE.get(int(s["stage"]), "other"), phone.ts(s["startTime"]), phone.ts(s["endTime"])
            else:
                yield c, sid, o, "sleeping", phone.ts(r["startTime"]), phone.ts(r["endTime"])
        except (KeyError, ValueError, TypeError):
            phone.bad_records[0] += 1


ASLEEP = {"asleep unspecified", "core", "deep", "REM", "sleeping", "light"}
people = {}  # person: {"cats": {cat: [intervals]}, "kinds": Counter((cat, kind)), "origins": set, "platform": ...}
recs = collections.Counter()           # (cat, kind): records
for p in subdirs(BYOD):
    x = {"cats": collections.defaultdict(list), "kinds": set(), "origins": set(), "platform": set()}
    raw = []
    for d in subdirs(os.path.join(BYOD, p)):
        for k, pf in (("SleepAnalysis", "iPhone"), ("SleepSession", "Android")):
            fp = os.path.join(BYOD, p, d, k + ".json")
            if not os.path.exists(fp):
                continue
            x["platform"].add(pf)
            for c, sid, o, kind, s, e in parse(fp):
                if e > s:
                    raw.append((c, sid, o, kind, s, e))
    # Apple's own sources, per device: an iPhone alone only writes "in bed"; asleep, awake or stages need a Watch
    dev_kinds = collections.defaultdict(set)
    for c, sid, _, kind, _, _ in raw:
        if c == APPLE:
            dev_kinds[sid].add(kind)
    apple_cat = {sid: "iPhone itself (in bed)" if ks <= {"in bed"} else "watch" for sid, ks in dev_kinds.items()}
    for c, sid, o, kind, s, e in raw:
        c = apple_cat[sid] if c == APPLE else c
        recs[(c, kind)] += 1
        x["kinds"].add((c, kind))
        x["origins"].add(o or "(none)")
        # wearables: asleep only (as byod_sleep_eda). Phone categories: in bed counts too.
        if kind in ASLEEP or (c in PHONE_CATS and kind in ("in bed", "awake in bed")):
            x["cats"][c].append((s, e, "unspecified"))
    if x["platform"]:
        people[p] = x


def valid_nights(ivs):
    return [r for r in phone.nights_for(ivs) if phone.MIN_H <= r["tst_h"] <= phone.MAX_H]


def t1_nights(p, rows):
    s = phone.start["T1 survey date"].get(p)
    return [r for r in rows if s and s <= r["night"] < s + timedelta(days=phone.WINDOW)] if s else None


def grp(p):
    return phone.group.get(p, "no T1 survey match")


def show0(n):
    return "0" if n == 0 else show(n)


def threshold_line(label, nights_by_person):
    n = [len(v) for v in nights_by_person.values()]
    print("  %-46s people %4s | %s" % (label, show0(len(n)), " | ".join("%d+: %s" % (t, show0(sum(k >= t for k in n))) for t in THRESH)))


wear = {p: bool(why) for p, _, why in dm.rows}
n_health = len(dm.rows)

header("1. Who has any health-app sleep, by wearable vs phone-only users")
print("people with health-app data: %s | wearable users %s | phone-only users %s" % (
    show0(n_health), show0(sum(wear.values())), show0(n_health - sum(wear.values()))))
print("people with a sleep file (any records): %s | wearable users %s | phone-only users %s" % (
    show0(len(people)), show0(sum(wear.get(p, False) for p in people)), show0(sum(not wear.get(p, False) for p in people))))
for pf in ("iPhone", "Android"):
    xs = [p for p in people if pf in people[p]["platform"]]
    print("  [%s] with sleep file %s | wearable users %s | phone-only users %s" % (
        pf, show0(len(xs)), show0(sum(wear.get(p, False) for p in xs)), show0(sum(not wear.get(p, False) for p in xs))))
print("note: wearable users include anyone with staged sleep, so phone-only users with sleep can only have unstaged sleep")

header("2. People and records by source category (one person can have several)")
print("  %-38s %8s %10s" % ("source", "people", "records"))
for c in CATS:
    n_p = sum(any(k[0] == c for k in x["kinds"]) for x in people.values())
    n_r = sum(v for k, v in recs.items() if k[0] == c)
    if n_p or n_r:
        print("  %-38s %8s %10s" % (c, show0(n_p), show0(n_r)))

header("3. Record type by source category (records; people in brackets)")
for c in CATS:
    ks = sorted({k for k in recs if k[0] == c}, key=lambda k: -recs[k])
    if ks:
        print("  [%s] %s" % (c, ", ".join("%s %s (%s)" % (k[1], show0(recs[k]), show0(sum(k in x["kinds"] for x in people.values()))) for k in ks)))

header("4. App identifiers with 5+ people (others grouped)")
oc = collections.Counter(o for x in people.values() for o in x["origins"])
small = sum(v for v in oc.values() if v < 5)
for o, v in oc.most_common():
    if v >= 5:
        print("  %-50s people %s" % (o, v))
print("  apps with under 5 people each: %d apps, %s person-app pairs" % (sum(v < 5 for v in oc.values()), show0(small) if small else 0))

header("5. Phone-recorded sleep (phone itself, phone sleep app, Android phone, manual entry)")
ph = {p for p, x in people.items() if any(c in x["cats"] for c in PHONE_CATS)}
only = {p for p in ph if not any(c not in PHONE_CATS for c in people[p]["cats"])}
print("people with any phone-recorded sleep or in-bed records: %s" % show0(len(ph)))
print("  of those, also have wearable sleep: %s | phone-recorded only: %s" % (show0(len(ph - only)), show0(len(only))))
print("  phone-recorded only, by group: %s" % ", ".join("%s %s" % (k, show0(v)) for k, v in collections.Counter(grp(p) for p in only).most_common()))
print("  phone-recorded only, by platform: %s" % ", ".join("%s %s" % (k, show0(v)) for k, v in collections.Counter("/".join(sorted(people[p]["platform"])) for p in only).most_common()))
app_kinds = collections.Counter(k[1] for x in people.values() for k in x["kinds"] if k[0] == "phone sleep app")
print("  phone sleep app record types (people): %s" % (", ".join("%s %s" % (k, show0(v)) for k, v in app_kinds.most_common()) or "none"))
for c in PHONE_CATS:
    xs = [p for p in ph if c in people[p]["cats"]]
    if xs:
        print("  [%s] people %s | of those, no wearable sleep %s" % (c, show0(len(xs)), show0(sum(p in only for p in xs))))

header("6. Valid nights (3-16 h) by source, all time (same thresholds as Xiaoyu's table, no stage rule)")
for c in CATS:
    nb = {p: valid_nights(x["cats"][c]) for p, x in people.items() if x["cats"].get(c)}
    if nb:
        threshold_line(c, nb)
nb_ph = {p: valid_nights([i for c in PHONE_CATS for i in people[p]["cats"].get(c, [])]) for p in ph}
threshold_line("ALL phone-recorded", nb_ph)
threshold_line("phone-recorded, people with no wearable sleep", {p: v for p, v in nb_ph.items() if p in only})
nb_w = {p: valid_nights([i for c, v in x["cats"].items() if c not in PHONE_CATS for i in v]) for p, x in people.items()
        if any(c not in PHONE_CATS for c in x["cats"])}
threshold_line("ALL wearable / other sources", nb_w)
print("  phone-recorded nights per person (all time): %s" % summ([len(v) for v in nb_ph.values()], 0))
print("  phone-recorded mean hours per night (in bed or asleep): %s" % summ([sum(r["tst_h"] for r in v) / len(v) for v in nb_ph.values() if v], 2))

header("7. Phone-recorded sleep in the %d days after the T1 survey" % phone.WINDOW)
for label, keep in (("all with phone-recorded sleep", ph), ("phone-recorded only (no wearable sleep)", only)):
    w = {p: t1_nights(p, nb_ph[p]) for p in keep}
    no_t1 = sum(v is None for v in w.values())
    w = {p: v for p, v in w.items() if v is not None}
    print("  [%s] with T1 date %s, no T1 date %s" % (label, show0(len(w)), show0(no_t1)))
    print("    nights in window: " + " | ".join("%d+: %s" % (t, show0(sum(len(v) >= t for v in w.values()))) for t in THRESH))
    five = [p for p, v in w.items() if len(v) >= phone.MIN_NIGHTS]
    print("    5+ nights: %s (participants %s, partners %s) | already in the T1 health-app sample: %s" % (
        show0(len(five)), show0(sum(grp(p) == "participant" for p in five)), show0(sum(grp(p) == "partner" for p in five)),
        show0(len(set(five) & g.phone_keep))))
    if len(five) >= 5:
        print("    mean hours per night in window: %s" % summ([sum(r["tst_h"] for r in w[p]) / len(w[p]) for p in five], 2))
        # a fixed bedtime schedule writes the same times every night
        print("    in-bed start SD under 5 min (looks like a fixed schedule, not behaviour): %s" % show0(
            sum(phone.sd([r["onset_h"] for r in w[p]]) < 5 / 60 for p in five)))

header("8. Phone-recorded sleep by month (people with 1+ valid night that month)")
months = collections.defaultdict(lambda: [set(), set()])
for p, v in nb_ph.items():
    for r in v:
        months[r["night"].strftime("%Y-%m")][p in only].add(p)
for m in sorted(months):
    print("  %s: all %s | phone-recorded only %s" % (m, show0(len(months[m][0] | months[m][1])), show0(len(months[m][1]))))
last = max((r["night"] for v in nb_ph.values() for r in v), default=None)
print("latest phone-recorded night:", last.strftime("%Y-%m") if last else "none")

print("\nfiles that could not be read:", bad_files[0], "| records skipped:", phone.bad_records[0])
