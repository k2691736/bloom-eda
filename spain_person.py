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
from common import pct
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


def night_panel(y0, w, h, r, title, block_mean, span_h):
    """One continuous SpO2 line for a night; x = hours since sleep onset on a shared scale (span_h)."""
    week, x, n = r
    t0 = n["t0"]
    L, T, B = 52, 44, 30
    pw, ph = w - L - 20, h - T - B
    X = lambda t: L + (t - t0) / 3600 / span_h * pw
    Y = lambda v: y0 + T + (YHI - max(min(v, YHI), YLO)) / (YHI - YLO) * ph
    out = ['<text x="%d" y="%d" font-size="16" font-weight="bold" fill="%s">%s</text>' % (L, y0 + 20, INK, title),
           '<text x="%d" y="%d" font-size="13" fill="%s">Week %d. Under 90%% for %.0f%% of sleep (her average for these weeks: %.0f%%)</text>' % (
               L, y0 + 38, MUTED, week, x, block_mean)]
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
picked, sections = [], []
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
            W, 2 * PH + 34, FONT, night_panel(0, W, PH, night_e, "Early pregnancy (11-14 weeks)", me, span_h),
            night_panel(PH, W, PH, night_m, "Mid-pregnancy (19-22 weeks)", mm, span_h), note))
    line = "%s (rank %d%%): t90 %.1f%% -> %.1f%% (%+.1f points), nights %d early / %d mid" % (label, q * 100, me, mm, change, len(e), len(m))
    print("  " + line)
    sections.append('<h3>%s</h3><img src="person_%s.svg"><hr>' % (line, label))

html = os.path.join(OUT, "person.html")
open(html, "w").write('<html><body style="font-family:Arial">%s<p>PARTICIPANT-LEVEL. Keep in the TRE unless Ben approves. '
                      'Women ranked by change in t90 (11-14 vs 19-22 weeks); rank = position in that ranking.</p></body></html>' % "".join(sections))
print("saved %d candidates to %s (open person.html)" % (len(sections), OUT))
