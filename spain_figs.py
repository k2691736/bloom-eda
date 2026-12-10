"""Spain (GLUCO_CGM) figures for Josip's talk, for viewing INSIDE the TRE only.

These pages hold participant-level pictures (one person's night, one row per person), so they must not
leave the TRE: no screenshots, no egress without approval. Nothing is written to the repo.

Writes to ~/spain_figs/ (SPAIN_FIG_DIR to change):
  best.html        8 best-scoring nights (one per person), with why each was picked; same layout as below
  candidates.html  8 random people (letters A-H, no IDs or dates), each with
                   - the opening night (Josip slide 1/4): SpO2, heart rate, sleep stages, gaps
                   - that person's nights in the same fortnight (slide 5), opening night highlighted
                   - the numbers needed to pick one (coverage, gap, difference from usual)
  cohort.html      coverage heat map, one row per person by gestational week (slide 3)
                   and weekly SpO2 per person with the cohort median (slide 7)
Same letters every run (SPAIN_FIG_SEED, default 1). SpO2 and stages from the Garmin API sleep
summaries, heart rate from the API dailies (15 s samples). Run: python3 spain_figs.py
Then open in the TRE: xdg-open ~/spain_figs/best.html  (or Files > Home > spain_figs)
"""
import os, random, statistics, collections
from datetime import datetime, timedelta
from common import pct, load_json, records
import spain_common as sc

OUT = os.path.expanduser(os.environ.get("SPAIN_FIG_DIR", "~/spain_figs"))
SEED = int(os.environ.get("SPAIN_FIG_SEED", "1"))
N_CAND = 8
FORTNIGHT_MIN = 10
STAGE_COL = {"deep": "#1f3a93", "light": "#7fa7e0", "rem": "#9b6bd3", "awake": "#e0533d"}

people = sc.load_people(sdk=False)
anchor, _ = sc.gestation_anchor(list(people))
good = {p: [n for n in v if n["api"]["adequate"]] for p, v in people.items()}


def gaw(p, night):
    return sc.ga_week(anchor[p], night)


# ---------- svg helpers ----------
def esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;")


def axes(w, h, m, x0, x1, y0, y1, xticks, yticks, xlab, ylab):
    sx = lambda x: m[3] + (x - x0) / (x1 - x0) * (w - m[1] - m[3])
    sy = lambda y: h - m[2] - (y - y0) / (y1 - y0) * (h - m[0] - m[2])
    g = ['<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#888"/>' % (m[3], h - m[2], w - m[1], h - m[2]),
         '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#888"/>' % (m[3], m[0], m[3], h - m[2])]
    for x, lab in xticks:
        g.append('<text x="%.1f" y="%d" font-size="11" text-anchor="middle" fill="#444">%s</text>' % (sx(x), h - m[2] + 14, esc(lab)))
    for y in yticks:
        g.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#eee"/>' % (m[3], sy(y), w - m[1], sy(y)))
        g.append('<text x="%d" y="%.1f" font-size="11" text-anchor="end" fill="#444">%s</text>' % (m[3] - 4, sy(y) + 4, y))
    g.append('<text x="%d" y="%d" font-size="11" fill="#444">%s</text>' % (m[3], m[0] - 6, esc(ylab)))
    g.append('<text x="%d" y="%d" font-size="11" text-anchor="end" fill="#444">%s</text>' % (w - m[1], h - 2, esc(xlab)))
    return g, sx, sy


def polyline(pts, sx, sy, colour, gap_s, width=1.5):
    """Line broken wherever readings are more than gap_s apart (so gaps show as gaps)."""
    out, seg, last = [], [], None
    for t, v in pts:
        if last is not None and t - last > gap_s and seg:
            out.append(seg)
            seg = []
        seg.append((t, v))
        last = t
    if seg:
        out.append(seg)
    return ['<polyline fill="none" stroke="%s" stroke-width="%s" points="%s"/>' % (
        colour, width, " ".join("%.1f,%.1f" % (sx(t), sy(v)) for t, v in s)) for s in out if len(s) > 1] + [
        '<circle cx="%.1f" cy="%.1f" r="1.5" fill="%s"/>' % (sx(t), sy(v), colour) for s in out if len(s) == 1 for t, v in s]


# ---------- heart rate from dailies ----------
daily_fields = collections.Counter()  # field names seen in the dailies (names only), to check where heart rate lives


def summaries(obj, depth=0):
    """Every dict with startTimeInSeconds, however deep (Spain wraps records in data, sometimes as json text)."""
    obj = sc.unwrap(obj)
    if depth > 6:
        return
    if isinstance(obj, list):
        for x in obj:
            yield from summaries(x, depth + 1)
    elif isinstance(obj, dict):
        if "startTimeInSeconds" in obj:
            yield obj
        else:
            for v in obj.values():
                yield from summaries(v, depth + 1)


def heart_rate(p, t0, t1):
    d = os.path.join(sc.garmin_dir(), p, "api", "dailies")
    out = {}
    for root, _, fs in os.walk(d):
        for f in fs:
            if not f.endswith(".json"):
                continue
            for r in summaries(load_json(os.path.join(root, f))):
                daily_fields.update(r.keys())
                hr, st = r.get("timeOffsetHeartRateSamples"), r.get("startTimeInSeconds")
                if not isinstance(hr, dict) or not st or st > t1 or st + 2 * 86400 < t0:
                    continue
                for o, v in hr.items():
                    try:
                        t = st + int(o)
                    except ValueError:
                        continue
                    if t0 <= t <= t1 and isinstance(v, (int, float)):
                        out[t] = v
    return sorted(out.items())


def night_svg(n, hr):
    w, h = 760, 330
    t0, t1, off = n["t0"], n["t1"], n["off"]
    clock = lambda t: datetime.utcfromtimestamp(t + off)
    start = clock(t0).replace(minute=0, second=0)
    ticks, t = [], start
    while t <= clock(t1) + timedelta(hours=1):
        ticks.append(((t - datetime(1970, 1, 1)).total_seconds() - off, t.strftime("%H:%M")))
        t += timedelta(hours=1)
    x0, x1 = ticks[0][0], ticks[-1][0]
    sp = [(t, v) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI]
    lo = min([v for _, v in sp] + [88])
    # panel 1: SpO2
    g1, sx, sy = axes(w, 170, (22, 10, 20, 44), x0, x1, int(lo) - 1, 100, ticks, list(range(int(lo) - 1 - (int(lo) - 1) % 2, 101, 2)), "", "SpO2 %")
    g1.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#c33" stroke-dasharray="4 3"/>' % (44, w - 10, sy(n["api"]["p10"]), sy(n["api"]["p10"])))
    g1.append('<text x="%d" y="%.1f" font-size="10" fill="#c33">10th percentile %.1f</text>' % (w - 140, sy(n["api"]["p10"]) - 3, n["api"]["p10"]))
    g1 += polyline(sp, sx, sy, "#1b7f5a", 5 * 60)
    # panel 2: heart rate
    if hr:
        hv = [v for _, v in hr]
        a, b = int(min(hv)) - 5, int(max(hv)) + 5
        g2, sx2, sy2 = axes(w, 110, (18, 10, 18, 44), x0, x1, a, b, ticks, [a + (b - a) // 4 * k for k in range(4)], "", "heart rate, bpm")
        g2 += polyline(hr, sx2, sy2, "#b5651d", 5 * 60, 1)
    else:
        g2 = ['<text x="50" y="40" font-size="12" fill="#888">no heart rate samples in the dailies for this night</text>']
    # band: sleep stages
    band = []
    for st, col in STAGE_COL.items():
        for iv in n["levels"].get(st, []) if isinstance(n["levels"], dict) else []:
            a, b = iv.get("startTimeInSeconds"), iv.get("endTimeInSeconds")
            if a and b:
                band.append('<rect x="%.1f" y="4" width="%.1f" height="18" fill="%s"/>' % (sx(a), max(sx(b) - sx(a), .5), col))
    legend = " ".join('<tspan fill="%s">&#9632; %s</tspan>' % (c, s) for s, c in STAGE_COL.items())
    band.append('<text x="44" y="38" font-size="11">%s <tspan fill="#888">(Garmin sleep stages; white = no stage)</tspan></text>' % legend)
    return ('<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" font-family="Arial, Liberation Sans, Helvetica, sans-serif"><g>%s</g><g transform="translate(0,170)">%s</g>'
            '<g transform="translate(0,282)">%s</g></svg>') % (w, h, "".join(g1), "".join(g2), "".join(band))


def fortnight_svg(nights, opening):
    w, h = 420, 220
    xs = list(range(len(nights)))
    ys = [x["api"]["p10"] for x in nights]
    a, b = int(min(ys)) - 1, int(max(ys)) + 2
    g, sx, sy = axes(w, h, (22, 10, 30, 40), -0.5, len(nights) - 0.5, a, b,
                     [(i, str(i + 1)) for i in xs], list(range(a, b + 1)), "night in fortnight", "10th percentile SpO2, %")
    others = [x["api"]["p10"] for x in nights if x is not opening]
    usual = statistics.median(others)
    g.append('<line x1="40" x2="%d" y1="%.1f" y2="%.1f" stroke="#555" stroke-dasharray="4 3"/>' % (w - 10, sy(usual), sy(usual)))
    g.append('<text x="%d" y="%.1f" font-size="10" fill="#555">usual (median of other nights)</text>' % (w - 175, sy(usual) - 4))
    for i, x in enumerate(nights):
        hl = x is opening
        g.append('<circle cx="%.1f" cy="%.1f" r="%d" fill="%s"/>' % (sx(i), sy(x["api"]["p10"]), 6 if hl else 4, "#e0533d" if hl else "#1b7f5a"))
    return '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" font-family="Arial, Liberation Sans, Helvetica, sans-serif">%s</svg>' % (w, h, "".join(g)), usual


# ---------- candidates ----------
eligible = {}
for p, v in good.items():
    if p not in anchor:
        continue
    by_f = collections.defaultdict(list)
    for n in v:
        by_f[gaw(p, n["night"]) // 2].append(n)
    fs = sorted(f for f, ns in by_f.items() if len(ns) >= FORTNIGHT_MIN)
    if fs:
        eligible[p] = by_f[fs[0]]
pick = random.Random(SEED).sample(sorted(eligible), min(N_CAND, len(eligible)))


# ---------- "best" ranking: every night in every eligible fortnight is scored ----------
EDGE_S = 20 * 60  # dips this close to the start or end are usually the watch going on or off


def dips(n):
    """(dip episodes in the body of the night, low readings near the edges). Dip = 2+ readings in a row
    at least 3 points under the night's median; a new episode needs 5+ min between them."""
    sp = [(t, v) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI]
    if not sp:
        return 0, 0
    base = statistics.median(v for _, v in sp)
    body, edge, run, last_end = 0, 0, [], None
    for t, v in sp + [(None, 999)]:
        if v <= base - 3:
            run.append(t)
            continue
        if len(run) >= 2:
            if run[0] - n["t0"] < EDGE_S or n["t1"] - run[-1] < EDGE_S:
                edge += 1
            elif last_end is None or run[0] - last_end >= 300:
                body += 1
                last_end = run[-1]
        run = []
    return body, edge


def score(n, ns):
    a = n["api"]
    if a["cover_h"] < 6 or (a["max_gap_min"] or 0) > 30:
        return None
    body, edge = dips(n)
    if body == 0:
        return None
    usual = statistics.median(x["api"]["p10"] for x in ns if x is not n)
    diff = a["p10"] - usual
    staged = isinstance(n["levels"], dict) and any(n["levels"].get(k) for k in ("deep", "light", "rem"))
    sc_ = 2 * min(body, 3) + min(abs(diff), 3) + (1 if staged else 0) - 2 * edge
    why = "%d dip%s in the night%s, %s usual by %.1f points, %s" % (
        body, "" if body == 1 else "s", "" if not edge else " (%d near start or end)" % edge,
        "below" if diff < 0 else "above", abs(diff), "sleep stages present" if staged else "no stages")
    return sc_, why


ranked = []
for p, v in good.items():
    if p not in anchor:
        continue
    by_f = collections.defaultdict(list)
    for n in v:
        by_f[gaw(p, n["night"]) // 2].append(n)
    best = None
    for ns in by_f.values():
        if len(ns) < FORTNIGHT_MIN:
            continue
        for n in ns:
            r = score(n, ns)
            if r and (best is None or r[0] > best[0]):
                best = (r[0], r[1], ns, n)
    if best:
        ranked.append((best[0], p, best))
ranked.sort(key=lambda x: -x[0])
# heart rate only for the top of the list (dailies are slow to read); a night with heart rate for half the night
# or more goes first, but nights without it are kept (the Spain dailies may not carry heart rate samples)
best_pick, hr_counts = [], collections.Counter()
for _, p, (sc_, why, ns, n) in ranked[:3 * N_CAND]:
    hr = heart_rate(p, n["t0"], n["t1"])
    share = min(100, round(100 * len(hr) / (n["span_h"] * 240))) if n["span_h"] else 0
    hr_counts["50%+" if share >= 50 else "1-49%" if share else "none"] += 1
    best_pick.append((share >= 50, sc_, (p, ns, n, hr, "score %.1f: %s, heart rate %d%% of the night" % (sc_, why, share))))
best_pick = [x[2] for x in sorted(best_pick, key=lambda x: (not x[0], -x[1]))[:N_CAND]]
print("heart rate in the dailies for the top %d nights: %s" % (min(len(ranked), 3 * N_CAND), dict(hr_counts)))
print("dailies field names:", ", ".join(sorted(daily_fields)) or "none (no dailies files read)")

os.makedirs(OUT, exist_ok=True)
css = ("body{font-family:sans-serif;margin:20px;max-width:1250px;color:#222}h2{margin-top:34px;border-top:2px solid #ccc;padding-top:12px}"
       "table{border-collapse:collapse;font-size:13px}td{padding:2px 10px 2px 0}.warn{background:#fff3cd;padding:8px 12px;border-radius:4px}"
       ".row{display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start}.why{color:#1b7f5a;font-weight:bold}")
CRITERIA = ("<p><b>Pick one that has:</b> (1) SpO2 over most of the night, no gap over 30 min; (2) at least one visible dip you can talk "
            "about, not single low points at the start or end (watch going on or off); (3) heart rate present; "
            "(4) for the slide 10 ending, the night clearly away from the person's usual (difference 1 point or more), "
            "or clearly typical if you prefer that story.</p>")


def page(fname, title, intro, items):
    html = ["<!doctype html><meta charset=utf-8><title>%s</title><style>%s</style>" % (esc(title), css), "<h1>%s</h1>" % esc(title),
            "<p class=warn><b>Inside the TRE only.</b> Participant-level pictures: no screenshots, no egress without approval. "
            "Tell Claude the letter only.</p>", intro, CRITERIA]
    for letter, (p, ns, op, hr, why) in zip("ABCDEFGH", items):
        fsvg, usual = fortnight_svg(ns, op)
        a = op["api"]
        html.append("<h2>%s</h2>%s<div class=row><div>%s</div><div>%s<table>" % (
            letter, "<p class=why>%s</p>" % esc(why) if why else "", night_svg(op, hr), fsvg))
        for k, v in (("gestational week", gaw(p, op["night"])), ("sleep window, h", "%.1f" % op["span_h"]),
                     ("SpO2 hours covered", "%.1f" % a["cover_h"]), ("longest SpO2 gap, min", "%.0f" % (a["max_gap_min"] or 0)),
                     ("readings under 90%", sum(1 for _, x in op["api_spo2"] if x < 90)),
                     ("median / 10th percentile", "%.1f / %.1f" % (a["median"], a["p10"])),
                     ("usual 10th percentile (other nights)", "%.1f" % usual),
                     ("difference from usual", "%+.1f" % (a["p10"] - usual)),
                     ("nights in fortnight", len(ns)), ("heart rate samples", len(hr))):
            html.append("<tr><td>%s</td><td><b>%s</b></td></tr>" % (k, v))
        html.append("</table></div></div>")
    with open(os.path.join(OUT, fname), "w", encoding="utf-8") as f:
        f.write("\n".join(html))


page("best.html", "Best opening-night candidates (Josip slides 1, 4, 5, 10)",
     "<p>Every night in every fortnight with %d+ adequate nights was scored (%d people with a gestation date). "
     "Kept: 6+ h of SpO2, no gap over 30 min, at least one dip in the body of the night (2+ readings in a row 3+ points under "
     "that night's median, not in the first or last 20 min), heart rate for at least half the night. "
     "Score = 2 per dip (up to 3) + distance from the person's usual (up to 3) + 1 if sleep stages, minus 2 per dip near the edges. "
     "Best night per person, top %d people. Not Josip's first-night rule: the night is chosen.</p>" % (FORTNIGHT_MIN, len(ranked), len(best_pick)),
     best_pick)
page("candidates.html", "Random opening-night candidates (Josip slides 1, 4, 5, 10)",
     "<p>%d people with a gestation date and a fortnight of %d+ nights with adequate SpO2; %d picked at random (seed %d). "
     "Opening night = first usable night of the person's first such fortnight (Josip's rule).</p>" % (len(eligible), FORTNIGHT_MIN, len(pick), SEED),
     [(p, eligible[p], eligible[p][0], heart_rate(p, eligible[p][0]["t0"], eligible[p][0]["t1"]), "") for p in pick])

# ---------- cohort pictures ----------
W0, W1 = 10, 40
rows = []
for p in sorted(anchor, key=lambda p: min([gaw(p, n["night"]) for n in people.get(p, [])] or [99])):
    if p not in people:
        continue
    wk = collections.Counter(gaw(p, n["night"]) for n in good.get(p, []))
    anyw = {gaw(p, n["night"]) for n in people[p]}
    rows.append((wk, anyw))
W0, W1 = 10, 40
cw, rh = 18, 4
w, h = 60 + cw * (W1 - W0 + 1), 40 + rh * len(rows)
g = []
for i, (wk, anyw) in enumerate(rows):
    for wkn in range(W0, W1 + 1):
        if wkn in wk:
            shade = min(wk[wkn], 7) / 7
            col = "rgb(%d,%d,%d)" % (230 - 200 * shade, 240 - 140 * shade, 230 - 160 * shade)
        elif wkn in anyw:
            col = "#f2c94c"
        else:
            continue
        g.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>' % (60 + cw * (wkn - W0), 20 + rh * i, cw - 1, rh - 0.5, col))
for wkn in range(W0, W1 + 1, 2):
    g.append('<text x="%d" y="%d" font-size="10" text-anchor="middle">%d</text>' % (60 + cw * (wkn - W0) + cw / 2, 14, wkn))
heat = '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" font-family="Arial, Liberation Sans, Helvetica, sans-serif">%s</svg>' % (w, h, "".join(g))

traj, byw = [], collections.defaultdict(list)
for p in anchor:
    wk = collections.defaultdict(list)
    for n in good.get(p, []):
        wk[gaw(p, n["night"])].append(n["api"]["p10"])
    pts = sorted((k, sum(v) / len(v)) for k, v in wk.items() if len(v) >= 2 and W0 <= k <= W1)
    if len(pts) >= 3:
        traj.append(pts)
        for k, v in pts:
            byw[k].append(v)
allv = [v for t in traj for _, v in t] or [90]
ya, yb = int(pct(sorted(allv), .01)) - 1, int(max(allv)) + 1
g, sx, sy = axes(760, 360, (22, 10, 30, 44), W0, W1, ya, yb, [(k, str(k)) for k in range(W0, W1 + 1, 2)],
                 list(range(ya, yb + 1, 2)), "gestational week", "weekly mean of nightly 10th percentile SpO2, %")
for t in traj:
    g.append('<polyline fill="none" stroke="#999" stroke-opacity=".35" stroke-width="1" points="%s"/>' % " ".join("%.1f,%.1f" % (sx(k), sy(v)) for k, v in t))
med = [(k, statistics.median(v)) for k, v in sorted(byw.items()) if len(v) >= 10]
g.append('<polyline fill="none" stroke="#1b7f5a" stroke-width="3" points="%s"/>' % " ".join("%.1f,%.1f" % (sx(k), sy(v)) for k, v in med))
for k, v in sorted(byw.items()):
    g.append('<text x="%.1f" y="%d" font-size="9" text-anchor="middle" fill="#666">%s</text>' % (sx(k), 352, len(v) if len(v) >= 5 else "<5"))
lines = '<svg width="760" height="360" xmlns="http://www.w3.org/2000/svg" font-family="Arial, Liberation Sans, Helvetica, sans-serif">%s</svg>' % "".join(g)

with open(os.path.join(OUT, "cohort.html"), "w", encoding="utf-8") as f:
    f.write("<!doctype html><meta charset=utf-8><title>Spain cohort</title><style>%s</style>" % css +
            "<h1>Cohort pictures (Josip slides 3 and 7)</h1><p class=warn><b>Inside the TRE only.</b> One row or line per person.</p>"
            "<h2>Slide 3: where are the nights?</h2><p>One row per person with a gestation date (%d), by gestational week. "
            "Green = nights with adequate SpO2 (darker = more nights, up to 7); yellow = sleep recorded but SpO2 not adequate.</p>%s"
            "<h2>Slide 7: does oxygenation change over pregnancy?</h2><p>Grey = one person (%d people with 3+ weeks of 2+ nights); "
            "green = median across people (weeks with 10+ people). Numbers along the bottom = people per week.</p>%s"
            % (len(rows), heat, len(traj), lines))
print("written in %s: best.html (%d of %d scored people), candidates.html (%d random), cohort.html" % (OUT, len(best_pick), len(ranked), len(pick)))
