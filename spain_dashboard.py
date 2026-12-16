"""Spain (GLUCO_CGM) dashboard, version 1: one static HTML page with the EDA tables and charts, rebuilt in one run.

Aggregates only: counts under 5 show as "<5" and their bars and points are left out. No IDs, no per-person rows.
Per-person views (like spain_completeness.py) stay separate.

Definitions (change with environment variables; the page prints the values used):
  DASH_VALID_DAY_H    valid day = Garmin daily summary with heart-rate samples in at least this many clock hours (default 10)
  DASH_VALID_NIGHT_H  valid night = Garmin sleep record with sleep stages and at least this many hours asleep (default 4)
  DASH_READY_NIGHTS   ready for analysis = first survey + at least this many valid nights ... (default 5)
  DASH_READY_DAYS     ... in this many days from the first survey date (default 14)
  DASH_SDK=0          skip SDK presence (saves about 5 minutes)
  DASH_CACHE=1        rebuild the page from the last full read (seconds): for layout or definition changes.
                      The cache (~/spain_figs/dashboard/.cache.pkl) is PARTICIPANT-LEVEL: it stays in the TRE.

Writes ~/spain_figs/dashboard/dashboard_<date>.html, latest.html and last_run.json (totals for "change since last run").
Run in the TRE: python3 spain_dashboard.py && xdg-open ~/spain_figs/dashboard/latest.html
"""
import os, re, sys, json, glob, time, pickle, statistics, collections
from datetime import datetime, date, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from html import escape
from common import subdirs, load_json, read_csv, day, date_col, missing, MIN_N, MIN_SUMMARY
from dash_ui import small, show, pct_txt, hbars, lines, tbl, legend, hero, stepchart, countbars, timeline, glance, Page
import spain_common as sc

VALID_DAY_H = float(os.environ.get("DASH_VALID_DAY_H", 10))
VALID_NIGHT_H = float(os.environ.get("DASH_VALID_NIGHT_H", 4))
READY_NIGHTS = int(os.environ.get("DASH_READY_NIGHTS", 5))
READY_DAYS = int(os.environ.get("DASH_READY_DAYS", 14))
SDK = os.environ.get("DASH_SDK", "1") != "0"
USE_CACHE = os.environ.get("DASH_CACHE", "0") == "1"
WORKERS = 24
OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "dashboard")
os.makedirs(OUT, exist_ok=True)
TODAY = datetime.now(timezone.utc).date()
SDK_SIG = re.compile(r"_([A-Za-z][A-Za-z0-9]*)\.json$")
SIGNALS = ["accelerometer", "actigraphy", "bbi", "enhancedBbi", "gyroscope", "heartRate", "respiration",
           "skinTemperature", "spo2", "steps", "stress", "wristStatus", "zeroCrossing"]
WINDOWS = [(9, 15, "9+0 to 15+6"), (24, 30, "24+0 to 30+6"), (33, 40, "33+0 to 40+6")]
t_start = time.time()


# ---------- reading one person folder ----------

def summaries(obj, depth=0):
    """Garmin summary records (dicts with calendarDate) anywhere in a push file."""
    if depth > 6:
        return []
    if isinstance(obj, str) and obj[:1] in "[{":
        try:
            obj = json.loads(obj)
        except ValueError:
            return []
    if isinstance(obj, list):
        return [r for x in obj for r in summaries(x, depth + 1)]
    if isinstance(obj, dict):
        if "calendarDate" in obj:
            return [obj]
        return [r for v in obj.values() if isinstance(v, (list, dict, str)) for r in summaries(v, depth + 1)]
    return []


def files_in(d):
    out = []
    for root, _, fs in os.walk(d):
        out += [os.path.join(root, f) for f in fs if f.endswith(".json")]
    return out


def has_json(d):
    for _, _, fs in os.walk(d):
        if any(f.endswith(".json") for f in fs):
            return True
    return False


def sdk_signals(person_dir):
    seen = set()
    for s in sc.SDK_DIRS:
        stack = [os.path.join(person_dir, s)]
        while stack:
            try:
                with os.scandir(stack.pop()) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            m = SDK_SIG.search(e.name)
                            if m and m.group(1) in SIGNALS:
                                seen.add(m.group(1))
            except OSError:
                continue
            if len(seen) == len(SIGNALS):
                return seen
    return seen


def one(p):
    d = os.path.join(BASE, p)
    try:
        names = os.listdir(d)
    except OSError:
        return p, None
    r = {"api": "api" in names, "sdk_dir": any(s in names for s in sc.SDK_DIRS), "types": set(), "signals": set(),
         "day_h": {}, "night_h": {}, "night_spo2": {}, "act": {}, "night_x": {}, "hr_map": 0, "daily_recs": 0}
    api = os.path.join(d, "api")
    if r["api"]:
        try:
            for t in os.listdir(api):
                if not t.endswith("_json") and has_json(os.path.join(api, t)):
                    r["types"].add(t)
        except OSError:
            pass
        # valid days: clock hours with heart-rate samples (later pushes for the same date replace earlier ones)
        hours = {}
        for fp in sorted(files_in(os.path.join(api, "dailies")), key=lambda f: (len(os.path.basename(f)), os.path.basename(f))):
            for rec in summaries(load_json(fp)):
                dd = day(rec.get("calendarDate"))
                if not dd:
                    continue
                r["daily_recs"] += 1
                g_ = lambda k: rec.get(k) or 0
                r["act"][dd] = (rec.get("steps"), (g_("moderateIntensityDurationInSeconds") + g_("vigorousIntensityDurationInSeconds")) / 60,
                                g_("distanceInMeters") / 1000)  # later pushes for the same date replace earlier ones
                hr = rec.get("timeOffsetHeartRateSamples")
                if isinstance(hr, dict) and hr:
                    r["hr_map"] += 1
                    hours[dd] = len({int(o) // 3600 for o in hr if str(o).lstrip("-").isdigit()})
                else:
                    hours.setdefault(dd, 0)
        r["day_h"] = hours
        # valid nights: staged sleep with enough hours asleep
        for rec in sc.api_sleeps(d):
            try:
                n = sc.night_from_api(rec)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            g = lambda k: rec.get(k) or 0
            staged = g("deepSleepDurationInSeconds") + g("lightSleepDurationInSeconds") + g("remSleepInSeconds") > 0
            h = n["tst_h"] if staged else 0
            if staged and h >= r["night_h"].get(n["night"], 0):
                lv = n["levels"] if isinstance(n["levels"], dict) else {}
                r["night_x"][n["night"]] = {"deep": g("deepSleepDurationInSeconds") / 3600, "light": g("lightSleepDurationInSeconds") / 3600,
                                            "rem": g("remSleepInSeconds") / 3600, "awake": g("awakeDurationInSeconds") / 3600,
                                            "onset": ((n["t0"] + n["off"]) % 86400) / 3600, "wake": ((n["t1"] + n["off"]) % 86400) / 3600,
                                            "wakings": len(lv.get("awake") or [])}
            r["night_h"][n["night"]] = max(r["night_h"].get(n["night"], 0), h)
            ok2 = bool(sc.spo2_night(n["api_spo2"], n["span_h"]).get("adequate"))
            r["night_spo2"][n["night"]] = r["night_spo2"].get(n["night"], False) or ok2
    if SDK and r["sdk_dir"]:
        r["signals"] = sdk_signals(d)
    return p, r


MEASURES = [  # key, label, pattern on column name or dictionary label, valid range, bands (upper bound, label)
    ("phq8", "PHQ-8 (depression)", r"phq.?8", (0, 24), [(4, "minimal 0-4"), (9, "mild 5-9"), (14, "moderate 10-14"), (19, "moderately severe 15-19"), (24, "severe 20-24")]),
    ("gad7", "GAD-7 (anxiety)", r"gad.?7", (0, 21), [(4, "minimal 0-4"), (9, "mild 5-9"), (14, "moderate 10-14"), (21, "severe 15-21")]),
    ("sleepq", "Sleep quality (self-reported)", r"sleep.?qual|quality.{0,12}sleep|calidad.{0,8}sue", (0, 10), None),
    ("sleeph", "Usual hours of sleep (self-reported)", r"hours.{0,20}sleep|sleep.{0,10}hours|horas.{0,12}(dorm|sue)", (2, 14), None),
]


def survey_dictionary():
    """Variable name -> (label, choices) from every *dictionary*.csv in Survey/_csv."""
    out = {}
    for f in sorted(glob.glob(os.path.join(sc.CSV_DIR, "*dictionary*.csv"))):
        try:
            drows = read_csv(f)
        except (OSError, PermissionError):
            continue
        cols = list(drows[0]) if drows else []
        pick = lambda pat, bad="^$": next((c for c in cols if re.search(pat, c, re.I) and not re.search(bad, c, re.I)), None)
        name, label, choices = pick(r"variable|field.?name") or (cols[0] if cols else None), pick(r"label|question|text", r"name"), pick(r"choice|option|answer")
        for r in drows:
            v = (r.get(name) or "").strip()
            if v and v not in out:
                out[v] = (" ".join(str(r.get(label) or "").split()), str(r.get(choices) or "") if choices else "")
    return out


def find_measures(rows, dic):
    """{measure key: column} for one survey table. Scores prefer columns named like score/total; values must be in range."""
    found = {}
    for key, _, pat, (lo, hi), _ in MEASURES:
        cands = [c for c in rows[0] if re.search(pat, c, re.I) or re.search(pat, dic.get(c, ("", ""))[0], re.I)]
        cands.sort(key=lambda c: (not re.search(r"score|total|sum|puntu", c + dic.get(c, ("", ""))[0], re.I), len(c)))
        for c in cands:
            vals = [sc.num(r.get(c)) for r in rows if not missing(r.get(c))]
            if vals and sum(v is not None and lo <= v <= hi for v in vals) >= .9 * len(vals) and len(set(vals)) > 1:
                found[key] = c
                break
    return found


CACHE = os.path.join(OUT, ".cache.pkl")
last_path = os.path.join(OUT, "last_run.json")
BASE = sc.garmin_dir()


def read_all():
    folders = subdirs(BASE)
    people = {}
    with ThreadPoolExecutor(WORKERS) as ex:
        for i, (p, r) in enumerate(ex.map(one, folders), 1):
            people[p] = r
            if i % 20 == 0:
                sys.stderr.write("  %d of %d folders (%.0f s)\n" % (i, len(folders), time.time() - t_start))
    opened = {p: r for p, r in people.items() if r is not None}
    monday = lambda d0: d0 - timedelta(days=d0.weekday())
    try:
        srows = read_csv(sc.study_file()) if sc.study_file() else []
    except (OSError, PermissionError):
        srows = []
    n_study = len(srows)
    enrol_week, study_groups = collections.Counter(), {}
    if srows:
        ec = next((c for c in srows[0] if re.search(r"creation", c, re.I)), None) or date_col(srows)
        for row in srows:
            d0 = day(row.get(ec)) if ec else None
            if d0:
                enrol_week[monday(d0)] += 1
        linked = sc.link(srows, list(opened))
        for c in srows[0]:  # set-up fields that can group people: named explicitly, 2-4 values (participant-level, cache only)
            if re.search(r"oedema|edema|wrist|strap", c, re.I) and not re.search(r"date|time|note|comment", c, re.I):
                vals = {p: str(row.get(c)).strip() for p, row in linked.items() if not missing(row.get(c))}
                if 2 <= len(set(vals.values())) <= 4:
                    study_groups[c] = vals

    ids = list(opened)
    survey = []  # (group, label, order, rows)
    survey_dates = {}  # participant survey label -> {linked open folder: completion date} (participant-level, cache only)
    survey_week = collections.Counter()  # participant survey rows per calendar week (aggregate)
    survey_scores, measure_cols = {}, {}  # window label -> {measure: [values]} (no IDs); window label -> {measure: column}
    dic = survey_dictionary()
    for f in sorted(glob.glob(os.path.join(sc.CSV_DIR, "*.csv"))):
        b = os.path.basename(f)
        grp = "Partners" if re.search(r"partner|supporter", b, re.I) else ("Participants" if re.search(r"pregnant|participant", b, re.I) else None)
        if not grp:
            continue
        m = re.search(r"(\d+)\+\d_to_(\d+)\+\d", b)
        pp = re.search(r"(\d+)_(weeks|months)_postpartum", b, re.I)
        if m:
            label, order = "%s+0 to %s+6 weeks" % (m.group(1), m.group(2)), int(m.group(1))
        elif pp:
            label, order = "%s %s postpartum" % (pp.group(1), pp.group(2).lower()), 100 + int(pp.group(1)) * (4 if "month" in pp.group(2).lower() else 1)
        else:
            continue
        try:
            rows = read_csv(f)
        except (OSError, PermissionError):
            continue
        survey.append((grp, label, order, len(rows)))
        if grp == "Participants" and rows:
            dc_ = date_col(rows)
            for row in rows:
                d0 = day(row.get(dc_)) if dc_ else None
                if d0:
                    survey_week[monday(d0)] += 1
            survey_dates[label] = {p: (day(row.get(dc_)) if dc_ else None) for p, row in sc.link(rows, ids).items()}
            cols = find_measures(rows, dic)
            measure_cols[label] = cols
            survey_scores[label] = {k: [sc.num(r.get(c)) for r in rows if sc.num(r.get(c)) is not None] for k, c in cols.items()}
            survey_scores[label]["_choices"] = {k: dic.get(c, ("", ""))[1] for k, c in cols.items()}

    anchor, anchor_note = sc.gestation_anchor(ids)
    t1_dates = {}
    try:
        t1_rows = read_csv(sc.t1_file()) if sc.t1_file() else []
        dc = date_col(t1_rows) if t1_rows else None
        for p, row in sc.link(t1_rows, ids).items():
            d0 = day(row.get(dc)) if dc else None
            if d0:
                t1_dates[p] = d0
    except (OSError, PermissionError):
        pass
    root_dirs, root_locked = [], []
    for dn in subdirs(sc.ROOT):
        root_dirs.append(dn)
        if not os.access(os.path.join(sc.ROOT, dn), os.R_OK | os.X_OK):
            root_locked.append(dn)
    last = load_json(last_path) if os.path.exists(last_path) else None
    return dict(read_date=TODAY, folders=folders, people=people, n_study=n_study, survey=survey, anchor=anchor,
                anchor_note=anchor_note, t1_dates=t1_dates, survey_dates=survey_dates, survey_week=survey_week, survey_scores=survey_scores, measure_cols=measure_cols,
                enrol_week=enrol_week, study_groups=study_groups, root_dirs=root_dirs, root_locked=root_locked, last=last)


if USE_CACHE and os.path.exists(CACHE):
    with open(CACHE, "rb") as f:
        D = pickle.load(f)
    sys.stderr.write("  rebuilt from cache of %s (no data read)\n" % D["read_date"])
else:
    D = read_all()
    with open(CACHE, "wb") as f:
        pickle.dump(D, f)
    os.chmod(CACHE, 0o600)
TODAY = D["read_date"]
folders, people, survey, anchor, anchor_note, t1_dates = D["folders"], D["people"], D["survey"], D["anchor"], D["anchor_note"], D["t1_dates"]
root_dirs, root_locked, last = D["root_dirs"], D["root_locked"], D["last"]
survey_dates = D.get("survey_dates", {})  # older caches lack these: overlays then stay empty
survey_people = {k: set(v) for k, v in survey_dates.items()}
survey_week, enrol_week = D.get("survey_week", collections.Counter()), D.get("enrol_week", collections.Counter())
study_groups = D.get("study_groups", {})
survey_scores, measure_cols = D.get("survey_scores", {}), D.get("measure_cols", {})
study_rows = [None] * D["n_study"]
opened = {p: r for p, r in people.items() if r is not None}
n_open = len(opened)
for r in opened.values():  # definitions applied here, so DASH_CACHE=1 can try other thresholds
    r["days"] = {dd: h >= VALID_DAY_H for dd, h in r["day_h"].items()}
    r["nights"] = {n: h >= VALID_NIGHT_H for n, h in r["night_h"].items()}
    r.setdefault("night_spo2", {})
    r.setdefault("act", {})
    r.setdefault("night_x", {})

# ---------- aggregates ----------
any_data = [p for p, r in opened.items() if r["days"] or r["nights"]]
all_days = [dd for r in opened.values() for dd in r["days"]]
latest = max(all_days) if all_days else None
def ready_count(dates, night_h):
    """People with READY_NIGHTS+ nights of night_h+ h (staged) within READY_DAYS of their survey date."""
    k = 0
    for p, d0 in dates.items():
        if not d0 or p not in opened:
            continue
        nh = opened[p]["night_h"]
        if sum(h >= night_h for n, h in nh.items() if d0 <= n < d0 + timedelta(days=READY_DAYS)) >= READY_NIGHTS:
            k += 1
    return k


ready = ready_count(t1_dates, VALID_NIGHT_H)
SECOND = "24+0 to 30+6 weeks"
FUNNELS = {}  # (window, night rule) -> funnel rows
for win, dates, lab in (("first", t1_dates, "First survey (linked)"), ("second", {p: d for p, d in survey_dates.get(SECOND, {}).items() if d}, "Second survey (linked)")):
    for rule in (3, 4, 5):
        FUNNELS[(win, rule)] = [("Enrolled", len(study_rows)), ("Garmin folder open", n_open), ("Any Garmin data", len(any_data)),
                                (lab, len(dates)), ("Ready (%d+ nights of %d+ h in %d d)" % (READY_NIGHTS, rule, READY_DAYS), ready_count(dates, rule))]
funnel = FUNNELS.get(("first", int(VALID_NIGHT_H))) or [("Enrolled", len(study_rows)), ("Ready", ready)]

access = collections.Counter()
for p, r in people.items():
    if r is None:
        access["Locked"] += 1
    elif r["api"] and r["sdk_dir"]:
        access["Open: API and SDK"] += 1
    elif r["api"]:
        access["Open: API only"] += 1
    elif r["sdk_dir"]:
        access["Open: SDK only"] += 1
    else:
        access["Open: neither"] += 1

api_cov = collections.Counter(t for r in opened.values() for t in r["types"])
sdk_cov = collections.Counter(s for r in opened.values() for s in r["signals"])

# by week of pregnancy: valid days (nights) as % of possible days, among people who had started wearing and reached that week
def ga_stats(pset):
    ga = collections.defaultdict(lambda: {"people": set(), "poss": 0, "vday": 0, "vnight": 0, "n7": 0, "spo2": 0, "anyp": set(), "tst": 0.0, "np": set()})
    for p, a in anchor.items():
        r = opened.get(p)
        if p not in pset or not r or not r["days"]:
            continue
        dd = min(list(r["days"]) + list(r["nights"]))
        while dd <= TODAY - timedelta(days=2):  # last 2 days left out: files land about 36 h late
            w = sc.ga_week(a, dd)
            if 4 <= w <= 42:
                g = ga[w]
                g["people"].add(p)
                g["poss"] += 1
                g["vday"] += bool(r["days"].get(dd))
                vn = bool(r["nights"].get(dd))
                g["vnight"] += vn
                g["n7"] += vn and r["night_h"].get(dd, 0) >= 7
                g["spo2"] += vn and bool(r["night_spo2"].get(dd))
                if vn:
                    g["tst"] += r["night_h"][dd]
                    g["np"].add(p)
                if dd in r["days"] or dd in r["nights"]:
                    g["anyp"].add(p)
            dd += timedelta(days=1)
    return ga


ga = ga_stats(set(opened))
season_of = lambda d0: {12: "Dec-Feb", 1: "Dec-Feb", 2: "Dec-Feb", 3: "Mar-May", 4: "Mar-May", 5: "Mar-May",
                        6: "Jun-Aug", 7: "Jun-Aug", 8: "Jun-Aug"}.get(d0.month, "Sep-Nov")
GROUPS = {}  # menu value -> (menu label, [(group label, set of people)]); only groupings with 2+ groups of 5+ people


def add_group(key, label, member):
    g = collections.defaultdict(set)
    for p, v in member.items():
        if v is not None:
            g[v].add(p)
    g = sorted(((k, ps) for k, ps in g.items() if len(ps) >= MIN_N), key=lambda kv: str(kv[0]))[:3]
    if len(g) >= 2:
        GROUPS[key] = (label, [(str(k), ps) for k, ps in g])


add_group("season", "start season", {p: "started " + season_of(min(r["days"])) for p, r in opened.items() if r["days"]})
add_group("setup", "pregnancy week at first Garmin day",
          {p: ("week %d or earlier" % 12 if sc.ga_week(anchor[p], min(r["days"])) <= 12 else "week 13 or later")
           for p, r in opened.items() if r["days"] and p in anchor})
for c, vals in study_groups.items():
    add_group("s:" + c, c.replace("_", " ").lower(), {p: v for p, v in vals.items() if p in opened})
GSTATS = {k: [(lab, ga_stats(ps)) for lab, ps in groups_] for k, (_, groups_) in GROUPS.items()}

# active over calendar weeks
monday = lambda d0: d0 - timedelta(days=d0.weekday())
started, active, active_n = collections.Counter(), collections.Counter(), collections.Counter()
weeks_all = set()
for r in opened.values():
    if not r["days"]:
        continue
    first = monday(min(r["days"]))
    for w in {monday(dd) for dd, ok in r["days"].items() if ok}:
        active[w] += 1
    for w in {monday(n) for n, ok in r["nights"].items() if ok}:
        active_n[w] += 1
    weeks_all.add(first)
    started[first] += 1
cal_weeks = []
if weeks_all:
    w, cum = min(weeks_all), 0
    while w < monday(TODAY - timedelta(days=2)):  # current week and upload delay left out
        cum += started[w]
        cal_weeks.append((w, cum, active[w], active_n[w], enrol_week.get(w, 0), survey_week.get(w, 0)))
        w += timedelta(days=7)

since = collections.Counter()
for r in opened.values():
    if not r["days"]:
        continue
    gap = (TODAY - max(r["days"])).days
    since["0-2 days" if gap <= 2 else "3-7 days" if gap <= 7 else "8-14 days" if gap <= 14 else "over 14 days"] += 1

# survey completion: completed / due, due = reached the window start by the read date (anchored, open folders)
ga_now = {p: sc.ga_week(a, TODAY) for p, a in anchor.items() if p in opened}
completion = []  # (label, start week, end week, done, due)
for a, b, lab in WINDOWS:
    key = "%d+0 to %d+6 weeks" % (a, b)
    due = {p for p, w in ga_now.items() if w >= a}
    done = survey_people.get(key, set()) & due
    completion.append((key, a, b, len(done), len(due)))

# CGM and locked-folder checks
cgm_hits = [dn for dn in root_dirs if re.search(r"cgm|glucose|libre|dexcom", dn, re.I) and not re.search(r"byod", dn, re.I)]
totals = {"date": str(TODAY), "folders": len(folders), "open": n_open, "any_data": len(any_data), "ready": ready,
          "locked_top": len(root_locked), "cgm_folders": len(cgm_hits),
          "surveys": {"%s %s" % (g, l): n for g, l, _, n in survey},
          # aggregate series for "compare with last run" (no IDs, weeks with fewer than 5 people left out)
          "series": {"ga": {str(w): [round(100 * s["vday"] / s["poss"], 1), round(100 * s["vnight"] / s["poss"], 1)]
                            for w, s in ga.items() if len(s["people"]) >= MIN_N and s["poss"]},
                     "since": dict(since), "api": dict(api_cov), "sdk": dict(sdk_cov)}}
prev = (last or {}).get("series") if last and last.get("date") else None


# ---------- HTML pieces ----------
# Layout (v3): no page scroll. One chart in the centre; headline strip on top; tabs on the left; views of the tab above
# the chart; dig-in buttons (overlays, chart/table, about this chart) under the title; previous/next below; next on the right.
VD = "Valid day = heart-rate samples in %g+ clock hours. Valid night = staged sleep with %g+ h asleep." % (VALID_DAY_H, VALID_NIGHT_H)


def delta(key, now):
    if not last or key not in last:
        return ""
    d = now - last[key]
    return "%+d" % d if d else ""


TABS = [("overview", "Overview"), ("coverage", "Coverage"), ("time", "Over time"), ("sleep", "Sleep"), ("activity", "Physical activity"), ("scores", "Questionnaires"),
        ("surveys", "Surveys"), ("about", "Changes and definitions")]
P = Page(TABS, VD, tables=False)  # Rohan does not use the Table button on the dashboard
view = P.view


HOLIDAYS = [(date(2026, 3, 29), "clocks forward"), (date(2026, 4, 5), "Easter"), (date(2026, 8, 15), "mid-August"),
            (date(2026, 10, 25), "clocks back"), (date(2026, 12, 25), "Christmas"), (date(2027, 1, 6), "Reyes"),
            (date(2027, 3, 28), "clocks forward")]


# overview
# at a glance: counts only, each linked to its chart
recent = TODAY - timedelta(days=30)
n_vn = sum(any(ok and n >= recent for n, ok in r["nights"].items()) for r in opened.values())
n_vd = sum(any(ok and d >= recent for d, ok in r["days"].items()) for r in opened.values())
first_rows = next((n for g, l, o, n in survey if g == "Participants" and o < 20), 0)
second_rows = next((n for g, l, o, n in survey if g == "Participants" and 20 <= o < 33), 0)
# onboarding over time: cumulative enrolled (study records) and started wearing (first Garmin day), by calendar week
ob_x = [c[0] for c in cal_weeks]
ob_enrol, ob_start, cum = [], [], sum(n for w, n in enrol_week.items() if ob_x and w < ob_x[0])
for c in cal_weeks:
    cum += enrol_week.get(c[0], 0)
    ob_enrol.append(cum)
    ob_start.append(c[1])
hide = lambda v: None if small(v) else v
view("overview", "glance", "At a glance", "At a glance",
     "Three key counts, then onboarding over time. Click a box to open its chart.",
     glance([(show(since["0-2 days"]), "up to date", "", "since"), (show(since["over 14 days"]), "stopped sending", "", "since"),
             (show(n_vd), "with a valid day in the last 30 days", "", "ga")], compact=True) +
     (legend([("Enrolled (cumulative)", "s5", None), ("Started wearing the watch (cumulative)", "s1", None)]) +
      lines(ob_x, [("Enrolled", "s5", [hide(v) for v in ob_enrol], None), ("Started wearing", "s1", [hide(v) for v in ob_start], None)],
            max(ob_enrol + ob_start + [1]), "", "week starting", xfmt=lambda d0: d0.strftime("%d %b"),
            vmarks=[(monday(d0), lab) for d0, lab in HOLIDAYS]) if ob_x else ""),
     None, "Enrolled = study records by enrolment date. Started wearing = first day of any Garmin data. The gap between the lines "
     "is people enrolled but not yet sending Garmin data (or in locked folders). The current week is left out; counts under 5 are not drawn.")
order = ["0-2 days", "3-7 days", "8-14 days", "over 14 days"]
SINCE_LAB = {"0-2 days": "Up to date (0-2 days)", "3-7 days": "Recent (3-7 days)", "8-14 days": "Gap (8-14 days)", "over 14 days": "Stopped (over 14 days)"}
SINCE_CLS = {"Up to date (0-2 days)": "s1", "Recent (3-7 days)": "s3", "Gap (8-14 days)": "s6", "Stopped (over 14 days)": "s2"}
n_since = sum(since.values())
view("overview", "since", "Last data received", "How recently each watch sent data",
     "People with daily Garmin data, by the date their watch last sent data, counting back from the read date on the right. Files arrive about 36 hours late, so the newest data is usually from 2 days before the read date.",
     hero(show(since["0-2 days"]), "of %s are up to date; %s have stopped sending (over 2 weeks)" % (show(n_since), show(since["over 14 days"]))) +
     timeline([("Up to date", 0, 2, since["0-2 days"], "s1"), ("Recent", 3, 7, since["3-7 days"], "s3"),
               ("Gap", 8, 14, since["8-14 days"], "s6"), ("Stopped", 15, None, since["over 14 days"], "s2")],
              cuts=[(3, "up to date until here"), (15, "stopped from here")], today=TODAY),
     None, "Files reach the TRE about 36 hours after recording, so up to date means data from the last 2 days. Stopped usually "
     "means the watch is no longer worn or synced: worth raising with the study team (who they are stays in the TRE).")

# coverage
segs = ["Open: API and SDK", "Open: API only", "Open: SDK only", "Open: neither", "Locked"]
SEG_CLS = {"Open: API and SDK": "s1", "Open: API only": "s2", "Open: SDK only": "s3", "Open: neither": "s5", "Locked": "s4"}
x, bar = 0, ['<svg viewBox="0 0 760 40" role="img">']
for s in segs:
    k = access[s]
    if k:
        w = 760 * k / len(folders)
        bar.append('<g><title>%s: %s</title><rect x="%.1f" y="4" width="%.1f" height="28" class="%s"/></g>' % (escape(s), show(k), x + 1, max(1, w - 2), SEG_CLS[s]))
        x += w
bar.append("</svg>")
view("coverage", "access", "Access", "Access to Garmin folders", "%s participant folders. Hover for counts." % show(len(folders)),
     '<div class="fill-x">%s%s</div>' % ("".join(bar), legend([("%s: %s" % (s, show(access[s])), SEG_CLS[s], None) for s in segs if access[s]])),
     tbl(["Folders", "Count"], [(s, show(access[s])) for s in segs if access[s]]),
     "There are more participant folders than enrolled participants; the reason is not yet known. Locked folders do not open for "
     "this account. API = Garmin Health API summaries; SDK = raw watch signals.")
api_rows = sorted(api_cov.items(), key=lambda kv: -kv[1])
view("coverage", "api", "Health API", "Health API: participants with any data, by data type",
     "Out of %s open folders. Any data counts one day the same as every day." % show(n_open),
     hbars(api_rows, n_open, prev={k: 100 * v / max(1, last.get("open", 1)) for k, v in prev["api"].items()} if prev and prev.get("api") else None), tbl(["Data type (folder)", "Participants", "% of open"], [(t_, show(k), pct_txt(k, n_open)) for t_, k in api_rows]),
     "Each bar is one folder under api/. These are summaries Garmin has already processed (daily totals, sleep stages, SpO2 "
     "spot values), not raw signals. userpermissionchange is an admin record, not health data.")
if SDK:
    sdk_rows = sorted(((s, sdk_cov[s]) for s in SIGNALS), key=lambda kv: -kv[1])
    view("coverage", "sdk", "SDK", "SDK: participants with any files, by signal",
         "Out of %s open folders, from file names only." % show(n_open),
         hbars(sdk_rows, n_open, prev={k: 100 * v / max(1, last.get("open", 1)) for k, v in prev["sdk"].items()} if prev and prev.get("sdk") else None), tbl(["Signal", "Participants", "% of open"], [(s, show(k), pct_txt(k, n_open)) for s, k in sdk_rows]),
         "Raw watch signals. Counted from file names, so a person with one file counts. The file name does not give the day, "
         "so daily SDK coverage would need every file opened (about 10-13 hours); left out for now. Gyroscope seems to run "
         "only in the first weeks after set-up.")

# over time
wks = sorted(ga)
if wks:
    wks = list(range(wks[0], wks[-1] + 1))
    win_shades = [(a, b, l) for a, b, l in WINDOWS]

    def wv(st, key, w, base="poss"):
        """% for week w, or None when fewer than 5 people (or 5 events) are behind it."""
        s = st.get(w)
        if not s or len(s["people"]) < MIN_N or not s[base]:
            return None
        num = len(s[key]) if isinstance(s[key], set) else s[key]
        den = len(s[base]) if isinstance(s[base], set) else s[base]
        return 100 * num / den if num >= MIN_N else None

    def by_group(key, base, name):
        """{group menu value: chart} with one line per group for one measure; "all" is filled by the caller."""
        cls = ["s1", "s2", "s3"]
        out = {}
        for g, stats in GSTATS.items():
            out[g] = legend([("%s, %s" % (name, lab), cls[i], None) for i, (lab, _) in enumerate(stats)]) + \
                lines(wks, [("%s, %s" % (name, lab), cls[i], [wv(st, key, w, base) for w in wks], None) for i, (lab, st) in enumerate(stats)],
                      100, "%", "week of pregnancy", win_shades)
        return out

    def share(kind, pset, thr):
        """Weekly % of possible days (kind "day") or nights ("night") meeting a cut-off of thr hours, for people in pset.
        None when fewer than 5 people, or fewer than 5 valid days/nights, are behind a week."""
        st = collections.defaultdict(lambda: [set(), 0, 0])
        for p, a_ in anchor.items():
            r = opened.get(p)
            if p not in pset or not r or not r["days"]:
                continue
            src = r["day_h"] if kind == "day" else r["night_h"]
            dd = min(list(r["days"]) + list(r["nights"]))
            while dd <= TODAY - timedelta(days=2):
                w = sc.ga_week(a_, dd)
                if 4 <= w <= 42:
                    st[w][0].add(p)
                    st[w][1] += 1
                    st[w][2] += src.get(dd, 0) >= thr
                dd += timedelta(days=1)
        return [100 * st[w][2] / st[w][1] if len(st[w][0]) >= MIN_N and st[w][2] >= MIN_N and st[w][1] else None for w in wks]

    def cutoff_variants(kind, cuts, name, extra=(), ghosts=()):
        """{"group|cut-off": chart}. "all|x": solid line at cut-off x, the other cut-offs as one dashed overlay (key "cut")."""
        cls, out, everyone = ["s1", "s2", "s3"], {}, set(opened)
        lines_all = {c: share(kind, everyone, c) for c in cuts}
        for c in cuts:
            others = [o for o in cuts if o != c]
            ocls = dict(zip(others, ["s5", "s6", "s3"]))
            out["all|%g" % c] = legend([("%s (%g+ h)" % (name, c), "s1", None)] + [(n_, c_, k_) for n_, c_, _, k_ in extra] +
                                       [("%g+ h" % o, ocls[o], "cut") for o in others]) + \
                lines(wks, [("%s, %g+ h" % (name, c), "s1", lines_all[c], None)] + [(n_, c_, ys, k_) for n_, c_, ys, k_ in extra] +
                      [("%g+ h" % o, ocls[o], lines_all[o], "cut") for o in others],
                      100, "%", "week of pregnancy", win_shades, ghosts=ghosts if c == cuts[0] else ())
            for g, (_, groups_) in GROUPS.items():
                out["%s|%g" % (g, c)] = legend([("%s, %s" % (name, lab), cls[i], None) for i, (lab, _) in enumerate(groups_)]) + \
                    lines(wks, [("%s, %s" % (name, lab), cls[i], share(kind, ps, c), None) for i, (lab, ps) in enumerate(groups_)],
                          100, "%", "week of pregnancy", win_shades)
        return out

    DAY_CUTS = [VALID_DAY_H] + [c for c in (8, 10, 12, 14) if c != VALID_DAY_H]
    NIGHT_CUTS = [VALID_NIGHT_H] + [c for c in (3, 4, 5, 6) if c != VALID_NIGHT_H]
    g_prev = [("s1", [prev["ga"].get(str(w), [None, None])[0] for w in wks])] if prev and prev.get("ga") else ()
    view("time", "ga", "By pregnancy week", "Valid days by week of pregnancy",
         "% of possible days that were valid, among participants who had started wearing the watch and reached that week. "
         "Weeks with fewer than 5 people left out. Survey windows shaded. Choose what counts as a valid day; nights are in the Sleep tab.",
         cutoff_variants("day", DAY_CUTS, "Valid days", extra=[("Still sending any data", "s3", [wv(ga, "anyp", w, "people") for w in wks], "send")], ghosts=g_prev),
         None,
         "A valid day needs heart-rate samples in at least the chosen number of clock hours. Other cut-offs shows the same line for the "
         "other choices, so you can see how much the result depends on the definition. Gestational age from %s." % (anchor_note or "-"),
         grouped=True, controls=[("daycut", "Valid day", [("%g" % c, "%g+ h worn%s" % (c, " (current)" if c == VALID_DAY_H else "")) for c in DAY_CUTS])],
         overlays=[("send", "Drop-out", "Dashed: % of people who reached the week with any Garmin data. The gap above the valid line is wear too short to count; a fall in the dashed line is drop-out."),
                   ("cut", "Other cut-offs", "Dashed: the same line for the other valid-day cut-offs.")])
    # sleep tab: at a glance first (counts), then valid nights, hours asleep, usable SpO2 by week of pregnancy
    def sleep_glance(c):
        """Cards and weekly chart for one valid-night cut-off of c hours asleep."""
        ok = lambda r, n: r["night_h"].get(n, 0) >= c
        recent = TODAY - timedelta(days=30)
        n_vn_c = sum(any(ok(r, n) and n >= recent for n in r["night_h"]) for r in opened.values())
        meds = [statistics.median(h for h in r["night_h"].values() if h >= c) for r in opened.values() if sum(h >= c for h in r["night_h"].values()) >= 5]
        n_valid_c = sum(sum(h >= c for h in r["night_h"].values()) for r in opened.values())
        wk = collections.Counter(w for r in opened.values() for w in {monday(n) for n in r["night_h"] if ok(r, n)})
        xs_ = [cw[0] for cw in cal_weeks]
        return glance([(show(n_vn_c), "with a valid night in the last 30 days", "", "nights"),
                       ("%.1f h" % statistics.median(meds) if len(meds) >= MIN_N else "<5", "typical hours asleep", "", "asleep"),
                       (show(n_valid_c), "valid nights recorded", "", "nights")], compact=True) + \
            (legend([("People with a valid night that week", "s1", None)]) +
             lines(xs_, [("With a valid night", "s1", [None if small(wk[x]) else wk[x] for x in xs_], None)],
                   max([cw[1] for cw in cal_weeks] + [1]), "", "week starting", xfmt=lambda d0: d0.strftime("%d %b"),
                   vmarks=[(monday(d0), lab) for d0, lab in HOLIDAYS]) if xs_ else "")

    view("sleep", "sleepglance", "Sleep at a glance", "Sleep at a glance",
         "Headline sleep counts, then people with a valid night each calendar week. Click a box to open its chart.",
         {"%g" % c: sleep_glance(c) for c in NIGHT_CUTS}, None,
         "Typical hours asleep = median of each person's median on valid nights (people with 5+ valid nights). Counts under 5 show "
         "as <5. The chart's top is the number of people who had started wearing the watch. The Valid night menu is linked: "
         "changing it here changes it on every chart that has it.",
         controls=[("nightcut", "Valid night", [("%g" % c, "%g+ h asleep%s" % (c, " (current)" if c == VALID_NIGHT_H else "")) for c in NIGHT_CUTS])])
    n_prev = [("s1", [prev["ga"].get(str(w), [None, None])[1] for w in wks])] if prev and prev.get("ga") else ()
    view("sleep", "nights", "Valid nights", "Valid nights by week of pregnancy",
         "% of possible nights with a valid sleep record, among participants who had started and reached that week. "
         "Weeks with fewer than 5 people left out. Choose what counts as a valid night.",
         cutoff_variants("night", NIGHT_CUTS, "Valid nights", ghosts=n_prev), None,
         "A night counts when Garmin recorded staged sleep of at least the chosen number of hours. Other cut-offs shows the same line "
         "for the other choices. Missing nights are mostly the watch not worn in bed, or worn too loosely for staging.",
         grouped=True, controls=[("nightcut", "Valid night", [("%g" % c, "%g+ h asleep%s" % (c, " (current)" if c == VALID_NIGHT_H else "")) for c in NIGHT_CUTS])],
         overlays=[("cut", "Other cut-offs", "Dashed: the same line for the other valid-night cut-offs.")])

    def hrs(st, w):
        s = st.get(w)
        return s["tst"] / s["vnight"] if s and len(s["np"]) >= MIN_N and s["vnight"] else None

    cls = ["s1", "s2", "s3"]
    chart = {g: legend([("Hours asleep, " + lab, cls[i], None) for i, (lab, _) in enumerate(stats)]) +
             lines(wks, [("Hours asleep, " + lab, cls[i], [hrs(st, w) for w in wks], None) for i, (lab, st) in enumerate(stats)],
                   10, " h", "week of pregnancy", win_shades, refs=[(7, "7 h")]) for g, stats in GSTATS.items()}
    chart["all"] = legend([("Hours asleep", "s1", None)]) + lines(wks, [("Hours asleep", "s1", [hrs(ga, w) for w in wks], None)],
                                                                  10, " h", "week of pregnancy", win_shades, refs=[(7, "7 h")])
    view("sleep", "asleep", "Hours asleep", "Hours asleep by week of pregnancy",
         "Mean hours asleep on valid nights. Weeks with fewer than 5 people with a valid night left out. Faint line: 7 h.",
         chart, None, "Garmin's sleep time (deep + light + REM) on valid nights only, so short partial-wear nights do not pull the "
         "mean down. Garmin tends to overestimate sleep compared with polysomnography; read trends rather than levels.", defn=True, grouped=True)
    sp = [wv(ga, "spo2", w, "vnight") for w in wks]
    if any(v is not None for v in sp):
        chart = by_group("spo2", "vnight", "Usable SpO2")
        chart["all"] = legend([("Usable SpO2, % of valid nights", "s1", None)]) + lines(wks, [("Usable SpO2", "s1", sp, None)], 100, "%", "week of pregnancy", win_shades)
        view("sleep", "spo2", "SpO2 nights", "Valid nights with usable overnight SpO2, by week of pregnancy",
             "%% of valid nights with enough SpO2 readings (%d+ readings covering %d+ h of the night). Weeks with fewer than 5 people left out." % (sc.MIN_SPO2_READINGS, sc.MIN_SPO2_H),
             chart, None,
             "From the Garmin Health API sleep records (SpO2 values during sleep), not the raw SDK. SpO2 depends on the watch setting "
             "for overnight pulse oximetry, so a low share can mean the setting was off rather than poor wear.", defn=True, grouped=True)
if cal_weeks:
    xs = [c[0] for c in cal_weeks]
    ymax = max(c[1] for c in cal_weeks) or 1
    hide = lambda v: None if small(v) else v
    view("time", "active", "By calendar week", "Started vs active, by calendar week",
         "Started = first Garmin day by that week. Active = at least one valid day that week. Counts under 5 and the current week left out. Faint lines: holidays and clock changes.",
         legend([("Started (cumulative)", "s1", None), ("Active (valid day)", "s2", None), ("Active (valid night)", "s3", "nights")]) +
         lines(xs, [("Started (cumulative)", "s1", [hide(c[1]) for c in cal_weeks], None), ("Active (valid day)", "s2", [hide(c[2]) for c in cal_weeks], None),
                    ("Active (valid night)", "s3", [hide(c[3]) for c in cal_weeks], "nights")],
               ymax, "", "week starting", xfmt=lambda d0: d0.strftime("%d %b"), vmarks=[(monday(d0), lab) for d0, lab in HOLIDAYS]),
         tbl(["Week starting", "Started", "Active (day)", "Active (night)", "New enrolments", "Surveys completed"],
             [(c[0], *[show(v) for v in c[1:]]) for c in cal_weeks]),
         "The gap between started and active is people who stopped wearing the watch or wear it too little for a valid day. "
         "Weekly enrolments and survey completions are in the table (they are weekly counts, so they do not share this scale).", defn=True,
         overlays=[("nights", "Valid nights", "Dashed: people with at least one valid night that week.")])

# questionnaire scores and self-reported sleep (survey windows, participants only; aggregates, counts under 5 hidden)
win_labels = [l for l in dict.fromkeys(l for g, l, o, n in sorted(survey, key=lambda x_: x_[2]) if g == "Participants") if l in survey_scores]


def answer_labels(choices):
    """REDCap-style "1, Very good | 2, Fairly good" (or 1=..;2=..) -> {1.0: "Very good", ...}."""
    out = {}
    for part in re.split(r"\s*[|;]\s*", choices or ""):
        m = re.match(r"\s*(-?\d+(?:\.\d+)?)\s*[,=:]\s*(.+)", part)
        if m:
            out[float(m.group(1))] = m.group(2).strip()[:40]
    return out


def score_chart(vals, bands):
    k = len(vals)
    rows = []
    lo = -1
    for hi, lab in bands:
        rows.append((lab, sum(lo < v <= hi for v in vals)))
        lo = hi
    med = statistics.median(vals) if k >= 10 else None
    return hero(show(k), "completed this score" + ("; median %.0f" % med if med is not None else "")) + countbars(rows, k, lab=230)


for key, mlabel, _, _, bands in MEASURES:
    wins = [w for w in win_labels if len(survey_scores[w].get(key, [])) >= MIN_N]
    if not wins:
        continue
    if bands:
        view("scores", key, mlabel.split(" (")[0], mlabel + " by survey window",
             "Participants' total scores in standard severity bands. Choose the survey window.",
             {w: score_chart(survey_scores[w][key], bands) for w in wins}, None,
             "Scores as calculated in the survey export. Bands follow the usual cut-offs. Only windows with 5 or more scores are shown; "
             "bands with fewer than 5 people show as <5.", controls=[("win", "Window", [(w, w) for w in wins])])
if not any(v["tab"] == "scores" for v in P.views):
    view("scores", "noscores", "Scores", "Questionnaire scores", "No PHQ-8 or GAD-7 score column was found in the survey exports.",
         '<p class="sub">Run overlay_checks.py and check the survey column names.</p>', None, "")


def self_report(key, w):
    vals = survey_scores[w].get(key, [])
    if key == "sleeph":
        bins = [("5 h or less", lambda v: v <= 5), ("6 h", lambda v: 5 < v <= 6.5), ("7 h", lambda v: 6.5 < v <= 7.5),
                ("8 h", lambda v: 7.5 < v <= 8.5), ("9 h or more", lambda v: v > 8.5)]
        rows = [(lab, sum(f(v) for v in vals)) for lab, f in bins]
    else:
        names = answer_labels(survey_scores[w].get("_choices", {}).get(key, ""))
        rows = [(names.get(v, "answer %g" % v), sum(x == v for x in vals)) for v in sorted(set(vals))]
    return hero(show(len(vals)), "answered at %s" % w) + countbars(rows, len(vals), lab=230)


sr = {"%s|%s" % (k_, w): self_report(k_, w) for k_ in ("sleepq", "sleeph") for w in win_labels if len(survey_scores[w].get(k_, [])) >= MIN_N}
if sr:
    items = [(k_, lab) for k_, lab in (("sleepq", "sleep quality"), ("sleeph", "usual hours")) if any(s.startswith(k_ + "|") for s in sr)]
    wins = [w for w in win_labels if any(s.endswith("|" + w) for s in sr)]
    for k_, _ in items:
        for w in wins:
            sr.setdefault("%s|%s" % (k_, w), '<p class="sub">Fewer than 5 answers for this item at this window.</p>')
    view("sleep", "selfsleep", "Self-reported sleep", "Self-reported sleep by survey window",
         "Answers to the survey sleep questions. Choose the item and the survey window.",
         sr, None, "From the pregnancy surveys, not the watch. Compare with Hours asleep, which comes from the watch: people often "
         "report more sleep than Garmin records, or less, depending on how they count time in bed.",
         controls=[("item", "Item", items), ("win", "Window", [(w, w) for w in wins])])

# ---------- sleep and physical activity across pregnancy ----------
TRI_MARKS = [(14, "2nd trimester from 14+0"), (28, "3rd trimester from 28+0")]  # standard cut-offs; change here


def nice(v):
    """Round an axis top up to a tidy number (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6 or 8 x 10^k)."""
    import math
    if v <= 0:
        return 1
    k = 10 ** math.floor(math.log10(v))
    return next(m * k for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if m * k >= v)


def by_person_week(values):
    """values(p, r) -> iterable of (date, value) for one person. Returns {week: [person means]} (one value per person per week)."""
    out = collections.defaultdict(list)
    for p, a in anchor.items():
        r = opened.get(p)
        if not r:
            continue
        per = collections.defaultdict(list)
        for d0, v in values(p, r):
            if v is not None and d0 <= TODAY - timedelta(days=2):
                per[sc.ga_week(a, d0)].append(v)
        for w, vs in per.items():
            if 4 <= w <= 42:
                out[w].append(sum(vs) / len(vs))
    return out


def q(vs, f):
    vs = sorted(vs)
    return vs[min(len(vs) - 1, int(f * len(vs)))]


def spread_chart(pw, name, ylab, ymax=None, yfmt=None, refs=()):
    """Median line plus 25th and 75th percentile (dashed), weeks with 10+ people only."""
    ws = sorted(w for w, vs in pw.items() if len(vs) >= MIN_SUMMARY)
    if not ws:
        return '<p class="sub">Fewer than 10 people in every week so far.</p>'
    xs = list(range(ws[0], ws[-1] + 1))
    get = lambda f: [q(pw[w], f) if len(pw.get(w, [])) >= MIN_SUMMARY else None for w in xs]
    med, lo, hi = get(.5), get(.25), get(.75)
    top = ymax or max(v for v in hi if v is not None) * 1.05
    return legend([(name + ", median", "s1", None), ("25th to 75th percentile", "band", None)]) + \
        lines(xs, [("Median", "s1", med, None)], nice(top), ylab, "week of pregnancy",
              vmarks=[m for m in TRI_MARKS if m[0] in xs], yfmt=yfmt, refs=refs, bands=[("s1", lo, hi)])


def multi_chart(series, ylab, ymax):
    """Several medians on one chart (same unit), weeks with 10+ people."""
    ws = sorted({w for _, _, pw in series for w, vs in pw.items() if len(vs) >= MIN_SUMMARY})
    if not ws:
        return '<p class="sub">Fewer than 10 people in every week so far.</p>'
    xs = list(range(ws[0], ws[-1] + 1))
    return legend([(n, c, None) for n, c, _ in series]) + lines(
        xs, [(n, c, [q(pw[w], .5) if len(pw.get(w, [])) >= MIN_SUMMARY else None for w in xs], None) for n, c, pw in series],
        ymax, ylab, "week of pregnancy", vmarks=[m for m in TRI_MARKS if m[0] in xs])


def count_chart(pw, name):
    ws = sorted(pw)
    xs = list(range(ws[0], ws[-1] + 1)) if ws else []
    return legend([(name, "s1", None)]) + lines(xs, [(name, "s1", [len(pw.get(w, [])) if len(pw.get(w, [])) >= MIN_N else None for w in xs], None)],
                                                nice(max([len(v) for v in pw.values()] + [1])), "", "week of pregnancy", vmarks=[m for m in TRI_MARKS if m[0] in xs]) if xs else ""


vn = lambda r: [(n, x) for n, x in r["night_x"].items() if r["nights"].get(n)]
tst_of = lambda x: x["deep"] + x["light"] + x["rem"]
S_DUR = by_person_week(lambda p, r: [(n, tst_of(x)) for n, x in vn(r)])
S_STAGE = {k: by_person_week(lambda p, r, k=k: [(n, 100 * x[k] / tst_of(x)) for n, x in vn(r) if tst_of(x)]) for k in ("deep", "light", "rem")}
S_EFF = by_person_week(lambda p, r: [(n, 100 * tst_of(x) / (tst_of(x) + x["awake"])) for n, x in vn(r) if tst_of(x) + x["awake"]])
S_WASO = by_person_week(lambda p, r: [(n, 60 * x["awake"]) for n, x in vn(r)])
S_WAKE_N = by_person_week(lambda p, r: [(n, x["wakings"]) for n, x in vn(r)])
rel = lambda h: (h - 12) % 24  # hours after noon, so an evening-to-morning night is continuous
S_ON = by_person_week(lambda p, r: [(n, rel(x["onset"])) for n, x in vn(r)])
S_OFF = by_person_week(lambda p, r: [(n, rel(x["wake"])) for n, x in vn(r)])
clock = lambda v: "%02d:00" % ((int(round(v)) + 12) % 24)
def timing_chart():
    ws = sorted({w for pw in (S_ON, S_OFF) for w, vs in pw.items() if len(vs) >= MIN_SUMMARY})
    if not ws:
        return '<p class="sub">Fewer than 10 people in every week so far.</p>'
    xs = list(range(ws[0], ws[-1] + 1))
    med = lambda pw: [q(pw[w], .5) if len(pw.get(w, [])) >= MIN_SUMMARY else None for w in xs]
    return legend([("Sleep onset, median", "s1", None), ("Wake time, median", "s2", None)]) + \
        lines(xs, [("Sleep onset", "s1", med(S_ON), None), ("Wake time", "s2", med(S_OFF), None)], 24, "", "week of pregnancy", vmarks=[m for m in TRI_MARKS if m[0] in xs], yfmt=clock)


if S_DUR:
    view("sleep", "rq1", "Across pregnancy", "Sleep across pregnancy",
         "Sleep on valid nights, week by week. Choose a measure. The line is the typical person; the shading shows the middle half of people.",
         {"dur": spread_chart(S_DUR, "Hours asleep", " h", refs=[(7, "7 h")]),
          "stage": multi_chart([("Deep, % of sleep", "s6", S_STAGE["deep"]), ("Light", "s1", S_STAGE["light"]), ("REM", "s3", S_STAGE["rem"])], "%", 100),
          "eff": spread_chart(S_EFF, "Sleep efficiency (asleep / sleep period)", "%", 100),
          "waso": spread_chart(S_WASO, "Awake after sleep onset", " min"),
          "wakings": spread_chart(S_WAKE_N, "Awakenings per night", ""),
          "timing": timing_chart(),
          "cover": count_chart(S_DUR, "People with a valid night that week")},
         None, "Each person counts once per week (her average), so people with many nights do not dominate; weeks with fewer than 10 people "
         "are left out, and dashed lines mark the trimesters. Duration, stages, efficiency, wake after sleep onset, awakenings and timing come from Garmin's sleep records "
         "(stage totals and the sleep window). They are Garmin's estimates, not polysomnography: compare weeks, not absolute levels. "
         "Timing is plotted as hours after noon (axis labels are clock times). Coverage shows how many people are behind each week; "
         "the first trimester is thin because most watches start around week 12.", defn=True,
         controls=[("m", "Measure", [("dur", "duration"), ("stage", "stages"), ("eff", "efficiency"), ("waso", "wake after onset"),
                                     ("wakings", "awakenings"), ("timing", "onset and wake time"), ("cover", "people per week")])])

# physical activity
vd = lambda r: [(d0, a_) for d0, a_ in r["act"].items() if r["days"].get(d0)]
A_STEPS = by_person_week(lambda p, r: [(d0, a_[0]) for d0, a_ in vd(r) if a_[0] is not None])
A_MVPA = by_person_week(lambda p, r: [(d0, a_[1]) for d0, a_ in vd(r)])
A_DIST = by_person_week(lambda p, r: [(d0, a_[2]) for d0, a_ in vd(r)])
recent30 = TODAY - timedelta(days=30)
n_steps30 = sum(any(ok and d0 >= recent30 and (r["act"].get(d0) or (None,))[0] for d0, ok in r["days"].items()) for r in opened.values())
pmed = [statistics.median(a_[0] for d0, a_ in vd(r) if a_[0] is not None) for r in opened.values() if sum(a_[0] is not None for _, a_ in vd(r)) >= 5]
n_vdays = sum(sum(a_[0] is not None for _, a_ in vd(r)) for r in opened.values())
if A_STEPS:
    view("activity", "actglance", "Activity at a glance", "Physical activity at a glance",
         "Headline activity counts, then people with a valid day each calendar week. Click a box to open its chart.",
         glance([(show(n_steps30), "with step data", "valid days, last 30 days", "rq6"),
                 ("{:,}".format(int(statistics.median(pmed))) if len(pmed) >= MIN_N else "<5", "typical daily steps", "median of each person's median", "rq6"),
                 (show(n_vdays), "valid days with steps", "all people, all weeks", "rq6")]) +
         (legend([("People with a valid day that week", "s1", None)]) +
          lines([c[0] for c in cal_weeks], [("With a valid day", "s1", [None if small(c[2]) else c[2] for c in cal_weeks], None)],
                max([c[1] for c in cal_weeks] + [1]), "", "week starting", xfmt=lambda d0: d0.strftime("%d %b"),
                vmarks=[(monday(d0), lab) for d0, lab in HOLIDAYS]) if cal_weeks else ""),
         None, "Activity counts use valid days only, so days with the watch off most of the time do not look like inactive days.", defn=True)
    view("activity", "rq6", "Across pregnancy", "Activity across pregnancy",
         "Activity on valid days, week by week. Choose a measure. The line is the typical person; the shading shows the middle half of people.",
         {"steps": spread_chart(A_STEPS, "Daily steps", ""), "mvpa": spread_chart(A_MVPA, "Moderate + vigorous minutes per day", " min"),
          "dist": spread_chart(A_DIST, "Distance per day", " km"), "cover": count_chart(A_STEPS, "People with a valid day that week")},
         None, "Each person counts once per week (her average); weeks with fewer than 10 people are left out, and dashed lines mark the trimesters. "
         "Steps, intensity minutes (moderate plus vigorous, as Garmin counts them) and distance come from the daily summaries. "
         "Coverage shows how many people are behind each week; the first trimester is thin because most watches start around week 12.", defn=True,
         controls=[("m", "Measure", [("steps", "daily steps"), ("mvpa", "intensity minutes"), ("dist", "distance"), ("cover", "people per week")])])

# surveys
sv = sorted(survey, key=lambda x_: (x_[2], x_[0]))
labels = []
for _, l, o, _ in sv:
    if l not in labels:
        labels.append(l)
cnt = {(g, l): n for g, l, _, n in sv}
comp = {k: (d, u) for k, _, _, d, u in completion}
view("surveys", "surveys", "Responses", "Survey responses by time point",
     "Rows in each survey export (may include started but unfinished surveys). Due = linked open folders that reached the window start.",
     tbl(["Time point", "Participants", "Partners", "Completed of due (linked)"],
         [(l, show(cnt[("Participants", l)]) if ("Participants", l) in cnt else "-", show(cnt[("Partners", l)]) if ("Partners", l) in cnt else "-",
           "%s of %s" % (show(comp[l][0]), show(comp[l][1])) if l in comp else "-") for l in labels]),
     None, "Counts are rows per export file. 'Completed of due' uses only participants whose survey row links to an open Garmin folder "
     "and who have a gestational age, so it is smaller than the row counts. Postpartum windows need delivery dates: not yet included.")

# changes and definitions
chg = []
if last:
    for k, lab in (("folders", "Garmin participant folders"), ("open", "Open folders"), ("any_data", "With any Garmin data"), ("locked_top", "Locked top-level folders")):
        if k in last and last[k] != totals[k]:
            chg.append((lab, show(last[k]), show(totals[k])))
    for k, n in totals["surveys"].items():
        if last.get("surveys", {}).get(k) != n:
            chg.append(("Survey: " + k, show(last.get("surveys", {}).get(k, 0)), show(n)))
checks = [("CGM-like folders", ", ".join(cgm_hits) if cgm_hits else "none"), ("Locked top-level folders", ", ".join(root_locked) if root_locked else "none")]
view("about", "changes", "Changes", "Changes since last run%s" % (" (%s)" % last["date"] if last else ""), "Totals compared with the previous full read, plus access checks.",
     (tbl(["What", "Before", "Now"], chg) if chg else '<p class="sub">%s</p>' % ("No changes." if last else "First run: nothing to compare yet.")) + tbl(["Check", "Result"], checks),
     None, "Only a full read (without DASH_CACHE=1) moves the comparison point.")
hr_share = sum(r["hr_map"] for r in opened.values()), sum(r["daily_recs"] for r in opened.values())
view("about", "defs", "Definitions", "Definitions used", "Change with environment variables; quick rebuild with DASH_CACHE=1.",
     "<ul>%s</ul>" % "".join("<li>%s</li>" % escape(x_) for x_ in [
         "Valid day: daily summary with heart-rate samples in at least %g clock hours (DASH_VALID_DAY_H)." % VALID_DAY_H,
         "Valid night: sleep record with sleep stages and at least %g h asleep (DASH_VALID_NIGHT_H)." % VALID_NIGHT_H,
         "Ready for analysis: first survey plus at least %d valid nights within %d days of its date (DASH_READY_NIGHTS, DASH_READY_DAYS)." % (READY_NIGHTS, READY_DAYS),
         "Daily records with heart-rate samples: %s of %s." % (show(hr_share[0]), show(hr_share[1])),
         "Counts under 5 show as <5 and are not drawn. The last 2 days are left out of time charts (upload delay).",
         "Gestational age from %s." % (anchor_note or "-"),
         "Questionnaire columns used: %s." % ("; ".join("%s: %s" % (w, ", ".join("%s = %s" % kv for kv in sorted(c.items()))) for w, c in measure_cols.items() if c) or "none found")]),
     None, "These are first choices, open to change.")

# ---------- page ----------
stats = [("enrolled", show(len(study_rows)), "", "glance"), ("open", "%s/%s" % (show(n_open), show(len(folders))), delta("open", n_open), "access"),
         ("with data", show(len(any_data)), delta("any_data", len(any_data)), "api"),
         ("last day", latest.strftime("%d %b") if latest else "-", "", "since")]
strip = "".join('<a class="stat" href="#%s"><b>%s</b> %s%s</a>' % (v_, escape(val_), escape(lab), ' <span class="d">%s</span>' % escape(d) if d else "")
                for lab, val_, d, v_ in stats)
cmp = ('<button id="cmp" class="stat" aria-pressed="false" title="Faint copy of each chart from the run of %s">Compare with last run</button>' % last["date"] if prev else
       '<span class="stat muted" title="Needs a previous full run">Compare: from next full run</span>')
page = P.render("GLUCO-CGM (Spain)", "data read %s%s &middot; aggregates only" % (TODAY, " (rebuilt from cache)" if USE_CACHE and os.path.exists(CACHE) else ""), strip, options=cmp,
                groups=[("all", "all")] + [(k, lab) for k, (lab, _) in GROUPS.items()])

for name in ("dashboard_%s.html" % TODAY, "latest.html"):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(page)
if not USE_CACHE:  # only a full read moves the baseline; a dated copy builds the run history
    with open(last_path, "w") as f:
        json.dump(totals, f, indent=1)
    os.makedirs(os.path.join(OUT, "history"), exist_ok=True)
    with open(os.path.join(OUT, "history", "%s.json" % datetime.now().strftime("%Y-%m-%d_%H%M")), "w") as f:
        json.dump(totals, f, indent=1)
print("open %s of %s folders | any data %s | latest day %s" % (show(n_open), show(len(folders)), show(len(any_data)), latest))
print("saved %s (%.0f s)" % (os.path.join(OUT, "latest.html"), time.time() - t_start))
