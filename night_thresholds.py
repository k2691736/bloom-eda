"""Garmin valid-night criterion for GLUCO_CGM: how much overnight wear is needed for valid sleep measures? Standalone (standard library only).

Night = noon to noon around a Garmin sleep record's calendarDate (the wake date). Night window = WEAR_NIGHT clock hours
(default 21,9 = 21:00-09:00, 12 h). Wear: minutes with a heart-rate sample in the daily summaries of the two dates.

1. Overnight wear distribution and sleep-record detection: of nights with a given wear in the window, how many have a
   staged Garmin sleep record (deep + light + REM) of 3+ h (observed, no simulation).
2. Retention by valid-night criterion (staged record 3+ h, plus window wear thresholds).
3. Semisimulation (as wear_thresholds.py, after Herrmann et al. 2014): reference nights (window wear >= REF_FRAC and a
   staged record) are masked with the worn minutes of real lower-wear nights (donors, by window-wear band). Sleep
   measures are recomputed from the masked sleepLevelsMap and compared with the full night: absolute percent error (APE).
   Note: on a real partly-worn night Garmin may score the night differently or not at all; masking the stage map
   approximates only the loss of observed time. Section 1 shows the detection side.
   Rule A = median APE <= TOL; rule B = SHARE% of simulations with APE <= TOL.

Aggregates only, printed and saved to ~/spain_figs/wear/: counts under 5 print as "<5"; percentiles need 10+ participants.
Settings: SPAIN_ROOT, SPAIN_GARMIN, WEAR_NIGHT (21,9), WEAR_REF_FRAC (0.95), WEAR_TOL (10), WEAR_SHARE (80),
WEAR_MIN_TST (3 h), WEAR_DONORS (5), WEAR_SEED (1), WEAR_WORKERS (16).
Run in the TRE: python3 night_thresholds.py
"""
import os, sys, json, time, random, statistics, collections
from datetime import datetime, date, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

ROOT = os.environ.get("SPAIN_ROOT", "/dataset/GLUCO_CGM")
NIGHT = tuple(int(x) for x in os.environ.get("WEAR_NIGHT", "21,9").split(","))
REF_FRAC = float(os.environ.get("WEAR_REF_FRAC", 0.95))
TOL = float(os.environ.get("WEAR_TOL", 10))
SHARE = float(os.environ.get("WEAR_SHARE", 80))
MIN_TST = float(os.environ.get("WEAR_MIN_TST", 3))
DONORS = int(os.environ.get("WEAR_DONORS", 5))
SEED = int(os.environ.get("WEAR_SEED", 1))
WORKERS = int(os.environ.get("WEAR_WORKERS", 16))
MIN_N, MIN_SUMMARY = 5, 10
OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "wear")
# noon-to-noon frame: minute 0 = 12:00 on the evening date, minute 1439 = 11:59 on the wake date
W0 = (NIGHT[0] - 12) * 60
W1 = (NIGHT[1] + 12) * 60
SPAN_H = (W1 - W0) / 60
WIN = sum(1 << m for m in range(W0, W1))
BANDS = [b for b in [(4, 6), (6, 8), (8, 9), (9, 10), (10, 11), (11, SPAN_H * REF_FRAC)] if b[0] < SPAN_H * REF_FRAC]
THRESHOLDS = [0, 4, 6, 8, 9, 10, 11]
STAGES = ("deep", "light", "rem", "awake")
lines_out = []
t_start = time.time()


def say(s=""):
    print(s)
    lines_out.append(s)


def show(n):
    return "<5" if 0 < n < MIN_N else str(n)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def records(obj, depth=0):
    if depth > 6:
        return []
    if isinstance(obj, str) and obj[:1] in "[{":
        try:
            obj = json.loads(obj)
        except ValueError:
            return []
    if isinstance(obj, list):
        return [r for x in obj for r in records(x, depth + 1)]
    if isinstance(obj, dict):
        if "calendarDate" in obj or "startTimeInSeconds" in obj:
            return [obj]
        return [r for v in obj.values() if isinstance(v, (list, dict, str)) for r in records(v, depth + 1)]
    return []


def files(d):
    out = []
    for root, _, fs in os.walk(d):
        out += [os.path.join(root, f) for f in fs if f.endswith(".json")]
    return sorted(out, key=lambda f: (len(os.path.basename(f)), os.path.basename(f)))


def garmin_dir():
    name = os.environ.get("SPAIN_GARMIN")
    if not name:
        try:
            name = next((d for d in sorted(os.listdir(ROOT)) if "garmin" in d.lower() and "byod" not in d.lower()
                         and os.path.isdir(os.path.join(ROOT, d))), None)
        except OSError:
            name = None
    return os.path.join(ROOT, name) if name else None


def ones(m):
    return bin(m).count("1")


def frame0(cd):
    """Local epoch seconds of 12:00 on the evening before wake date cd."""
    d = date.fromisoformat(cd) - timedelta(days=1)
    return datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc).timestamp()


def one(folder):
    api = os.path.join(folder, "api")
    if not os.access(api, os.R_OK | os.X_OK):
        return None
    day_mask = {}
    for fp in files(os.path.join(api, "dailies")):
        for r in records(load_json(fp)):
            cd = r.get("calendarDate")
            hr = r.get("timeOffsetHeartRateSamples")
            if not cd:
                continue
            m = 0
            if isinstance(hr, dict):
                for k in hr:
                    try:
                        o = int(k)
                    except ValueError:
                        continue
                    if 0 <= o < 86400:
                        m |= 1 << (o // 60)
            day_mask[cd] = m
    sleeps = {}
    for fp in files(os.path.join(api, "sleeps")):
        for r in records(load_json(fp)):
            if r.get("calendarDate"):
                sleeps[r["calendarDate"]] = r  # later pushes replace earlier ones
    nights = {}
    for cd in day_mask:  # a night needs daily summaries on both dates
        prev = (date.fromisoformat(cd) - timedelta(days=1)).isoformat()
        if prev not in day_mask:
            continue
        mask = (day_mask[prev] >> 720) | ((day_mask[cd] & ((1 << 720) - 1)) << 720)
        n = {"mask": mask, "levels": None, "tst": 0.0}
        r = sleeps.get(cd)
        if r:
            g = lambda k: r.get(k) or 0
            n["tst"] = (g("deepSleepDurationInSeconds") + g("lightSleepDurationInSeconds") + g("remSleepInSeconds")) / 3600
            lv, off, f0 = r.get("sleepLevelsMap"), r.get("startTimeOffsetInSeconds") or 0, frame0(cd)
            if isinstance(lv, dict) and n["tst"] > 0:
                mins = {}
                for st in STAGES:
                    m = 0
                    for seg in lv.get(st) or []:
                        try:
                            a = int((seg["startTimeInSeconds"] + off - f0) // 60)
                            b = int((seg["endTimeInSeconds"] + off - f0) // 60)
                        except (KeyError, TypeError):
                            continue
                        for x in range(max(a, 0), min(b, 1440)):
                            m |= 1 << x
                    mins[st] = m
                n["levels"] = mins
        nights[cd] = n
    order = sorted(nights)
    inner = set(order[1:-1])
    ref = {cd for cd in inner if ones(nights[cd]["mask"] & WIN) >= SPAN_H * REF_FRAC * 60 and nights[cd]["levels"]
           and nights[cd]["tst"] >= MIN_TST}
    for cd in nights:
        if cd not in ref:
            nights[cd]["levels"] = None
    return {"nights": nights, "inner": inner, "ref": ref}


def measures(lv, keep):
    k = {st: ones(lv[st] & keep) for st in STAGES}
    tst = k["deep"] + k["light"] + k["rem"]
    return {"Total sleep time": tst, "Deep sleep": k["deep"], "Light sleep": k["light"], "REM sleep": k["rem"],
            "Awake (WASO)": k["awake"], "% deep": 100 * k["deep"] / tst if tst else None,
            "% REM": 100 * k["rem"] / tst if tst else None}


def pct(s, p):
    if not s:
        return None
    k = (len(s) - 1) * p
    f = int(k)
    return s[f] + (s[min(f + 1, len(s) - 1)] - s[f]) * (k - f)


def table(head, rows):
    w = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    say("  ".join(str(h).ljust(n) for h, n in zip(head, w)))
    for r in rows:
        say("  ".join(str(x).ljust(n) for x, n in zip(r, w)))
    say()


base = garmin_dir()
if not base:
    sys.exit("No Garmin folder under %s (set SPAIN_GARMIN)" % ROOT)
folders = sorted(os.path.join(base, f) for f in os.listdir(base) if os.path.isdir(os.path.join(base, f)))
people = []
with ThreadPoolExecutor(WORKERS) as ex:
    for i, r in enumerate(ex.map(one, folders), 1):
        if r is not None and r["nights"]:
            people.append(r)
        if i % 20 == 0:
            sys.stderr.write("  %d of %d folders (%.0f s)\n" % (i, len(folders), time.time() - t_start))

alln = [n for p in people for n in p["nights"].values()]
say("Garmin valid-night criterion, GLUCO_CGM, read %s" % date.today())
say("Night window %02d:00-%02d:00 (%g h). Wear = minutes with a heart-rate sample. Folders %d, with nights %d, nights %d. "
    "Aggregates only; <5 = under 5." % (NIGHT[0], NIGHT[1], SPAN_H, len(folders), len(people), len(alln)))
say()

# 1. overnight wear and detection
say("1. Overnight wear in the window and staged sleep records (deep + light + REM >= %g h)" % MIN_TST)
edges = [0, 2, 4, 6, 8, 9, 10, 11, SPAN_H * REF_FRAC, SPAN_H + 0.01]
rows = []
for a, b in zip(edges, edges[1:]):
    sel = [n for n in alln if a <= ones(n["mask"] & WIN) / 60 < b]
    det = sum(n["tst"] >= MIN_TST for n in sel)
    rows.append(("%g-%g h" % (a, min(b, SPAN_H)), show(len(sel)), "%.0f%%" % (100 * len(sel) / len(alln)) if len(sel) >= MIN_N else "",
                 show(det), "%.0f%%" % (100 * det / len(sel)) if len(sel) >= MIN_N and det >= MIN_N else ""))
table(["Window wear", "Nights", "% nights", "With staged record", "% with staged record"], rows)
tst = sorted(n["tst"] for n in alln if n["tst"] >= MIN_TST)
if len(people) >= MIN_SUMMARY and tst:
    say("Staged nights: total sleep time median %.1f h (IQR %.1f to %.1f)." % (pct(tst, .5), pct(tst, .25), pct(tst, .75)))
    say()

# 2. retention
say("2. Retention by valid-night criterion (staged record >= %g h, plus window wear)" % MIN_TST)
rows = []
for t in THRESHOLDS:
    per, weeks = [], 0
    for p in people:
        ok = [cd for cd, n in p["nights"].items() if n["tst"] >= MIN_TST and ones(n["mask"] & WIN) >= t * 60]
        per.append(len(ok))
        wk = collections.Counter(date.fromisoformat(cd).isocalendar()[:2] for cd in ok)
        weeks += any(c >= 4 for c in wk.values())
    vd = sorted(x for x in per if x > 0)
    rows.append(("record only" if t == 0 else "record + %g h of %g" % (t, SPAN_H), show(sum(x > 0 for x in per)), show(sum(per)),
                 "%.0f%%" % (100 * sum(per) / len(alln)), show(weeks), "%.0f" % pct(vd, .5) if len(vd) >= MIN_SUMMARY else ""))
table(["Criterion", "Participants (1+ valid night)", "Valid nights", "% of nights", "Participants with a week of 4+ valid nights",
       "Median valid nights per participant"], rows)

# 3. semisimulation
rnd = random.Random(SEED)
donors = {b: [] for b in BANDS}
for p in people:
    for cd in p["inner"]:
        h = ones(p["nights"][cd]["mask"] & WIN) / 60
        for b in BANDS:
            if b[0] <= h < b[1]:
                donors[b].append(p["nights"][cd]["mask"])
refs = [(pi, p["nights"][cd]) for pi, p in enumerate(people) for cd in sorted(p["ref"])]
say("3. Semisimulation: reference nights (window wear >= %.0f%%, staged >= %g h): %s nights from %s participants; %d donors per night and band" % (
    100 * REF_FRAC, MIN_TST, show(len(refs)), show(len({pi for pi, _ in refs})), DONORS))
table(["Donor band (window wear)", "Donor nights"], [("%g-%g h" % b, show(len(donors[b]))) for b in BANDS])
res = collections.defaultdict(lambda: collections.defaultdict(list))
for pi, n in refs:
    full = measures(n["levels"], n["mask"])
    for b in BANDS:
        if len(donors[b]) < MIN_N:
            continue
        for _ in range(DONORS):
            keep = n["mask"] & rnd.choice(donors[b])
            m = measures(n["levels"], keep)
            kw = ones(keep & WIN) / 60
            for k, v in m.items():
                if v is not None and full[k]:
                    res[b][k].append((pi, 100 * abs(v - full[k]) / abs(full[k]), 100 * (v - full[k]) / abs(full[k]), kw))
names = ["Total sleep time", "Deep sleep", "Light sleep", "REM sleep", "Awake (WASO)", "% deep", "% REM"]
by_a, by_b = {}, {}
for k in names:
    say(k)
    rows = []
    for b in BANDS:
        r = res[b][k]
        np_ = len({x[0] for x in r})
        if np_ < MIN_SUMMARY:
            rows.append(("%g-%g h" % b, show(np_), "", "", "", "", "", ""))
            continue
        ape, sgn, kw = sorted(x[1] for x in r), sorted(x[2] for x in r), [x[3] for x in r]
        med, share = pct(ape, .5), 100 * sum(x <= TOL for x in ape) / len(ape)
        rows.append(("%g-%g h" % b, str(np_), "%.1f" % statistics.mean(kw), "%.1f (%.1f-%.1f)" % (med, pct(ape, .25), pct(ape, .75)),
                     "%.1f" % statistics.mean(ape), "%.1f" % pct(sgn, .5), "%.0f%%" % share, "%.0f%%" % (100 * sum(x <= 5 for x in ape) / len(ape))))
        if med <= TOL and k not in by_a:
            by_a[k] = b[0]
        if share >= SHARE and k not in by_b:
            by_b[k] = b[0]
    table(["Donor band", "Participants", "Mean window wear after masking (h)", "Median APE % (IQR)", "Mean APE %",
           "Median signed error %", "Simulations APE <= %g%%" % TOL, "Simulations APE <= 5%"], rows)
say("Suggested minimum window wear (lowest band from %g h): rule A = median APE <= %g%%; rule B = %g%%+ of simulations with APE <= %g%%" % (
    BANDS[0][0], TOL, SHARE, TOL))
for k in names:
    say("  %s: A %s; B %s" % (k, "%g h" % by_a[k] if k in by_a else "not reached", "%g h" % by_b[k] if k in by_b else "not reached"))
say()
say("Run time %.0f s. Settings: NIGHT %s, REF_FRAC %g, MIN_TST %g h, TOL %g%%, SHARE %g%%, DONORS %d, SEED %d." % (
    time.time() - t_start, NIGHT, REF_FRAC, MIN_TST, TOL, SHARE, DONORS, SEED))
os.makedirs(OUT, exist_ok=True)
path = os.path.join(OUT, "night_thresholds_%s.txt" % date.today())
with open(path, "w") as f:
    f.write("\n".join(lines_out) + "\n")
sys.stderr.write("Saved %s\n" % path)
