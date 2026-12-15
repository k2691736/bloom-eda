"""Spain (GLUCO_CGM): data completeness across all Garmin data types for ONE participant.

PARTICIPANT-LEVEL. Writes to ~/spain_figs/ask_ben/ only: view in the TRE; nothing leaves without Ben's explicit OK.
No IDs or calendar dates are shown: the person is labelled by rank, days are counted from her first day of any Garmin data.

Who: open Garmin folders ranked by number of API data types (most first); SPAIN_PERSON=N picks rank N (default 1).
For each API type (api/<type>/) and SDK signal (from the file name ending, e.g. *_spo2.json):
files, days with data, % of her wear span (first to last day of any data), first and last day, longest gap.
Daily shade in the grid = that day's count / her 90th percentile day for that type (capped at 100%).
Count = API samples; SDK files (only the first 8 KB of each SDK file is read, for its first timestamp: full reads take hours).
SPAIN_SDK=0 skips SDK.
Run in the TRE: python3 spain_completeness.py && xdg-open ~/spain_figs/ask_ben/completeness.html
"""
import os, re, sys, time, collections
from datetime import datetime, date, timedelta
from concurrent.futures import ThreadPoolExecutor
from common import subdirs, load_json, pct
import spain_common as sc

OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "ask_ben")
os.makedirs(OUT, exist_ok=True)
RANK = int(os.environ.get("SPAIN_PERSON", "1"))
SDK = os.environ.get("SPAIN_SDK", "1") != "0"
WORKERS = 24  # the VM has 32 CPUs; the wait is the network drive
SDK_SIG = re.compile(r"_([A-Za-z][A-Za-z0-9]*)\.json$")
INK, MUTED, GRID, GREEN = "#1A1F36", "#6B7280", "#E5E7EB", "#1B7F5A"
FONT = 'font-family="Arial, Liberation Sans, Helvetica, sans-serif"'

# ---------- pick the person ----------
base = sc.garmin_dir()
ranked = []
for p in subdirs(base):
    try:
        ranked.append((len(os.listdir(os.path.join(base, p, "api"))), p))
    except OSError:
        pass
ranked.sort(key=lambda x: -x[0])
if not 1 <= RANK <= len(ranked):
    sys.exit("SPAIN_PERSON must be 1 to %d" % len(ranked))
person = os.path.join(base, ranked[RANK - 1][1])
label = "P%d" % RANK
print("PARTICIPANT-LEVEL output, keep in the TRE. %s = rank %d of %d open folders by number of API types" % (label, RANK, len(ranked)))


# ---------- day of each sample ----------
def day_of(sec, off=0):
    try:
        return datetime.utcfromtimestamp(int(sec) + int(off or 0)).date()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def api_days(obj, days):
    """Add {date: samples} for every Garmin summary in a push file. Samples = entries of time-offset maps, else 1."""
    if isinstance(obj, str):
        obj = sc.unwrap(obj)
    if isinstance(obj, list):
        for x in obj:
            api_days(x, days)
        return
    if not isinstance(obj, dict):
        return
    if not ("calendarDate" in obj or "summaryId" in obj or "startTimeInSeconds" in obj):
        for v in obj.values():
            if isinstance(v, (list, dict, str)):
                api_days(v, days)
        return
    d = sc.day(obj["calendarDate"]) if obj.get("calendarDate") else day_of(obj.get("startTimeInSeconds"), obj.get("startTimeOffsetInSeconds"))
    if d is None:
        return
    maps = [v for v in obj.values() if isinstance(v, dict) and v and all(str(k).lstrip("-").isdigit() for k in v)]
    days[d] += max((len(m) for m in maps), default=1)


FIRST_TIME = re.compile(r'\\?"(?:%s)\\?"\s*:\s*\\?"?([0-9][0-9T:.+\-Z ]*)' % "|".join(sc.TIME_KEYS))


def sdk_day(fp, days):
    """Day of the first timestamp in the first 8 KB of an SDK file (full parse only if none found there)."""
    try:
        with open(fp, encoding="utf-8", errors="ignore") as f:
            m = FIRST_TIME.search(f.read(8192))
    except OSError:
        return
    t = sc.to_epoch(m.group(1).strip()) if m else None
    if t is None:
        for _, tk, recs in sc.series(sc.unwrap(load_json(fp)), "sdk"):
            t = sc.to_epoch(recs[0].get(tk))
            break
    d = day_of(t) if t is not None else None
    if d:
        days[d] += 1


def files_under(d):
    return [os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs if f.endswith(".json")]


def read_type(files, fn, raw=False):
    days = collections.Counter()

    def one(fp):
        c = collections.Counter()
        fn(fp, c) if raw else fn(load_json(fp), c)
        return c
    with ThreadPoolExecutor(WORKERS) as ex:
        for c in ex.map(one, files):
            days.update(c)
    return days


t0 = time.time()
types = {}  # (source, name) -> (files, {date: samples})
api = os.path.join(person, "api")
for t in sorted(os.listdir(api)):
    if t.endswith("_json") or not os.path.isdir(os.path.join(api, t)):
        continue  # *_json = processed copies of the same data
    fs = files_under(os.path.join(api, t))
    types[("API", t)] = (len(fs), read_type(fs, api_days))
sys.stderr.write("  API read (%.0f s)\n" % (time.time() - t0))
if SDK:
    by_sig = collections.defaultdict(list)
    for sub in sc.SDK_DIRS:
        for fp in files_under(os.path.join(person, sub)):
            m = SDK_SIG.search(os.path.basename(fp))
            by_sig[m.group(1) if m else "other"].append(fp)
    for s in sorted(by_sig):
        sys.stderr.write("  SDK %s: %d files (%.0f s)\n" % (s, len(by_sig[s]), time.time() - t0))
        types[("SDK", s)] = (len(by_sig[s]), read_type(by_sig[s], sdk_day, raw=True))

# ---------- summary ----------
all_days = [d for _, c in types.values() for d in c]
if not all_days:
    sys.exit("No dated records found for %s." % label)
first, last = min(all_days), max(all_days)
span = (last - first).days + 1
rel = lambda d: (d - first).days + 1


def longest_gap(ds):
    ds = sorted(ds)
    return max([(b - a).days - 1 for a, b in zip(ds, ds[1:])], default=0)


rows = []
for (src, name), (nf, c) in types.items():
    ds = sorted(c)
    rows.append((src, name, nf, len(ds), 100 * len(ds) / span, rel(ds[0]) if ds else None,
                 rel(ds[-1]) if ds else None, longest_gap(ds) if ds else None, c))
rows.sort(key=lambda r: (r[0], -r[3]))
print("Wear span: day 1 to day %d (%d days, %.1f weeks)\n" % (span, span, span / 7))
fmt = "%-4s %-34s %7s %6s %7s %6s %6s %8s"
print(fmt % ("", "data type", "files", "days", "% span", "first", "last", "max gap"))
for src, name, nf, nd, pc, a, b, g, _ in rows:
    print(fmt % (src, name[:34], nf, nd, "%.0f%%" % pc, a or "-", b or "-", g if g is not None else "-"))

# ---------- grid: one row per type, one column per day ----------
CELL, LEFT, TOP = 4, 230, 40
W, H = LEFT + span * CELL + 20, TOP + len(rows) * 16 + 30
svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" %s font-size="11">' % (W, H, FONT)]
for wk in range(0, span, 7):
    x = LEFT + wk * CELL
    svg.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s"/>' % (x, TOP - 4, x, H - 26, GRID))
    if wk % 28 == 0:
        svg.append('<text x="%d" y="%d" fill="%s">wk %d</text>' % (x, TOP - 8, MUTED, wk // 7 + 1))
for i, (src, name, nf, nd, pc, a, b, g, c) in enumerate(rows):
    y = TOP + i * 16
    svg.append('<text x="%d" y="%d" fill="%s" text-anchor="end">%s %s (%.0f%%)</text>' % (LEFT - 6, y + 10, INK, src, name[:26], pc))
    full = pct(sorted(c.values()), .9) if c else 1
    for d, n in c.items():
        op = min(1, n / full) if full else 1
        svg.append('<rect x="%d" y="%d" width="%d" height="12" fill="%s" fill-opacity="%.2f"><title>day %d: %d</title></rect>'
                   % (LEFT + (rel(d) - 1) * CELL, y, CELL, GREEN, max(op, .15), rel(d), n))
svg.append('<text x="%d" y="%d" fill="%s">Day 1 = first day of any Garmin data. Shade = samples (API) or files (SDK) that day vs her 90th percentile day for that type.</text>'
           % (LEFT, H - 8, MUTED))
svg.append("</svg>")
html = ['<!doctype html><meta charset="utf-8"><title>Completeness %s</title><body style="font-family:Arial,sans-serif;color:%s">' % (label, INK),
        "<h3>%s: Garmin data completeness (participant-level, keep in the TRE)</h3>" % label,
        "<p>Wear span %d days (%.1f weeks). %% = days with data / wear span.</p>" % (span, span / 7), "\n".join(svg),
        '<table cellpadding="3" style="border-collapse:collapse;font-size:12px;margin-top:12px"><tr>'
        + "".join("<th align=left>%s</th>" % h for h in ("source", "data type", "files", "days", "% span", "first day", "last day", "longest gap (days)")) + "</tr>"]
for src, name, nf, nd, pc, a, b, g, _ in rows:
    html.append("<tr>" + "".join("<td>%s</td>" % v for v in (src, name, nf, nd, "%.0f%%" % pc, a or "-", b or "-", g if g is not None else "-")) + "</tr>")
html.append("</table></body>")
path = os.path.join(OUT, "completeness.html")
with open(path, "w") as f:
    f.write("\n".join(html))
print("\nSaved %s (%.0f s)" % (path, time.time() - t0))
