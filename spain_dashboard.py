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
from common import subdirs, load_json, read_csv, day, date_col, MIN_N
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
         "day_h": {}, "night_h": {}, "hr_map": 0, "daily_recs": 0}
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
    try:
        n_study = len(read_csv(sc.study_file())) if sc.study_file() else 0
    except (OSError, PermissionError):
        n_study = 0

    ids = list(opened)
    survey = []  # (group, label, order, rows)
    survey_people = {}  # participant survey label -> set of linked open folders (participant-level, cache only)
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
            survey_people[label] = set(sc.link(rows, ids))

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
                anchor_note=anchor_note, t1_dates=t1_dates, survey_people=survey_people, root_dirs=root_dirs, root_locked=root_locked, last=last)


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
survey_people = D.get("survey_people", {})  # older caches lack it: survey overlay then stays empty
study_rows = [None] * D["n_study"]
opened = {p: r for p, r in people.items() if r is not None}
n_open = len(opened)
for r in opened.values():  # definitions applied here, so DASH_CACHE=1 can try other thresholds
    r["days"] = {dd: h >= VALID_DAY_H for dd, h in r["day_h"].items()}
    r["nights"] = {n: h >= VALID_NIGHT_H for n, h in r["night_h"].items()}

# ---------- aggregates ----------
any_data = [p for p, r in opened.items() if r["days"] or r["nights"]]
all_days = [dd for r in opened.values() for dd in r["days"]]
latest = max(all_days) if all_days else None
ready = 0
for p, d0 in t1_dates.items():
    nights = opened[p]["nights"]
    if sum(ok for n, ok in nights.items() if d0 <= n < d0 + timedelta(days=READY_DAYS)) >= READY_NIGHTS:
        ready += 1
funnel = [("Enrolled", len(study_rows)), ("Garmin folder open", n_open), ("Any Garmin data", len(any_data)),
          ("First survey (linked)", len(t1_dates)), ("Ready (%d+ nights in %d d)" % (READY_NIGHTS, READY_DAYS), ready)]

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
ga = collections.defaultdict(lambda: {"people": set(), "poss": 0, "vday": 0, "vnight": 0, "anyp": set()})
for p, a in anchor.items():
    r = opened.get(p)
    if not r or not r["days"]:
        continue
    first = min(list(r["days"]) + list(r["nights"]))
    dd = first
    while dd <= TODAY - timedelta(days=2):  # last 2 days left out: files land about 36 h late
        w = sc.ga_week(a, dd)
        if 4 <= w <= 42:
            g = ga[w]
            g["people"].add(p)
            g["poss"] += 1
            g["vday"] += bool(r["days"].get(dd))
            g["vnight"] += bool(r["nights"].get(dd))
            if dd in r["days"] or dd in r["nights"]:
                g["anyp"].add(p)
        dd += timedelta(days=1)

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
        cal_weeks.append((w, cum, active[w], active_n[w]))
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
          "surveys": {"%s %s" % (g, l): n for g, l, _, n in survey}}


# ---------- HTML pieces ----------
# Layout (v3): no page scroll. One chart in the centre; headline strip on top; tabs on the left; views of the tab above
# the chart; dig-in buttons (overlays, chart/table, about this chart) under the title; previous/next below; next on the right.
VD = "Valid day = heart-rate samples in %g+ clock hours. Valid night = staged sleep with %g+ h asleep." % (VALID_DAY_H, VALID_NIGHT_H)


def hbars(rows, total, unit="of open folders", lab=200):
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
        if not small(k) and total:
            wbar = max(2, (x1 - x0) * k / total)
            out.append('<g><title>%s: %s (%s %s)</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="s1"/></g>' % (
                escape(label), show(k), txt, unit, x0, y, wbar, bh))
            out.append('<text x="%.1f" y="%d" class="val">%s</text>' % (x0 + wbar + 6, y + bh - 5, txt))
        else:
            out.append('<text x="%d" y="%d" class="val">%s</text>' % (x0 + 4, y + bh - 5, txt))
    out.append("</svg>")
    return "".join(out)


def lines(xs, series, ymax, ylab, xlab, shades=(), xfmt=str, marks=()):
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


def view(tab, vid, label, title, sub, chart, table=None, about="", defn=False, overlays=()):
    VIEWS.append(dict(id=vid, tab=tab, label=label, title=title, sub=sub, chart=chart, table=table, about=about, defn=defn, overlays=list(overlays)))


# overview
view("overview", "ready", "Ready for analysis", "Ready for analysis",
     "Bars as %% of enrolled. Ready = first survey plus %d+ valid nights within %d days of its date." % (READY_NIGHTS, READY_DAYS),
     hbars(funnel, funnel[0][1] or 1, "of enrolled"), tbl(["Step", "Participants"], [(s, show(k)) for s, k in funnel]),
     "Each bar is a step towards analysis. 'First survey (linked)' counts first-survey rows that match an open Garmin folder: "
     "people in locked folders drop out here, not because they skipped the survey. The last bar is the number that can enter a "
     "first-trimester sleep analysis today.", defn=True)
order = ["0-2 days", "3-7 days", "8-14 days", "over 14 days"]
n_since = sum(since.values())
view("overview", "since", "Still sending data", "Days since last Garmin data",
     "Out of %s participants with daily data." % show(n_since),
     hbars([(o, since[o]) for o in order], n_since, "of participants with data"),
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
     hbars(api_rows, n_open), tbl(["Data type (folder)", "Participants", "% of open"], [(t_, show(k), pct_txt(k, n_open)) for t_, k in api_rows]),
     "Each bar is one folder under api/. These are summaries Garmin has already processed (daily totals, sleep stages, SpO2 "
     "spot values), not raw signals. userpermissionchange is an admin record, not health data.")
if SDK:
    sdk_rows = sorted(((s, sdk_cov[s]) for s in SIGNALS), key=lambda kv: -kv[1])
    view("coverage", "sdk", "SDK", "SDK: participants with any files, by signal",
         "Out of %s open folders, from file names only." % show(n_open),
         hbars(sdk_rows, n_open), tbl(["Signal", "Participants", "% of open"], [(s, show(k), pct_txt(k, n_open)) for s, k in sdk_rows]),
         "Raw watch signals. Counted from file names, so a person with one file counts. The file name does not give the day, "
         "so daily SDK coverage would need every file opened (about 10-13 hours); left out for now. Gyroscope seems to run "
         "only in the first weeks after set-up.")

# over time
wks = sorted(ga)
if wks:
    wks = list(range(wks[0], wks[-1] + 1))
    ok_w = lambda w: w in ga and len(ga[w]["people"]) >= MIN_N and ga[w]["poss"]
    val = lambda w, key: (100 * ga[w][key] / ga[w]["poss"]) if ok_w(w) else None
    anyp = lambda w: (100 * len(ga[w]["anyp"]) / len(ga[w]["people"])) if ok_w(w) and len(ga[w]["anyp"]) >= MIN_N else None
    marks = []
    for key, a, b, done, due in completion:
        if due >= MIN_N and done >= MIN_N:
            marks.append((min(b, wks[-1]) if a <= wks[-1] else None, 100 * done / due, "%s survey: %.0f%%" % (key, 100 * done / due), "survey"))
    marks = [m for m in marks if m[0] is not None]
    view("time", "ga", "By pregnancy week", "Valid days and nights by week of pregnancy",
         "% of possible days that were valid, among participants who had started wearing the watch and reached that week. "
         "Weeks with fewer than 5 people left out. Survey windows shaded.",
         legend([("Valid days", "s1", None), ("Valid nights", "s2", None), ("Still sending any data", "s3", "send"), ("Survey completed (of due)", "s5", "survey")]) +
         lines(wks, [("Valid days", "s1", [val(w, "vday") for w in wks], None), ("Valid nights", "s2", [val(w, "vnight") for w in wks], None),
                     ("Still sending any data", "s3", [anyp(w) for w in wks], "send")],
               100, "%", "week of pregnancy", [(a, b, l) for a, b, l in WINDOWS], marks=marks),
         tbl(["Week", "People", "Valid days %", "Valid nights %", "Sending any data %"],
             [(w, show(len(ga[w]["people"])) if w in ga else "0", "%.0f" % val(w, "vday") if val(w, "vday") is not None else "-",
               "%.0f" % val(w, "vnight") if val(w, "vnight") is not None else "-", "%.0f" % anyp(w) if anyp(w) is not None else "-") for w in wks]),
         "Gestational age from %s. 'Still sending any data' = share of people who reached that week with any Garmin day or night in it: "
         "the gap above the valid lines is wear that was too short, the drop of the line itself is drop-out. Survey completion = "
         "completed / due, where due = reached the window start by the read date (open folders with a gestational age only)." % (anchor_note or "-"),
         defn=True, overlays=[("send", "Drop-out"), ("survey", "Survey completion")])
if cal_weeks:
    xs = [c[0] for c in cal_weeks]
    ymax = max(c[1] for c in cal_weeks) or 1
    hide = lambda v: None if small(v) else v
    view("time", "active", "By calendar week", "Started vs active, by calendar week",
         "Started = first Garmin day by that week. Active = at least one valid day that week. Counts under 5 and the current week left out.",
         legend([("Started (cumulative)", "s1", None), ("Active (valid day)", "s2", None), ("Active (valid night)", "s3", "nights")]) +
         lines(xs, [("Started (cumulative)", "s1", [hide(c[1]) for c in cal_weeks], None), ("Active (valid day)", "s2", [hide(c[2]) for c in cal_weeks], None),
                    ("Active (valid night)", "s3", [hide(c[3]) for c in cal_weeks], "nights")],
               ymax, "", "week starting", xfmt=lambda d0: d0.strftime("%d %b")),
         tbl(["Week starting", "Started", "Active (day)", "Active (night)"], [(c[0], show(c[1]), show(c[2]), show(c[3])) for c in cal_weeks]),
         "The gap between started and active is people who have stopped wearing the watch, or wear it too little for a valid day. "
         "The night overlay shows how many of them also give usable sleep.", defn=True, overlays=[("nights", "Valid nights")])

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
    dig = "".join('<button class="ovb" data-ov="%s" aria-pressed="false">%s</button>' % (k, escape(lab)) for k, lab in v["overlays"])
    if v["table"]:
        dig += '<button class="tb" aria-pressed="false">Table</button>'
    if v["about"]:
        dig += '<button class="ab" aria-pressed="false">About this chart</button>'
    views_html.append(
        '<article class="view" id="v-%s" data-tab="%s" hidden><div class="vhead"><h2>%s</h2><p class="sub">%s</p>%s<div class="dig">%s</div></div>'
        '<div class="stage"><div class="chart">%s</div><div class="tablev">%s</div><aside class="about"><b>About this chart</b><p>%s</p></aside></div></article>' % (
            v["id"], v["tab"], escape(v["title"]), escape(v["sub"]), '<p class="defn">%s</p>' % escape(VD) if v["defn"] else "", dig,
            v["chart"], v["table"] or "", escape(v["about"])))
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
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--ink2);margin:0 0 4px}.key i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle}
.key i.s1{background:var(--s1)}.key i.s2{background:var(--s2)}.key i.s3{background:var(--s3)}.key i.s5{background:var(--s5)}.key i.s4{background:var(--s4)}
table{border-collapse:collapse}td,th{padding:4px 14px 4px 0;text-align:left;border-bottom:1px solid var(--grid)}ul{margin:0;padding-left:18px}li{margin:4px 0}
@media (max-width:820px){body{overflow:auto;display:block}.frame{grid-template-columns:1fr}nav{flex-direction:row;flex-wrap:wrap;border-right:0}.next{display:none}.stage{min-height:60vh}}
</style></head><body>
<header><h1>GLUCO-CGM (Spain)</h1><span class="meta">data read %s%s &middot; aggregates only &middot; keys: &larr; &rarr;</span><div class="strip">%s</div></header>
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
 view.querySelectorAll('.ovb').forEach(b=>b.onclick=()=>{const on=b.getAttribute('aria-pressed')!=='true';b.setAttribute('aria-pressed',on);
  view.querySelectorAll('[data-ov="'+b.dataset.ov+'"]').forEach(e=>{if(e!==b)e.classList.toggle('on',on);});});
 const tb=view.querySelector('.tb');if(tb)tb.onclick=()=>{const on=!view.classList.contains('show-table');view.classList.toggle('show-table',on);tb.setAttribute('aria-pressed',on);};
 const ab=view.querySelector('.ab');if(ab)ab.onclick=()=>{const on=!view.classList.contains('show-about');view.classList.toggle('show-about',on);ab.setAttribute('aria-pressed',on);};});
document.addEventListener('keydown',e=>{if(e.target.tagName==='INPUT')return;const i=V.indexOf(cur());
 if(e.key==='ArrowRight')location.hash=V[(i+1)%%V.length].id;if(e.key==='ArrowLeft')location.hash=V[(i-1+V.length)%%V.length].id;});
window.addEventListener('hashchange',show);show();
</script></body></html>""" % (
    TODAY, " (rebuilt from cache)" if USE_CACHE and os.path.exists(CACHE) else "", strip, nav, subtabs, "".join(views_html),
    json.dumps([{"id": v["id"], "tab": v["tab"], "label": v["label"]} for v in VIEWS]))

for name in ("dashboard_%s.html" % TODAY, "latest.html"):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(page)
if not USE_CACHE:  # only a full read moves the baseline
    with open(last_path, "w") as f:
        json.dump(totals, f, indent=1)
print("open %s of %s folders | any data %s | ready %s | latest day %s" % (show(n_open), show(len(folders)), show(len(any_data)), show(ready), latest))
print("saved %s (%.0f s)" % (os.path.join(OUT, "latest.html"), time.time() - t_start))
