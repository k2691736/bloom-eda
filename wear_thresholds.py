"""Garmin wear-time thresholds for GLUCO_CGM: how much daily wear is needed for a valid day? Standalone (standard library only).

Wear: a minute counts as worn if the daily summary has a heart-rate sample in it (timeOffsetHeartRateSamples, ~15 s).

1. Daily wear distribution and retention under several thresholds (participants, person-days, valid weeks).
2. Semisimulation (Herrmann et al. 2014, Br J Sports Med 48:278): reference days (wear >= REF h) are masked with the
   worn minutes of real lower-wear days (donors, by wear band). Each measure is recomputed on the masked day and
   compared with the full reference day: absolute percent error (APE) and signed percent error (bias).
   Suggested threshold = lowest band meeting rule A (median APE <= TOL) or rule B (SHARE% of simulations with APE <= TOL).
3. by 24-h wear (all measures); 4. by wear within a waking window (WEAR_WAKE, default 7,22 = 07:00-22:00; steps and
   active minutes), because for additive measures the timing of non-wear matters, not only the amount.
   Measures: steps and active minutes (epochs, additive), mean heart rate (HR samples) and mean stress (stressdetails).
   First and last day of each participant's data are left out of reference and donor days (set-up and last sync).

Aggregates only, printed and saved to ~/spain_figs/wear/: counts under 5 print as "<5"; percentiles need 10+ participants.
Settings (environment): SPAIN_ROOT (default /dataset/GLUCO_CGM), SPAIN_GARMIN (Garmin folder name), WEAR_REF (21.6),
WEAR_TOL (10), WEAR_SHARE (80), WEAR_WAKE (7,22), WEAR_DONORS (5 donor days per reference day and band), WEAR_SEED (1), WEAR_WORKERS (16).
Run in the TRE: python3 wear_thresholds.py
"""
import os, re, sys, json, time, random, statistics, collections
from datetime import datetime, date, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

ROOT = os.environ.get("SPAIN_ROOT", "/dataset/GLUCO_CGM")
REF = float(os.environ.get("WEAR_REF", 21.6))
TOL = float(os.environ.get("WEAR_TOL", 10))
DONORS = int(os.environ.get("WEAR_DONORS", 5))
SEED = int(os.environ.get("WEAR_SEED", 1))
WORKERS = int(os.environ.get("WEAR_WORKERS", 16))
THRESHOLDS = [0.01, 10, 12, 14, 16, 19.2, 21.6]  # hours/day; 0.01 = any wear; 19.2 = 80%, 21.6 = 90% of 24 h
BANDS = [(10, 12), (12, 14), (14, 16), (16, 19.2), (19.2, REF)]  # donor wear bands (h)
MIN_N, MIN_SUMMARY = 5, 10
WAKE = tuple(int(x) for x in os.environ.get("WEAR_WAKE", "7,22").split(","))  # waking window, local clock hours
WAKE_MASK = sum(1 << m for m in range(WAKE[0] * 60, WAKE[1] * 60))
WAKE_SPAN = WAKE[1] - WAKE[0]
WAKE_BANDS = [(x, y) for x, y in [(8, 10), (10, 11), (11, 12), (12, 13), (13, 14), (14, WAKE_SPAN - 0.25)] if x < WAKE_SPAN]
WAKE_THRESHOLDS = [8, 10, 12, 13, 14]
SHARE = float(os.environ.get("WEAR_SHARE", 80))  # rule B: this % of simulations within TOL
OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "wear")
QMASK = [((1 << 15) - 1) << (15 * q) for q in range(96)]  # minutes of each 15-min epoch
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
    """Garmin records (dicts with calendarDate or startTimeInSeconds) anywhere in a push file."""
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
    return sorted(out, key=lambda f: (len(os.path.basename(f)), os.path.basename(f)))  # push order: later replaces earlier


def offsets(m):
    out = {}
    if isinstance(m, dict):
        for k, v in m.items():
            try:
                out[int(k)] = float(v)
            except (TypeError, ValueError):
                pass
    return out


def garmin_dir():
    name = os.environ.get("SPAIN_GARMIN")
    if not name:
        try:
            name = next((d for d in sorted(os.listdir(ROOT)) if "garmin" in d.lower() and "byod" not in d.lower()
                         and os.path.isdir(os.path.join(ROOT, d))), None)
        except OSError:
            name = None
    return os.path.join(ROOT, name) if name else None


def one(folder):
    """Per participant: {date: wear mask} for all days, full detail for reference days. Stays in memory only."""
    api = os.path.join(folder, "api")
    if not os.access(api, os.R_OK | os.X_OK):
        return None
    dailies = {}
    for fp in files(os.path.join(api, "dailies")):
        for r in records(load_json(fp)):
            if r.get("calendarDate"):
                dailies[r["calendarDate"]] = r
    days = {}
    for cd, r in dailies.items():
        hr = offsets(r.get("timeOffsetHeartRateSamples"))
        mins = collections.defaultdict(list)
        for o, v in hr.items():
            if 0 <= o < 86400 and 25 <= v <= 230:
                mins[o // 60].append(v)
        mask = 0
        for m in mins:
            mask |= 1 << m
        days[cd] = {"mask": mask, "hr": {m: sum(v) / len(v) for m, v in mins.items()}}
    if not days:
        return {"days": {}}
    order = sorted(days)
    ref = {cd for cd in order[1:-1] if bin(days[cd]["mask"]).count("1") >= REF * 60}
    if ref:  # epochs and stress only needed for reference days
        ep = collections.defaultdict(dict)
        for fp in files(os.path.join(api, "epochs")):
            for r in records(load_json(fp)):
                t, off = r.get("startTimeInSeconds"), r.get("startTimeOffsetInSeconds") or 0
                if not isinstance(t, (int, float)):
                    continue
                loc = t + off
                cd = datetime.fromtimestamp(loc, timezone.utc).date().isoformat()
                if cd in ref:
                    act = r.get("activeTimeInSeconds")
                    if act is None:
                        act = r.get("durationInSeconds") or 0
                    active = act / 60 if str(r.get("intensity", "")).upper() in ("ACTIVE", "HIGHLY_ACTIVE") else 0.0
                    ep[cd][int(loc % 86400) // 900] = (r.get("steps") or 0, active)
        st = {}
        for fp in files(os.path.join(api, "stressdetails")):
            for r in records(load_json(fp)):
                if r.get("calendarDate") in ref:
                    st[r["calendarDate"]] = {o // 60: v for o, v in offsets(r.get("timeOffsetStressLevelValues")).items() if 0 <= o < 86400 and v >= 0}
        for cd in ref:
            days[cd]["ep"], days[cd]["st"] = ep.get(cd, {}), st.get(cd, {})
    for cd in days:
        if cd not in ref:
            days[cd].pop("hr")
    return {"days": days, "ref": ref, "inner": set(order[1:-1])}


def measures(d, keep):
    """Day measures using only minutes in keep (bit mask). None when undefined."""
    worn = d["mask"]
    steps = active = 0.0
    have_ep = False
    for q, (s, a) in d["ep"].items():
        base = bin(worn & QMASK[q]).count("1") if q < 96 else 0
        if not base:
            continue
        have_ep = True
        frac = bin(keep & QMASK[q]).count("1") / base
        steps, active = steps + s * frac, active + a * frac
    hr = [v for m, v in d["hr"].items() if keep >> m & 1]
    st = [v for m, v in d["st"].items() if keep >> m & 1]
    return {"Steps": steps if have_ep else None, "Active minutes": active if have_ep else None,
            "Mean heart rate": sum(hr) / len(hr) if hr else None, "Mean stress": sum(st) / len(st) if st else None}


def wake_h(mask):
    return bin(mask & WAKE_MASK).count("1") / 60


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
        if r is not None and r["days"]:
            people.append(r)
        if i % 20 == 0:
            sys.stderr.write("  %d of %d folders (%.0f s)\n" % (i, len(folders), time.time() - t_start))

say("Garmin wear-time thresholds, GLUCO_CGM, read %s" % date.today())
say("Wear = minutes with a heart-rate sample. Folders %d, with daily summaries %d. Aggregates only; <5 = under 5." % (len(folders), len(people)))
say()

# 1. distribution of daily wear
wear = [bin(d["mask"]).count("1") / 60 for p in people for d in p["days"].values()]
say("1. Daily wear (all person-days with a daily summary: %d)" % len(wear))
edges = [0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 19.2, 20, 21.6, 22, 23, 24.01]
rows = []
for a, b in zip(edges, edges[1:]):
    n = sum(a <= x < b for x in wear)
    rows.append(("%g-%g h" % (a, min(b, 24)), show(n), "%.1f%%" % (100 * n / len(wear)) if n >= MIN_N else ""))
table(["Wear", "Days", "% days"], rows)
sw = sorted(wear)
say("Median daily wear %.1f h (IQR %.1f to %.1f)." % (pct(sw, .5), pct(sw, .25), pct(sw, .75)) if len(people) >= MIN_SUMMARY else "")
say()

# 2. retention by threshold
say("2. Retention by valid-day threshold")
rows = []
for t in THRESHOLDS:
    per = [sum(bin(d["mask"]).count("1") >= t * 60 for d in p["days"].values()) for p in people]
    weeks = 0
    for p in people:
        wk = collections.Counter()
        for cd, d in p["days"].items():
            if bin(d["mask"]).count("1") >= t * 60:
                y, w, _ = date.fromisoformat(cd).isocalendar()
                wk[(y, w)] += 1
        weeks += any(n >= 4 for n in wk.values())
    n1 = sum(x > 0 for x in per)
    vd = sorted(x for x in per if x > 0)
    rows.append(("any wear" if t < 1 else "%g h (%.0f%%)" % (t, 100 * t / 24), show(n1), show(sum(per)),
                 "%.0f%%" % (100 * sum(per) / len(wear)) if wear else "", show(weeks),
                 "%.0f" % pct(vd, .5) if len(vd) >= MIN_SUMMARY else ""))
table(["Threshold", "Participants (1+ valid day)", "Valid days", "% of days", "Participants with a week of 4+ valid days",
       "Median valid days per participant"], rows)

rows = []
for t in WAKE_THRESHOLDS:
    per = [sum(wake_h(d["mask"]) >= t for d in p["days"].values()) for p in people]
    vd = sorted(x for x in per if x > 0)
    rows.append(("%g h of %g (%02d:00-%02d:00)" % (t, WAKE_SPAN, WAKE[0], WAKE[1]), show(sum(x > 0 for x in per)), show(sum(per)),
                 "%.0f%%" % (100 * sum(per) / len(wear)) if wear else "", "%.0f" % pct(vd, .5) if len(vd) >= MIN_SUMMARY else ""))
table(["Waking-window threshold", "Participants (1+ valid day)", "Valid days", "% of days", "Median valid days per participant"], rows)

# 3 and 4. semisimulation
def simulate(title, bands, hours, names):
    """Mask reference days with donor days from each band (band chosen by hours(donor mask)); print error tables."""
    rnd = random.Random(SEED)
    donors = {b: [] for b in bands}
    for p in people:
        for cd in p["inner"]:
            h = hours(p["days"][cd]["mask"])
            for b in bands:
                if b[0] <= h < b[1]:
                    donors[b].append(p["days"][cd]["mask"])
    say(title)
    table(["Donor band", "Donor days"], [("%g-%g h" % b, show(len(donors[b]))) for b in bands])
    res = collections.defaultdict(lambda: collections.defaultdict(list))  # band -> measure -> [(participant, ape, signed, wear)]
    for pi, d in refs:
        full = measures(d, d["mask"])
        for b in bands:
            if len(donors[b]) < MIN_N:
                continue
            for _ in range(DONORS):
                keep = d["mask"] & rnd.choice(donors[b])
                m = measures(d, keep)
                kw = hours(keep)
                for k in names:
                    v = m[k]
                    if v is not None and full[k]:
                        res[b][k].append((pi, 100 * abs(v - full[k]) / abs(full[k]), 100 * (v - full[k]) / abs(full[k]), kw))
    by_median, by_share = {}, {}
    for k in names:
        say("%s (additive: masked total vs full day)" % k if k in ("Steps", "Active minutes") else "%s (average over worn minutes)" % k)
        rows = []
        for b in bands:
            r = res[b][k]
            np_ = len({x[0] for x in r})
            if np_ < MIN_SUMMARY:
                rows.append(("%g-%g h" % b, show(np_), "", "", "", "", "", ""))
                continue
            ape, sgn, kw = sorted(x[1] for x in r), sorted(x[2] for x in r), [x[3] for x in r]
            med, share = pct(ape, .5), 100 * sum(x <= TOL for x in ape) / len(ape)
            rows.append(("%g-%g h" % b, str(np_), "%.1f" % statistics.mean(kw), "%.1f (%.1f-%.1f)" % (med, pct(ape, .25), pct(ape, .75)),
                         "%.1f" % statistics.mean(ape), "%.1f" % pct(sgn, .5), "%.0f%%" % share,
                         "%.0f%%" % (100 * sum(x <= 5 for x in ape) / len(ape))))
            if med <= TOL and k not in by_median:
                by_median[k] = b[0]
            if share >= SHARE and k not in by_share:
                by_share[k] = b[0]
        table(["Donor band", "Participants", "Mean wear after masking (h)", "Median APE % (IQR)", "Mean APE %", "Median signed error %",
               "Simulations APE <= %g%%" % TOL, "Simulations APE <= 5%"], rows)
    say("Suggested minimum (lowest band from %g h): rule A = median APE <= %g%%; rule B = %g%%+ of simulations with APE <= %g%%" % (bands[0][0], TOL, SHARE, TOL))
    for k in names:
        say("  %s: A %s; B %s" % (k, "%g h" % by_median[k] if k in by_median else "not reached",
                                   "%g h" % by_share[k] if k in by_share else "not reached"))
    say()


refs = [(pi, p["days"][cd]) for pi, p in enumerate(people) for cd in sorted(p["ref"])]
say("Reference days (wear >= %g h of 24): %s days from %s participants; %d donor days per reference day and band" % (
    REF, show(len(refs)), show(len({pi for pi, _ in refs})), DONORS))
say()
simulate("3. Semisimulation by 24-h wear", BANDS, lambda m: bin(m).count("1") / 60,
         ["Steps", "Active minutes", "Mean heart rate", "Mean stress"])
simulate("4. Semisimulation by waking-window wear (%02d:00-%02d:00, %g h; additive measures)" % (WAKE[0], WAKE[1], WAKE[1] - WAKE[0]),
         WAKE_BANDS, wake_h, ["Steps", "Active minutes"])
say("Run time %.0f s. Settings: REF %g h, TOL %g%%, SHARE %g%%, WAKE %s, DONORS %d, SEED %d." % (time.time() - t_start, REF, TOL, SHARE, WAKE, DONORS, SEED))

os.makedirs(OUT, exist_ok=True)
path = os.path.join(OUT, "wear_thresholds_%s.txt" % date.today())
with open(path, "w") as f:
    f.write("\n".join(lines_out) + "\n")
sys.stderr.write("Saved %s\n" % path)
