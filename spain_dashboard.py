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

    survey = []  # (group, label, order, rows)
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
            n = len(read_csv(f))
        except (OSError, PermissionError):
            continue
        survey.append((grp, label, order, n))

    ids = list(opened)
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
                anchor_note=anchor_note, t1_dates=t1_dates, root_dirs=root_dirs, root_locked=root_locked, last=last)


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
ga = collections.defaultdict(lambda: {"people": set(), "poss": 0, "vday": 0, "vnight": 0})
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
        dd += timedelta(days=1)

# active over calendar weeks
monday = lambda d0: d0 - timedelta(days=d0.weekday())
started, active = collections.Counter(), collections.Counter()
weeks_all = set()
for r in opened.values():
    if not r["days"]:
        continue
    first = monday(min(r["days"]))
    for w in {monday(dd) for dd, ok in r["days"].items() if ok}:
        active[w] += 1
    weeks_all.add(first)
    started[first] += 1
cal_weeks = []
if weeks_all:
    w, cum = min(weeks_all), 0
    while w < monday(TODAY - timedelta(days=2)):  # current week and upload delay left out
        cum += started[w]
        cal_weeks.append((w, cum, active[w]))
        w += timedelta(days=7)

since = collections.Counter()
for r in opened.values():
    if not r["days"]:
        continue
    gap = (TODAY - max(r["days"])).days
    since["0-2 days" if gap <= 2 else "3-7 days" if gap <= 7 else "8-14 days" if gap <= 14 else "over 14 days"] += 1

# CGM and locked-folder checks
cgm_hits = [dn for dn in root_dirs if re.search(r"cgm|glucose|libre|dexcom", dn, re.I) and not re.search(r"byod", dn, re.I)]
totals = {"date": str(TODAY), "folders": len(folders), "open": n_open, "any_data": len(any_data), "ready": ready,
          "locked_top": len(root_locked), "cgm_folders": len(cgm_hits),
          "surveys": {"%s %s" % (g, l): n for g, l, _, n in survey}}


# ---------- HTML pieces ----------
def hbars(rows, total, unit="of open folders", lab=190):
    """rows: (label, count). Bars as % of total; counts under 5 get no bar."""
    W, bh, gap = 640, 16, 8
    h = len(rows) * (bh + gap) + 24
    out = ['<svg viewBox="0 0 %d %d" role="img" class="chart">' % (W, h)]
    x0, x1 = lab, W - 70
    for t in (0, 50, 100):
        x = x0 + (x1 - x0) * t / 100
        out.append('<line x1="%.0f" x2="%.0f" y1="0" y2="%d" class="grid"/><text x="%.0f" y="%d" class="axis" text-anchor="middle">%d%%</text>' % (x, x, h - 18, x, h - 4, t))
    for i, (label, k) in enumerate(rows):
        y = i * (bh + gap) + 4
        out.append('<text x="%d" y="%d" class="lab" text-anchor="end">%s</text>' % (lab - 8, y + bh - 4, escape(label)))
        txt = pct_txt(k, total)
        if not small(k) and total:
            wbar = max(2, (x1 - x0) * k / total)
            out.append('<g><title>%s: %s (%s %s)</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="s1"/></g>' % (
                escape(label), show(k), txt, unit, x0, y, wbar, bh))
            out.append('<text x="%.1f" y="%d" class="val">%s</text>' % (x0 + wbar + 6, y + bh - 4, txt))
        else:
            out.append('<text x="%d" y="%d" class="val">%s</text>' % (x0 + 4, y + bh - 4, txt))
    out.append("</svg>")
    return "".join(out)


def table(head, rows):
    h = "".join("<th>%s</th>" % escape(str(c)) for c in head)
    b = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % escape(str(c)) for c in r) for r in rows)
    return "<details><summary>Table</summary><table><tr>%s</tr>%s</table></details>" % (h, b)


def lines(xs, series, ymax, ylab, xlab, shades=(), xfmt=str):
    """series: (name, css class, [y or None]). One y axis. None = gap (hidden small count)."""
    W, H, L, R, T, B = 680, 260, 48, 16, 12, 40
    sx = lambda i: L + (W - L - R) * (i / max(1, len(xs) - 1))
    sy = lambda v: T + (H - T - B) * (1 - v / ymax) if ymax else H - B
    out = ['<svg viewBox="0 0 %d %d" role="img" class="chart">' % (W, H)]
    for a, b, lab in shades:
        idx = [i for i, x in enumerate(xs) if a <= x <= b]
        if idx:
            out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" class="shade"/><text x="%.1f" y="%d" class="axis">%s</text>' % (
                sx(idx[0]), T, max(4, sx(idx[-1]) - sx(idx[0])), H - T - B, sx(idx[0]) + 3, T + 10, escape(lab)))
    for t in (0, 0.5, 1):
        y = sy(ymax * t)
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" text-anchor="end">%s</text>' % (
            L, W - R, y, y, L - 6, y + 4, ("%.0f" % (ymax * t)) + ylab))
    step = max(1, len(xs) // 10)
    for i, x in enumerate(xs):
        if i % step == 0:
            out.append('<text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (sx(i), H - B + 16, escape(xfmt(x))))
    out.append('<text x="%d" y="%d" class="axis" text-anchor="middle">%s</text>' % ((W + L) // 2, H - 4, escape(xlab)))
    for name, cls, ys in series:
        seg = []
        for i, v in enumerate(ys + [None]):
            if v is None:
                if len(seg) > 1:
                    out.append('<polyline points="%s" class="line %s"/>' % (" ".join("%.1f,%.1f" % (sx(j), sy(u)) for j, u in seg), cls))
                seg = []
            else:
                seg.append((i, v))
        for i, v in enumerate(ys):
            if v is not None:
                out.append('<g><title>%s, %s: %.0f%s</title><circle cx="%.1f" cy="%.1f" r="7" class="hit"/><circle cx="%.1f" cy="%.1f" r="2.5" class="dot %s"/></g>' % (
                    escape(name), escape(xfmt(xs[i])), v, ylab, sx(i), sy(v), sx(i), sy(v), cls))
    out.append("</svg>")
    leg = "".join('<span class="key"><i class="%s"></i>%s</span>' % (cls, escape(name)) for name, cls, _ in series)
    return '<div class="legend">%s</div>%s' % (leg, "".join(out))


def tile(label, value, note="", tab="overview"):
    return '<a class="tile" href="#%s"><div class="tv">%s</div><div class="tl">%s</div><div class="tn">%s</div></a>' % (tab, escape(str(value)), escape(label), escape(note))


def go(tab, text):
    """Link to another tab."""
    return ' <a class="go" href="#%s">%s &rarr;</a>' % (tab, escape(text))


def delta(key, now):
    if not last or key not in last:
        return ""
    d = now - last[key]
    return "%+d since %s" % (d, last.get("date", "last run")) if d else "no change since %s" % last.get("date", "last run")


# ---------- build the page ----------
TABS = [("overview", "Overview"), ("coverage", "Coverage"), ("time", "Over time"), ("surveys", "Surveys"), ("about", "Changes and definitions")]
S = collections.defaultdict(list)


def add(tab, html, pos=None):
    S[tab].insert(len(S[tab]) if pos is None else pos, html)


TILES = '<div class="tiles">%s</div>' % "".join([
    tile("enrolled (study records)", show(len(study_rows)), "", "overview"),
    tile("Garmin folders open", "%s of %s" % (show(n_open), show(len(folders))), delta("open", n_open), "coverage"),
    tile("with any Garmin data", show(len(any_data)), delta("any_data", len(any_data)), "coverage"),
    tile("ready for analysis", show(ready), delta("ready", ready), "overview"),
    tile("latest Garmin day", str(latest) if latest else "-", "files land about 36 h late", "time"),
])

# access
segs = ["Open: API and SDK", "Open: API only", "Open: SDK only", "Open: neither", "Locked"]
SEG_CLS = {"Open: API and SDK": "s1", "Open: API only": "s2", "Open: SDK only": "s3", "Open: neither": "s5", "Locked": "s4"}
W = 640
x, bar = 0, ['<svg viewBox="0 0 %d 34" role="img" class="chart">' % W]
for s in segs:
    k = access[s]
    if not k:
        continue
    w = W * k / len(folders)
    cls = SEG_CLS[s]
    bar.append('<g><title>%s: %s</title><rect x="%.1f" y="2" width="%.1f" height="22" class="%s"/></g>' % (escape(s), show(k), x + 1, max(1, w - 2), cls))
    x += w
bar.append("</svg>")
add("coverage", '<section><h2>Access to Garmin folders</h2><p class="sub">%s participant folders. Hover for counts.</p>%s<div class="legend">%s</div>%s</section>' % (
    show(len(folders)), "".join(bar),
    "".join('<span class="key"><i class="%s"></i>%s: %s</span>' % (SEG_CLS[s], s, show(access[s])) for s in segs if access[s]),
    table(["Folders", "Count"], [(s, show(access[s])) for s in segs if access[s]])))

# coverage by type
api_rows = sorted(api_cov.items(), key=lambda kv: -kv[1])
add("coverage", '<section><h2>Health API: participants with any data, by data type</h2><p class="sub">Out of %s open folders. "Any data" counts one day the same as every day.</p>%s%s</section>' % (
    show(n_open), hbars(api_rows, n_open), table(["Data type (folder)", "Participants", "% of open"], [(t, show(k), pct_txt(k, n_open)) for t, k in api_rows])))
if SDK:
    sdk_rows = sorted(((s, sdk_cov[s]) for s in SIGNALS), key=lambda kv: -kv[1])
    add("coverage", '<section><h2>SDK: participants with any files, by signal</h2><p class="sub">Out of %s open folders, from file names only.</p>%s%s</section>' % (
        show(n_open), hbars(sdk_rows, n_open), table(["Signal", "Participants", "% of open"], [(s, show(k), pct_txt(k, n_open)) for s, k in sdk_rows])))

# by week of pregnancy
wks = sorted(ga)
if wks:
    wks = list(range(wks[0], wks[-1] + 1))
    val = lambda w, key: (100 * ga[w][key] / ga[w]["poss"]) if w in ga and len(ga[w]["people"]) >= MIN_N and ga[w]["poss"] else None
    add("time", '<section><h2>Valid days and nights by week of pregnancy</h2><p class="sub">%% of possible days that were valid, among participants who had started wearing the watch and reached that week. Weeks with fewer than 5 people are left out. Survey windows shaded. Gestational age from %s.</p>%s%s</section>' % (
        escape(anchor_note or "-"),
        lines(wks, [("Valid days", "s1", [val(w, "vday") for w in wks]), ("Valid nights", "s2", [val(w, "vnight") for w in wks])],
              100, "%", "week of pregnancy", [(a, b, l) for a, b, l in WINDOWS]),
        table(["Week", "People", "Valid days %", "Valid nights %"],
              [(w, show(len(ga[w]["people"])) if w in ga else "0", "%.0f" % val(w, "vday") if val(w, "vday") is not None else "-",
                "%.0f" % val(w, "vnight") if val(w, "vnight") is not None else "-") for w in wks])))

# active over calendar weeks
if cal_weeks:
    xs = [w for w, _, _ in cal_weeks]
    ymax = max(c for _, c, _ in cal_weeks) or 1
    hide = lambda v: None if small(v) else v
    add("time", '<section><h2>Started vs active, by calendar week</h2><p class="sub">Started = first Garmin day by that week. Active = at least one valid day that week. The gap is drop-out or non-wear. Counts under 5 and the current, incomplete week left out.</p>%s%s</section>' % (
        lines(xs, [("Started (cumulative)", "s1", [hide(c) for _, c, _ in cal_weeks]), ("Active", "s2", [hide(a) for _, _, a in cal_weeks])],
              ymax, "", "week starting", xfmt=lambda d0: d0.strftime("%d %b")),
        table(["Week starting", "Started", "Active"], [(w, show(c), show(a)) for w, c, a in cal_weeks])))

# still syncing
order = ["0-2 days", "3-7 days", "8-14 days", "over 14 days"]
n_since = sum(since.values())
add("overview", '<section><h2>Days since last Garmin data</h2><p class="sub">Out of %s participants with daily data. 0-2 days is normal (upload delay).%s</p>%s%s</section>' % (
    show(n_since), go("time", "Started vs active by week"), hbars([(o, since[o]) for o in order], n_since, "of participants with data"), table(["Days since last data", "Participants"], [(o, show(since[o])) for o in order])))

# funnel
add("overview", '<section><h2>Ready for analysis</h2><p class="sub">Bars as %% of enrolled. Ready = first survey plus %d+ valid nights within %d days of its date.%s</p>%s%s</section>' % (
    READY_NIGHTS, READY_DAYS, go("time", "Valid nights by week of pregnancy"), hbars(funnel, funnel[0][1] or 1, "of enrolled", lab=200), table(["Step", "Participants"], [(s, show(k)) for s, k in funnel])), pos=0)

# surveys
sv = sorted(survey, key=lambda x: (x[2], x[0]))
labels = []
for _, l, o, _ in sv:
    if l not in labels:
        labels.append(l)
cnt = {(g, l): n for g, l, _, n in sv}
add("surveys", '<section><h2>Survey responses by time point</h2><p class="sub">Rows in each survey export (may include started but unfinished surveys).</p>%s</section>' % (
    "<table><tr><th>Time point</th><th>Participants</th><th>Partners</th></tr>%s</table>" % "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (escape(l), show(cnt[("Participants", l)]) if ("Participants", l) in cnt else "-",
                                                         show(cnt[("Partners", l)]) if ("Partners", l) in cnt else "-") for l in labels)))

# changes and checks
chg = []
if last:
    for k, lab in (("folders", "Garmin participant folders"), ("open", "Open folders"), ("any_data", "With any Garmin data"), ("ready", "Ready for analysis"), ("locked_top", "Locked top-level folders")):
        if k in last and last[k] != totals[k]:
            chg.append((lab, show(last[k]), show(totals[k])))
    for k, n in totals["surveys"].items():
        if last.get("surveys", {}).get(k) != n:
            chg.append(("Survey: " + k, show(last.get("surveys", {}).get(k, 0)), show(n)))
checks = [("CGM-like folders under %s" % sc.ROOT, ", ".join(cgm_hits) if cgm_hits else "none"),
          ("Locked top-level folders", ", ".join(root_locked) if root_locked else "none")]
add("about", '<section><h2>Changes since last run%s</h2>%s<table>%s</table></section>' % (
    " (%s)" % last["date"] if last else "",
    "<table><tr><th>What</th><th>Before</th><th>Now</th></tr>%s</table>" % "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % tuple(map(escape, c)) for c in chg) if chg else "<p class=\"sub\">%s</p>" % ("No changes." if last else "First run: nothing to compare yet."),
    "".join("<tr><td>%s</td><td>%s</td></tr>" % (escape(a), escape(b)) for a, b in checks)))

# definitions and diagnostics
hr_share = sum(r["hr_map"] for r in opened.values()), sum(r["daily_recs"] for r in opened.values())
add("about", '<section><h2>Definitions used</h2><ul>%s</ul></section>' % "".join("<li>%s</li>" % escape(x) for x in [
    "Valid day: daily summary with heart-rate samples in at least %g clock hours (DASH_VALID_DAY_H)." % VALID_DAY_H,
    "Valid night: sleep record with sleep stages and at least %g h asleep (DASH_VALID_NIGHT_H)." % VALID_NIGHT_H,
    "Ready for analysis: first survey plus at least %d valid nights within %d days of its date (DASH_READY_NIGHTS, DASH_READY_DAYS)." % (READY_NIGHTS, READY_DAYS),
    "Daily records with heart-rate samples: %s of %s (if low, the valid-day rule needs another source)." % (show(hr_share[0]), show(hr_share[1])),
    "Counts under 5 show as <5 and are not drawn. Last 2 days left out of the pregnancy-week chart (upload delay).",
]))

page = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Spain dashboard</title><style>
:root{--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#8a8984;--grid:#e6e5e1;--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s5:#8a8984;--s4:#c9c8c3;--shade:#f1f0ec}
@media (prefers-color-scheme:dark){:root{--surface:#1a1a19;--ink:#fff;--ink2:#c3c2b7;--muted:#9b9a93;--grid:#33332f;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s5:#9b9a93;--s4:#55544f;--shade:#262624}}
body{margin:0;background:var(--surface);color:var(--ink);font:14px/1.45 Arial,"Liberation Sans",Helvetica,sans-serif}
header,.wrap{max-width:1040px;margin:0 auto;padding:0 16px}h1{font-size:22px;margin:16px 0 2px}h2{font-size:16px;margin:0 0 2px}
.wrap{display:grid;grid-template-columns:190px minmax(0,1fr);gap:24px;align-items:start}
nav{position:sticky;top:12px;display:flex;flex-direction:column;gap:4px;padding-top:16px}
nav a{display:block;padding:8px 10px;border-radius:6px;color:var(--ink2);text-decoration:none}nav a:hover{background:var(--shade)}
nav a[aria-current="page"]{background:var(--shade);color:var(--ink);font-weight:bold;box-shadow:inset 3px 0 0 var(--s1)}
@media (max-width:820px){.wrap{grid-template-columns:minmax(0,1fr)}nav{position:static;flex-direction:row;flex-wrap:wrap;padding-top:8px}nav a[aria-current="page"]{box-shadow:inset 0 -3px 0 var(--s1)}}
.panel[hidden]{display:none}section{padding:16px 0;border-top:1px solid var(--grid)}section:first-child{border-top:0}.sub{color:var(--ink2);margin:0 0 8px;overflow-wrap:anywhere}main{min-width:0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0 4px}
.tile{display:block;padding:10px 12px;border:1px solid var(--grid);border-radius:8px;color:inherit;text-decoration:none}.tile:hover{border-color:var(--s1)}
.tv{font-size:24px;font-weight:bold}.tl{color:var(--ink2)}.tn{color:var(--muted);font-size:12px}
.go{color:var(--s1);text-decoration:none;white-space:nowrap}.go:hover{text-decoration:underline}
.pager{display:flex;justify-content:space-between;gap:12px;padding:16px 0 32px;border-top:1px solid var(--grid)}.pager a{color:var(--s1);text-decoration:none}
.chart{width:100%%;height:auto;display:block}.grid{stroke:var(--grid)}.axis{fill:var(--muted);font-size:11px}.lab{fill:var(--ink2);font-size:12px}.val{fill:var(--ink);font-size:12px}
.s1{fill:var(--s1)}.s2{fill:var(--s2)}.s3{fill:var(--s3)}.s5{fill:var(--s5)}.s4{fill:var(--s4)}.shade{fill:var(--shade)}.hit{fill:transparent}
.line{fill:none;stroke-width:2}.line.s1{stroke:var(--s1)}.line.s2{stroke:var(--s2)}.dot.s1{fill:var(--s1)}.dot.s2{fill:var(--s2)}
.legend{display:flex;gap:16px;flex-wrap:wrap;color:var(--ink2);margin:6px 0}.key i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle}
.key i.s1{background:var(--s1)}.key i.s2{background:var(--s2)}.key i.s3{background:var(--s3)}.key i.s5{background:var(--s5)}.key i.s4{background:var(--s4)}
table{border-collapse:collapse;margin:6px 0}td,th{padding:3px 10px 3px 0;text-align:left;border-bottom:1px solid var(--grid)}summary{color:var(--ink2);cursor:pointer}
</style></head><body><header><h1>GLUCO-CGM (Spain) data dashboard</h1><p class="sub">Data read %s from %s%s. Aggregates only. Built in %.0f s. Click a tile or a tab.</p>%s</header>
<div class="wrap"><nav>%s</nav><main>%s</main></div>
<script>
const ids=%s;
function show(id){if(!ids.includes(id))id=ids[0];
 document.querySelectorAll('.panel').forEach(p=>p.hidden=p.id!=='p-'+id);
 document.querySelectorAll('nav a').forEach(a=>a.getAttribute('href')==='#'+id?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current'));
 window.scrollTo(0,0);}
window.addEventListener('hashchange',()=>show(location.hash.slice(1)));
show(location.hash.slice(1));
</script></body></html>""" % (
    TODAY, escape(sc.ROOT), " (rebuilt from cache)" if USE_CACHE and os.path.exists(CACHE) else "", time.time() - t_start, TILES,
    "".join('<a href="#%s">%s</a>' % (k, escape(n)) for k, n in TABS),
    "".join('<div class="panel" id="p-%s">%s<div class="pager">%s%s</div></div>' % (
        k, "".join(S[k]) or '<p class="sub">Nothing here yet.</p>',
        '<a href="#%s">&larr; %s</a>' % TABS[i - 1] if i else "<span></span>",
        '<a href="#%s">%s &rarr;</a>' % TABS[i + 1] if i + 1 < len(TABS) else "<span></span>") for i, (k, n) in enumerate(TABS)),
    json.dumps([k for k, _ in TABS]))

for name in ("dashboard_%s.html" % TODAY, "latest.html"):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(page)
if not USE_CACHE:  # only a full read moves the baseline
    with open(last_path, "w") as f:
        json.dump(totals, f, indent=1)
print("open %s of %s folders | any data %s | ready %s | latest day %s" % (show(n_open), show(len(folders)), show(len(any_data)), show(ready), latest))
print("saved %s (%.0f s)" % (os.path.join(OUT, "latest.html"), time.time() - t_start))
