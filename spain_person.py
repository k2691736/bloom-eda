"""Spain (GLUCO_CGM): one woman's nights, early vs mid pregnancy, to illustrate the rise in time under 90% SpO2.

PARTICIPANT-LEVEL. Writes to ~/spain_figs/ask_ben/ only: view in the TRE; nothing leaves without Ben's explicit OK.

Who is shown is chosen by rule, not by eye: women with 3+ adequate asleep nights at 11-14 weeks and 3+ at
19-22 weeks; their change in mean % of asleep readings under 90% (t90) is ranked, and one candidate is taken
nearest each rank in SPAIN_PERSON_RANKS (default 0.5,0.6,...,0.95), labelled C1, C2, ... Within each block the
night shown is the one whose t90 is nearest her block mean (a typical night for her, not her worst).

Output per candidate: person_C<k>.svg, two continuous SpO2 lines stacked (early above mid), same hours scale,
y 70-100%; line = 5-min rolling median (SPAIN_SMOOTH_MIN=0 for raw); area below 90% shaded. person.html shows all.
Run in the TRE: python3 spain_person.py 2>/dev/null && xdg-open ~/spain_figs/ask_ben/person.html
"""
import os, bisect
from common import pct, MIN_SUMMARY
import spain_common as sc

EARLY, MID = (11, 14), (19, 22)
MIN_NIGHTS, MIN_ASLEEP_H = 3, 3
OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "ask_ben")
os.makedirs(OUT, exist_ok=True)
GREEN, SHADE, INK, MUTED, GRID = "#1B7F5A", "#E0533D", "#1A1F36", "#6B7280", "#E5E7EB"
FONT = 'font-family="Arial, Liberation Sans, Helvetica, sans-serif"'


def awake_spans(levels):
    return sorted((int(s["startTimeInSeconds"]), int(s["endTimeInSeconds"])) for s in (levels or {}).get("awake", []) or []
                  if "startTimeInSeconds" in s and "endTimeInSeconds" in s)


def is_awake(t, spans, starts):
    i = bisect.bisect_right(starts, t) - 1
    return i >= 0 and spans[i][0] <= t < spans[i][1]


def t90(n):
    spans = awake_spans(n["levels"])
    starts = [a for a, _ in spans]
    vals = [v for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI and not is_awake(t, spans, starts)]
    step = n["api"].get("step_s") or 60
    if len(vals) * step / 3600 < MIN_ASLEEP_H:
        return None
    return 100 * sum(v < 90 for v in vals) / len(vals)


people = sc.load_people(sdk=False)
anchor, _ = sc.gestation_anchor(list(people))
cands = []
for p, v in people.items():
    if p not in anchor:
        continue
    rows = []
    for n in v:
        if n["api"]["adequate"]:
            x = t90(n)
            if x is not None:
                rows.append((sc.ga_week(anchor[p], n["night"]), x, n))
    e = [r for r in rows if EARLY[0] <= r[0] <= EARLY[1]]
    m = [r for r in rows if MID[0] <= r[0] <= MID[1]]
    if len(e) >= MIN_NIGHTS and len(m) >= MIN_NIGHTS:
        me, mm = sc.mean(r[1] for r in e), sc.mean(r[1] for r in m)
        cands.append((mm - me, p, me, mm, e, m, rows))
if len(cands) < 10:
    print("Too few women with %d+ nights in both blocks (%d); stopping." % (MIN_NIGHTS, len(cands)))
    raise SystemExit
cands.sort(key=lambda c: c[0])
RANKS = [float(x) for x in os.environ.get("SPAIN_PERSON_RANKS", "0.5,0.6,0.7,0.75,0.8,0.85,0.9,0.95").split(",")]
SMOOTH_MIN = float(os.environ.get("SPAIN_SMOOTH_MIN", "5"))  # rolling median window for the trace; 0 = raw line
YLO, YHI = 70, 100
typical = lambda block, mean_: min(block, key=lambda r: abs(r[1] - mean_))
print("PARTICIPANT-LEVEL output, keep in the TRE. Women eligible: %d" % len(cands))


def smooth(pts):
    if not SMOOTH_MIN:
        return pts
    ts = [t for t, _ in pts]
    half = SMOOTH_MIN * 30
    out = []
    for t, _ in pts:
        a, b = bisect.bisect_left(ts, t - half), bisect.bisect_right(ts, t + half)
        out.append((t, pct(sorted(v for _, v in pts[a:b]), .5)))
    return out


def night_panel(x0, y0, w, h, r, title, block_mean, span_h, sub=None):
    """One continuous SpO2 line for a night; x = hours since sleep onset on a shared scale (span_h)."""
    week, x, n = r
    t0 = n["t0"]
    L, T, B = x0 + 52, 44, 30
    pw, ph = w - 52 - 20, h - T - B
    X = lambda t: L + (t - t0) / 3600 / span_h * pw
    Y = lambda v: y0 + T + (YHI - max(min(v, YHI), YLO)) / (YHI - YLO) * ph
    sub = sub or "Week %d. Under 90%% for %.0f%% of sleep (her average for these weeks: %.0f%%)" % (week, x, block_mean)
    out = ['<text x="%d" y="%d" font-size="16" font-weight="bold" fill="%s">%s</text>' % (L, y0 + 20, INK, title),
           '<text x="%d" y="%d" font-size="13" fill="%s">%s</text>' % (L, y0 + 38, MUTED, sub)]
    out.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="%s" fill-opacity="0.08"/>' % (L, Y(90), pw, Y(YLO) - Y(90), SHADE))  # zone below 90%%
    out.append('<text x="%d" y="%.1f" font-size="12" text-anchor="end" fill="%s">below 90%%</text>' % (L + pw - 6, Y(90) + 16, SHADE))
    for v in range(YLO, YHI + 1, 5):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/>' % (L, L + pw, Y(v), Y(v), GRID))
        out.append('<text x="%d" y="%.1f" font-size="12" text-anchor="end" fill="%s">%d%%</text>' % (L - 8, Y(v) + 4, MUTED, v))
    sm = smooth([(t, v) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI])
    runs, cur = [], []
    for i, (t, v) in enumerate(sm):
        if i and t - sm[i - 1][0] > 300:
            runs.append(cur)
            cur = []
        cur.append((t, v))
    if cur:
        runs.append(cur)
    for run in runs:  # shade between the line and 90% where the line is below 90
        for (ta, va), (tb, vb) in zip(run, run[1:]):
            if va < 90 or vb < 90:
                out.append('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s" fill-opacity="0.3"/>' % (
                    X(ta), Y(90), X(ta), Y(min(va, 90)), X(tb), Y(min(vb, 90)), X(tb), Y(90), SHADE))
    for run in runs:
        out.append('<path d="M%s" fill="none" stroke="%s" stroke-width="2.2" stroke-linejoin="round"/>' % (
            " L".join("%.1f,%.1f" % (X(t), Y(v)) for t, v in run), GREEN))
    out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="5 3"/>' % (L, L + pw, Y(90), Y(90), SHADE))
    for hh in range(0, int(span_h) + 1):
        out.append('<text x="%.1f" y="%.1f" font-size="12" text-anchor="middle" fill="%s">%d h</text>' % (X(t0 + hh * 3600), y0 + T + ph + 18, MUTED, hh))
    return "".join(out)


changes = [c[0] for c in cands]
picked, sections, grid = [], [], []
for k, q in enumerate(RANKS):
    target = pct(changes, q)
    c = min((c for c in cands if c[1] not in picked), key=lambda c: abs(c[0] - target), default=None)
    if c is None:
        break
    change, p, me, mm, e, m, rows = c
    picked.append(p)
    label = "C%d" % (k + 1)
    night_e, night_m = typical(e, me), typical(m, mm)
    span_h = max((r[2]["t1"] - r[2]["t0"]) / 3600 for r in (night_e, night_m))
    W, PH = 1000, 300
    note = '<text x="52" y="%d" font-size="12" fill="%s">Hours since sleep onset. Line = SpO2, %s. Pink zone = below 90%%; darker shading = time the line spent there.</text>' % (
        2 * PH + 22, MUTED, ("%g-minute rolling median" % SMOOTH_MIN) if SMOOTH_MIN else "readings")
    open(os.path.join(OUT, "person_%s.svg" % label), "w").write(
        '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s%s%s</svg>' % (
            W, 2 * PH + 34, FONT, night_panel(0, 0, W, PH, night_e, "Early pregnancy (11-14 weeks)", me, span_h),
            night_panel(0, PH, W, PH, night_m, "Mid-pregnancy (19-22 weeks)", mm, span_h), note))
    line = "%s (rank %d%%): t90 %.1f%% -> %.1f%% (%+.1f points), nights %d early / %d mid" % (label, q * 100, me, mm, change, len(e), len(m))
    print("  " + line)
    sections.append('<h3>%s</h3><img src="person_%s.svg"><hr>' % (line, label))
    grid.append((label, night_e, night_m, me, mm))

# ---- grid: all early nights left, all mid nights right ----
GW, GH, HEAD = 1400, 250, 70
gspan = max((r[2]["t1"] - r[2]["t0"]) / 3600 for _, a, b, _, _ in grid for r in (a, b))
body = ['<text x="%d" y="34" font-size="22" font-weight="bold" fill="%s" text-anchor="middle">Early pregnancy (11-14 weeks)</text>' % (GW // 4, INK),
        '<text x="%d" y="34" font-size="22" font-weight="bold" fill="%s" text-anchor="middle">Mid-pregnancy (19-22 weeks)</text>' % (3 * GW // 4, INK),
        '<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="%s"/>' % (GW // 2, GW // 2, 12, HEAD + GH * len(grid), GRID)]
for i, (label, a, b, me_, mm_) in enumerate(grid):
    y0 = HEAD + i * GH
    body.append(night_panel(0, y0, GW // 2, GH, a, label, me_, gspan, "Week %d: under 90%% for %.0f%% of sleep" % (a[0], a[1])))
    body.append(night_panel(GW // 2, y0, GW // 2, GH, b, label, mm_, gspan, "Week %d: under 90%% for %.0f%% of sleep" % (b[0], b[1])))
note_y = HEAD + GH * len(grid) + 16
body.append('<text x="52" y="%d" font-size="12" fill="%s">Each row is one woman (C1-C%d, chosen by rank of change). x = hours since sleep onset; line = SpO2, %s; pink zone = below 90%%.</text>' % (
    note_y, MUTED, len(grid), ("%g-minute rolling median" % SMOOTH_MIN) if SMOOTH_MIN else "readings"))
open(os.path.join(OUT, "person_grid.svg"), "w").write(
    '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s</svg>' % (
        GW, note_y + 14, FONT, "".join(body)))
sections.insert(0, '<h2>All candidates</h2><img src="person_grid.svg" style="max-width:100%"><hr>')

# ---- summary across all eligible women (AGGREGATE: medians need 10+ women; saved to egress/) ----
BIN_MIN, HOURS = 15, 7
nb = HOURS * 60 // BIN_MIN


def profile(block):
    """One woman's average SpO2 per 15-min bin since sleep onset over her nights in a block (bins with 2+ nights)."""
    acc = [[] for _ in range(nb)]
    for _, _, n in block:
        per = [[] for _ in range(nb)]
        for t, v in n["api_spo2"]:
            k = int((t - n["t0"]) / 60 // BIN_MIN)
            if 0 <= k < nb and sc.SPO2_LO <= v <= sc.SPO2_HI:
                per[k].append(v)
        for k in range(nb):
            if per[k]:
                acc[k].append(pct(sorted(per[k]), .5))
    return [sc.mean(a) if len(a) >= 2 else None for a in acc]


def dist(block):
    """One woman's share of readings at each whole SpO2 value 80-100 over her nights in a block."""
    c = [0] * 21
    for _, _, n in block:
        for _, v in n["api_spo2"]:
            if 80 <= v <= 100:
                c[int(round(v)) - 80] += 1
    tot = sum(c)
    return [100 * x / tot for x in c] if tot else None


prof = {"e": [profile(c[4]) for c in cands], "m": [profile(c[5]) for c in cands]}
dists = {"e": [d for d in (dist(c[4]) for c in cands) if d], "m": [d for d in (dist(c[5]) for c in cands) if d]}
t90s = {"e": [c[2] for c in cands], "m": [c[3] for c in cands]}
EG = os.path.join(os.path.dirname(OUT), "egress")
os.makedirs(EG, exist_ok=True)
SW, SH = 1400, 330
body = ['<text x="%d" y="30" font-size="20" font-weight="bold" fill="%s" text-anchor="middle">Early pregnancy (11-14 weeks)</text>' % (SW // 4, INK),
        '<text x="%d" y="30" font-size="20" font-weight="bold" fill="%s" text-anchor="middle">Mid-pregnancy (19-22 weeks)</text>' % (3 * SW // 4, INK)]
summary_lines = ["Summary across %d women with 3+ adequate nights at both 11-14 and 19-22 weeks (aggregate)" % len(cands)]
for j, key in enumerate(("e", "m")):
    x0, y0 = j * SW // 2, 40
    L, T, B = x0 + 60, 52, 34
    pw, ph = SW // 2 - 60 - 24, SH - T - B
    X = lambda k: L + k / nb * pw
    Y = lambda v: y0 + T + (YHI - max(min(v, YHI), YLO)) / (YHI - YLO) * ph
    t90m, t90s_ = sc.mean(t90s[key]), sorted(t90s[key])
    body.append('<text x="%d" y="%d" font-size="13" fill="%s">%d women. Median across women; band = middle half. Under 90%%: mean %.1f%% of sleep (median %.1f%%)</text>' % (
        L, y0 + 22, MUTED, len(cands), t90m, pct(t90s_, .5)))
    summary_lines.append("  %s: mean %% of sleep under 90%% = %.1f (median %.1f, IQR %.1f to %.1f)" % (
        "11-14 weeks" if key == "e" else "19-22 weeks", t90m, pct(t90s_, .5), pct(t90s_, .25), pct(t90s_, .75)))
    body.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="%s" fill-opacity="0.08"/>' % (L, Y(90), pw, Y(YLO) - Y(90), SHADE))
    for v in range(YLO, YHI + 1, 5):
        body.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/><text x="%d" y="%.1f" font-size="12" text-anchor="end" fill="%s">%d%%</text>' % (
            L, L + pw, Y(v), Y(v), GRID, L - 8, Y(v) + 4, MUTED, v))
    med, lo, hi = [], [], []
    for k in range(nb):
        vals = sorted(p[k] for p in prof[key] if p[k] is not None)
        if len(vals) >= MIN_SUMMARY:
            med.append((k + .5, pct(vals, .5))); lo.append((k + .5, pct(vals, .25))); hi.append((k + .5, pct(vals, .75)))
    if med:
        body.append('<polygon points="%s" fill="%s" fill-opacity="0.18"/>' % (" ".join("%.1f,%.1f" % (X(k), Y(v)) for k, v in hi + lo[::-1]), GREEN))
        body.append('<path d="M%s" fill="none" stroke="%s" stroke-width="2.5"/>' % (" L".join("%.1f,%.1f" % (X(k), Y(v)) for k, v in med), GREEN))
    body.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="5 3"/>' % (L, L + pw, Y(90), Y(90), SHADE))
    for hh in range(0, HOURS + 1):
        body.append('<text x="%.1f" y="%.1f" font-size="12" text-anchor="middle" fill="%s">%d h</text>' % (X(hh * 60 / BIN_MIN), y0 + T + ph + 18, MUTED, hh))
open(os.path.join(EG, "summary_early_mid_profile.svg"), "w").write(
    '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s'
    '<text x="60" y="%d" font-size="12" fill="%s">x = hours since sleep onset; each woman = average of her nights per 15 minutes; pink zone = below 90%%. Garmin SpO2, EMBRACE GLUCO-CGM.</text></svg>' % (
        SW, SH + 70, FONT, "".join(body), SH + 60, MUTED))

# distribution: share of readings at each SpO2 value, early vs mid (women weighted equally)
DW, DH, L, T, B = 900, 360, 60, 50, 50
de = [sc.mean(d[i] for d in dists["e"]) for i in range(21)]
dm = [sc.mean(d[i] for d in dists["m"]) for i in range(21)]
ymax = (int(max(de + dm) / 5) + 1) * 5
X = lambda i: L + (i + .5) / 21 * (DW - L - 20)
Y = lambda v: T + (ymax - v) / ymax * (DH - T - B)
EARLY_C, MID_C = "#2a78d6", "#eb6834"
body = ['<text x="%d" y="24" font-size="18" font-weight="bold" fill="%s">Share of sleep at each SpO2 value, early vs mid-pregnancy</text>' % (L, INK),
        '<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s" fill-opacity="0.08"/>' % (L, T, X(9.5) - L, DH - T - B, SHADE)]
for v in range(0, ymax + 1, 5):
    body.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/><text x="%d" y="%.1f" font-size="12" text-anchor="end" fill="%s">%d%%</text>' % (
        L, DW - 20, Y(v), Y(v), GRID, L - 8, Y(v) + 4, MUTED, v))
for d, c, name, dy in ((de, EARLY_C, "11-14 weeks (n %d)" % len(dists["e"]), 0), (dm, MID_C, "19-22 weeks (n %d)" % len(dists["m"]), 18)):
    body.append('<path d="M%s" fill="none" stroke="%s" stroke-width="2.5"/>' % (" L".join("%.1f,%.1f" % (X(i), Y(v)) for i, v in enumerate(d)), c))
    body.append('<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="%s" stroke-width="3"/><text x="%d" y="%d" font-size="13" fill="%s">%s</text>' % (
        L + 16, L + 41, T + 14 + dy, T + 14 + dy, c, L + 48, T + 18 + dy, INK, name))
for i in range(0, 21, 2):
    body.append('<text x="%.1f" y="%d" font-size="12" text-anchor="middle" fill="%s">%d%%</text>' % (X(i), DH - B + 18, MUTED, 80 + i))
body.append('<text x="%.1f" y="%d" font-size="12" text-anchor="middle" fill="%s">SpO2 reading (pink = below 90%%). Each woman weighted equally.</text>' % ((L + DW) / 2, DH - 8, INK))
open(os.path.join(EG, "summary_early_mid_distribution.svg"), "w").write(
    '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s</svg>' % (DW, DH, FONT, "".join(body)))
summary_lines.append("  share of readings under 90%%: 11-14 weeks %.1f, 19-22 weeks %.1f (women weighted equally)" % (sum(de[:10]), sum(dm[:10])))
for l in summary_lines:
    print(l)
open(os.path.join(EG, "summary_early_mid.txt"), "w").write("\n".join(summary_lines) + "\n")
open(os.path.join(EG, "summary.html"), "w").write('<html><body style="font-family:Arial"><img src="summary_early_mid_profile.svg" style="max-width:100%%"><br>'
    '<img src="summary_early_mid_distribution.svg"><pre>%s</pre><p>AGGREGATE (medians and shares over %d women).</p></body></html>' % ("\n".join(summary_lines), len(cands)))

html = os.path.join(OUT, "person.html")
open(html, "w").write('<html><body style="font-family:Arial">%s<p>PARTICIPANT-LEVEL. Keep in the TRE unless Ben approves. '
                      'Women ranked by change in t90 (11-14 vs 19-22 weeks); rank = position in that ranking.</p></body></html>' % "".join(sections))
print("saved %d candidates + person_grid.svg to %s (open person.html); summary in %s (open summary.html)" % (len(grid), OUT, EG))
