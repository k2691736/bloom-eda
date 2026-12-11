"""Spain (GLUCO_CGM) Garmin sleep: does time at low SpO2 really rise across pregnancy? (round 2, 11 Dec 2026)

spain_dips.py found dip counts flat but time under 90% (t90) rising within women. This checks that rise:
  t90 / t88 / t85   % of asleep readings under 90 / 88 / 85
  t90_late          t90 in the second half of the asleep readings (more REM, longer supine time)
  t90_rem / _light / _deep   t90 within each Garmin stage (nights with 30+ min in that stage)
  own3              % of asleep readings 3+ points below the woman's own weeks 11-14 level
                    (median of her nightly medians, 3+ early nights): a drop that ignores Garmin's low bias
  median            nightly median SpO2 (is the t90 rise only a shift of the whole night?)
  hours             asleep SpO2 hours (does a change in recording explain it?)

For each: by gestational block, median (IQR) and share of women at or above the top quarter at weeks 11-14;
change from own weeks 11-14 and slope per 4 weeks (95% CI resampling women); then the same for the women
with nights in every block 11-14, 15-18, 19-22. API SpO2 only (fast). Aggregates only; writes nothing.
A share is shown only when both the flagged and the not-flagged counts are 5+.
Run in the TRE: python3 spain_low.py
"""
import bisect, collections, sys
from common import show, pct, header, MIN_N, MIN_SUMMARY
import spain_common as sc

MIN_ASLEEP_H = 3
WEEK_MIN_NIGHTS = 2
EARLY_MIN_NIGHTS = 3
STAGE_MIN_H = 0.5
BLOCKS = ((11, 14), (15, 18), (19, 22), (23, 26), (27, 42))
METRICS = ("t90", "t88", "t85", "t90_late", "t90_rem", "t90_light", "t90_deep", "own3", "median", "hours")


def out(*a):
    print(*a)
    sys.stdout.flush()


def fmt(x, nd=2):
    return "-" if x is None else "%.*f" % (nd, x)


def stage_lookup(levels):
    iv = []
    for stage, spans in (levels or {}).items():
        for s in spans or []:
            try:
                iv.append((int(s["startTimeInSeconds"]), int(s["endTimeInSeconds"]), stage))
            except (KeyError, TypeError, ValueError):
                pass
    iv.sort()
    starts = [a for a, _, _ in iv]

    def f(t):
        i = bisect.bisect_right(starts, t) - 1
        return iv[i][2] if i >= 0 and iv[i][0] <= t < iv[i][1] else None
    return f


def under(vals, cut):
    return 100 * sum(v < cut for v in vals) / len(vals) if vals else None


def night(n):
    stage = stage_lookup(n["levels"])
    asleep = [(v, stage(t)) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI and stage(t) != "awake"]
    step = n["api"].get("step_s") or 60
    hours = len(asleep) * step / 3600
    if hours < MIN_ASLEEP_H:
        return None
    vals = [v for v, _ in asleep]
    m = {"t90": under(vals, 90), "t88": under(vals, 88), "t85": under(vals, 85),
         "t90_late": under(vals[len(vals) // 2:], 90), "median": pct(sorted(vals), .5), "hours": hours, "_vals": vals}
    for stg in ("rem", "light", "deep"):
        sv = [v for v, s in asleep if s == stg]
        m["t90_" + stg] = under(sv, 90) if len(sv) * step / 3600 >= STAGE_MIN_H else None
    return m


def block_of(w):
    return next((b for b in BLOCKS if b[0] <= w <= b[1]), None)


def bname(b):
    return "%d-%d" % b if b[1] < 42 else "%d+" % b[0]


def share(vals, cut):
    k, n = sum(x >= cut for x in vals), len(vals)
    if n < MIN_SUMMARY:
        return "-"
    if k < MIN_N or n - k < MIN_N:
        return "suppressed/%d" % n
    return "%d/%d (%.0f%%)" % (k, n, 100 * k / n)


def slope(pts, keys):
    sxy = sxx = 0
    for p in keys:
        xs = sorted(pts[p].items())
        mx, my = sum(w for w, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)
        sxy += sum((w - mx) * (y - my) for w, y in xs)
        sxx += sum((w - mx) ** 2 for w, _ in xs)
    return 4 * sxy / sxx if sxx else 0


# ---------- load ----------
people = sc.load_people(sdk=False)
anchor, anchor_label = sc.gestation_anchor(list(people))
out("people with valid sleep nights: %s | gestation-dated: %s | folders not opened: %d" % (
    show(len(people)), show(sum(p in anchor for p in people)), len(sc.closed)))
if not anchor:
    out("No gestation dates; stopping.")
    raise SystemExit

nights = {}   # person -> [(week, metrics)]
for p, v in people.items():
    if p not in anchor:
        continue
    rows = []
    for n in v:
        if n["api"]["adequate"]:
            m = night(n)
            if m:
                rows.append((sc.ga_week(anchor[p], n["night"]), m))
    if rows:
        nights[p] = rows

# own early level -> own3
early_level = {}
for p, rows in nights.items():
    e = sorted(m["median"] for w, m in rows if BLOCKS[0][0] <= w <= BLOCKS[0][1])
    if len(e) >= EARLY_MIN_NIGHTS:
        early_level[p] = pct(e, .5)
for p, rows in nights.items():
    for w, m in rows:
        m["own3"] = under(m["_vals"], early_level[p] - 3 + 0.5) if p in early_level else None  # whole numbers: <= level-3
out("women with adequate asleep nights: %s | with an own weeks 11-14 level (%d+ nights): %s" % (
    show(len(nights)), EARLY_MIN_NIGHTS, show(len(early_level))))


def weekly(key):
    res = {}
    for p, rows in nights.items():
        wk = collections.defaultdict(list)
        for w, m in rows:
            if m.get(key) is not None:
                wk[w].append(m[key])
        wk = {w: sum(x) / len(x) for w, x in wk.items() if len(x) >= WEEK_MIN_NIGHTS}
        if wk:
            res[p] = wk
    return res


def blocks(wm):
    res = {}
    for p, wk in wm.items():
        bl = collections.defaultdict(list)
        for w, x in wk.items():
            b = block_of(w)
            if b:
                bl[b].append(x)
        res[p] = {b: sum(x) / len(x) for b, x in bl.items()}
    return res


def report(bm, wm, keep=None, q=None):
    sel = {p: m for p, m in bm.items() if keep is None or p in keep}
    out("  block   women  median (IQR)              top quarter of 11-14 (>= %s)" % fmt(q))
    for b in BLOCKS:
        vals = sorted(m[b] for m in sel.values() if b in m)
        if not vals:
            continue
        mid = "%s (%s to %s)" % (fmt(pct(vals, .5)), fmt(pct(vals, .25)), fmt(pct(vals, .75))) if len(vals) >= MIN_SUMMARY else "-"
        out("  %-7s %-6s %-25s %s" % (bname(b), show(len(vals)), mid, share(vals, q) if q is not None else "-"))
    for b in BLOCKS[1:]:
        d = [m[b] - m[BLOCKS[0]] for m in sel.values() if b in m and BLOCKS[0] in m]
        if len(d) >= MIN_SUMMARY:
            lo, hi = sc.boot_ci(d)
            out("    %s minus 11-14: %s (95%% CI %s to %s), women %d" % (bname(b), fmt(sc.mean(d)), fmt(lo), fmt(hi), len(d)))
    pts = {p: wk for p, wk in wm.items() if len(wk) >= 3 and (keep is None or p in keep)}
    if len(pts) >= MIN_SUMMARY:
        lo, hi = sc.boot_ci(list(pts), stat=lambda keys: slope(pts, keys))
        out("    slope per 4 weeks: %s (95%% CI %s to %s), women %d" % (fmt(slope(pts, list(pts))), fmt(lo), fmt(hi), len(pts)))


bms, wms, qs = {}, {}, {}
for k in METRICS:
    wms[k] = weekly(k)
    bms[k] = blocks(wms[k])
    early = sorted(m[BLOCKS[0]] for m in bms[k].values() if BLOCKS[0] in m)
    qs[k] = pct(early, .75) if len(early) >= MIN_SUMMARY else None

keep = {p for p, m in bms["t90"].items() if all(b in m for b in BLOCKS[:3])}
for k in METRICS:
    header("%s: all gestation-dated women" % k)
    report(bms[k], wms[k], q=qs[k])
    header("%s: same women (every block 11-14, 15-18, 19-22; %s women)" % (k, show(len(keep))))
    if len(keep) >= MIN_SUMMARY:
        report(bms[k], wms[k], keep=keep, q=qs[k])
