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
import os, re, sys, json, glob, time, pickle, collections
from datetime import datetime, date, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from html import escape
from common import subdirs, load_json, read_csv, day, date_col, missing, MIN_N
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


def small(n):
    return n < MIN_N


def show(n):
    return "<5" if small(n) else str(n)


def pct_txt(k, n):
    return "<5" if small(k) else ("%.0f%%" % (100 * k / n) if n else "-")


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
         "day_h": {}, "night_h": {}, "night_spo2": {}, "hr_map": 0, "daily_recs": 0}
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
            r["night_h"][n["night"]] = max(r["night_h"].get(n["night"], 0), h)
            ok2 = bool(sc.spo2_night(n["api_spo2"], n["span_h"]).get("adequate"))
            r["night_spo2"][n["night"]] = r["night_spo2"].get(n["night"], False) or ok2
    if SDK and r["sdk_dir"]:
        r["signals"] = sdk_signals(d)
    return p, r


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
    enrol_week, model, model_col = collections.Counter(), {}, None
    if srows:
        ec = next((c for c in srows[0] if re.search(r"creation", c, re.I)), None) or date_col(srows)
        for row in srows:
            d0 = day(row.get(ec)) if ec else None
            if d0:
                enrol_week[monday(d0)] += 1
        for c in srows[0]:  # watch model: a model/device column with a few distinct values (not serial numbers)
            if re.search(r"model|device|watch", c, re.I) and not re.search(r"serial|number|id$|date", c, re.I):
                vals = {str(row.get(c)).strip() for row in srows if not missing(row.get(c))}
                if 2 <= len(vals) <= 6:
                    model_col = c
                    break
        if model_col:
            model = {p: str(row.get(model_col)).strip() for p, row in sc.link(srows, list(opened)).items() if not missing(row.get(model_col))}

    ids = list(opened)
    survey = []  # (group, label, order, rows)
    survey_dates = {}  # participant survey label -> {linked open folder: completion date} (participant-level, cache only)
    survey_week = collections.Counter()  # participant survey rows per calendar week (aggregate)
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
                anchor_note=anchor_note, t1_dates=t1_dates, survey_dates=survey_dates, survey_week=survey_week,
                enrol_week=enrol_week, model=model, model_col=model_col, root_dirs=root_dirs, root_locked=root_locked, last=last)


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
model, model_col = D.get("model", {}), D.get("model_col")
study_rows = [None] * D["n_study"]
opened = {p: r for p, r in people.items() if r is not None}
n_open = len(opened)
for r in opened.values():  # definitions applied here, so DASH_CACHE=1 can try other thresholds
    r["days"] = {dd: h >= VALID_DAY_H for dd, h in r["day_h"].items()}
    r["nights"] = {n: h >= VALID_NIGHT_H for n, h in r["night_h"].items()}
    r.setdefault("night_spo2", {})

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
    ga = collections.defaultdict(lambda: {"people": set(), "poss": 0, "vday": 0, "vnight": 0, "n7": 0, "spo2": 0, "anyp": set()})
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
                if dd in r["days"] or dd in r["nights"]:
                    g["anyp"].add(p)
            dd += timedelta(days=1)
    return ga


ga = ga_stats(set(opened))
season_of = lambda d0: {12: "Dec-Feb", 1: "Dec-Feb", 2: "Dec-Feb", 3: "Mar-May", 4: "Mar-May", 5: "Mar-May",
                        6: "Jun-Aug", 7: "Jun-Aug", 8: "Jun-Aug"}.get(d0.month, "Sep-Nov")
SPLITS = {}  # split name -> [(group label, ga stats)]
groups = collections.defaultdict(set)
for p, r in opened.items():
    if r["days"]:
        groups[season_of(min(r["days"]))].add(p)
SPLITS["season"] = [("started " + g, ga_stats(ps)) for g, ps in sorted(groups.items()) if len(ps) >= MIN_N]
groups = collections.defaultdict(set)
for p, m in model.items():
    groups[m].add(p)
SPLITS["model"] = [(g, ga_stats(ps)) for g, ps in sorted(groups.items(), key=lambda kv: -len(kv[1])) if len(ps) >= MIN_N][:3]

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


def hbars(rows, total, unit="of open folders", lab=200, prev=None):
    """prev: {label: % last run}, drawn as a faint outline shown only with "Compare with last run"."""
    """rows: (label, count). Bars as % of total; counts under 5 get no bar."""
    W, bh, gap = 760, 18, 8
    h = len(rows) * (bh + gap) + 26
    out = ['<svg viewBox="0 0 %d %d" role="img" style="max-height:%dpx;margin:auto 0">' % (W, h, int(h * 1.5))]  # few bars: do not blow up
    x0, x1 = lab, W - 70
    for t_ in (0, 50, 100):
        x = x0 + (x1 - x0) * t_ / 100
        out.append('<line x1="%.0f" x2="%.0f" y1="0" y2="%d" class="grid"/><text x="%.0f" y="%d" class="axis" text-anchor="middle">%d%%</text>' % (x, x, h - 18, x, h - 4, t_))
    for i, (label, k) in enumerate(rows):
        y = i * (bh + gap) + 4
        out.append('<text x="%d" y="%d" class="lab" text-anchor="end">%s</text>' % (lab - 8, y + bh - 5, escape(label)))
        txt = pct_txt(k, total)
        if prev and prev.get(label) is not None:
            out.append('<g class="ghost"><title>last run: %.0f%%</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="ghostr"/></g>' % (
                prev[label], x0, y - 2, max(2, (x1 - x0) * prev[label] / 100), bh + 4))
        if not small(k) and total:
            wbar = max(2, (x1 - x0) * k / total)
            out.append('<g><title>%s: %s (%s %s)</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="s1"/></g>' % (
                escape(label), show(k), txt, unit, x0, y, wbar, bh))
            out.append('<text x="%.1f" y="%d" class="val">%s</text>' % (x0 + wbar + 6, y + bh - 5, txt))
        else:
            out.append('<text x="%d" y="%d" class="val">%s</text>' % (x0 + 4, y + bh - 5, txt))
    out.append("</svg>")
    return "".join(out)


def lines(xs, series, ymax, ylab, xlab, shades=(), xfmt=str, marks=(), ghosts=(), vmarks=()):
    """ghosts: (css class, [y or None]) from the last run, shown only with "Compare with last run". vmarks: (x, label) faint lines."""
    """series: (name, css class, [y or None], overlay key or None). One y axis; None = gap (small count hidden).
    marks: (x, y, label, overlay key) drawn as diamonds. Overlay layers start hidden and are switched by buttons."""
    W, H, L, R, T, B = 760, 330, 48, 16, 14, 42
    sx = lambda i: L + (W - L - R) * (i / max(1, len(xs) - 1))
    sy = lambda v: T + (H - T - B) * (1 - v / ymax) if ymax else H - B
    out = ['<svg viewBox="0 0 %d %d" role="img">' % (W, H)]
    for a, b, lab in shades:
        idx = [i for i, x in enumerate(xs) if a <= x <= b]
        if idx:
            out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" class="shade"/><text x="%.1f" y="%d" class="axis">%s</text>' % (
                sx(idx[0]), T, max(4, sx(idx[-1]) - sx(idx[0])), H - T - B, sx(idx[0]) + 3, T + 11, escape(lab)))
    for t_ in (0, 0.5, 1):
        y = sy(ymax * t_)
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" text-anchor="end">%s</text>' % (
            L, W - R, y, y, L - 6, y + 4, ("%.0f" % (ymax * t_)) + ylab))
    step = max(1, len(xs) // 10)
    for i, x in enumerate(xs):
        if i % step == 0:
            out.append('<text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (sx(i), H - B + 16, escape(xfmt(x))))
    out.append('<text x="%d" y="%d" class="axis" text-anchor="middle">%s</text>' % ((W + L) // 2, H - 4, escape(xlab)))
    for x, lab in vmarks:
        if x in xs:
            out.append('<g><title>%s</title><line x1="%.1f" x2="%.1f" y1="%d" y2="%d" class="vmark"/><text x="%.1f" y="%d" class="axis vlab">%s</text></g>' % (
                escape(lab), sx(xs.index(x)), sx(xs.index(x)), T, H - B, sx(xs.index(x)) + 3, H - B - 4, escape(lab)))
    for cls, ys in ghosts:
        pts = [(i, v) for i, v in enumerate(ys) if v is not None]
        if len(pts) > 1:
            out.append('<polyline points="%s" class="line ghostl %s"/>' % (" ".join("%.1f,%.1f" % (sx(i), sy(v)) for i, v in pts), cls))
    for name, cls, ys, ov in series:
        g = ['<g class="%s"%s>' % ("ov" if ov else "", ' data-ov="%s"' % ov if ov else "")]
        seg = []
        for i, v in enumerate(ys + [None]):
            if v is None:
                if len(seg) > 1:
                    g.append('<polyline points="%s" class="line %s%s"/>' % (" ".join("%.1f,%.1f" % (sx(j), sy(u)) for j, u in seg), cls, " dash" if ov else ""))
                seg = []
            else:
                seg.append((i, v))
        for i, v in enumerate(ys):
            if v is not None:
                g.append('<g><title>%s, %s: %.0f%s</title><circle cx="%.1f" cy="%.1f" r="8" class="hit"/><circle cx="%.1f" cy="%.1f" r="3" class="dot %s"/></g>' % (
                    escape(name), escape(xfmt(xs[i])), v, ylab, sx(i), sy(v), sx(i), sy(v), cls))
        g.append("</g>")
        out.append("".join(g))
    for x, v, lab, ov in marks:
        if x in xs and v is not None:
            cx, cy = sx(xs.index(x)), sy(v)
            out.append('<g class="ov" data-ov="%s"><title>%s</title><path d="M%.1f %.1fl7 7-7 7-7-7z" class="mark"/><text x="%.1f" y="%.1f" class="val" text-anchor="middle">%s</text></g>' % (
                ov, escape(lab), cx, cy - 7, cx, cy - 12, escape(lab.split(":")[-1].strip())))
    out.append("</svg>")
    return "".join(out)


def tbl(head, rows):
    h = "".join("<th>%s</th>" % escape(str(c)) for c in head)
    b = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % escape(str(c)) for c in r) for r in rows)
    return "<table><tr>%s</tr>%s</table>" % (h, b)


def legend(items):
    """items: (name, css class, overlay key or None). Overlay keys show only when that overlay is on."""
    return '<div class="legend">%s</div>' % "".join('<span class="key%s"%s><i class="%s"></i>%s</span>' % (
        " ov" if ov else "", ' data-ov="%s"' % ov if ov else "", cls, escape(name)) for name, cls, ov in items)


def delta(key, now):
    if not last or key not in last:
        return ""
    d = now - last[key]
    return "%+d" % d if d else ""


TABS = [("overview", "Overview"), ("coverage", "Coverage"), ("time", "Over time"), ("surveys", "Surveys"), ("about", "Changes and definitions")]
VIEWS = []  # dicts: id, tab, label, title, sub, defn, chart, table, about, overlays [(key, label)]


def view(tab, vid, label, title, sub, chart, table=None, about="", defn=False, overlays=(), controls=()):
    """chart: html, or {variant key: html} chosen by controls [(name, label, [(value, label)])]; key = values joined by "|".
    overlays: (key, button label, one-line note shown while on). One overlay at a time."""
    VIEWS.append(dict(id=vid, tab=tab, label=label, title=title, sub=sub, chart=chart, table=table, about=about, defn=defn,
                      overlays=list(overlays), controls=list(controls)))


HOLIDAYS = [(date(2026, 3, 29), "clocks forward"), (date(2026, 4, 5), "Easter"), (date(2026, 8, 15), "mid-August"),
            (date(2026, 10, 25), "clocks back"), (date(2026, 12, 25), "Christmas"), (date(2027, 1, 6), "Reyes"),
            (date(2027, 3, 28), "clocks forward")]


# overview
view("overview", "ready", "Ready for analysis", "Ready for analysis",
     "Bars as %% of enrolled. Ready = survey plus %d+ valid nights within %d days of its date. Choose the survey window and the night rule." % (READY_NIGHTS, READY_DAYS),
     {"%s|%d" % k: hbars(f, f[0][1] or 1, "of enrolled") for k, f in FUNNELS.items()} if FUNNELS else hbars(funnel, funnel[0][1] or 1, "of enrolled"),
     tbl(["Step", "Participants"], [(s, show(k)) for s, k in funnel]),
     "Each bar is a step towards analysis. 'First survey (linked)' counts first-survey rows that match an open Garmin folder: "
     "people in locked folders drop out here, not because they skipped the survey. The last bar is the number that can enter a "
     "first-trimester sleep analysis today. The night rule shows how much the result depends on the valid-night definition.", defn=True,
     controls=[("win", "Survey", [("first", "first (9-15 wk)"), ("second", "second (24-30 wk)")]),
               ("rule", "Night rule", [(str(int(VALID_NIGHT_H)), "%d+ h (current)" % VALID_NIGHT_H)] + [(str(r_), "%d+ h" % r_) for r_ in (3, 4, 5) if r_ != int(VALID_NIGHT_H)])])
order = ["0-2 days", "3-7 days", "8-14 days", "over 14 days"]
n_since = sum(since.values())
view("overview", "since", "Still sending data", "Days since last Garmin data",
     "Out of %s participants with daily data." % show(n_since),
     hbars([(o, since[o]) for o in order], n_since, "of participants with data",
           prev={o: 100 * (prev["since"].get(o, 0)) / max(1, sum(prev["since"].values())) for o in order} if prev and prev.get("since") else None),
     tbl(["Days since last data", "Participants"], [(o, show(since[o])) for o in order]),
     "Files reach the TRE about 36 hours after recording, so 0-2 days is normal. Over 14 days usually means the watch is "
     "no longer worn or synced: worth raising with the study team (who they are stays in the TRE).")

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

    def wv(st, key, w, base="poss"):
        """% for week w, or None when fewer than 5 people (or 5 events) are behind it."""
        s = st.get(w)
        if not s or len(s["people"]) < MIN_N or not s[base]:
            return None
        num = len(s[key]) if isinstance(s[key], set) else s[key]
        den = len(s[base]) if isinstance(s[base], set) else s[base]
        return 100 * num / den if num >= MIN_N else None

    marks = []
    for key, a, b, done, due in completion:
        if due >= MIN_N and done >= MIN_N and a <= wks[-1]:
            marks.append((min(b, wks[-1]), 100 * done / due, "%s survey: %.0f%%" % (key, 100 * done / due), "survey"))
    g_prev = [("s1", [prev["ga"].get(str(w), [None, None])[0] for w in wks]), ("s2", [prev["ga"].get(str(w), [None, None])[1] for w in wks])] if prev and prev.get("ga") else ()
    base = legend([("Valid days", "s1", None), ("Valid nights", "s2", None), ("Still sending any data", "s3", "send"),
                   ("Survey completed (of due)", "s5", "survey"), ("Valid nights with 7+ h asleep", "s3", "n7")]) + \
        lines(wks, [("Valid days", "s1", [wv(ga, "vday", w) for w in wks], None), ("Valid nights", "s2", [wv(ga, "vnight", w) for w in wks], None),
                    ("Still sending any data", "s3", [wv(ga, "anyp", w, "people") for w in wks], "send"),
                    ("Valid nights with 7+ h asleep", "s3", [wv(ga, "n7", w, "vnight") for w in wks], "n7")],
              100, "%", "week of pregnancy", [(a, b, l) for a, b, l in WINDOWS], marks=marks, ghosts=g_prev)
    variants = {"none": base}
    for split, groups_ in SPLITS.items():
        if len(groups_) >= 2:
            cls = ["s1", "s2", "s3"]
            variants[split] = legend([("Valid nights, " + g, cls[i], None) for i, (g, _) in enumerate(groups_)]) + \
                lines(wks, [("Valid nights, " + g, cls[i], [wv(st, "vnight", w) for w in wks], None) for i, (g, st) in enumerate(groups_)],
                      100, "%", "week of pregnancy", [(a, b, l) for a, b, l in WINDOWS])
    ctrl = [("split", "Split by", [("none", "none")] + [(k, {"season": "start season", "model": "watch model"}[k]) for k in ("season", "model") if k in variants])]
    view("time", "ga", "By pregnancy week", "Valid days and nights by week of pregnancy",
         "% of possible days that were valid, among participants who had started wearing the watch and reached that week. "
         "Weeks with fewer than 5 people left out. Survey windows shaded.",
         variants if len(variants) > 1 else base,
         tbl(["Week", "People", "Valid days %", "Valid nights %", "Sending any data %", "7+ h of valid nights %"],
             [(w, show(len(ga[w]["people"])) if w in ga else "0",
               *["%.0f" % v if v is not None else "-" for v in (wv(ga, "vday", w), wv(ga, "vnight", w), wv(ga, "anyp", w, "people"), wv(ga, "n7", w, "vnight"))]) for w in wks]),
         "Gestational age from %s. Overlays and the split work one at a time; overlays show with Split by = none. "
         "Survey completion = completed / due, where due = reached the window start by the read date (open folders with a gestational age only)." % (anchor_note or "-"),
         defn=True, overlays=[("send", "Drop-out", "Dashed: % of people who reached the week with any Garmin data. The gap above the valid lines is wear too short to count; a fall in the dashed line is drop-out."),
                              ("survey", "Survey completion", "Diamonds: share of people due for each survey window who completed it."),
                              ("n7", "Sleep 7+ h", "Dashed: % of valid nights with at least 7 h asleep (recommended adult sleep).")],
         controls=ctrl if len(variants) > 1 else ())
    sp = [wv(ga, "spo2", w, "vnight") for w in wks]
    if any(v is not None for v in sp):
        view("time", "spo2", "SpO2 nights", "Valid nights with usable overnight SpO2, by week of pregnancy",
             "%% of valid nights with enough SpO2 readings (%d+ readings covering %d+ h of the night). Weeks with fewer than 5 people left out." % (sc.MIN_SPO2_READINGS, sc.MIN_SPO2_H),
             legend([("Usable SpO2, % of valid nights", "s1", None)]) + lines(wks, [("Usable SpO2", "s1", sp, None)], 100, "%", "week of pregnancy", [(a, b, l) for a, b, l in WINDOWS]),
             tbl(["Week", "Usable SpO2 % of valid nights"], [(w, "%.0f" % v if v is not None else "-") for w, v in zip(wks, sp)]),
             "From the Garmin Health API sleep records (SpO2 values during sleep), not the raw SDK. SpO2 depends on the watch setting "
             "for overnight pulse oximetry, so a low share can mean the setting was off rather than poor wear.", defn=True)
if cal_weeks:
    xs = [c[0] for c in cal_weeks]
    ymax = max(c[1] for c in cal_weeks) or 1
    hide = lambda v: None if small(v) else v
    vm = [(monday(d0), lab) for d0, lab in HOLIDAYS]
    view("time", "active", "By calendar week", "Started vs active, by calendar week",
         "Started = first Garmin day by that week. Active = at least one valid day that week. Counts under 5 and the current week left out. Faint lines: holidays and clock changes.",
         legend([("Started (cumulative)", "s1", None), ("Active (valid day)", "s2", None), ("Active (valid night)", "s3", "nights"),
                 ("New enrolments", "s5", "enrol"), ("Surveys completed", "s5", "surv")]) +
         lines(xs, [("Started (cumulative)", "s1", [hide(c[1]) for c in cal_weeks], None), ("Active (valid day)", "s2", [hide(c[2]) for c in cal_weeks], None),
                    ("Active (valid night)", "s3", [hide(c[3]) for c in cal_weeks], "nights"),
                    ("New enrolments", "s5", [hide(c[4]) for c in cal_weeks], "enrol"),
                    ("Surveys completed", "s5", [hide(c[5]) for c in cal_weeks], "surv")],
               ymax, "", "week starting", xfmt=lambda d0: d0.strftime("%d %b"), vmarks=vm),
         tbl(["Week starting", "Started", "Active (day)", "Active (night)", "New enrolments", "Surveys completed"],
             [(c[0], *[show(v) for v in c[1:]]) for c in cal_weeks]),
         "The gap between started and active is people who stopped wearing the watch or wear it too little for a valid day. "
         "Overlays show whether enrolment waves or survey reminders line up with changes in activity.", defn=True,
         overlays=[("nights", "Valid nights", "Dashed: people with at least one valid night that week."),
                   ("enrol", "New enrolments", "Dashed: people enrolled that week (study records)."),
                   ("surv", "Surveys completed", "Dashed: participant surveys completed that week (all time points).")])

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
    for k, lab in (("folders", "Garmin participant folders"), ("open", "Open folders"), ("any_data", "With any Garmin data"), ("ready", "Ready for analysis"), ("locked_top", "Locked top-level folders")):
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
         "Gestational age from %s." % (anchor_note or "-")]),
     None, "These are first choices, open to change.")

# ---------- page ----------
first_view = {}
for v in VIEWS:
    first_view.setdefault(v["tab"], v["id"])
stats = [("enrolled", show(len(study_rows)), "", "ready"), ("open", "%s/%s" % (show(n_open), show(len(folders))), delta("open", n_open), "access"),
         ("with data", show(len(any_data)), delta("any_data", len(any_data)), "api"), ("ready", show(ready), delta("ready", ready), "ready"),
         ("last day", latest.strftime("%d %b") if latest else "-", "", "since")]
strip = "".join('<a class="stat" href="#%s"><b>%s</b> %s%s</a>' % (v_, escape(val_), escape(lab), ' <span class="d">%s</span>' % escape(d) if d else "")
                for lab, val_, d, v_ in stats)
views_html = []
for v in VIEWS:
    dig = "".join('<label class="ctl">%s <select data-ctl="%s">%s</select></label>' % (escape(lab), n_, "".join(
        '<option value="%s">%s</option>' % (escape(val_), escape(ol)) for val_, ol in opts)) for n_, lab, opts in v["controls"])
    dig += "".join('<button class="ovb" data-ov="%s" data-note="%s" aria-pressed="false">%s</button>' % (k, escape(note), escape(lab)) for k, lab, note in v["overlays"])
    if v["table"]:
        dig += '<button class="tb" aria-pressed="false">Table</button>'
    if v["about"]:
        dig += '<button class="ab" aria-pressed="false">About this chart</button>'
    if isinstance(v["chart"], dict):
        default = "|".join(opts[0][0] for _, _, opts in v["controls"])
        chart = "".join('<div class="variant" data-key="%s"%s>%s</div>' % (escape(k), "" if k == default else " hidden", h_) for k, h_ in v["chart"].items())
    else:
        chart = v["chart"]
    views_html.append(
        '<article class="view" id="v-%s" data-tab="%s" hidden><div class="vhead"><h2>%s</h2><p class="sub">%s</p>%s<div class="dig">%s</div><p class="ovnote"></p></div>'
        '<div class="stage"><div class="chart">%s</div><div class="tablev">%s</div><aside class="about"><b>About this chart</b><p>%s</p></aside></div></article>' % (
            v["id"], v["tab"], escape(v["title"]), escape(v["sub"]), '<p class="defn">%s</p>' % escape(VD) if v["defn"] else "", dig,
            chart, v["table"] or "", escape(v["about"])))
subtabs = "".join('<a class="subtab" data-tab="%s" href="#%s">%s</a>' % (v["tab"], v["id"], escape(v["label"])) for v in VIEWS)
nav = "".join('<a class="tab" data-tab="%s" href="#%s">%s</a>' % (k, first_view.get(k, ""), escape(n)) for k, n in TABS if k in first_view)

page = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Spain dashboard</title><style>
:root{--surface:#fcfcfb;--panel:#ffffff;--ink:#0b0b0b;--ink2:#52514e;--muted:#8a8984;--grid:#e6e5e1;--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s5:#6b6a66;--s4:#c9c8c3;--shade:#f1f0ec}
@media (prefers-color-scheme:dark){:root{--surface:#1a1a19;--panel:#222220;--ink:#fff;--ink2:#c3c2b7;--muted:#9b9a93;--grid:#33332f;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s5:#b5b4ad;--s4:#55544f;--shade:#2b2b28}}
*{box-sizing:border-box}html,body{height:100%%;margin:0}
body{background:var(--surface);color:var(--ink);font:14px/1.4 Arial,"Liberation Sans",Helvetica,sans-serif;display:grid;grid-template-rows:auto minmax(0,1fr);overflow:hidden}
header{display:flex;align-items:baseline;gap:18px;flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--grid)}
h1{font-size:17px;margin:0}.meta{color:var(--muted);font-size:12px;overflow-wrap:anywhere}
.strip{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto}
.stat{padding:3px 10px;border:1px solid var(--grid);border-radius:999px;color:var(--ink2);text-decoration:none;white-space:nowrap}.stat b{color:var(--ink)}.stat:hover{border-color:var(--s1)}.d{color:var(--s1);font-size:12px}
.frame{display:grid;grid-template-columns:170px minmax(0,1fr) 64px;min-height:0}
nav{display:flex;flex-direction:column;gap:2px;padding:12px 8px;border-right:1px solid var(--grid)}
.tab{padding:9px 10px;border-radius:6px;color:var(--ink2);text-decoration:none}.tab:hover{background:var(--shade)}
.tab[aria-current]{background:var(--shade);color:var(--ink);font-weight:bold;box-shadow:inset 3px 0 0 var(--s1)}
.centre{display:grid;grid-template-rows:auto minmax(0,1fr) auto;min-height:0;padding:8px 20px 0}
.subtabs{display:flex;gap:6px;flex-wrap:wrap}.subtab{padding:5px 12px;border-radius:999px;border:1px solid var(--grid);color:var(--ink2);text-decoration:none}
.subtab[hidden]{display:none}.subtab[aria-current]{background:var(--s1);border-color:var(--s1);color:#fff}
.views{min-height:0;display:grid}.view{display:grid;grid-template-rows:auto minmax(0,1fr);min-height:0}.view[hidden]{display:none}
.vhead{padding:10px 0 6px}h2{font-size:16px;margin:0 0 2px}.sub{color:var(--ink2);margin:0}.defn{margin:4px 0 0;font-size:12px;color:var(--ink2);border-left:3px solid var(--s2);padding-left:8px}
.dig{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}.dig button{font:inherit;font-size:12px;padding:4px 10px;border-radius:6px;border:1px solid var(--grid);background:var(--panel);color:var(--ink2);cursor:pointer}
.dig button[aria-pressed="true"]{border-color:var(--ink2);color:var(--ink);background:var(--shade)}
.stage{position:relative;min-height:0;border:1px solid var(--grid);border-radius:10px;background:var(--panel);padding:10px;display:grid}
.chart{min-height:0;display:flex;flex-direction:column}.chart svg{flex:1;min-height:0;width:100%%;height:100%%}.fill-x{margin:auto 0;width:100%%}.fill-x svg{height:auto}
.tablev{display:none;overflow:auto;min-height:0}.view.show-table .tablev{display:block}.view.show-table .chart{display:none}
.about{display:none;position:absolute;top:10px;right:10px;width:min(340px,60%%);padding:12px 14px;background:var(--panel);border:1px solid var(--grid);border-radius:8px;box-shadow:0 4px 18px rgba(0,0,0,.12);color:var(--ink2)}
.view.show-about .about{display:block}.about p{margin:6px 0 0}
.pager{display:flex;justify-content:space-between;align-items:center;padding:8px 0 10px;color:var(--muted);font-size:12px}.pager a{color:var(--s1);text-decoration:none;font-size:14px}
.next{display:flex;align-items:center;justify-content:center;border-left:1px solid var(--grid);color:var(--s1);text-decoration:none;font-size:56px}.next:hover{background:var(--shade)}
.grid{stroke:var(--grid)}.axis{fill:var(--muted);font-size:11px}.lab{fill:var(--ink2);font-size:12px}.val{fill:var(--ink);font-size:12px}
.s1{fill:var(--s1)}.s2{fill:var(--s2)}.s3{fill:var(--s3)}.s5{fill:var(--s5)}.s4{fill:var(--s4)}.shade{fill:var(--shade)}.hit{fill:transparent}.mark{fill:var(--s5)}
.line{fill:none;stroke-width:2}.line.dash{stroke-dasharray:5 4}.line.s1{stroke:var(--s1)}.line.s2{stroke:var(--s2)}.line.s3{stroke:var(--s3)}
.dot.s1{fill:var(--s1)}.dot.s2{fill:var(--s2)}.dot.s3{fill:var(--s3)}
.ov{display:none}.ov.on{display:inline}g.ov.on{display:inline}
.ghost,.ghostl{display:none}body.compare .ghost{display:inline}body.compare .ghostl{display:inline}.ghostr{fill:none;stroke:var(--muted);stroke-dasharray:3 3}
.ghostl{stroke-width:1.5;stroke-dasharray:2 4;opacity:.55}.vmark{stroke:var(--muted);stroke-dasharray:2 3;opacity:.6}.vlab{font-size:10px}
.ovnote{margin:6px 0 0;font-size:12px;color:var(--ink2);min-height:0}.ovnote:empty{display:none}
.ctl{font-size:12px;color:var(--ink2)}.ctl select{font:inherit;font-size:12px;padding:3px 6px;border-radius:6px;border:1px solid var(--grid);background:var(--panel);color:var(--ink)}
.variant[hidden]{display:none}.variant{display:flex;flex-direction:column;flex:1;min-height:0}.variant svg{flex:1;min-height:0;width:100%%;height:100%%}
button.stat{font:inherit;background:none;cursor:pointer}button.stat[aria-pressed="true"]{border-color:var(--ink2);color:var(--ink);background:var(--shade)}.muted{color:var(--muted)}
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--ink2);margin:0 0 4px}.key i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle}
.key i.s1{background:var(--s1)}.key i.s2{background:var(--s2)}.key i.s3{background:var(--s3)}.key i.s5{background:var(--s5)}.key i.s4{background:var(--s4)}
table{border-collapse:collapse}td,th{padding:4px 14px 4px 0;text-align:left;border-bottom:1px solid var(--grid)}ul{margin:0;padding-left:18px}li{margin:4px 0}
@media (max-width:820px){body{overflow:auto;display:block}.frame{grid-template-columns:1fr}nav{flex-direction:row;flex-wrap:wrap;border-right:0}.next{display:none}.stage{min-height:60vh}}
</style></head><body>
<header><h1>GLUCO-CGM (Spain)</h1><span class="meta">data read %s%s &middot; aggregates only &middot; keys: &larr; &rarr;</span><div class="strip">%s%s</div></header>
<div class="frame"><nav>%s</nav>
<div class="centre"><div class="subtabs">%s</div><div class="views">%s</div>
<div class="pager"><a id="prev" href="#">&larr; previous</a><span id="pos"></span><a id="nxt" href="#">next &rarr;</a></div></div>
<a class="next" id="bignext" href="#" title="Next chart">&rsaquo;</a></div>
<script>
const V=%s;
function cur(){const h=location.hash.slice(1);return V.find(v=>v.id===h)||V[0];}
function show(){const v=cur(),i=V.indexOf(v);
 document.querySelectorAll('.view').forEach(e=>e.hidden=e.id!=='v-'+v.id);
 document.querySelectorAll('.tab').forEach(a=>a.dataset.tab===v.tab?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current'));
 document.querySelectorAll('.subtab').forEach(a=>{a.hidden=a.dataset.tab!==v.tab;a.getAttribute('href')==='#'+v.id?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current');});
 const p=V[(i-1+V.length)%%V.length],n=V[(i+1)%%V.length];
 document.getElementById('prev').href='#'+p.id;document.getElementById('prev').textContent='\\u2190 '+p.label;
 document.getElementById('nxt').href='#'+n.id;document.getElementById('nxt').textContent=n.label+' \\u2192';
 document.getElementById('bignext').href='#'+n.id;document.getElementById('pos').textContent=(i+1)+' of '+V.length;}
document.querySelectorAll('.view').forEach(view=>{
 const note=view.querySelector('.ovnote');
 view.querySelectorAll('.ovb').forEach(b=>b.onclick=()=>{const on=b.getAttribute('aria-pressed')!=='true';
  view.querySelectorAll('.ovb').forEach(o=>{o.setAttribute('aria-pressed','false');view.querySelectorAll('.ov[data-ov="'+o.dataset.ov+'"]').forEach(e=>e.classList.remove('on'));});
  if(on){b.setAttribute('aria-pressed','true');view.querySelectorAll('.ov[data-ov="'+b.dataset.ov+'"]').forEach(e=>e.classList.add('on'));}
  note.textContent=on?b.dataset.note:'';});
 const sels=[...view.querySelectorAll('select[data-ctl]')];
 sels.forEach(s=>s.onchange=()=>{const k=sels.map(x=>x.value).join('|');
  view.querySelectorAll('.variant').forEach(d=>d.hidden=d.dataset.key!==k);});
 const tb=view.querySelector('.tb');if(tb)tb.onclick=()=>{const on=!view.classList.contains('show-table');view.classList.toggle('show-table',on);tb.setAttribute('aria-pressed',on);};
 const ab=view.querySelector('.ab');if(ab)ab.onclick=()=>{const on=!view.classList.contains('show-about');view.classList.toggle('show-about',on);ab.setAttribute('aria-pressed',on);};});
document.addEventListener('keydown',e=>{if(e.target.tagName==='INPUT')return;const i=V.indexOf(cur());
 if(e.key==='ArrowRight')location.hash=V[(i+1)%%V.length].id;if(e.key==='ArrowLeft')location.hash=V[(i-1+V.length)%%V.length].id;});
const cmp=document.getElementById('cmp');if(cmp)cmp.onclick=()=>{const on=!document.body.classList.contains('compare');
 document.body.classList.toggle('compare',on);cmp.setAttribute('aria-pressed',on);};
window.addEventListener('hashchange',show);show();
</script></body></html>""" % (
    TODAY, " (rebuilt from cache)" if USE_CACHE and os.path.exists(CACHE) else "", strip,
    '<button id="cmp" class="stat" aria-pressed="false" title="Faint copy of each chart from the run of %s">Compare with last run</button>' % last["date"] if prev else
    '<span class="stat muted" title="Needs a previous full run">Compare: from next full run</span>',
    nav, subtabs, "".join(views_html),
    json.dumps([{"id": v["id"], "tab": v["tab"], "label": v["label"]} for v in VIEWS]))

for name in ("dashboard_%s.html" % TODAY, "latest.html"):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(page)
if not USE_CACHE:  # only a full read moves the baseline; a dated copy builds the run history
    with open(last_path, "w") as f:
        json.dump(totals, f, indent=1)
    os.makedirs(os.path.join(OUT, "history"), exist_ok=True)
    with open(os.path.join(OUT, "history", "%s.json" % datetime.now().strftime("%Y-%m-%d_%H%M")), "w") as f:
        json.dump(totals, f, indent=1)
print("open %s of %s folders | any data %s | ready %s | latest day %s" % (show(n_open), show(len(folders)), show(len(any_data)), show(ready), latest))
print("saved %s (%.0f s)" % (os.path.join(OUT, "latest.html"), time.time() - t_start))
