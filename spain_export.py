"""Spain (GLUCO_CGM): files for egress, in two folders under ~/spain_figs/.

egress/    aggregate figures and numbers only (counts under 5 hidden, medians and CIs for 10+ people):
           slide3_people_per_week.svg, slide6_one_vs_several_nights.svg, slide7_change_over_pregnancy.svg,
           slide9_survey.svg, results.txt (all numbers, incl. slide 8 and the cohort number for slide 10)
ask_ben/   the chosen opening nights (SPAIN_PICK, default D,G = letters on best.html): night (with SDK movement and
           off-wrist shading, slide 4) and fortnight
           figures and their numbers. PARTICIPANT-LEVEL: only with Ben's explicit approval, never by default.

Rebuilds the spain_figs pages first, so the letters match best.html from the same data.
Run in the TRE: python3 spain_export.py 2>/dev/null
"""
import os, io, re, random, statistics, collections, contextlib
from datetime import timedelta
from common import pct, read_csv, missing, MIN_N, MIN_SUMMARY
import spain_common as sc

with contextlib.redirect_stdout(io.StringIO()):
    import spain_figs as fg

EG, ASK = os.path.join(fg.OUT, "egress"), os.path.join(fg.OUT, "ask_ben")
for d in (EG, ASK):
    os.makedirs(d, exist_ok=True)
res = []
say = lambda *a: res.append(" ".join(str(x) for x in a))
show = lambda n: str(n) if n >= MIN_N else "<5"
svg = lambda w, h, body: '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" font-family="Arial, Liberation Sans, Helvetica, sans-serif">%s</svg>' % (w, h, body)


def write(name, text):
    with open(name, "w", encoding="utf-8") as f:
        f.write(text)


def ci(vals, stat=None):
    lo, hi = sc.boot_ci(vals, stat=stat) if stat else sc.boot_ci(vals)
    return lo, hi


people, good, anchor, gaw = fg.people, fg.good, fg.anchor, fg.gaw
on_scale = [p for p in people if p in anchor]
say("Spain (GLUCO_CGM) Garmin sleep SpO2: aggregate results. SpO2 from Garmin API sleep summaries (about 1 reading/min).")
say("Counts under 5 shown as <5; medians and CIs only for 10+ people. Adequate night: 20+ readings, 4+ h covered.")
say("people with valid sleep nights: %d | nights: %d | adequate SpO2 nights: %d | with a gestation date: %d" % (
    len(people), sum(map(len, people.values())), sum(map(len, good.values())), len(on_scale)))

# ---------- slide 3 (aggregate): people per gestational week ----------
anyw, okw = collections.defaultdict(set), collections.defaultdict(set)
for p in on_scale:
    for n in people[p]:
        anyw[gaw(p, n["night"])].add(p)
        if n["api"]["adequate"]:
            okw[gaw(p, n["night"])].add(p)
weeks = [w for w in sorted(anyw) if len(anyw[w]) >= MIN_N]
W, H, x0, bw = 760, 300, 50, (700 / max(len(weeks), 1))
top = max([len(anyw[w]) for w in weeks] or [1])
b = []
for i, w in enumerate(weeks):
    for s_, col in ((anyw, "#cfe3d8"), (okw, "#1b7f5a")):
        n_ = len(s_[w])
        if n_ >= MIN_N:
            hh = 220 * n_ / top
            b.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>' % (x0 + i * bw + 1, 250 - hh, bw - 2, hh, col))
    b.append('<text x="%.1f" y="266" font-size="10" text-anchor="middle">%d</text>' % (x0 + i * bw + bw / 2, w))
b.append('<text x="%d" y="290" font-size="11" text-anchor="end">gestational week</text>' % (W - 10))
b.append('<text x="%d" y="18" font-size="12">People contributing each week: light = any Garmin sleep night, dark = night with adequate SpO2 (weeks with 5+ people)</text>' % x0)
write(os.path.join(EG, "slide3_people_per_week.svg"), svg(W, H, "".join(b)))
say("\nSlide 3: people per gestational week (any night | adequate SpO2):",
    ", ".join("%d: %s|%s" % (w, show(len(anyw[w])), show(len(okw[w]))) for w in sorted(anyw)))

# ---------- slide 6: one night vs several ----------
say("\nSlide 6: one night vs the other nights of the same gestational fortnight (fortnights with 10+ adequate nights)")
six = {}
for metric in ("p10", "median"):
    rnd, per = random.Random(7), collections.defaultdict(lambda: collections.defaultdict(list))
    for p, v in good.items():
        by_f = collections.defaultdict(list)
        for n in v:
            by_f[(gaw(p, n["night"]) if p in anchor else (n["night"] - people[p][0]["night"]).days // 7) // 2].append(n["api"][metric])
        for vals in by_f.values():
            if len(vals) < 10:
                continue
            acc = collections.defaultdict(float)
            for _ in range(200):
                s_ = vals[:]
                rnd.shuffle(s_)
                ref = sum(s_[7:]) / len(s_[7:])
                for k in (1, 3, 7):
                    acc[k] += abs(sum(s_[:k]) / k - ref)
            for k in (1, 3, 7):
                per[p][k].append(acc[k] / 200)
    six[metric] = {}
    for k in (1, 3, 7):
        vals = [sc.mean(d[k]) for d in per.values()]
        lo, hi = ci(vals)
        six[metric][k] = (sc.mean(vals), lo, hi, len(vals))
        say("  %s SpO2, %d night%s: mean absolute difference %.2f points (95%% CI %.2f to %.2f), people %d" % (
            "10th percentile" if metric == "p10" else "median", k, "" if k == 1 else "s", sc.mean(vals), lo, hi, len(vals)))
W, H = 620, 320
top = max(v[2] for m in six.values() for v in m.values()) * 1.15
b = ['<text x="50" y="18" font-size="12">How far a 1-, 3- or 7-night average sits from the person\'s other nights (SpO2 points, 95% CI)</text>']
for j, (metric, col, lab) in enumerate((("median", "#1b7f5a", "median SpO2"), ("p10", "#b5651d", "10th percentile SpO2"))):
    for i, k in enumerate((1, 3, 7)):
        m, lo, hi, n_ = six[metric][k]
        x = 80 + i * 170 + j * 60
        y = lambda v: 270 - 230 * v / top
        b.append('<rect x="%d" y="%.1f" width="50" height="%.1f" fill="%s"/>' % (x, y(m), 270 - y(m), col))
        b.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#222"/>' % (x + 25, x + 25, y(lo), y(hi)))
        b.append('<text x="%d" y="%.1f" font-size="11" text-anchor="middle">%.1f</text>' % (x + 25, y(hi) - 4, m))
    b.append('<rect x="%d" y="296" width="10" height="10" fill="%s"/><text x="%d" y="305" font-size="11">%s</text>' % (80 + j * 200, col, 94 + j * 200, lab))
for i, k in enumerate((1, 3, 7)):
    b.append('<text x="%d" y="286" font-size="12" text-anchor="middle">%d night%s</text>' % (80 + i * 170 + 55, k, "" if k == 1 else "s"))
b.append('<text x="50" y="316" font-size="10" fill="#666">people %d</text>' % six["median"][1][3])
write(os.path.join(EG, "slide6_one_vs_several_nights.svg"), svg(W, H + 10, "".join(b)))

# ---------- slide 7 (aggregate): change over pregnancy ----------
say("\nSlide 7: change over pregnancy (weekly means of 2+ adequate nights, people with 3+ such weeks)")
slopes = {}
for metric in ("p10", "median"):
    pts = {}
    for p in on_scale:
        wk = collections.defaultdict(list)
        for n in good.get(p, []):
            wk[gaw(p, n["night"])].append(n["api"][metric])
        wk = {w: sum(x) / len(x) for w, x in wk.items() if len(x) >= 2}
        if len(wk) >= 3:
            pts[p] = sorted(wk.items())

    def slope(keys, pts=pts):
        sxy = sxx = 0
        for p in keys:
            xs = pts[p]
            mx, my = sum(w for w, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)
            sxy += sum((w - mx) * (y - my) for w, y in xs)
            sxx += sum((w - mx) ** 2 for w, _ in xs)
        return 4 * sxy / sxx if sxx else 0
    lo, hi = ci(list(pts), stat=slope)
    slopes[metric] = (slope(list(pts)), lo, hi, len(pts), pts)
    say("  %s SpO2: within-person change per 4 weeks %.2f points (95%% CI %.2f to %.2f), people %d" % (
        "10th percentile" if metric == "p10" else "median", slope(list(pts)), lo, hi, len(pts)))
byw = collections.defaultdict(list)
for v in slopes["median"][4].values():
    for w, y in v:
        byw[w].append(y)
rows = [(w, sorted(v)) for w, v in sorted(byw.items()) if len(v) >= MIN_SUMMARY]
W, H = 720, 330
if rows:
    w0, w1 = rows[0][0], rows[-1][0]
    allq = [pct(v, q) for _, v in rows for q in (.25, .75)]
    ya, yb = int(min(allq)) - 1, int(max(allq)) + 2
    g, sx, sy = fg.axes(W, H - 30, (46, 10, 30, 44), w0 - .5, w1 + .5, ya, yb, [(w, str(w)) for w, _ in rows],
                        list(range(ya, yb + 1)), "gestational week", "median SpO2, %: median and IQR across people")
    g.append('<polygon fill="#1b7f5a" fill-opacity=".15" points="%s"/>' % " ".join(
        ["%.1f,%.1f" % (sx(w), sy(pct(v, .75))) for w, v in rows] + ["%.1f,%.1f" % (sx(w), sy(pct(v, .25))) for w, v in reversed(rows)]))
    g.append('<polyline fill="none" stroke="#1b7f5a" stroke-width="3" points="%s"/>' % " ".join("%.1f,%.1f" % (sx(w), sy(pct(v, .5))) for w, v in rows))
    for w, v in rows:
        g.append('<text x="%.1f" y="%d" font-size="9" text-anchor="middle" fill="#666">%d</text>' % (sx(w), H - 6, len(v)))
    s_, lo, hi, n_, _ = slopes["median"]
    g.append('<text x="50" y="14" font-size="12">Within-person change: %.2f points per 4 weeks (95%% CI %.2f to %.2f), %d people. Numbers at the bottom: people per week.</text>' % (s_, lo, hi, n_))
    write(os.path.join(EG, "slide7_change_over_pregnancy.svg"), svg(W, H, "".join(g)))

# ---------- slide 8 ----------
diffs = []
for p, v in good.items():
    v = [n for n in v if n["awake_min_per_h"] is not None]
    if len(v) >= 6:
        s_ = sorted(v, key=lambda n: n["api"]["p10"])
        cut = len(s_) // 3
        diffs.append(sc.mean(n["awake_min_per_h"] for n in s_[:cut]) - sc.mean(n["awake_min_per_h"] for n in s_[cut:]))
lo, hi = ci(diffs)
say("\nSlide 8: lowest-third SpO2 nights minus the same person's other nights, Garmin awake minutes per hour of sleep window: "
    "%.2f (95%% CI %.2f to %.2f), people %d" % (sc.mean(diffs), lo, hi, len(diffs)))

# ---------- slide 9: survey ----------
t1 = sc.t1_file()
rows_ = read_csv(t1)
dc = sc.date_col(rows_)
linked = sc.link(rows_, list(good))
labels = {}
dic = next((os.path.join(sc.CSV_DIR, f) for f in os.listdir(sc.CSV_DIR) if re.search(r"survey.*dictionary", f, re.I)), None)
if dic:
    for d in read_csv(dic):
        name = next((v for k, v in d.items() if re.search(r"variable", k, re.I)), None)
        choice = next((v for k, v in d.items() if re.search(r"choice", k, re.I)), "") or ""
        lab = next((v for k, v in d.items() if re.search(r"field label", k, re.I)), "") or ""
        if name:
            labels[name] = (lab, dict((a.strip(), b.strip()) for a, b in (c.split(",", 1) for c in choice.split("|") if "," in c)))
say("\nSlide 9: T1 survey (%s) vs mean nightly 10th percentile SpO2 in the 30 days after the survey (3+ adequate nights)" % os.path.basename(t1))
exposure = {}
for p, r in linked.items():
    d0 = sc.day(r.get(dc))
    w = [n["api"]["p10"] for n in good[p] if d0 and d0 <= n["night"] < d0 + timedelta(days=30)]
    if len(w) >= 3:
        exposure[p] = sum(w) / len(w)
say("  matched people: %d" % len(exposure))
panels = []
for c in ("sleep6p9pc", "wakeup6p9pb"):
    if not rows_ or c not in rows_[0]:
        continue
    groups = collections.defaultdict(list)
    for p, x in exposure.items():
        v = linked[p].get(c)
        if not missing(v):
            groups[str(v).strip()].append(x)
    lab, choices = labels.get(c, (c, {}))
    say("  %s (%s):" % (c, lab))
    for a in sorted(groups, key=lambda a: sc.num(a) or 0):
        v = sorted(groups[a])
        say("    %s %s: n %s%s" % (a, choices.get(a, ""), show(len(v)),
                                   ", median %.1f (IQR %.1f to %.1f)" % (pct(v, .5), pct(v, .25), pct(v, .75)) if len(v) >= MIN_SUMMARY else ""))
    panels.append((c, lab, choices, groups))
W, H = 760, 60 + 170 * len(panels)
b = ['<text x="20" y="18" font-size="12">T1 sleep answers vs 10th percentile SpO2 in the following 30 days: median and IQR, answers with 10+ people</text>']
allv = [x for _, _, _, g_ in panels for v in g_.values() if len(v) >= MIN_SUMMARY for x in (pct(sorted(v), .25), pct(sorted(v), .75))] or [90, 92]
ya, yb = min(allv) - .5, max(allv) + .5
for j, (c, lab, choices, groups) in enumerate(panels):
    y0 = 40 + 170 * j
    b.append('<text x="20" y="%d" font-size="12" font-weight="bold">%s</text>' % (y0 + 10, fg.esc(lab or c)))
    keep = [(a, sorted(v)) for a, v in sorted(groups.items(), key=lambda kv: sc.num(kv[0]) or 0) if len(v) >= MIN_SUMMARY]
    for i, (a, v) in enumerate(keep):
        x = 240 + i * 130
        sy = lambda val: y0 + 140 - (val - ya) / (yb - ya) * 110
        b.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#1b7f5a" stroke-width="6"/>' % (x, x, sy(pct(v, .25)), sy(pct(v, .75))))
        b.append('<circle cx="%d" cy="%.1f" r="6" fill="#fff" stroke="#1b7f5a" stroke-width="2"/>' % (x, sy(pct(v, .5))))
        b.append('<text x="%d" y="%.1f" font-size="10" text-anchor="middle">%.1f</text>' % (x + 26, sy(pct(v, .5)) + 4, pct(v, .5)))
        b.append('<text x="%d" y="%d" font-size="10" text-anchor="middle">%s (n %d)</text>' % (x, y0 + 158, fg.esc((choices.get(a) or a)[:22]), len(v)))
write(os.path.join(EG, "slide9_survey.svg"), svg(W, H, "".join(b)))

# ---------- slide 10 cohort number ----------
m = six["median"][1]
say("\nSlide 10 (cohort number): a single night's median SpO2 sits on average %.1f points from the person's other nights "
    "in the same fortnight (95%% CI %.1f to %.1f, %d people)." % (m[0], m[1], m[2], m[3]))
write(os.path.join(EG, "results.txt"), "\n".join(res) + "\n")

# ---------- slide 4 movement: SDK actigraphy and wrist status, chosen people only ----------
sdk_check = {}  # (person, pattern) -> (files, records, days from the night to the nearest record, unreadable time shapes)


def sdk_values(p, name_pat, keys, t0, t1, whole=False):
    """(epoch s, value) from SDK files whose name matches name_pat, inside t0..t1. Only this person's files are opened."""
    out, nfiles, nrec, nearest, bad = [], 0, 0, None, collections.Counter()
    base = os.path.join(sc.garmin_dir(), p)
    for sub in sc.SDK_DIRS:
        for root, _, fs in os.walk(os.path.join(base, sub)):
            for f in fs:
                if not f.endswith(".json") or not re.search(name_pat, f, re.I):
                    continue
                nfiles += 1
                for sig, tk, recs in sc.series(sc.unwrap(sc.load_json(os.path.join(root, f))), name_pat):
                    vk = next((k for k in keys if k in recs[0]), None)
                    if not vk:
                        bad["no value key; record keys: " + ", ".join(sorted(recs[0]))[:80]] += 1
                        continue
                    for r in recs:
                        t = sc.to_epoch(r.get(tk))
                        if t is None:
                            bad["%s=%s" % (tk, sc.mask(r.get(tk))[:40])] += 1
                            continue
                        nrec += 1
                        d = 0 if t0 <= t <= t1 else min(abs(t - t0), abs(t - t1)) / 86400
                        nearest = d if nearest is None else min(nearest, d)
                        if t0 - 1800 <= t <= t1 + 1800:
                            out.append((t, r if whole else r.get(vk)))
    sdk_check[(p, name_pat)] = (nfiles, nrec, nearest, bad)
    return sorted(out, key=lambda x: x[0])


def movement_minutes(recs, n, letter):
    """Per-minute movement from actigraphy records (dicts). For each numeric field: one value per minute (median of
    that minute's records, so duplicate records from overlapping files do not add up). A field whose per-minute
    values mostly rise is a running total: its minute-to-minute increases are used (drops = resets, set to 0).
    The field with the most varied per-minute movement is drawn. Prints the spread of each field (values only)."""
    keys = sorted({k for _, r in recs for k, v in r.items() if isinstance(v, (int, float)) and not isinstance(v, bool)
                   and not re.search(r"time|stamp|epoch|id$", k, re.I)})
    best = None
    for key in keys:
        per = collections.defaultdict(list)
        for t, r in recs:
            v = r.get(key)
            if isinstance(v, (int, float)) and n["t0"] <= t <= n["t1"]:
                per[int(t // 60)].append(v)
        mins = sorted((m, statistics.median(v)) for m, v in per.items())
        if len(mins) < 10:
            continue
        steps = [b[1] - a[1] for a, b in zip(mins, mins[1:])]
        cumulative = sum(d >= 0 for d in steps) / len(steps) > .9 and mins[-1][1] > mins[0][1]
        if cumulative:
            bins = {b[0]: max(b[1] - a[1], 0) for a, b in zip(mins, mins[1:])}
        else:  # a level with a large constant floor (e.g. energy including gravity): movement = rise above the night's 5th percentile
            floor = pct(sorted(v for _, v in mins), .05)
            bins = {m: max(v - floor, 0) for m, v in mins}
        vals = sorted(bins.values())
        print("%s: %s per minute%s: min %.0f, median %.0f, 95th %.0f, max %.0f" % (
            letter, key, " (running total, differenced)" if cumulative else "", vals[0], pct(vals, .5), pct(vals, .95), vals[-1]))
        lo, hi = vals[0], pct(vals, .95)
        spread = (hi - lo) / (abs(hi) + abs(lo) + 1e-9)  # relative spread, so a big constant does not win
        if hi > lo and (best is None or spread > best[0]):
            best = (spread, "SDK actigraphy " + key + (" increase" if cumulative else " above the night's floor"), bins, pct(sorted(bins.values()), .95) or hi)
    return best


def sdk_inventory(p):
    """SDK file types for one person: counts by name ending (names only)."""
    c = collections.Counter()
    for sub in sc.SDK_DIRS:
        for root, _, fs in os.walk(os.path.join(sc.garmin_dir(), p, sub)):
            for f in fs:
                m = re.search(r"_([A-Za-z][A-Za-z0-9]*)\.json$", f)
                c[m.group(1) if m else "(other)"] += 1
    return c


def near_night(fname, t0, t1):
    """False only when the file name holds epoch-like numbers and none is within 2 days of the night (saves reading GBs)."""
    nums = [sc.to_epoch(x) for x in re.findall(r"\d{10,13}", fname)]
    nums = [x for x in nums if x and 1.5e9 < x < 2.2e9]
    return not nums or any(t0 - 2 * 86400 <= x <= t1 + 2 * 86400 for x in nums)


def accel_minutes(p, n, letter):
    """Per-minute movement from the SDK raw accelerometer in the sleep window. Drawn: mean amplitude deviation
    (MAD, Vaha-Ypya 2015): in each 5 s epoch, mean distance of the vector length from the epoch's own mean, in mg,
    averaged over the minute. MAD ignores a constant offset, so an uncalibrated sensor in a new wrist position after
    turning over does not show as hours of movement (ENMO did: flat blocks). ENMO still printed for comparison.
    1 g is taken from the data (median vector length), so the raw units do not need to be known."""
    import math
    t0, t1 = n["t0"], n["t1"]
    per, nfiles, nsamp, layouts = collections.defaultdict(list), 0, 0, collections.Counter()
    for sub in sc.SDK_DIRS:
        for root, _, fs in os.walk(os.path.join(sc.garmin_dir(), p, sub)):
            for f in fs:
                if not f.endswith(".json") or not re.search(r"accel", f, re.I) or not near_night(f, t0, t1):
                    continue
                nfiles += 1
                for sig, tk, recs in sc.series(sc.unwrap(sc.load_json(os.path.join(root, f))), "accel"):
                    keys = recs[0].keys()
                    layouts[", ".join(sorted(keys))[:120]] += 1
                    ax, ay, az = (next((k for k in keys if re.fullmatch(r"%s|%sAxis|acc%s|a%s|%s_?value" % (c, c, c.upper(), c, c), k, re.I)), None) for c in "xyz")
                    if not (ax and ay and az):
                        continue
                    for r in recs:
                        t = sc.to_epoch(r.get(tk))
                        if t is None or not t0 <= t <= t1:
                            continue
                        xs, ys, zs = r.get(ax), r.get(ay), r.get(az)
                        if not isinstance(xs, list):
                            xs, ys, zs = [xs], [ys], [zs]
                        for x, y, z in zip(xs, ys, zs):
                            if all(isinstance(v, (int, float)) for v in (x, y, z)):
                                per[int(t // 5)].append(math.sqrt(x * x + y * y + z * z))
                                nsamp += 1
    print("%s: accelerometer files read %d, samples in night %d, record layouts %s" % (
        letter, nfiles, nsamp, "; ".join("%s (%d)" % kv for kv in layouts.most_common(2)) or "none"))
    if nsamp < 1000:
        return None
    g = statistics.median(v for vals in per.values() for v in vals) or 1
    enmo, mad = collections.defaultdict(list), collections.defaultdict(list)
    for e, vals in per.items():  # e = 5 s epoch
        mean = sum(vals) / len(vals)
        enmo[e // 12].append(1000 * sum(max(v / g - 1, 0) for v in vals) / len(vals))
        mad[e // 12].append(1000 * sum(abs(v - mean) for v in vals) / len(vals) / g)
    minutes = {m: sum(v) / len(v) for m, v in mad.items()}
    vals, ev = sorted(minutes.values()), sorted(sum(v) / len(v) for v in enmo.values())
    print("%s: samples per 5 s epoch median %.0f; 1 g = %.1f raw units; minutes with data %d of %.0f in the sleep window" % (
        letter, statistics.median(len(v) for v in per.values()), g, len(minutes), (t1 - t0) / 60))
    print("%s: per minute (mg) MAD median %.1f, 95th %.1f, max %.1f | ENMO median %.1f, 95th %.1f, max %.1f" % (
        letter, pct(vals, .5), pct(vals, .95), vals[-1], pct(ev, .5), pct(ev, .95), ev[-1]))
    return (1.0, "mean amplitude deviation, MAD, mg; hatched = no accelerometer data", minutes, max(pct(vals, .95), 1e-6))


def with_movement(n, night_svg, mv, wrist):
    """Night figure plus a movement panel and grey shading where the watch reports off-wrist."""
    w, off = 760, n["off"]
    from datetime import datetime as dt
    clock = lambda t: dt.utcfromtimestamp(t + off)
    start = clock(n["t0"]).replace(minute=0, second=0)
    x0 = (start - dt(1970, 1, 1)).total_seconds() - off
    hours = int((n["t1"] - x0) // 3600) + 2
    x1 = x0 + 3600 * (hours - 1)
    sx = lambda t: 44 + (t - x0) / (x1 - x0) * (w - 54)
    label = mv[1] if mv else "none"
    g = ['<text x="44" y="12" font-size="11" fill="#444">movement per minute (%s; top = busiest 5%% of minutes); grey = watch reports off wrist</text>' % label]
    if mv and mv[3] > 0:
        g.append('<defs><pattern id="nd" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
                 '<line x1="0" y1="0" x2="0" y2="4" stroke="#bbb" stroke-width="1"/></pattern></defs>')
        for m in range(int(n["t0"] // 60), int(n["t1"] // 60) + 1):  # minutes with no movement data: hatched
            if m not in mv[2]:
                g.append('<rect x="%.1f" y="20" width="%.2f" height="60" fill="url(#nd)"/>' % (sx(m * 60), sx(m * 60 + 60) - sx(m * 60)))
        for m, v in sorted(mv[2].items()):
            h = 60 * min(v / mv[3], 1)
            g.append('<rect x="%.1f" y="%.1f" width="1.5" height="%.1f" fill="#555"/>' % (sx(m * 60), 80 - h, h))
    else:
        g.append('<text x="44" y="50" font-size="12" fill="#888">no varying SDK movement for this night</text>')
    for (t, v), nxt in zip(wrist, wrist[1:] + [(n["t1"], None)]):
        if re.search(r"off|not|remov", str(v), re.I) and n["t0"] <= t <= n["t1"]:
            g.append('<rect x="%.1f" y="18" width="%.1f" height="62" fill="#999" fill-opacity=".35"/>' % (sx(t), max(sx(min(nxt[0], n["t1"])) - sx(t), 1)))
    g.append('<line x1="44" x2="%d" y1="80" y2="80" stroke="#888"/>' % (w - 10))
    return '<svg width="%d" height="430" xmlns="http://www.w3.org/2000/svg" font-family="Arial, Liberation Sans, Helvetica, sans-serif">%s<g transform="translate(0,340)">%s</g></svg>' % (
        w, night_svg.replace("<svg ", '<svg x="0" y="0" ', 1), "".join(g))


# ---------- chosen nights: ask Ben ----------
picks = [x.strip().upper() for x in os.environ.get("SPAIN_PICK", "D,G").split(",") if x.strip()]
for letter in picks:
    i = "ABCDEFGH".find(letter)
    if i < 0 or i >= len(fg.best_pick):
        print("no candidate", letter)
        continue
    p, ns, op, hr, why = fg.best_pick[i]
    fsvg, usual = fg.fortnight_svg(ns, op)
    act = sdk_values(p, r"actigraphy", ("zeroCrossingCount", "totalEnergy"), op["t0"], op["t1"], whole=True)
    wrist = sdk_values(p, r"wristStatus", ("status",), op["t0"], op["t1"])
    inv = sdk_inventory(p)
    print("%s: SDK file types: %s" % (letter, ", ".join("%s %d" % kv for kv in sorted(inv.items()))))
    mv = accel_minutes(p, op, letter) or movement_minutes(act, op, letter)
    write(os.path.join(ASK, "%s_night.svg" % letter), with_movement(op, fg.night_svg(op, hr), mv, wrist))
    print("%s: actigraphy epochs %d, wrist-status records %d, status values %s" % (
        letter, len(act), len(wrist), sorted({str(v) for _, v in wrist})[:6]))
    for pat in ("actigraphy", "wristStatus"):
        nf, nr, near, bad = sdk_check[(p, pat)]
        print("   %s files %d, records %d, nearest record %s days from this night" % (pat, nf, nr, "-" if near is None else "%.0f" % near))
        for k, v in bad.most_common(3):
            print("     not read: %s (%d)" % (k, v))
    write(os.path.join(ASK, "%s_fortnight.svg" % letter), fsvg)
    write(os.path.join(ASK, "%s_numbers.txt" % letter), "gestational week %d\nmedian / 10th percentile SpO2 %.1f / %.1f\n"
          "usual 10th percentile (other nights in fortnight) %.1f\ndifference %+.1f\nnights in fortnight %d\n" % (
              gaw(p, op["night"]), op["api"]["median"], op["api"]["p10"], usual, op["api"]["p10"] - usual, len(ns)))
    print("%s: %s" % (letter, why.split(":")[0]))  # score only: check it matches the score under the letter on best.html
print("egress/ (aggregates): %s" % ", ".join(sorted(os.listdir(EG))))
print("ask_ben/ (participant-level, needs Ben's OK): %s" % ", ".join(sorted(os.listdir(ASK))))
