"""Spain (GLUCO_CGM) Garmin sleep: the analyses in Josip's "osa talk" plan (9 Dec 2026), as aggregates.

Nightly SpO2 summary per valid sleep night (API sleep window, 3-16 h asleep): median and 10th percentile
(P10) of readings inside the window. Adequate night: 20+ readings in 70-100% covering 4+ h.
SpO2 source: API sleep summary or SDK readings in the window (SPAIN_SPO2=api|sdk|auto).

0. Coverage: nights, SpO2 nights, sampling interval and gaps, people per gestational week
1. How representative is one night: within a gestational fortnight with 10+ adequate nights,
   7 nights are drawn at random; 1-, 3- and 7-night means vs the mean of the remaining nights
   (same people for all three). Mean absolute difference in % points, 95% CI resampling people.
   Plus single-night reliability (ICC) and nights needed for 0.8.
2. Change over pregnancy: weekly person means; within-person slope (fixed effects), per 4 weeks, 95% CI.
3. Survey: T1 sleep answers vs mean P10 over adequate nights in the 30 days before the survey.
4. Lower-oxygen nights: each person's lowest-third P10 nights vs their other nights,
   difference in Garmin awake minutes per hour of sleep window.

Not done here (participant-level, cannot leave the TRE): single-night traces, per-person plots.
Not done: movement around low readings (SDK movement fields not known yet), apnoea counts or AHI.

Prints aggregates only; writes nothing. Run in the TRE: python3 spain_sleep.py
"""
import os, re, random, collections
from datetime import timedelta
from common import show, summ, pct, header, read_csv, missing, MIN_N, MIN_SUMMARY
import spain_common as sc

REPS = 200          # random draws per person-fortnight in analysis 1
FORTNIGHT_MIN = 10  # 7 nights to draw from + 3 or more reference nights
WEEK_MIN_NIGHTS = 2
SURVEY_DAYS, SURVEY_MIN_NIGHTS = 30, 3
LOW_MIN_NIGHTS = 6


def fmt(x, nd=2):
    return "-" if x is None else "%.*f" % (nd, x)


def mean_ci(vals, nd=2):
    vals = list(vals)
    if len(vals) < MIN_SUMMARY:
        return "people %s (estimate needs 10+)" % show(len(vals))
    lo, hi = sc.boot_ci(vals)
    return "%s (95%% CI %s to %s), people %d" % (fmt(sc.mean(vals), nd), fmt(lo, nd), fmt(hi, nd), len(vals))


people = sc.load_people()
if not people:
    print("No Garmin API sleep nights found under", sc.garmin_dir(), "- run spain_check.py first.")
    raise SystemExit
anchor, anchor_label = sc.gestation_anchor(list(people))

# ---------- 0. coverage ----------
header("0. Coverage")
nights_all = [n for v in people.values() for n in v]
print("person folders that do not open (skipped): %d" % len(sc.closed))
print("people with valid API sleep nights: %s | nights: %s" % (show(len(people)), show(len(nights_all))))
print("nights per person:", summ([len(v) for v in people.values()], 0))
counts = {}
for src in ("api", "sdk"):
    any_ = [n for n in nights_all if n[src]["n"] > 0]
    ok = [n for n in nights_all if n[src]["adequate"]]
    counts[src] = len(ok)
    ppl = sum(any(n[src]["adequate"] for n in v) for v in people.values())
    print("\n  [%s SpO2] nights with any reading: %s | adequate: %s | people with an adequate night: %s" % (
        src, show(len(any_)), show(len(ok)), show(ppl)))
    if any_:
        per_person = lambda key: [sc.mean(n[src][key] for n in v if n[src]["n"] > 1 and n[src].get(key) is not None)
                                  for v in people.values() if any(n[src]["n"] > 1 and n[src].get(key) is not None for n in v)]
        print("    sampling interval, s (person means of nightly median step):", summ(per_person("step_s"), 0))
        print("    hours covered per night (person means):", summ(per_person("cover_h"), 1))
        print("    longest gap per night, min (person means):", summ(per_person("max_gap_min"), 0))
        big = [n for n in any_ if (n[src].get("max_gap_min") or 0) > 30]
        print("    nights with a gap over 30 min: %s of %s" % (show(len(big)), show(len(any_))))
mode = os.environ.get("SPAIN_SPO2", "auto")
SRC = mode if mode in ("api", "sdk") else max(counts, key=counts.get)
print("\nSpO2 source used below: %s (adequate nights api %s, sdk %s)" % (SRC, show(counts["api"]), show(counts["sdk"])))

print("gestation anchor:", anchor_label or "none: weeks below are weeks since the person's first night")


def week_of(p, night):
    if p in anchor:
        return sc.ga_week(anchor[p], night)
    return (night - people[p][0]["night"]).days // 7


def fortnight(p, night):  # within-person grouping only, so people without a gestation date can use follow-up weeks
    return week_of(p, night) // 2


# gestational-week sections use only people with a gestation date (mixing in follow-up weeks would blur the scale)
on_scale = [p for p in people if p in anchor] if anchor else list(people)
if anchor:
    print("people with a gestation date: %s | without (left out of gestational-week tables): %s" % (
        show(len(on_scale)), show(len(people) - len(on_scale))))
ga_people = collections.defaultdict(lambda: [set(), set()])
for p in on_scale:
    v = people[p]
    for n in v:
        w = week_of(p, n["night"])
        ga_people[w][0].add(p)
        if n[SRC]["adequate"]:
            ga_people[w][1].add(p)
label = "gestational week" if anchor else "week since first night"
print("people per %s (any sleep night | adequate SpO2 night):" % label)
for w in sorted(ga_people):
    print("  %3d: %s | %s" % (w, show(len(ga_people[w][0])), show(len(ga_people[w][1]))))

good = {p: [n for n in v if n[SRC]["adequate"]] for p, v in people.items()}
good = {p: v for p, v in good.items() if v}

# ---------- 1. one night vs several ----------
for metric in ("p10", "median"):
    header("1. How representative is one night? (%s SpO2, %% points)" % metric)
    rnd = random.Random(7)
    per_person = collections.defaultdict(lambda: collections.defaultdict(list))
    for p, v in good.items():
        by_f = collections.defaultdict(list)
        for n in v:
            by_f[fortnight(p, n["night"])].append(n[SRC][metric])
        for vals in by_f.values():
            if len(vals) < FORTNIGHT_MIN:
                continue
            acc = collections.defaultdict(float)
            for _ in range(REPS):
                s = vals[:]
                rnd.shuffle(s)
                ref = sum(s[7:]) / len(s[7:])
                for k in (1, 3, 7):
                    acc[k] += abs(sum(s[:k]) / k - ref)
            for k in (1, 3, 7):
                per_person[p][k].append(acc[k] / REPS)
    print("eligible: people %s with a fortnight of %d+ adequate nights (person-fortnights %s)" % (
        show(len(per_person)), FORTNIGHT_MIN, show(sum(len(d[1]) for d in per_person.values()))))
    for k in (1, 3, 7):
        print("  %d night%s vs other nights, mean absolute difference: %s" % (
            k, "" if k == 1 else "s", mean_ci([sc.mean(d[k]) for d in per_person.values()])))
    # single-night reliability: one-way ICC over person-fortnights with 3+ nights
    groups = []
    for p, v in good.items():
        by_f = collections.defaultdict(list)
        for n in v:
            by_f[fortnight(p, n["night"])].append(n[SRC][metric])
        groups += [g for g in by_f.values() if len(g) >= 3]
    if len(groups) >= MIN_SUMMARY and len(good) >= MIN_SUMMARY:
        N, k = sum(map(len, groups)), len(groups)
        grand = sum(map(sum, groups)) / N
        msb = sum(len(g) * (sum(g) / len(g) - grand) ** 2 for g in groups) / (k - 1)
        msw = sum((x - sum(g) / len(g)) ** 2 for g in groups for x in g) / (N - k)
        n0 = (N - sum(len(g) ** 2 for g in groups) / N) / (k - 1)
        icc = (msb - msw) / (msb + (n0 - 1) * msw) if msb + (n0 - 1) * msw else None
        need = 0.8 * (1 - icc) / (0.2 * icc) if icc and icc > 0 else None
        print("  single-night ICC within fortnights: %s (person-fortnights %d, nights %d); nights for reliability 0.8: %s" % (
            fmt(icc), k, N, fmt(need, 1)))
        print("  SD between nights within a fortnight (%% points): %s" % fmt(msw ** .5))

# ---------- 2. change over pregnancy ----------
header("2. Change over %s (P10 and median SpO2)" % ("pregnancy (gestational week)" if anchor else "follow-up (weeks since first night)"))
for metric in ("p10", "median"):
    pts = {}
    for p, v in good.items():
        if p not in on_scale:
            continue
        wk = collections.defaultdict(list)
        for n in v:
            wk[week_of(p, n["night"])].append(n[SRC][metric])
        wk = {w: sum(x) / len(x) for w, x in wk.items() if len(x) >= WEEK_MIN_NIGHTS}
        if len(wk) >= 3:
            pts[p] = sorted(wk.items())

    def slope(keys):
        sxy = sxx = 0
        for p in keys:
            xs = pts[p]
            mx, my = sum(w for w, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)
            sxy += sum((w - mx) * (y - my) for w, y in xs)
            sxx += sum((w - mx) ** 2 for w, _ in xs)
        return 4 * sxy / sxx if sxx else 0

    if len(pts) < MIN_SUMMARY:
        print("  [%s] people with 3+ weeks of %d+ adequate nights: %s (estimate needs 10+)" % (metric, WEEK_MIN_NIGHTS, show(len(pts))))
        continue
    lo, hi = sc.boot_ci(list(pts), stat=slope)
    print("  [%s] within-person change per 4 weeks: %s %% points (95%% CI %s to %s), people %d, person-weeks %d" % (
        metric, fmt(slope(list(pts))), fmt(lo), fmt(hi), len(pts), sum(len(v) for v in pts.values())))
    print("    weeks spanned per person:", summ([v[-1][0] - v[0][0] + 1 for v in pts.values()], 0))
    byw = collections.defaultdict(list)
    for v in pts.values():
        for w, y in v:
            byw[w].append(y)
    print("    week: people | median of person-week means (10+ people only)")
    for w in sorted(byw):
        s = sorted(byw[w])
        print("    %3d: %s | %s" % (w, show(len(s)), fmt(pct(s, .5)) if len(s) >= MIN_SUMMARY else "-"))

# ---------- 3. survey ----------
header("3. T1 sleep answers vs P10 SpO2, %d days before and %d days after the survey" % (SURVEY_DAYS, SURVEY_DAYS))
t1 = sc.t1_file()
try:
    rows = read_csv(t1) if t1 else []
except (OSError, PermissionError):
    rows = []
if not rows:
    print("T1 survey not found or not readable:", t1)
else:
    cols = list(rows[0])
    dc = sc.date_col(rows)
    pick = [c.strip() for c in os.environ.get("SPAIN_SLEEP_COLS", "").split(",") if c.strip()]
    if not pick:
        pick = [c for c in cols if re.search(r"sleep|sue", c, re.I) and re.search(r"qual|calid|awak|wake|despert|disturb", c, re.I)]
        if not pick:  # GLUCO_CGM names (wakeup6p9pb, sleep6p9pc ...): any sleep-like column with few answer options
            pick = [c for c in cols if re.search(r"sleep|sue|wake|awak|despert|nap", c, re.I) and not re.search(r"time|hora", c, re.I)
                    and not any(":" in str(r[c]) for r in rows)]  # clock times are not answer groups
        pick = [c for c in pick if 1 < len({r[c] for r in rows if not missing(r[c])}) <= 10][:6]
    linked = sc.link(rows, list(good))
    print("survey date column: %s | T1 rows: %s | linked to people with adequate SpO2 nights: %s" % (dc, show(len(rows)), show(len(linked))))
    print("sleep columns used (set SPAIN_SLEEP_COLS to change):", ", ".join(pick) or "none found")
    for when, lo, hi in (("before", -SURVEY_DAYS, 0), ("after", 0, SURVEY_DAYS)):
        exposure = {}
        for p, r in linked.items():
            d0 = sc.day(r.get(dc)) if dc else None
            if not d0:
                continue
            w = [n[SRC]["p10"] for n in good[p] if d0 + timedelta(days=lo) <= n["night"] < d0 + timedelta(days=hi)]
            if len(w) >= SURVEY_MIN_NIGHTS:
                exposure[p] = sum(w) / len(w)
        print("\n [%s] matched sample (%d+ adequate nights in the %d days %s the survey): %s" % (when.upper(), SURVEY_MIN_NIGHTS, SURVEY_DAYS, when, show(len(exposure))))
        for c in pick:
            groups = collections.defaultdict(list)
            for p, x in exposure.items():
                v = linked[p].get(c)
                if not missing(v):
                    groups[str(v).strip()].append(x)
            print("\n  [%s] answer: people | P10 SpO2" % c)
            for a in sorted(groups, key=lambda a: (sc.num(a) is None, sc.num(a) or 0, a)):
                print("    %s: %s" % (re.sub(r"\d{4,}", "#", a)[:40], summ(groups[a], 1)))
            pairs = [(sc.num(linked[p].get(c)), x) for p, x in exposure.items() if sc.num(linked[p].get(c)) is not None]
            if len(pairs) >= MIN_SUMMARY:
                rank = lambda v: {x: sum(1 for y in v if y < x) + (sum(1 for y in v if y == x) + 1) / 2 for x in v}
                ra, rb = rank([a for a, _ in pairs]), rank([b for _, b in pairs])
                xs, ys = [ra[a] for a, _ in pairs], [rb[b] for _, b in pairs]
                mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
                num_ = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
                den = (sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys)) ** .5
                print("    Spearman rho (answer code vs P10): %s, n %d" % (fmt(num_ / den if den else None), len(pairs)))

# ---------- 4. lower-oxygen nights ----------
header("4. Lower-oxygen nights vs the same person's other nights: Garmin awake min per hour of sleep window")
diffs = []
for p, v in good.items():
    v = [n for n in v if n["awake_min_per_h"] is not None]
    if len(v) < LOW_MIN_NIGHTS:
        continue
    s = sorted(v, key=lambda n: n[SRC]["p10"])
    cut = len(s) // 3
    low, rest = s[:cut], s[cut:]
    diffs.append(sc.mean(n["awake_min_per_h"] for n in low) - sc.mean(n["awake_min_per_h"] for n in rest))
print("people with %d+ adequate nights: %s" % (LOW_MIN_NIGHTS, show(len(diffs))))
print("lowest-third P10 nights minus other nights (awake min per h): %s" % mean_ci(diffs))
print("awake min per h, all adequate nights (person means):", summ([sc.mean(n["awake_min_per_h"] for n in v) for v in good.values()], 1))
