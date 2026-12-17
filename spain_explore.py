"""Spain (GLUCO_CGM) data explorer: one click-based HTML page (no page scroll) covering every data type.

Reads, read-only, from SPAIN_ROOT (default /dataset/GLUCO_CGM):
  Garmin/<person>/api/<type>/   all Garmin Health API types (daily summaries, through-the-day values, sleep, events)
  Garmin/<person>/garmin/       Garmin SDK signals: file counts for every file, values from a sample of files
  Survey/_csv/                  participant and partner surveys, study records, data dictionary
  GLUCO_CGM_BYOD/<main>/        partner phone health-app data (Apple Health, Health Connect)
  APP_Analytics/                study app events

The page holds aggregates only: counts under 5 show as "<5" and are not drawn; medians and 25th-75th
percentile bands need 10+ people. No IDs, no rows, no per-person values or dates.

Writes ~/spain_figs/explore/explore_<date>.html and latest.html. The cache (.cache.pkl, mode 600) is
PARTICIPANT-LEVEL and stays in the TRE. Options (environment variables):
  EXPLORE_CACHE=1        rebuild the page from the last full read (seconds)
  EXPLORE_SDK=count      SDK: count|stat|off. count = file names only; stat also reads file sizes and dates (slower)
  EXPLORE_SDK_SAMPLE=20  SDK files opened per signal per person to show values (0 = none)
  EXPLORE_WORKERS        parallel readers (default: CPUs, at most 16)
  SPAIN_BYOD_SUB         BYOD sub-folder with the study data (default: the one that is not archive or test)
Run in the TRE: python3 spain_explore.py && xdg-open ~/spain_figs/explore/latest.html
"""
import os, re, sys, json, glob, math, time, pickle, bisect, collections
from datetime import datetime, date, timedelta, timezone
from concurrent.futures import ProcessPoolExecutor
from common import subdirs, load_json, read_csv, day, date_col, missing, pct, MIN_N, MIN_SUMMARY
import spain_common as sc

OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "explore")
CACHE = os.path.join(OUT, ".cache.pkl")
HERE = os.path.dirname(os.path.abspath(__file__))
SDK_MODE = os.environ.get("EXPLORE_SDK", "count")
SDK_SAMPLE = int(os.environ.get("EXPLORE_SDK_SAMPLE", 20))
WORKERS = int(os.environ.get("EXPLORE_WORKERS", min(16, os.cpu_count() or 4)))
TODAY = datetime.now(timezone.utc).date()

API = [  # type folder, tab, label
    ("dailies", "daily", "Daily summary"), ("usermetrics", "daily", "User metrics"),
    ("epochs", "intraday", "15-minute activity"), ("stressdetails", "intraday", "Stress and Body Battery"),
    ("alldayrespiration", "intraday", "All-day respiration"), ("pulseox", "intraday", "Pulse oximetry"),
    ("hrv", "intraday", "Heart rate variability"), ("skintemp", "intraday", "Skin temperature"),
    ("sleeps", "sleep", "Sleep"),
    ("activities", "events", "Activities"), ("activitydetails", "events", "Activity details"), ("activityfiles", "events", "Activity files"),
    ("moveiqactivities", "events", "Move IQ"), ("manuallyupdatedactivities", "events", "Manually updated activities"),
    ("bodycomps", "events", "Body composition"), ("mct", "events", "Menstrual cycle tracking"),
    ("healthsnapshot", "events", "Health snapshot"), ("bloodpressures", "events", "Blood pressure")]
API_IDS = [a for a, _, _ in API]
SUM_TYPES = {"epochs", "activities", "activitydetails", "activityfiles", "moveiqactivities", "manuallyupdatedactivities"}
DAILY_ONE = {"dailies", "usermetrics"}  # one record per day: no "records per day" measure
SUM_RE = re.compile(r"steps|distance|kilocalories|calories|duration|floors|records", re.I)
SKIP_RE = re.compile(r"(^|\.)(summaryId|activityId|userId|userAccessToken|deviceName|activityName|callbackURL|manufacturer|"
                     r"startTimeInSeconds|startTimeOffsetInSeconds|offsetInSeconds|measurementTimeInSeconds|measurementTimeOffsetInSeconds|"
                     r"endTimeInSeconds|uploadTimeInSeconds|timestamp|lastUpdated\w*)$", re.I)
CAT_KEYS = {"activityType", "activitySubType", "intensity", "validation", "fileType", "sourceType", "qualifierKey", "onDemand"}
SIGNALS = ["accelerometer", "actigraphy", "bbi", "enhancedBbi", "gyroscope", "heartRate", "respiration",
           "skinTemperature", "spo2", "steps", "stress", "wristStatus", "zeroCrossing"]
SIG_LABEL = {"accelerometer": "Accelerometer", "actigraphy": "Actigraphy", "bbi": "Beat-to-beat intervals", "enhancedBbi": "Enhanced BBI",
             "gyroscope": "Gyroscope", "heartRate": "Heart rate", "respiration": "Respiration", "skinTemperature": "Skin temperature",
             "spo2": "SpO2", "steps": "Steps", "stress": "Stress", "wristStatus": "Wrist status", "zeroCrossing": "Zero crossing"}
SDK_SIG = re.compile(r"_([A-Za-z][A-Za-z0-9]*)\.json$")
WINDOWS = [(9, 15), (24, 30), (33, 40)]
try:
    from zoneinfo import ZoneInfo
    MADRID = ZoneInfo("Europe/Madrid")
except Exception:
    MADRID = timezone(timedelta(hours=1))


# ---------- Garmin Health API ----------

def records_of(obj, depth=0):
    if depth > 5:
        return []
    obj = sc.unwrap(obj)
    if isinstance(obj, list):
        return [r for x in obj for r in records_of(x, depth + 1)]
    if isinstance(obj, dict):
        if any(k in obj for k in ("calendarDate", "startTimeInSeconds", "summaryId", "measurementTimeInSeconds")):
            return [obj]
        return [r for v in obj.values() if isinstance(v, (list, dict, str)) for r in records_of(v, depth + 1)]
    return []


def offset_map(v):
    if not isinstance(v, dict) or not v:
        return None
    out = []
    for o, x in v.items():
        if not str(o).lstrip("-").isdigit():
            return None
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            out.append((int(o), float(x)))
    return out


def conv(k, v):
    if k.endswith("InSeconds"):
        return v / 60
    if k.endswith("InMeters"):
        return v / 1000
    if k.endswith("InGrams"):
        return v / 1000
    return v


def flatten(rec, base, short, out, hours, cats, prefix="", depth=0):
    """Numeric fields (one value each), offset maps (mean, plus values by local hour), categories."""
    for k, v in rec.items():
        name = prefix + k
        if isinstance(v, bool):
            if k in CAT_KEYS:
                cats[name] = str(v).lower()
            continue
        if SKIP_RE.search(name):
            continue
        if isinstance(v, (int, float)):
            if abs(v) < 1e9:
                out[name] = conv(k, float(v))
                if short:
                    hours.append((int((base % 86400) // 3600), name, out[name]))
        elif isinstance(v, str):
            if k in CAT_KEYS and 0 < len(v) <= 40:
                cats[name] = v
        elif isinstance(v, dict):
            m = offset_map(v)
            if m is not None:
                if m:
                    out[name + " (mean)"] = sum(x for _, x in m) / len(m)
                    for o, x in m:
                        if x >= 0:  # Garmin uses -1 / -2 for "no reading"
                            hours.append((int(((base + o) % 86400) // 3600), name + " (mean)", x))
            elif depth < 2:
                flatten(v, base, short, out, hours, cats, name + ".", depth + 1)
        elif isinstance(v, list) and v and isinstance(v[0], dict) and "summaryType" in v[0]:
            for s in v:
                if isinstance(s.get("avgValue"), (int, float)):
                    out["%s%s average" % (prefix, s["summaryType"])] = float(s["avgValue"])


def rec_date_base(r):
    """(local date, local start in epoch-like seconds or None)."""
    st = r.get("startTimeInSeconds", r.get("measurementTimeInSeconds"))
    off = r.get("startTimeOffsetInSeconds", r.get("offsetInSeconds", r.get("measurementTimeOffsetInSeconds"))) or 0
    base = st + off if isinstance(st, (int, float)) else None
    d = day(r.get("calendarDate")) if r.get("calendarDate") else None
    if d is None and base is not None:
        d = datetime.utcfromtimestamp(base).date()
    return d, base


def read_api(d, typ):
    files = []
    for root, _, fs in os.walk(os.path.join(d, "api", typ)):
        files += [os.path.join(root, f) for f in fs if f.endswith(".json")]
    if not files:
        return None
    recs = {}
    for fp in sorted(files, key=lambda f: (len(os.path.basename(f)), os.path.basename(f))):  # later pushes replace earlier ones
        for r in records_of(load_json(fp)):
            if isinstance(r.get("summary"), dict):  # activity details: the summary holds the activity
                r = dict(r["summary"])
            key = (r.get("summaryId"), r.get("calendarDate"), r.get("startTimeInSeconds"), r.get("measurementTimeInSeconds"))
            recs[key] = r
    res = {"files": len(files), "recs": len(recs), "undated": 0, "day": collections.defaultdict(lambda: collections.defaultdict(list)),
           "hour": {}, "cats": collections.Counter()}
    many = typ not in DAILY_ONE
    for r in recs.values():
        dd, base = rec_date_base(r)
        if dd is None:
            res["undated"] += 1
            continue
        out, hours, cats = {}, [], {}
        dur = r.get("durationInSeconds")
        short = base is not None and (not isinstance(dur, (int, float)) or dur <= 3600) and typ != "sleeps"
        flatten(r, base or 0, short, out, hours, cats)
        if typ not in SUM_TYPES and typ not in ("sleeps", "healthsnapshot"):
            out.pop("durationInSeconds", None)  # length of the summary period, not a measure
        if typ == "epochs":
            out.pop("durationInSeconds", None)
            hours = [h for h in hours if h[1] != "durationInSeconds"]
        if typ == "sleeps":
            st = sum(r.get(k) or 0 for k in ("deepSleepDurationInSeconds", "lightSleepDurationInSeconds", "remSleepInSeconds"))
            if st:
                out["hours asleep"] = st / 3600
        if many:
            out["records"] = 1.0
            if base is not None:
                hours.append((int((base % 86400) // 3600), "records", 1.0))
        for k, v in out.items():
            res["day"][k][dd].append(v)
        for h, k, v in hours:
            a = res["hour"].setdefault(k, [[0.0] * 24, [0] * 24])
            a[0][h] += v
            a[1][h] += 1
        for k, v in cats.items():
            res["cats"][(k, v)] += 1
    day_ = {}
    for k, per in res["day"].items():
        summed = typ in SUM_TYPES and SUM_RE.search(k) or k == "records"
        day_[k] = {dd: (sum(v) if summed else sum(v) / len(v)) for dd, v in per.items()}
    res["day"] = day_
    # hourly means per person: for sums (epoch steps) the mean per record
    res["hour"] = {k: [s / n if n else None for s, n in zip(*a)] for k, a in res["hour"].items()}
    if "records" in res["hour"]:  # records by hour: share of this person's records that start in each hour (%)
        tot = sum(1 for _ in recs)
        cnt = [0] * 24
        for r in recs.values():
            _, b = rec_date_base(r)
            if b is not None:
                cnt[int((b % 86400) // 3600)] += 1
        res["hour"]["records"] = [100 * c / tot if tot else None for c in cnt]
    return res


# ---------- Garmin SDK ----------

def sdk_values(fp, sig):
    """[(epoch s, value)] from one SDK file."""
    out = []
    for _, tk, recs in sc.series(sc.unwrap(load_json(fp)), sig):
        r0 = recs[0]
        vk = sc.value_key(r0, tk)
        if not vk and "value" in r0:
            vk = "value"
        for r in recs:
            t = sc.to_epoch(r.get(tk))
            if t is None:
                continue
            if vk and isinstance(r.get(vk), (int, float)) and not isinstance(r.get(vk), bool):
                out.append((t, float(r[vk])))
            elif all(isinstance(r.get(a), (int, float)) for a in "xyz"):
                out.append((t, math.sqrt(sum(float(r[a]) ** 2 for a in "xyz"))))
    return out


def read_sdk(d):
    files = collections.defaultdict(list)
    sizes, weeks = collections.Counter(), collections.defaultdict(set)
    for s in sc.SDK_DIRS:
        stack = [os.path.join(d, s)]
        while stack:
            try:
                with os.scandir(stack.pop()) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                            continue
                        m = SDK_SIG.search(e.name)
                        if not m or m.group(1) not in SIGNALS:
                            continue
                        files[m.group(1)].append(e.path)
                        if SDK_MODE == "stat":
                            st = e.stat()
                            sizes[m.group(1)] += st.st_size
                            weeks[m.group(1)].add(datetime.utcfromtimestamp(st.st_mtime).date())
            except OSError:
                continue
    out = {}
    for sig, fs in files.items():
        r = {"files": len(fs), "bytes": sizes.get(sig) if SDK_MODE == "stat" else None, "arrive": weeks.get(sig, set()),
             "vals": [], "hour": None, "per_file": []}
        if SDK_SAMPLE:
            fs = sorted(fs)
            pick = [fs[int(i * len(fs) / SDK_SAMPLE)] for i in range(min(SDK_SAMPLE, len(fs)))]
            hs, hn = [0.0] * 24, [0] * 24
            for fp in pick:
                vals = sdk_values(fp, sig)
                r["per_file"].append(len(vals))
                for t, v in vals:
                    r["vals"].append(v)
                    h = datetime.fromtimestamp(t, MADRID).hour
                    hs[h] += v
                    hn[h] += 1
            r["hour"] = [s / n if n else None for s, n in zip(hs, hn)]
        out[sig] = r
    return out


def one(args):
    base, p = args
    d = os.path.join(base, p)
    try:
        names = os.listdir(d)
    except OSError:
        return p, None
    r = {"api_dir": "api" in names, "sdk_dir": any(s in names for s in sc.SDK_DIRS), "api": {}, "sdk": {}, "api_other": []}
    if r["api_dir"]:
        try:
            types = os.listdir(os.path.join(d, "api"))
        except OSError:
            types = []
        for t in types:
            if t in API_IDS:
                res = read_api(d, t)
                if res and res["recs"]:
                    r["api"][t] = res
            elif not t.endswith("_json"):
                r["api_other"].append(t)
    if SDK_MODE != "off" and r["sdk_dir"]:
        r["sdk"] = read_sdk(d)
    return p, r


# ---------- partner phone data ----------
IOS_ASLEEP, HC_ASLEEP = {1, 3, 4, 5}, {2, 4, 5, 6}
BYOD_SUM = re.compile(r"step|distance|energy|exercise|stand|flights|floors", re.I)
BYOD_LABEL = {"StepCount": "Steps (iPhone)", "Steps": "Steps (Android)", "HeartRate": "Heart rate", "RestingHeartRate": "Resting heart rate",
              "WalkingSpeed": "Walking speed", "WalkingAsymmetryPercentage": "Walking asymmetry", "AppleWalkingSteadiness": "Walking steadiness",
              "SleepAnalysis": "Sleep (Apple Health)", "SleepSession": "Sleep (Health Connect)", "AppleExerciseTime": "Exercise time",
              "AppleStandHour": "Stand hours", "BodyMass": "Weight", "Weight": "Weight", "HeartRateVariabilitySDNN": "HRV", "RespiratoryRate": "Respiratory rate"}


def iso(s):
    try:
        return datetime.fromisoformat(str(s)[:19])
    except ValueError:
        return None


def byod_person(d):
    out = collections.defaultdict(lambda: {"files": 0, "day": collections.defaultdict(list), "hour": [[0.0] * 24, [0] * 24]})
    for dd in subdirs(d):
        for f in os.listdir(os.path.join(d, dd)):
            if not f.endswith(".json"):
                continue
            typ = f[:-5]
            t = out[typ]
            t["files"] += 1
            recs = (load_json(os.path.join(d, dd, f)) or {})
            recs = recs.get("records", []) if isinstance(recs, dict) else recs if isinstance(recs, list) else []
            for r in recs:
                if not isinstance(r, dict):
                    continue
                if re.search(r"sleep", typ, re.I):
                    ivs = []
                    if "value" in r and typ == "SleepAnalysis":
                        if sc.num(r["value"]) in IOS_ASLEEP:
                            ivs.append((iso(r.get("startDate")), iso(r.get("endDate"))))
                    elif r.get("stages"):
                        ivs += [(iso(s.get("startTime")), iso(s.get("endTime"))) for s in r["stages"] if sc.num(s.get("stage")) in HC_ASLEEP]
                    else:
                        ivs.append((iso(r.get("startTime") or r.get("startDate")), iso(r.get("endTime") or r.get("endDate"))))
                    for a, b in ivs:
                        if a and b and b > a:
                            t["day"][(a - timedelta(hours=18)).date()].append((b - a).total_seconds() / 3600)
                    continue
                start = iso(r.get("startDate") or r.get("startTime") or r.get("time"))
                if not start:
                    continue
                v = sc.num(r.get("value"))
                if v is None:
                    for k in ("count", "beatsPerMinute", "speed", "percentage", "weight", "rate", "heartRateVariabilityMillis"):
                        if sc.num(r.get(k)) is not None:
                            v = sc.num(r[k])
                            break
                if v is None and isinstance(r.get("samples"), list):
                    xs = [sc.num(s.get("beatsPerMinute", s.get("value", s.get("speed")))) for s in r["samples"] if isinstance(s, dict)]
                    xs = [x for x in xs if x is not None]
                    v = sum(xs) / len(xs) if xs else None
                if v is None:
                    continue
                t["day"][start.date()].append(v)
                t["hour"][0][start.hour] += v
                t["hour"][1][start.hour] += 1
    res = {}
    for typ, t in out.items():
        summed = BYOD_SUM.search(typ) or re.search(r"sleep", typ, re.I)
        res[typ] = {"files": t["files"], "day": {k: (sum(v) if summed else sum(v) / len(v)) for k, v in t["day"].items() if v},
                    "hour": [s / n if n else None for s, n in zip(*t["hour"])]}
    return res


def read_byod():
    base = os.path.join(sc.ROOT, "GLUCO_CGM_BYOD")
    if not os.path.isdir(base):
        return {"present": False}
    subs = subdirs(base)
    main = os.environ.get("SPAIN_BYOD_SUB") or next((s for s in subs if s.lower() not in ("archive", "test")), None)
    res = {"present": True, "subs": [(s, len(subdirs(os.path.join(base, s))) if os.access(os.path.join(base, s), os.R_OK) else None) for s in subs],
           "main": main, "people": {}}
    if main:
        for p in subdirs(os.path.join(base, main)):
            try:
                res["people"][p] = byod_person(os.path.join(base, main, p))
            except OSError:
                res["people"][p] = None
    return res


# ---------- app analytics ----------

def read_app():
    base = os.path.join(sc.ROOT, "APP_Analytics")
    files = [f for f in glob.glob(os.path.join(base, "**", "*"), recursive=True) if os.path.isfile(f) and re.search(r"\.(json|jsonl)$", f)]
    names, people_by, week, week_p, hour, plat, per_person = (collections.Counter(), collections.defaultdict(set), collections.Counter(),
                                                             collections.defaultdict(set), collections.Counter(), collections.defaultdict(set), collections.Counter())
    n_ev, undated = 0, 0
    for fp in files:
        if fp.endswith(".jsonl"):
            obj = []
            with open(fp, encoding="utf-8") as f:
                for line in f:
                    try:
                        obj.append(json.loads(line))
                    except ValueError:
                        pass
        else:
            obj = load_json(fp)
        stack = [obj]
        evs = []
        while stack:
            o = sc.unwrap(stack.pop())
            if isinstance(o, list):
                stack += o
            elif isinstance(o, dict):
                if any(k in o for k in ("name", "event", "event_name", "eventName", "event_type", "action")):
                    evs.append(o)
                else:
                    stack += [v for v in o.values() if isinstance(v, (list, dict))]
        for e in evs:
            n_ev += 1
            nm = str(next((e[k] for k in ("event", "event_name", "eventName", "name", "event_type", "action") if e.get(k)), "?"))[:40]
            who = next((str(e[k]) for k in ("participant_id", "participantId", "user_id", "userId", "uid", "distinct_id", "user") if e.get(k)), None)
            props = e.get("properties") if isinstance(e.get("properties"), dict) else {}
            pl = props.get("platform") or e.get("platform") or props.get("os") or e.get("os")
            names[nm] += 1
            if who:
                people_by[nm].add(who)
                per_person[who] += 1
                if pl:
                    plat[str(pl).lower()[:20]].add(who)
            tv = next((e[k] for k in ("timestamp", "time", "created_at", "createdAt", "event_time", "eventTime", "datetime", "date", "ts") if e.get(k)), None)
            t = sc.to_epoch(tv)
            if t is None:
                undated += 1
                continue
            lt = datetime.fromtimestamp(t, MADRID)
            w = lt.date() - timedelta(days=lt.weekday())
            week[w] += 1
            if who:
                week_p[w].add(who)
            hour[lt.hour] += 1
    return {"files": len(files), "events": n_ev, "undated": undated, "names": names, "name_people": {k: len(v) for k, v in people_by.items()},
            "week": week, "week_people": {k: len(v) for k, v in week_p.items()}, "hour": hour,
            "platform": {k: len(v) for k, v in plat.items()}, "per_person": list(per_person.values())}


# ---------- surveys and study records ----------
SKIP_COL = re.compile(r"(^|_)(id|name|surname|email|e_?mail|phone|tel|mrn|nhs|address|postcode|zip|serial|device|imei|birth|dob|"
                      r"comment|comments|note|notes|specify|other_text|free_text|signature|ip)($|_)|participant.?id|record.?id|completed.?at", re.I)
TIME_VAL = re.compile(r"^\d{1,2}:\d\d|^\d{4}-\d\d-\d\d|^\d{1,2}/\d{1,2}/\d{2,4}")
MEASURES = [("phq8", "PHQ-8 (depression)", r"phq.?8", 24, [(4, "Minimal 0-4"), (9, "Mild 5-9"), (14, "Moderate 10-14"), (19, "Moderately severe 15-19"), (24, "Severe 20-24")]),
            ("phq9", "PHQ-9 (depression)", r"phq.?9", 27, [(4, "Minimal 0-4"), (9, "Mild 5-9"), (14, "Moderate 10-14"), (19, "Moderately severe 15-19"), (27, "Severe 20-27")]),
            ("gad7", "GAD-7 (anxiety)", r"gad.?7", 21, [(4, "Minimal 0-4"), (9, "Mild 5-9"), (14, "Moderate 10-14"), (21, "Severe 15-21")])]


def dictionary():
    out = {}
    for f in sorted(glob.glob(os.path.join(sc.CSV_DIR, "*dictionary*.csv"))):
        try:
            rows = read_csv(f)
        except (OSError, PermissionError):
            continue
        cols = list(rows[0]) if rows else []
        pick = lambda pat, bad="^$": next((c for c in cols if re.search(pat, c, re.I) and not re.search(bad, c, re.I)), None)
        name, label, ch = pick(r"variable|field.?name") or (cols[0] if cols else None), pick(r"label|question|text", r"name"), pick(r"choice|option|answer")
        for r in rows:
            v = (r.get(name) or "").strip()
            if v and v not in out:
                choices = {}
                for part in str(r.get(ch) or "").split("|"):
                    if "," in part:
                        a, b = part.split(",", 1)
                        choices[a.strip()] = b.strip()
                out[v] = (" ".join(str(r.get(label) or "").split()), choices)
    return out


def item_summaries(rows, dic):
    """Per column, answer counts (participant-level values never leave this function as rows)."""
    items = []
    for c in (rows[0] if rows else []):
        if SKIP_COL.search(c):
            continue
        vals = [str(r.get(c)).strip() for r in rows if not missing(r.get(c))]
        if not vals or sum(bool(TIME_VAL.search(v)) for v in vals) > .5 * len(vals):
            continue
        label, choices = dic.get(c, ("", {}))
        nums = [sc.num(v) for v in vals]
        distinct = set(vals)
        if choices or len(distinct) <= 12:
            if not choices and len(distinct) > 12:
                continue
            if not choices and sum(n is None for n in nums) and max(len(v) for v in vals) > 40:
                continue
            cnt = collections.Counter(vals)
            order = list(choices) + sorted((v for v in cnt if v not in choices), key=lambda v: (sc.num(v) is None, sc.num(v) or 0, v))
            items.append({"col": c, "label": label, "kind": "cat", "n": len(vals),
                          "answers": [[choices.get(v, v), cnt.get(v, 0)] for v in order]})
        elif sum(n is not None for n in nums) >= .9 * len(vals):
            items.append({"col": c, "label": label, "kind": "num", "n": len(vals), "values": [n for n in nums if n is not None]})
    return items


def read_surveys(ids):
    dic = dictionary()
    out = []
    for f in sorted(glob.glob(os.path.join(sc.CSV_DIR, "*.csv"))):
        b = os.path.basename(f)
        if re.search(r"dictionary", b, re.I):
            continue
        grp = "Partners" if re.search(r"partner|supporter", b, re.I) else "Study records" if re.search(r"study", b, re.I) else \
            "Participants" if re.search(r"pregnant|participant", b, re.I) else "Other"
        m = re.search(r"(\d+)\+\d_to_(\d+)\+\d", b)
        pp = re.search(r"(\d+)_(weeks|months)_postpartum", b, re.I)
        if m:
            label, order = "%s+0 to %s+6 weeks" % (m.group(1), m.group(2)), int(m.group(1))
        elif pp:
            label, order = "%s %s postpartum" % (pp.group(1), pp.group(2).lower()), 100 + int(pp.group(1)) * (4 if "month" in pp.group(2).lower() else 1)
        else:
            label, order = re.sub(r"[_-]+", " ", b[:-4]), 200
        try:
            rows = read_csv(f)
        except (OSError, PermissionError):
            out.append({"group": grp, "label": label, "order": order, "rows": None})
            continue
        s = {"group": grp, "label": label, "order": order, "rows": len(rows), "cols": len(rows[0]) if rows else 0,
             "items": item_summaries(rows, dic), "linked": len(sc.link(rows, ids)) if grp != "Partners" and rows else None, "scores": {}}
        for key, lab, pat, hi, bands in MEASURES:
            cands = sorted((c for c in (rows[0] if rows else []) if re.search(pat, c, re.I) or re.search(pat, dic.get(c, ("", {}))[0], re.I)),
                           key=lambda c: (not re.search(r"score|total|sum", c + dic.get(c, ("", {}))[0], re.I), len(c)))
            for c in cands:
                v = [sc.num(r.get(c)) for r in rows if not missing(r.get(c))]
                if v and sum(x is not None and 0 <= x <= hi for x in v) >= .9 * len(v) and len(set(v)) > 1:
                    s["scores"][key] = (c, [x for x in v if x is not None])
                    break
        if grp == "Study records" and rows:
            ec = next((c for c in rows[0] if re.search(r"creation", c, re.I)), None) or date_col(rows)
            s["enrol"] = [day(r.get(ec)) for r in rows if ec and day(r.get(ec))]
            s["enrol_col"] = ec
            s["linked_dates"] = {p: day(r.get(ec)) for p, r in sc.link(rows, ids).items()} if ec else {}
        out.append(s)
    return out, len(dic)


def read_all():
    t0 = time.time()
    base = sc.garmin_dir()
    folders = subdirs(base) if base else []
    people = {}
    with ProcessPoolExecutor(WORKERS) as ex:
        for i, (p, r) in enumerate(ex.map(one, [(base, p) for p in folders], chunksize=1), 1):
            people[p] = r
            if i % 10 == 0:
                sys.stderr.write("  Garmin: %d of %d folders (%.0f s)\n" % (i, len(folders), time.time() - t0))
    opened = [p for p, r in people.items() if r is not None]
    anchor, anchor_note = sc.gestation_anchor(opened)
    sys.stderr.write("  surveys, partners, app (%.0f s)\n" % (time.time() - t0))
    surveys, n_dic = read_surveys(opened)
    root_dirs = [(dn, os.access(os.path.join(sc.ROOT, dn), os.R_OK | os.X_OK)) for dn in subdirs(sc.ROOT)]
    return dict(read_date=TODAY, folders=folders, people=people, anchor=anchor, anchor_note=anchor_note, surveys=surveys, n_dic=n_dic,
                byod=read_byod(), app=read_app(), root_dirs=root_dirs, sdk_mode=SDK_MODE, sdk_sample=SDK_SAMPLE, secs=time.time() - t0)


# ---------- aggregates (everything below this line is what the page sees) ----------

def cnt(n):
    return n if n >= MIN_N else None


def r3(x):
    if x is None:
        return None
    if x == 0:
        return 0
    return round(x, max(0, 2 - int(math.floor(math.log10(abs(x))))))


def stat(vals):
    v = sorted(x for x in vals if x is not None)
    if len(v) < MIN_N:
        return [None, None, None, None]
    if len(v) < MIN_SUMMARY:
        return [len(v), None, None, None]
    return [len(v), r3(pct(v, .5)), r3(pct(v, .25)), r3(pct(v, .75))]


def monday(d0):
    return d0 - timedelta(days=d0.weekday())


def by_week(per_person, key, ok=lambda d0: True):
    """per_person: {p: {date: value}} -> [[week, n, median, p25, p75]] of person-week means."""
    acc = collections.defaultdict(list)
    for p, dv in per_person.items():
        pw = collections.defaultdict(list)
        for d0, v in dv.items():
            if ok(d0):
                k = key(p, d0)
                if k is not None:
                    pw[k].append(v)
        for k, v in pw.items():
            acc[k].append(sum(v) / len(v))
    return [[k] + stat(v) for k, v in sorted(acc.items())]


def hist(vals, bins=12):
    v = sorted(x for x in vals if x is not None)
    if len(v) < MIN_N:
        return None
    lo, hi = pct(v, .05), pct(v, .95)
    if hi <= lo:
        return {"edges": [r3(lo), r3(lo + 1)], "counts": [cnt(len(v))]}
    step = (hi - lo) / bins
    mag = 10 ** math.floor(math.log10(step))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= step)
    lo = math.floor(lo / step) * step
    n = int(math.ceil((hi - lo) / step)) or 1
    counts = [0] * n
    for x in v:  # values outside the 5th-95th range go into the end bins
        counts[min(n - 1, max(0, int((x - lo) // step)))] += 1
    return {"edges": [r3(lo + i * step) for i in range(n + 1)], "counts": [cnt(c) for c in counts], "open_ends": True}


def hours_of(per_person_hours):
    acc = [[] for _ in range(24)]
    for hs in per_person_hours:
        for h, v in enumerate(hs or []):
            if v is not None:
                acc[h].append(v)
    return [[h] + stat(a) for h, a in enumerate(acc)]


def label_of(k):
    base = k.split(".")[-1] if not k.startswith("sleepScores") else k.replace("sleepScores.", "sleep score ").replace(".value", "")
    unit = ""
    for suf, u in (("DurationInSeconds", "min"), ("InSeconds", "min"), ("InMeters", "km"), ("InGrams", "kg"), ("InBeatsPerMinute", "bpm"),
                   ("InPercent", "%"), ("Celsius", "°C")):
        if suf in base:
            base, unit = base.replace(suf, " " + suf.replace("InSeconds", "").replace("In", "").replace("Celsius", "").strip()), u
            break
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", base).replace("_", " ").replace("Duration", "duration").strip()
    words = re.sub(r"\s+", " ", words.replace(" Beats Per Minute", "").replace(" Meters", "").replace(" Grams", "").replace(" Percent", ""))
    words = words[:1].upper() + words[1:].lower()
    words = (words.replace("Spo2", "SpO2").replace("spo2", "SpO2").replace("Hrv", "HRV").replace("hrv", "HRV").replace("rmssd", "RMSSD")
             .replace("Bmi", "BMI").replace("Vo2 max", "VO2 max").replace("bbi", "BBI").replace(" sleep ", " sleep "))
    if k in NAMES:
        return NAMES[k]
    if k == "records":
        return "Records per day", "records"
    if k == "hours asleep":
        return "Hours asleep (deep + light + REM)", "h"
    if "spo2" in k.lower() and not unit:
        unit = "%"
    return words, unit


NAMES = {"timeOffsetHeartRateSamples (mean)": ("Heart rate, all samples (mean)", "bpm"), "timeOffsetStressLevelValues (mean)": ("Stress level (mean)", ""),
         "timeOffsetBodyBatteryValues (mean)": ("Body Battery (mean)", ""), "timeOffsetEpochToBreaths (mean)": ("Breaths per minute (mean)", "brpm"),
         "timeOffsetSpo2Values (mean)": ("SpO2 (mean)", "%"), "hrvValues (mean)": ("HRV through the night (mean)", "ms"),
         "timeOffsetSleepSpo2 (mean)": ("SpO2 during sleep (mean)", "%"), "timeOffsetSleepRespiration (mean)": ("Breathing rate during sleep (mean)", "brpm"),
         "lastNightAvg": ("HRV, last-night average", "ms"), "lastNight5MinHigh": ("HRV, 5-minute high", "ms"), "avgDeviationCelsius": ("Skin temperature deviation", "°C"),
         "remSleepInSeconds": ("REM sleep", "min"), "met": ("MET", ""), "sleepScores.overall.value": ("Sleep score, overall", ""), "vo2Max": ("VO2 max", ""),
         "bodyBatteryChargedValue": ("Body Battery charged", ""), "bodyBatteryDrainedValue": ("Body Battery drained", ""), "bmi": ("BMI", ""),
         "bodyFatInPercent": ("Body fat", "%"), "systolic": ("Systolic blood pressure", "mmHg"), "diastolic": ("Diastolic blood pressure", "mmHg"),
         "pulse": ("Pulse", "bpm"), "heart_rate average": ("Heart rate average", "bpm"), "spo2 average": ("SpO2 average", "%"),
         "respiration average": ("Respiration average", "brpm"), "rmssd_hrv average": ("HRV (RMSSD) average", "ms"), "stress average": ("Stress average", "")}
DEFAULT_FIELD = {"dailies": "steps", "usermetrics": "vo2Max", "epochs": "steps", "stressdetails": "timeOffsetStressLevelValues (mean)",
                 "alldayrespiration": "timeOffsetEpochToBreaths (mean)", "pulseox": "timeOffsetSpo2Values (mean)", "hrv": "lastNightAvg",
                 "skintemp": "avgDeviationCelsius", "sleeps": "hours asleep", "activities": "durationInSeconds", "bodycomps": "weightInGrams",
                 "bloodpressures": "systolic", "moveiqactivities": "durationInSeconds", "healthsnapshot": "heart_rate average"}


def measure_source(sid, tab, label, per_person, anchor, denom, about, cats=None, hours=None, extra_cov=None, default=None, cal_ok=None):
    """per_person: {p: {field: {date: value}}}; hours: {p: {field: [24]}}. Returns the source dict for the page."""
    fields = sorted({f for fv in per_person.values() for f in fv}, key=lambda f: (f == "records", label_of(f)[0]))
    people_any = [p for p, fv in per_person.items() if any(fv.values())]
    last_ok = (read_date - timedelta(days=2))
    cur_week = monday(read_date - timedelta(days=2))
    out_fields = []
    for f in fields:
        pp = {p: fv[f] for p, fv in per_person.items() if fv.get(f)}
        if len(pp) < MIN_N:
            out_fields.append({"key": f, "label": label_of(f)[0], "unit": label_of(f)[1], "people": None})
            continue
        ga = by_week({p: v for p, v in pp.items() if p in anchor}, lambda p, d0: (lambda w: w if 4 <= w <= 44 else None)(sc.ga_week(anchor[p], d0)),
                     lambda d0: d0 <= last_ok)
        cal = by_week(pp, lambda p, d0: monday(d0).isoformat(), lambda d0: monday(d0) < cur_week)
        means = [sum(v.values()) / len(v) for v in pp.values()]
        hrs = hours_of([hours[p][f] for p in pp if hours and f in hours.get(p, {})]) if hours else None
        if hrs and not any(x[2] is not None for x in hrs):
            hrs = None
        out_fields.append({"key": f, "label": label_of(f)[0], "unit": label_of(f)[1], "people": len(pp), "overall": stat(means),
                           "ga": ga if any(x[2] is not None for x in ga) else None, "cal": cal if any(x[2] is not None for x in cal) else None,
                           "hour": hrs, "dist": hist(means)})
    # people sending data per calendar week, days with data per person
    wk = collections.defaultdict(set)
    days_pp = []
    for p, fv in per_person.items():
        ds = {d0 for v in fv.values() for d0 in v}
        if ds:
            days_pp.append(len(ds))
        for d0 in ds:
            if monday(d0) < cur_week:
                wk[monday(d0)].add(p)
    cov = [[w.isoformat(), cnt(len(ps))] for w, ps in sorted(wk.items())]
    gaw = collections.defaultdict(set)
    for p, fv in per_person.items():
        if p in anchor:
            for d0 in {d0 for v in fv.values() for d0 in v}:
                w = sc.ga_week(anchor[p], d0)
                if 4 <= w <= 44 and d0 <= last_ok:
                    gaw[w].add(p)
    cats_out = []
    for k, rows in sorted((cats or {}).items()):
        cats_out.append({"key": k, "label": label_of(k)[0], "rows": sorted(([v, cnt(len(ps)), cnt(n)] for v, (ps, n) in rows.items()), key=lambda r: -(r[2] or 0))})
    src = {"id": sid, "tab": tab, "label": label, "people": cnt(len(people_any)), "of": denom, "about": about, "fields": out_fields,
           "cov_cal": cov, "cov_ga": [[w, cnt(len(ps))] for w, ps in sorted(gaw.items())], "days": stat(days_pp), "cats": cats_out,
           "default": default if default in fields else next((f for f in fields if f != "records"), fields[0] if fields else None)}
    src.update(extra_cov or {})
    return src


ABOUT = {
    "dailies": "One Garmin daily summary per day: steps, distance, heart rate (resting, average, min, max), stress, Body Battery, intensity minutes. "
               "Values are processed by Garmin. A later push for the same date replaces the earlier one.",
    "usermetrics": "Garmin user metrics (VO2 max, fitness age), usually updated about once a week.",
    "epochs": "15-minute activity records: steps, distance, MET, motion intensity, activity type. Per day, steps and distance are summed; "
              "MET and intensity are averaged. Records per day shows how much of the day was recorded (96 = whole day).",
    "stressdetails": "Stress level (0-100) and Body Battery values through the day. Garmin marks no reading as -1 or -2: those are left out of hourly values.",
    "alldayrespiration": "Breaths per minute through the day and night.",
    "pulseox": "SpO2 values, mostly at night (all-day SpO2 only if switched on). On-demand spot checks are in the same records.",
    "hrv": "Overnight heart rate variability: last-night average, 5-minute high, and values through the night (ms).",
    "skintemp": "Overnight skin temperature, as the deviation from the person's own baseline (°C).",
    "sleeps": "Garmin sleep records: stages (deep, light, REM, awake), sleep score, SpO2 and respiration during sleep. "
              "The date is Garmin's calendarDate for the sleep (the day of waking).",
    "activities": "Recorded workouts (started on the watch). Per day, duration and distance are summed.",
    "activitydetails": "The same workouts with their sample streams (heart rate, pace). The summary of each workout is used here.",
    "activityfiles": "Notices of workout files (FIT) that can be downloaded. No values, only counts.",
    "moveiqactivities": "Activities the watch detected by itself (walking, running, cycling), not started by the participant.",
    "manuallyupdatedactivities": "Workouts that the participant edited in Garmin Connect after recording.",
    "bodycomps": "Body composition entries (weight, BMI, body fat), entered by hand or from a smart scale.",
    "mct": "Menstrual cycle and pregnancy tracking entries from Garmin Connect. Very few people.",
    "healthsnapshot": "2-minute health snapshot sessions started by the participant: heart rate, stress, SpO2, respiration, HRV averages.",
    "bloodpressures": "Blood pressure readings entered or synced into Garmin Connect.",
}


def build(D):
    global read_date
    read_date = D["read_date"]
    people, anchor = D["people"], D["anchor"]
    opened = {p: r for p, r in people.items() if r is not None}
    n_open = len(opened)
    sources = []
    # Garmin API
    for typ, tab, label in API:
        pp, hrs, cats = {}, {}, collections.defaultdict(lambda: collections.defaultdict(lambda: [set(), 0]))
        files = []
        for p, r in opened.items():
            a = r["api"].get(typ)
            if not a:
                continue
            pp[p] = a["day"]
            hrs[p] = a["hour"]
            files.append(a["files"])
            for (k, v), n in a["cats"].items():
                c = cats[k][v]
                c[0].add(p)
                c[1] += n
        cats = {k: {v: (ps, n) for v, (ps, n) in vs.items()} for k, vs in cats.items()}
        src = measure_source(typ, tab, label, pp, anchor, n_open, ABOUT.get(typ, ""), cats, hrs, default=DEFAULT_FIELD.get(typ))
        src["group"] = "Garmin Health API"
        src["folder"] = "api/" + typ
        src["files"] = stat(files)
        sources.append(src)
    # Garmin SDK
    sdk_people = [r for r in opened.values() if r["sdk"]]
    for sig in SIGNALS:
        have = {p: r["sdk"][sig] for p, r in opened.items() if r["sdk"].get(sig)}
        fields = []
        if have:
            vals_pp = [x["vals"] for x in have.values() if x["vals"]]
            med_pp = [sorted(v)[len(v) // 2] for v in vals_pp]
            fields.append({"key": "value", "label": "Sampled value (median per person)", "unit": "", "people": cnt(len(med_pp)) if med_pp else None,
                           "overall": stat(med_pp), "dist": hist(med_pp) if len(med_pp) >= MIN_N else None,
                           "hour": hours_of([x["hour"] for x in have.values() if x["hour"]]) if len(vals_pp) >= MIN_N else None, "ga": None, "cal": None})
            fields.append({"key": "files", "label": "Files per person", "unit": "files", "people": cnt(len(have)), "overall": stat([x["files"] for x in have.values()]),
                           "dist": hist([x["files"] for x in have.values()]), "hour": None, "ga": None, "cal": None})
            if D.get("sdk_mode") == "stat":
                fields.append({"key": "mb", "label": "Data per person", "unit": "MB", "people": cnt(len(have)), "overall": stat([x["bytes"] / 1e6 for x in have.values()]),
                               "dist": hist([x["bytes"] / 1e6 for x in have.values()]), "hour": None, "ga": None, "cal": None})
            fields.append({"key": "recs", "label": "Records per sampled file", "unit": "records", "people": cnt(len(vals_pp)),
                           "overall": stat([sorted(x["per_file"])[len(x["per_file"]) // 2] for x in have.values() if x["per_file"]]),
                           "dist": hist([sorted(x["per_file"])[len(x["per_file"]) // 2] for x in have.values() if x["per_file"]]), "hour": None, "ga": None, "cal": None})
        wk = collections.defaultdict(set)
        for p, x in have.items():
            for d0 in x["arrive"]:
                if monday(d0) < monday(read_date):
                    wk[monday(d0)].add(p)
        sources.append({"id": "sdk_" + sig, "tab": "sdk", "group": "Garmin SDK", "label": SIG_LABEL[sig], "folder": "garmin/*_%s.json" % sig,
                        "people": cnt(len(have)), "of": n_open, "fields": [f for f in fields if f["people"]], "cats": [], "default": "value" if fields and fields[0]["people"] else "files",
                        "cov_cal": [[w.isoformat(), cnt(len(ps))] for w, ps in sorted(wk.items())], "cov_ga": [], "days": None,
                        "about": "Raw signal files from the Garmin SDK. File counts use every file name. Values come from %d evenly spaced files per person, "
                                 "so they show what the signal looks like, not totals. Times are converted to Madrid time. %s"
                                 % (D.get("sdk_sample", 0), "People sending by week uses the date each file reached the TRE." if D.get("sdk_mode") == "stat"
                                    else "File dates are not read (run with EXPLORE_SDK=stat for arrival weeks).")})
    # partner phone data
    by = D["byod"]
    partners = {p: v for p, v in by.get("people", {}).items() if v is not None}
    for typ in sorted({t for v in partners.values() for t in v}, key=lambda t: -sum(t in v for v in partners.values())):
        pp = {p: {"value": v[typ]["day"]} for p, v in partners.items() if typ in v and v[typ]["day"]}
        hrs = {p: {"value": v[typ]["hour"]} for p, v in partners.items() if typ in v}
        lab = BYOD_LABEL.get(typ, re.sub(r"([a-z])([A-Z])", r"\1 \2", typ))
        src = measure_source("byod_" + typ, "partners", lab, pp, {}, len(partners),
                             "Partner phone health-app data (%s), from the %s folder. Per day, counts (steps, exercise) are summed and readings "
                             "(heart rate, walking speed) are averaged. Sleep = hours asleep per night (night = 18:00 to 18:00)."
                             % ("Apple Health" if typ in ("StepCount", "SleepAnalysis") or typ.startswith(("Apple", "Walking")) else "Health Connect or Apple Health", by.get("main")),
                             hours=None if re.search(r"sleep", typ, re.I) else hrs)
        for f in src["fields"]:
            f["label"] = "Hours asleep per night" if re.search(r"sleep", typ, re.I) else ("Daily total" if BYOD_SUM.search(typ) else "Daily average")
            f["unit"] = "h" if re.search(r"sleep", typ, re.I) else ""
        src["people"] = cnt(sum(typ in v for v in partners.values()))
        src["files"] = stat([v[typ]["files"] for v in partners.values() if typ in v])
        src["group"] = "Partner phone data"
        src["folder"] = "GLUCO_CGM_BYOD/%s/*/%s.json" % (by.get("main"), typ)
        sources.append(src)
    # surveys
    surveys = []
    for s in sorted(D["surveys"], key=lambda s: (s["group"], s["order"])):
        items = []
        for it in s.get("items") or []:
            if it["n"] < MIN_N:
                continue
            if it["kind"] == "cat":
                items.append({"col": it["col"], "label": it["label"], "kind": "cat", "n": it["n"], "answers": [[a, cnt(n)] for a, n in it["answers"]]})
            else:
                items.append({"col": it["col"], "label": it["label"], "kind": "num", "n": it["n"], "overall": stat(it["values"]), "dist": hist(it["values"])})
        scores = []
        for key, lab, _, _, bands in MEASURES:
            if key in s.get("scores", {}):
                col, v = s["scores"][key]
                rows, lo = [], -1
                for up, bl in bands:
                    rows.append([bl, cnt(sum(lo < x <= up for x in v))])
                    lo = up
                scores.append({"key": key, "label": lab, "col": col, "n": cnt(len(v)), "bands": rows})
        surveys.append({"group": s["group"], "label": s["label"], "order": s["order"], "rows": None if s["rows"] is None else s["rows"],
                        "rows_show": None if s["rows"] is None else cnt(s["rows"]) if s["rows"] else 0, "cols": s.get("cols"),
                        "linked": None if s.get("linked") is None else cnt(s["linked"]), "items": items, "scores": scores})
    study = next((s for s in D["surveys"] if s["group"] == "Study records" and s.get("enrol")), None)
    enrol = None
    if study:
        ew = collections.Counter(d0.replace(day=1) for d0 in study["enrol"])
        cum, cum_rows = 0, []
        for m, n in sorted(ew.items()):
            cum += n
            cum_rows.append([m.isoformat(), cnt(n), cnt(cum)])
        ga_en = [sc.ga_week(anchor[p], d0) for p, d0 in study.get("linked_dates", {}).items() if p in anchor and d0]
        enrol = {"month": cum_rows, "total": cnt(len(study["enrol"])), "ga": hist([g for g in ga_en if 4 <= g <= 42], bins=10), "col": study.get("enrol_col")}
    for s in surveys:
        for it in s["items"]:
            it.pop("values", None)
    # overview: folder access, last data received
    access = collections.Counter()
    for p, r in people.items():
        access["Locked" if r is None else "Open: API and SDK" if r["api_dir"] and r["sdk_dir"] else "Open: API only" if r["api_dir"]
               else "Open: SDK only" if r["sdk_dir"] else "Open: neither"] += 1
    since = collections.Counter()
    any_api = 0
    for r in opened.values():
        ds = [d0 for a in r["api"].values() for v in a["day"].values() for d0 in v]
        if ds:
            any_api += 1
            g = (read_date - max(ds)).days
            since["0-2 days" if g <= 2 else "3-7 days" if g <= 7 else "8-14 days" if g <= 14 else "15-30 days" if g <= 30 else "over 30 days"] += 1
    app = D["app"]
    appd = {"files": app["files"], "events": cnt(app["events"]), "people": cnt(len(app["per_person"])),
            "names": sorted(([k, cnt(n), cnt(app["name_people"].get(k, 0))] for k, n in app["names"].items()), key=lambda r: -(r[1] or 0)),
            "week": [[w.isoformat(), cnt(n), cnt(app["week_people"].get(w, 0))] for w, n in sorted(app["week"].items()) if w < monday(read_date)],
            "hour": [[h, cnt(app["hour"].get(h, 0))] for h in range(24)], "platform": [[k, cnt(n)] for k, n in sorted(app["platform"].items())],
            "per_person": stat(app["per_person"]), "per_person_dist": hist(app["per_person"])}
    n_part = len([s for s in D["surveys"] if s["group"] == "Participants"])
    meta = {"read_date": str(read_date), "folders": len(D["folders"]), "open": n_open, "locked": cnt(len(D["folders"]) - n_open) if len(D["folders"]) - n_open else 0,
            "any_api": cnt(any_api), "anchor": cnt(len([p for p in anchor if p in opened])), "anchor_note": D["anchor_note"],
            "partners": cnt(len(partners)) if partners else 0, "byod_subs": [[s, cnt(n) if n is not None else None] for s, n in by.get("subs", [])],
            "byod_main": by.get("main"), "dictionary": D.get("n_dic"), "root": [[dn, ok] for dn, ok in D["root_dirs"]],
            "api_other": sorted({t for r in opened.values() for t in r["api_other"]}), "sdk_mode": D.get("sdk_mode"), "sdk_sample": D.get("sdk_sample"),
            "min_n": MIN_N, "min_summary": MIN_SUMMARY, "made_up": os.environ.get("EXPLORE_MADE_UP") == "1", "read_secs": round(D.get("secs") or 0),
            "survey_windows": n_part, "built": datetime.now().strftime("%Y-%m-%d %H:%M")}
    return {"meta": meta, "sources": sources, "surveys": surveys, "enrol": enrol, "app": appd,
            "access": [[k, cnt(access.get(k, 0)) if access.get(k) else 0] for k in ("Open: API and SDK", "Open: API only", "Open: SDK only", "Open: neither", "Locked")],
            "since": [[k, cnt(since.get(k, 0)) if since.get(k) else 0] for k in ("0-2 days", "3-7 days", "8-14 days", "15-30 days", "over 30 days")]}


def check_no_ids(blob, D):
    """Stop if a folder name or survey ID ends up in the page."""
    ids = set(D["folders"]) | {p for v in [D["byod"].get("people", {})] for p in v}
    hits = [i for i in ids if i and len(i) >= 4 and i in blob]
    if hits:
        raise SystemExit("stopped: %d IDs would appear in the page; nothing written" % len(hits))


def main():
    os.makedirs(OUT, exist_ok=True)
    if os.environ.get("EXPLORE_CACHE") == "1" and os.path.exists(CACHE):
        with open(CACHE, "rb") as f:
            D = pickle.load(f)
        sys.stderr.write("  rebuilt from the read of %s (no data read)\n" % D["read_date"])
    else:
        D = read_all()
        with open(CACHE, "wb") as f:
            pickle.dump(D, f)
        os.chmod(CACHE, 0o600)
    data = build(D)
    blob = json.dumps(data, separators=(",", ":"), default=str).replace("</", "<\\/")
    check_no_ids(blob, D)
    with open(os.path.join(HERE, "spain_explore_page.html"), encoding="utf-8") as f:
        page = f.read().replace("/*__DATA__*/null", blob)
    for name in ("explore_%s.html" % D["read_date"], "latest.html"):
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
            f.write(page)
    sys.stderr.write("  wrote %s (%d KB)\n" % (os.path.join(OUT, "latest.html"), len(page) // 1024))


if __name__ == "__main__":
    main()
