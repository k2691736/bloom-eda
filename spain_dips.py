"""Spain (GLUCO_CGM) Garmin sleep: oxygen dips across pregnancy, for the FMF talk (11 Dec 2026).

Question: do overnight oxygen dips become more frequent as pregnancy goes on? A hint, not an AHI.
API sleep SpO2 only (about 1 reading/min, fast to read; SDK files are not opened).

Per adequate night (same rule as spain_sleep: 20+ readings, 4+ h), asleep minutes only
(readings inside Garmin "awake" periods dropped):
  dip3 / dip4   dips per hour: runs of readings 3 (4) or more points below the median of the
                previous 10 minutes (5+ readings needed for the baseline)
  dipP90        dips per hour against a fixed night baseline: 3+ points below the night's 90th percentile
  t90           % of asleep readings under 90%
  resp          median sleep breathing rate, if the summary has it (no SpO2 needed)

0. Is the signal usable? sampling step, whole numbers, share of low readings, nights with dips at all
1. Dips by sleep stage (REM / light / deep): breathing dips should be more common in REM if the signal is real
2. By gestational block (11-14, 15-18, 19-22, 23-26, 27+): median of person-block means, and % of women
   flagged at several cut-offs (fixed, plus the top quarter at weeks 11-14)
3. Change from own early baseline (weeks 11-14) and within-person slope per 4 weeks, 95% CI resampling women
4. Same women only: women with nights in every block 11-14, 15-18, 19-22
5. Breathing rate across pregnancy (if present)

Prints aggregates only, sections in order of speed; writes nothing. Counts under 5 print as "<5";
medians, percentages and CIs need 10+ women. Run in the TRE: python3 spain_dips.py
"""
import bisect, collections, sys
from common import show, summ, pct, header, MIN_N, MIN_SUMMARY
import spain_common as sc

BASE_MIN = 10       # minutes before each reading used as its baseline
BASE_READINGS = 5
MIN_ASLEEP_H = 3    # asleep SpO2 coverage needed for a dip rate
WEEK_MIN_NIGHTS = 2
BLOCKS = ((11, 14), (15, 18), (19, 22), (23, 26), (27, 42))
CUTS = {"dip3": (3, 5, 10), "dip4": (1, 3, 5), "dipP90": (3, 5, 10), "t90": (1, 5, 10)}
METRICS = ("dip3", "dip4", "dipP90", "t90")
RESP_KEYS = ("timeOffsetSleepRespiration",)


def fmt(x, nd=2):
    return "-" if x is None else "%.*f" % (nd, x)


def out(*a):
    print(*a)
    sys.stdout.flush()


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


def runs(flags):
    """Number of runs of True."""
    return sum(1 for i, x in enumerate(flags) if x and (i == 0 or not flags[i - 1]))


def night_metrics(n, raw):
    vals = [(t, v) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI]
    stage = stage_lookup(n["levels"])
    staged = [(t, v, stage(t)) for t, v in vals]
    asleep = [(t, v, s) for t, v, s in staged if s != "awake"]
    step = n["api"].get("step_s") or 60
    hours = len(asleep) * step / 3600
    if hours < MIN_ASLEEP_H:
        return None
    ts = [t for t, _, _ in staged]
    f3, f4 = [], []
    for t, v, s in asleep:
        a = bisect.bisect_left(ts, t - BASE_MIN * 60)
        b = bisect.bisect_left(ts, t)
        prev = sorted(x[1] for x in staged[a:b])
        base = pct(prev, .5) if len(prev) >= BASE_READINGS else None
        f3.append(base is not None and v <= base - 3)
        f4.append(base is not None and v <= base - 4)
    p90 = pct(sorted(v for _, v, _ in asleep), .9)
    fp = [v <= p90 - 3 for _, v, _ in asleep]
    m = {"dip3": runs(f3) / hours, "dip4": runs(f4) / hours, "dipP90": runs(fp) / hours,
         "t90": 100 * sum(v < 90 for _, v, _ in asleep) / len(asleep), "hours": hours}
    # per stage: dip3 onsets and hours in that stage
    st = collections.Counter()
    on = collections.Counter()
    for i, (t, v, s) in enumerate(asleep):
        st[s or "none"] += step / 3600
        if f3[i] and (i == 0 or not f3[i - 1]):
            on[s or "none"] += 1
    m["stage_h"], m["stage_dips"] = st, on
    raw["whole"] += sum(float(v).is_integer() for _, v in vals)
    raw["all"] += len(vals)
    raw["lt90"] += sum(v < 90 for _, v in vals)
    raw["lt85"] += sum(v < 85 for _, v in vals)
    raw["step"].append(step)
    raw["no_levels"] += not n["levels"]
    return m


def resp_median(rec):
    for k in RESP_KEYS:
        v = rec.get(k)
        if isinstance(v, dict) and v:
            xs = sorted(float(x) for x in v.values() if isinstance(x, (int, float)) and 5 <= x <= 40)
            if len(xs) >= 20:
                return pct(xs, .5)
    return None


def block_of(w):
    return next((b for b in BLOCKS if b[0] <= w <= b[1]), None)


def bname(b):
    return "%d-%d" % b if b[1] < 42 else "%d+" % b[0]


# ---------- load (API only) ----------
people = sc.load_people(sdk=False)
if not people:
    out("No Garmin API sleep nights found under", sc.garmin_dir())
    raise SystemExit
anchor, anchor_label = sc.gestation_anchor(list(people))
out("people with valid sleep nights: %s | folders that did not open: %d" % (show(len(people)), len(sc.closed)))
out("gestation anchor:", anchor_label or "none", "| women with a gestation date:", show(sum(p in anchor for p in people)))

# breathing rate needs the raw summaries (night_from_api drops it): re-read only the respiration maps
resp = collections.defaultdict(dict)   # person -> night -> median breathing rate
base = sc.garmin_dir()
for p in people:
    for r in sc.api_sleeps(sc.os.path.join(base, p)):
        rm = resp_median(r)
        if rm is None:
            continue
        try:
            n = sc.night_from_api(r)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        resp[p][n["night"]] = rm

raw = {"whole": 0, "all": 0, "lt90": 0, "lt85": 0, "step": [], "no_levels": 0}
nm = {}   # person -> list of (night, metrics)
for p, v in people.items():
    rows = []
    for n in v:
        if n["api"]["adequate"]:
            m = night_metrics(n, raw)
            if m:
                rows.append((n["night"], m))
    if rows:
        nm[p] = rows

# ---------- 0. usable? ----------
header("0. Is the API SpO2 usable for dips?")
nights = [m for v in nm.values() for _, m in v]
out("women with a night of %d+ asleep SpO2 hours: %s | nights: %s" % (MIN_ASLEEP_H, show(len(nm)), show(len(nights))))
if not nights:
    raise SystemExit
s = sorted(raw["step"])
out("sampling step, s: median %.0f (IQR %.0f to %.0f)" % (pct(s, .5), pct(s, .25), pct(s, .75)))
out("readings that are whole numbers: %.1f%% | under 90%%: %.2f%% | under 85%%: %.3f%%" % (
    100 * raw["whole"] / raw["all"], 100 * raw["lt90"] / raw["all"], 100 * raw["lt85"] / raw["all"]))
out("nights without Garmin stages (awake not removed): %s of %s" % (show(raw["no_levels"]), show(len(nights))))
for k in METRICS:
    out("  %-6s per night: %s | nights with zero: %.0f%%" % (
        k, summ([m[k] for m in nights], 2), 100 * sum(m[k] == 0 for m in nights) / len(nights)))
    out("         woman means: %s" % summ([sc.mean(m[k] for _, m in v) for v in nm.values()], 2))
out("women with breathing rate nights: %s | nights: %s" % (show(len(resp)), show(sum(len(v) for v in resp.values()))))

# ---------- 1. by stage ----------
header("1. dip3 per hour by Garmin sleep stage (woman means, women with 1+ h in that stage)")
for stg in ("rem", "light", "deep", "none"):
    vals = []
    for v in nm.values():
        h = sum(m["stage_h"].get(stg, 0) for _, m in v)
        d = sum(m["stage_dips"].get(stg, 0) for _, m in v)
        if h >= 1:
            vals.append(d / h)
    out("  %-5s %s" % (stg, summ(vals, 2)))

# ---------- weekly means on the gestation scale ----------
def week_means(key_vals):
    """person -> {week: mean} from person -> [(night, value)], weeks with 2+ nights, gestation-dated women only."""
    res = {}
    for p, v in key_vals.items():
        if p not in anchor:
            continue
        wk = collections.defaultdict(list)
        for night, x in v:
            wk[sc.ga_week(anchor[p], night)].append(x)
        wk = {w: sum(x) / len(x) for w, x in wk.items() if len(x) >= WEEK_MIN_NIGHTS}
        if wk:
            res[p] = wk
    return res


def block_means(wm):
    res = {}
    for p, wk in wm.items():
        bl = collections.defaultdict(list)
        for w, x in wk.items():
            b = block_of(w)
            if b:
                bl[b].append(x)
        res[p] = {b: sum(x) / len(x) for b, x in bl.items()}
    return res


def slope(pts, keys):
    sxy = sxx = 0
    for p in keys:
        xs = sorted(pts[p].items())
        mx, my = sum(w for w, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)
        sxy += sum((w - mx) * (y - my) for w, y in xs)
        sxx += sum((w - mx) ** 2 for w, _ in xs)
    return 4 * sxy / sxx if sxx else 0


def flag_line(vals, cut):
    k = sum(x >= cut for x in vals)
    if len(vals) < MIN_SUMMARY:
        return "-"
    if k < MIN_N or len(vals) - k < MIN_N:  # either count under 5 can be worked out from the other
        return "suppressed/%d" % len(vals)
    return "%d/%d (%.0f%%)" % (k, len(vals), 100 * k / len(vals))


def block_table(bm, key, cuts, keep=None):
    hdr = "  block   women  median (IQR)          " + "  ".join(">=%g" % c for c in cuts)
    out(hdr)
    for b in BLOCKS:
        vals = sorted(m[b] for p, m in bm.items() if b in m and (keep is None or p in keep))
        if not vals:
            continue
        mid = "%s (%s to %s)" % (fmt(pct(vals, .5)), fmt(pct(vals, .25)), fmt(pct(vals, .75))) if len(vals) >= MIN_SUMMARY else "-"
        out("  %-7s %-6s %-21s %s" % (bname(b), show(len(vals)), mid, "  ".join(flag_line(vals, c) for c in cuts)))


def change_vs_baseline(bm, keep=None):
    for b in BLOCKS[1:]:
        d = [m[b] - m[BLOCKS[0]] for p, m in bm.items() if b in m and BLOCKS[0] in m and (keep is None or p in keep)]
        if len(d) >= MIN_SUMMARY:
            lo, hi = sc.boot_ci(d)
            out("    %s minus 11-14: %s (95%% CI %s to %s), women %d" % (bname(b), fmt(sc.mean(d)), fmt(lo), fmt(hi), len(d)))
        else:
            out("    %s minus 11-14: women %s (needs 10+)" % (bname(b), show(len(d))))


if not anchor:
    out("\nNo gestation dates: sections 2-5 skipped.")
    raise SystemExit

# ---------- 2 + 3. by block, change ----------
bms = {}
for k in METRICS:
    header("2-3. %s by gestational block (woman means of weekly means; flagged = block mean at or above cut-off)" % k)
    wm = week_means({p: [(n, m[k]) for n, m in v] for p, v in nm.items()})
    bm = block_means(wm)
    bms[k] = bm
    early = sorted(m[BLOCKS[0]] for m in bm.values() if BLOCKS[0] in m)
    q = round(pct(early, .75), 2) if len(early) >= MIN_SUMMARY else None
    if q is not None:
        out("  last cut-off = top quarter of women at weeks 11-14: %s" % fmt(q))
    block_table(bm, k, CUTS[k] + ((q,) if q is not None else ()))
    out("  change from own weeks 11-14:")
    change_vs_baseline(bm)
    pts = {p: wk for p, wk in wm.items() if len(wk) >= 3}
    if len(pts) >= MIN_SUMMARY:
        lo, hi = sc.boot_ci(list(pts), stat=lambda keys: slope(pts, keys))
        out("  within-woman slope per 4 weeks: %s (95%% CI %s to %s), women %d (3+ weeks)" % (
            fmt(slope(pts, list(pts))), fmt(lo), fmt(hi), len(pts)))

# ---------- 4. same women ----------
header("4. Same women only: nights in every block 11-14, 15-18, 19-22")
keep = {p for p, m in bms["dip3"].items() if all(b in m for b in BLOCKS[:3])}
out("women: %s" % show(len(keep)))
if len(keep) >= MIN_SUMMARY:
    for k in METRICS:
        out(" [%s]" % k)
        block_table(bms[k], k, CUTS[k], keep)
        change_vs_baseline(bms[k], keep)

# ---------- 5. breathing rate ----------
header("5. Sleep breathing rate (breaths/min, median per night)")
wm = week_means({p: sorted(v.items()) for p, v in resp.items()})
if len(wm) < MIN_SUMMARY:
    out("women with weekly breathing rate: %s (needs 10+)" % show(len(wm)))
else:
    bm = block_means(wm)
    block_table(bm, "resp", (18, 20))
    out("  change from own weeks 11-14:")
    change_vs_baseline(bm)
    pts = {p: wk for p, wk in wm.items() if len(wk) >= 3}
    if len(pts) >= MIN_SUMMARY:
        lo, hi = sc.boot_ci(list(pts), stat=lambda keys: slope(pts, keys))
        out("  within-woman slope per 4 weeks: %s (95%% CI %s to %s), women %d" % (
            fmt(slope(pts, list(pts))), fmt(lo), fmt(hi), len(pts)))
