"""Spain (GLUCO_CGM): one woman's nights, early vs mid pregnancy, to illustrate the rise in time under 90% SpO2.

PARTICIPANT-LEVEL. Writes to ~/spain_figs/ask_ben/ only: view in the TRE; nothing leaves without Ben's explicit OK.

Who is shown is chosen by rule, not by eye: women with 3+ adequate asleep nights at 11-14 weeks and 3+ at
19-22 weeks; their change in mean % of asleep readings under 90% (t90) is ranked, and one candidate is taken
nearest each rank in SPAIN_PERSON_RANKS (default 0.5,0.6,...,0.95), labelled C1, C2, ... Within each block the
night shown is the one whose t90 is nearest her block mean (a typical night for her, not her worst).

Output per candidate: person_C<k>.svg (two night traces side by side, y 70-100%; line = 5-min rolling median,
SPAIN_SMOOTH_MIN=0 for raw; dots = readings, red under 90; awake grey) and person_C<k>_weeks.svg (every adequate night's t90 by gestational week, block means as lines),
plus person.html to open both. Run in the TRE: python3 spain_person.py 2>/dev/null && xdg-open ~/spain_figs/ask_ben/person.html
"""
import os, bisect
from common import pct
import spain_common as sc

EARLY, MID = (11, 14), (19, 22)
MIN_NIGHTS, MIN_ASLEEP_H = 3, 3
OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "ask_ben")
os.makedirs(OUT, exist_ok=True)
GREEN, SHADE, INK, MUTED, GRID, AWAKE = "#1B7F5A", "#E0533D", "#1A1F36", "#6B7280", "#E5E7EB", "#EEF1F4"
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


def night_panel(x0, w, h, r, title, block_mean):
    week, x, n = r
    t0 = n["t0"]
    span_h = (n["t1"] - t0) / 3600
    L, T, B = 44, 46, 40
    pw, ph = w - L - 14, h - T - B
    X = lambda t: x0 + L + (t - t0) / 3600 / max(span_h, 1) * pw
    Y = lambda v: T + (YHI - max(min(v, YHI), YLO)) / (YHI - YLO) * ph
    out = ['<text x="%d" y="20" font-size="15" font-weight="bold" fill="%s">%s</text>' % (x0 + L, INK, title),
           '<text x="%d" y="38" font-size="12.5" fill="%s">Week %d. Under 90%% for %.0f%% of sleep (her block average %.0f%%)</text>' % (
               x0 + L, MUTED, week, x, block_mean)]
    for a, b in awake_spans(n["levels"]):
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s"/>' % (X(a), T, max(X(b) - X(a), 1), ph, AWAKE))
    for v in range(YLO, YHI + 1, 5):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/>' % (x0 + L, x0 + L + pw, Y(v), Y(v), GRID))
        out.append('<text x="%d" y="%.1f" font-size="11" text-anchor="end" fill="%s">%d%%</text>' % (x0 + L - 6, Y(v) + 4, MUTED, v))
    pts = [(t, v) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI]
    for t, v in pts:  # raw readings: faint dots, red when under 90
        out.append('<circle cx="%.1f" cy="%.1f" r="1.4" fill="%s" fill-opacity="%s"/>' % (X(t), Y(v), SHADE if v < 90 else GREEN, "0.7" if v < 90 else "0.3"))
    sm = smooth(pts)
    seg = []
    for i, (t, v) in enumerate(sm):
        gap = i > 0 and t - sm[i - 1][0] > 300
        seg.append(("M" if i == 0 or gap else "L") + "%.1f,%.1f" % (X(t), Y(v)))
    out.append('<path d="%s" fill="none" stroke="%s" stroke-width="2.2" stroke-linejoin="round"/>' % (" ".join(seg), GREEN))
    out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="5 3"/>' % (x0 + L, x0 + L + pw, Y(90), Y(90), SHADE))
    for hh in range(0, int(span_h) + 1):
        out.append('<text x="%.1f" y="%d" font-size="11" text-anchor="middle" fill="%s">%d h</text>' % (X(t0 + hh * 3600), T + ph + 16, MUTED, hh))
    out.append('<text x="%.1f" y="%d" font-size="11.5" text-anchor="middle" fill="%s">Hours since sleep onset (grey = awake; line = %s; dots = readings, red under 90%%)</text>' % (
        x0 + L + pw / 2, T + ph + 34, INK, ("%g-min rolling median" % SMOOTH_MIN) if SMOOTH_MIN else "readings"))
    return "".join(out)


def weeks_svg(rows, me, mm, night_e, night_m):
    W2, H2, L, T, B = 760, 300, 50, 30, 44
    weeks = [r[0] for r in rows]
    wlo, whi = min(weeks) - 0.5, max(weeks) + 0.5
    ymax = max(10, (int(max(r[1] for r in rows) / 10) + 1) * 10)
    X = lambda w: L + (w - wlo) / (whi - wlo) * (W2 - L - 16)
    Y = lambda v: T + (ymax - v) / ymax * (H2 - T - B)
    body = ['<text x="%d" y="18" font-size="14" font-weight="bold" fill="%s">Every night: %% of sleep under 90%% SpO2, by gestational week</text>' % (L, INK)]
    for v in range(0, ymax + 1, 10):
        body.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/><text x="%d" y="%.1f" font-size="11" text-anchor="end" fill="%s">%d%%</text>' % (
            L, W2 - 16, Y(v), Y(v), GRID, L - 6, Y(v) + 4, MUTED, v))
    for (a, b), mean_ in ((EARLY, me), (MID, mm)):
        body.append('<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="%s" stroke-width="2.5"/>' % (
            X(max(a - .4, wlo)), X(min(b + .4, whi)), Y(mean_), Y(mean_), SHADE))
    for w, x, n in rows:
        hl = n is night_e[2] or n is night_m[2]
        body.append('<circle cx="%.1f" cy="%.1f" r="%d" fill="%s" fill-opacity="%s" stroke="white"/>' % (X(w), Y(x), 6 if hl else 4, GREEN, "1" if hl else "0.55"))
    for w in range(int(wlo + .5), int(whi) + 1, 2):
        body.append('<text x="%.1f" y="%d" font-size="11" text-anchor="middle" fill="%s">%d</text>' % (X(w), H2 - B + 16, MUTED, w))
    body.append('<text x="%.1f" y="%d" font-size="11.5" text-anchor="middle" fill="%s">Gestational week (red lines = her 11-14 and 19-22 week averages; large dots = nights shown above)</text>' % (
        (L + W2) / 2, H2 - 8, INK))
    return '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s</svg>' % (
        W2, H2, FONT, "".join(body))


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
    W, H = 1100, 330
    open(os.path.join(OUT, "person_%s.svg" % label), "w").write(
        '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s%s</svg>' % (
            W, H, FONT, night_panel(0, W // 2, H, night_e, "Early pregnancy (11-14 weeks)", me),
            night_panel(W // 2, W // 2, H, night_m, "Mid-pregnancy (19-22 weeks)", mm)))
    open(os.path.join(OUT, "person_%s_weeks.svg" % label), "w").write(weeks_svg(rows, me, mm, night_e, night_m))
    line = "%s (rank %d%%): t90 %.1f%% -> %.1f%% (%+.1f points), nights %d early / %d mid" % (label, q * 100, me, mm, change, len(e), len(m))
    print("  " + line)
    sections.append('<h3>%s</h3><img src="person_%s.svg"><br><img src="person_%s_weeks.svg"><hr>' % (line, label, label))

html = os.path.join(OUT, "person.html")
open(html, "w").write('<html><body style="font-family:Arial">%s<p>PARTICIPANT-LEVEL. Keep in the TRE unless Ben approves. '
                      'Women ranked by change in t90 (11-14 vs 19-22 weeks); rank = position in that ranking.</p></body></html>' % "".join(sections))
print("saved %d candidates to %s (open person.html)" % (len(sections), OUT))
