"""Shared helpers for the Spain (GLUCO_CGM) Garmin sleep and SpO2 scripts.

Layout assumed to match BLOOM: <root>/<Garmin folder>/<person>/api/sleeps/*.json (Garmin Health API)
and <person>/garmin/*.json (SDK), surveys in <root>/Survey/_csv. Folder and file names are found by
pattern, and can be set with environment variables if the guess is wrong:
  SPAIN_ROOT    default /dataset/GLUCO_CGM
  SPAIN_GARMIN  Garmin folder name under SPAIN_ROOT (default: first folder with "garmin" in its name, not BYOD)
  SPAIN_T1      T1 survey csv path (default: "T1 ... survey" file, else Pregnant_participants_<earliest window>_weeks.csv)
  SPAIN_SDK_DIR SDK subfolders in each person folder, comma-separated (default sdk,garmin; one file per signal, *_spo2.json)
  SPAIN_SPO2    api | sdk | auto (default auto = the source with more adequate nights)
All scripts only read and print. Counts under 5 print as "<5"; medians and CIs need 10+ people.
"""
import os, re, glob, json, random, collections
from datetime import datetime, timedelta, timezone
from common import show, summ, pct, header, subdirs, load_json, read_csv, missing, mask, day, date_col, MIN_N, MIN_SUMMARY

ROOT = os.environ.get("SPAIN_ROOT", "/dataset/GLUCO_CGM")
CSV_DIR = os.path.join(ROOT, "Survey", "_csv")

MIN_H, MAX_H = 3, 16          # valid sleep window: 3 to 16 h asleep (same as BLOOM)
SPO2_LO, SPO2_HI = 70, 100    # readings outside this range are dropped as artefacts
MIN_SPO2_H = 4                # adequate SpO2 night: readings cover 4+ h of the sleep window ...
MIN_SPO2_READINGS = 20        # ... and 20+ readings
SPO2_KEY = re.compile(r"spo2|pulse.?ox|oxygen|saturation", re.I)
closed = []  # person folders that did not open in the last load_people()
SDK_DIRS = os.environ.get("SPAIN_SDK_DIR", "sdk,garmin").split(",")
SDK_DIR = SDK_DIRS[0]
SDK_FILE = re.compile(r"spo2|pulse.?ox", re.I)  # only SDK files with this in the name are opened (73 GB in total)
TIME_KEYS = ("timestamp", "startTimestamp", "time", "startTime", "startTimeInSeconds", "timestampInSeconds")


def garmin_dir():
    name = os.environ.get("SPAIN_GARMIN")
    if not name:
        try:
            name = next((d for d in subdirs(ROOT) if "garmin" in d.lower() and "byod" not in d.lower()), None)
        except OSError:
            name = None
    return os.path.join(ROOT, name) if name else None


def t1_file():
    if os.environ.get("SPAIN_T1"):
        return os.environ["SPAIN_T1"]
    files = sorted(glob.glob(os.path.join(CSV_DIR, "*.csv")))
    hits = [f for f in files if re.search(r"(^|[^0-9])T1([^0-9]|$)", os.path.basename(f), re.I)
            and re.search(r"survey|questionnaire", os.path.basename(f), re.I)
            and not re.search(r"partner", os.path.basename(f), re.I)]
    if hits:
        return hits[0]
    # GLUCO_CGM names files by window: Pregnant_participants_9+0_to_15+6_weeks.csv = T1 (earliest pregnancy window)
    preg = [f for f in files if re.search(r"pregnant", os.path.basename(f), re.I) and re.search(r"weeks", os.path.basename(f), re.I)
            and not re.search(r"partner|postpartum", os.path.basename(f), re.I)]
    first_week = lambda f: int(re.search(r"(\d+)\+", os.path.basename(f)).group(1)) if re.search(r"(\d+)\+", os.path.basename(f)) else 99
    return min(preg, key=first_week) if preg else None


def study_file():
    f = glob.glob(os.path.join(CSV_DIR, "study*data*.csv"))
    return f[0] if f else None


# ---------- Garmin API sleep ----------

def sleep_records(obj):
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


def api_sleeps(person_dir, fields=None):
    """One summary per calendarDate (later pushes replace earlier ones), push order from file name."""
    files = []
    for root, _, fs in os.walk(os.path.join(person_dir, "api", "sleeps")):
        files += [os.path.join(root, f) for f in fs if f.endswith(".json")]
    by_date = {}
    for fp in sorted(files, key=lambda f: (len(os.path.basename(f)), os.path.basename(f))):
        for r in sleep_records(load_json(fp)):
            if fields is not None:
                fields.update(r.keys())
            by_date[r.get("calendarDate") or r.get("summaryId")] = r
    return list(by_date.values())


def spo2_offsets(r):
    """{offset seconds: SpO2} from a sleep summary, if the device recorded sleep SpO2."""
    for k, v in r.items():
        if SPO2_KEY.search(k) and isinstance(v, dict):
            out = {}
            for o, x in v.items():
                try:
                    out[int(o)] = float(x)
                except (TypeError, ValueError):
                    pass
            if out:
                return out
    return {}


def night_from_api(r):
    g = lambda k: r.get(k) or 0
    t0 = g("startTimeInSeconds")
    off = g("startTimeOffsetInSeconds")
    staged = g("deepSleepDurationInSeconds") + g("lightSleepDurationInSeconds") + g("remSleepInSeconds")
    awake = g("awakeDurationInSeconds")
    tst = (staged or g("durationInSeconds") - awake) / 3600
    span = max(g("durationInSeconds"), staged + awake)
    start_local = datetime.utcfromtimestamp(t0 + off)
    night = (start_local + timedelta(seconds=span / 2) - timedelta(hours=18)).date()
    api = sorted((t0 + o, v) for o, v in spo2_offsets(r).items())
    return {"night": night, "t0": t0, "t1": t0 + span, "tst_h": tst, "span_h": span / 3600,
            "awake_min_per_h": (awake / 60) / (span / 3600) if span else None, "api_spo2": api, "sdk_spo2": [],
            "off": off, "levels": r.get("sleepLevelsMap") or {}}


# ---------- Garmin SDK ----------

ISO = re.compile(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(\.\d+)?)?\s*(Z|[+-]\d\d:?\d\d)?")


def to_epoch(v):
    """Epoch seconds from s / ms / us / ns numbers (also as text) or ISO text with or without zone (no zone = UTC)."""
    try:
        if isinstance(v, bool) or v is None:
            return None
        if isinstance(v, (int, float)) or re.fullmatch(r"\s*\d+(\.\d+)?\s*", str(v)):
            x = float(v)
            for limit, div in ((1e17, 1e9), (1e14, 1e6), (1e11, 1e3)):  # ns, us, ms
                if x > limit:
                    return x / div
            return x
        m = ISO.search(str(v))
        if not m:
            return None
        y, mo, d, h, mi, sec, frac, zone = m.groups()
        t = datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0), tzinfo=timezone.utc).timestamp() + float(frac or 0)
        if zone and zone != "Z":
            z = zone.replace(":", "")
            t -= (1 if z[0] == "+" else -1) * (int(z[1:3]) * 3600 + int(z[3:5]) * 60)
        return t
    except (ValueError, OverflowError, OSError):
        return None


def unwrap(v):
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            pass
    return v


def series(obj, label):
    """Yield (signal name, time key, records) for every list of timed records in an SDK json."""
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


def value_key(rec, tk):
    nums = [k for k, v in rec.items() if k != tk and isinstance(v, (int, float)) and not isinstance(v, bool)]
    return next((k for k in nums if SPO2_KEY.search(k)), None) or next(
        (k for k in nums if re.search(r"value|reading|percent", k, re.I)), None) or (nums[0] if len(nums) == 1 else None)


def sdk_spo2(person_dir, seen=None):
    """Sorted (epoch s, SpO2) from SDK files whose name has spo2 / pulseox in it."""
    out = []
    walk = [w for sub in SDK_DIRS for w in os.walk(os.path.join(person_dir, sub))]
    for root, _, fs in walk:
        for f in fs:
            if not f.endswith(".json") or not SDK_FILE.search(f):
                continue
            obj = unwrap(load_json(os.path.join(root, f)))
            for sig, tk, recs in series(obj, "spo2"):
                if seen is not None:
                    seen[(sig, ", ".join(sorted(recs[0].keys()))[:150])] += 1
                if not SPO2_KEY.search(sig):
                    continue
                vk = value_key(recs[0], tk)
                if not vk:
                    continue
                for r in recs:
                    t, v = to_epoch(r.get(tk)), r.get(vk)
                    if t is not None and isinstance(v, (int, float)):
                        out.append((t, float(v)))
    return sorted(set(out))


def attach_sdk(nights, readings):
    """Put SDK readings into the sleep window they fall in."""
    if not readings:
        return
    ts = [t for t, _ in readings]
    import bisect
    for n in nights:
        a, b = bisect.bisect_left(ts, n["t0"]), bisect.bisect_right(ts, n["t1"])
        n["sdk_spo2"] = readings[a:b]


def spo2_night(readings, span_h):
    """Nightly SpO2 summary from (epoch, value) readings within the sleep window, or None if not adequate."""
    vals = [(t, v) for t, v in readings if SPO2_LO <= v <= SPO2_HI]
    if len(vals) < 2:
        return {"n": len(vals), "adequate": False}
    diffs = sorted(b[0] - a[0] for a, b in zip(vals, vals[1:]) if b[0] > a[0])
    step = diffs[len(diffs) // 2] if diffs else 0
    cover_h = min(len(vals) * step / 3600, span_h)
    v = sorted(x for _, x in vals)
    return {"n": len(vals), "step_s": step, "cover_h": cover_h, "max_gap_min": (diffs[-1] / 60) if diffs else None,
            "median": pct(v, .5), "p10": pct(v, .1),
            "adequate": len(vals) >= MIN_SPO2_READINGS and cover_h >= MIN_SPO2_H}


# ---------- people, surveys, gestation ----------

def load_people(sdk=None, fields=None, seen=None):
    """Nights per person. SDK SpO2 is read unless SPAIN_SDK=0 or SPAIN_SPO2=api (SDK files are slow to read)."""
    import sys, time
    if sdk is None:
        sdk = os.environ.get("SPAIN_SDK", "1") != "0" and os.environ.get("SPAIN_SPO2") != "api"
    base = garmin_dir()
    people = {}
    if not base or not os.path.isdir(base):
        return people
    closed[:] = []
    folders, t_start = subdirs(base), time.time()
    for i, p in enumerate(folders):
        if i % 20 == 0:
            sys.stderr.write("  reading person folder %d of %d (%.0f s, SDK %s)\n" % (i, len(folders), time.time() - t_start, "on" if sdk else "off"))
        d = os.path.join(base, p)
        if not os.access(d, os.R_OK | os.X_OK):
            closed.append(p)
            continue
        nights = {}
        for r in api_sleeps(d, fields):
            try:
                n = night_from_api(r)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if MIN_H <= n["tst_h"] <= MAX_H and (n["night"] not in nights or n["tst_h"] > nights[n["night"]]["tst_h"]):
                nights[n["night"]] = n
        nights = [nights[k] for k in sorted(nights)]
        if sdk and nights:
            attach_sdk(nights, sdk_spo2(d, seen))
        for n in nights:
            n["api"] = spo2_night(n["api_spo2"], n["span_h"])
            n["sdk"] = spo2_night(n["sdk_spo2"], n["span_h"])
        if nights:
            people[p] = nights
    return people


def id_keys(s):
    s = str(s or "")
    return re.sub(r"[^0-9A-Za-z]", "", s).upper(), re.sub(r"\D", "", s)


def link(rows, ids):
    """{person folder: survey row} via the column whose values best match the folder names."""
    idx = ({id_keys(p)[0]: p for p in ids}, {id_keys(p)[1]: p for p in ids if id_keys(p)[1]})
    best = (0, None, None)
    for c in (rows[0] if rows else []):
        if "mrn" in c.lower():
            continue
        for k in (0, 1):
            n = len({id_keys(r[c])[k] for r in rows} & idx[k].keys())
            if n > best[0]:
                best = (n, c, k)
    _, c, k = best
    return {idx[k][id_keys(r[c])[k]]: r for r in rows if c and id_keys(r[c])[k] in idx[k]} if c else {}


def num(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def ga_days(v, d0):
    """Gestational days on date d0 from one survey value: weeks (12 or 12.4), "12+3", or a date
    (a date after d0 = due date, before d0 = first day of last period). None if it does not fit 4-42 weeks."""
    t = str(v or "").strip()
    m = re.match(r"^(\d{1,2})\s*\+\s*(\d)$", t)
    if m:
        g = int(m.group(1)) * 7 + int(m.group(2))
    elif num(t) is not None:
        g = num(t) * 7
    elif day(t):
        dd = (day(t) - d0).days
        g = 280 - dd if dd > 0 else -dd
    else:
        return None
    return g if 28 <= g <= 294 else None


def gestation_anchor(ids):
    """{person: (date, gestational days on that date)} from the T1 survey, else study data. Plus a label.
    Tries every gestation-like column and keeps the one that gives the most people a plausible value."""
    for label, path in (("T1 survey", t1_file()), ("study data", study_file())):
        if not path:
            continue
        try:
            rows = read_csv(path)
        except (OSError, PermissionError):
            continue
        cols = list(rows[0]) if rows else []
        gest = [c for c in cols if re.search(r"gest|preg|semana|embara|lmp|due|edd|fur|fpp", c, re.I)]
        dy = next((c for c in gest if re.search(r"day|dia", c, re.I)), None)
        if not dy:  # GLUCO_CGM: gestational9pseca = weeks, gestationalage9pseca1 = days (0-6), names say neither
            vals = {c: [num(r[c]) for r in rows if not missing(r[c])] for c in gest}
            dy = next((c for c, v in vals.items() if v and all(x is not None and 0 <= x <= 6 for x in v)
                       and any(x > 6 for c2, v2 in vals.items() if c2 != c for x in v2 if x is not None)), None)
        dc = (next((c for c in cols if re.search(r"creation", c, re.I)), None) if label == "study data" else None) or date_col(rows)
        if not dc:
            continue
        linked = link(rows, ids)
        best = ({}, None)
        for c in gest:
            if c == dy:
                continue
            out = {}
            for p, r in linked.items():
                d0 = day(r.get(dc))
                g = ga_days(r.get(c), d0) if d0 else None
                if g is not None:
                    extra = num(r.get(dy)) if dy and num(r.get(c)) is not None and float(num(r.get(c))).is_integer() else 0
                    out[p] = (d0, g + (extra or 0))
            if len(out) > len(best[0]):
                best = (out, c)
        if best[0]:
            return best[0], "%s (column %s, days %s, date %s)" % (label, best[1], dy, dc)
    return {}, None


def ga_week(anchor, night):
    d0, gd = anchor
    return int((gd + (night - d0).days) // 7)


def boot_ci(per_person, stat=lambda v: sum(v) / len(v), reps=2000, seed=1):
    """Percentile 95% CI, resampling people."""
    rnd = random.Random(seed)
    vals = list(per_person)
    bs = sorted(stat([rnd.choice(vals) for _ in vals]) for _ in range(reps))
    return pct(bs, .025), pct(bs, .975)


def mean(v):
    v = list(v)
    return sum(v) / len(v) if v else None
