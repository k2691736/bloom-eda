"""Spain (GLUCO_CGM): one woman's nights, early vs mid pregnancy, to illustrate the rise in time under 90% SpO2.

PARTICIPANT-LEVEL. Writes to ~/spain_figs/ask_ben/ only: view in the TRE; nothing leaves without Ben's explicit OK.

Who is shown is chosen by rule, not by eye: women with 3+ adequate asleep nights at 11-14 weeks and 3+ at
19-22 weeks; their change in mean % of asleep readings under 90% (t90) is ranked, and the woman nearest the
chosen rank is shown (SPAIN_PERSON_RANK=median, default; or p75 for a clearer example). Within each block the
night shown is the one whose t90 is nearest her block mean (a typical night for her, not her worst).

Output: person_<rank>.svg (two night traces side by side, same scale; awake periods grey; area under 90% shaded)
and person_<rank>_weeks.svg (every adequate night's t90 by gestational week, block means as lines),
plus person.html to open both. Run in the TRE: python3 spain_person.py 2>/dev/null && xdg-open ~/spain_figs/ask_ben/person.html
"""
import os, bisect
from common import pct
import spain_common as sc

RANK = os.environ.get("SPAIN_PERSON_RANK", "median")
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
target = pct([c[0] for c in cands], .75 if RANK == "p75" else .5)
change, p, me, mm, e, m, rows = min(cands, key=lambda c: abs(c[0] - target))
typical = lambda block, mean_: min(block, key=lambda r: abs(r[1] - mean_))
night_e, night_m = typical(e, me), typical(m, mm)
print("PARTICIPANT-LEVEL output, keep in the TRE. Women eligible: %d; rank %s; change in this woman: %+.1f points" % (len(cands), RANK, change))
print("  11-14 weeks: %d nights, mean t90 %.1f%% | 19-22 weeks: %d nights, mean t90 %.1f%%" % (len(e), me, len(m), mm))


def night_panel(x0, w, h, r, title):
    week, x, n = r
    t0 = n["t0"]
    span_h = (n["t1"] - t0) / 3600
    ylo, yhi = 80, 100
    L, T, B = 44, 46, 40
    pw, ph = w - L - 14, h - T - B
    X = lambda t: x0 + L + (t - t0) / 3600 / max(span_h, 1) * pw
    Y = lambda v: T + (yhi - max(min(v, yhi), ylo)) / (yhi - ylo) * ph
    out = ['<text x="%d" y="20" font-size="15" font-weight="bold" fill="%s">%s</text>' % (x0 + L, INK, title),
           '<text x="%d" y="38" font-size="12.5" fill="%s">Week %d. Under 90%% for %.0f%% of sleep (her block average %.0f%%)</text>' % (
               x0 + L, MUTED, week, x, me if r is night_e else mm)]
    for a, b in awake_spans(n["levels"]):
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s"/>' % (X(a), T, max(X(b) - X(a), 1), ph, AWAKE))
    for v in (80, 85, 90, 95, 100):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/>' % (x0 + L, x0 + L + pw, Y(v), Y(v), GRID))
        out.append('<text x="%d" y="%.1f" font-size="11" text-anchor="end" fill="%s">%d%%</text>' % (x0 + L - 6, Y(v) + 4, MUTED, v))
    pts = [(t, v) for t, v in n["api_spo2"] if sc.SPO2_LO <= v <= sc.SPO2_HI]
    for (ta, va), (tb, vb) in zip(pts, pts[1:]):  # shade below 90 reading by reading
        if tb - ta <= 300 and (va < 90 or vb < 90):
            out.append('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s" fill-opacity="0.35"/>' % (
                X(ta), Y(90), X(ta), Y(min(va, 90)), X(tb), Y(min(vb, 90)), X(tb), Y(90), SHADE))
    seg = []
    for (ta, va), (tb, vb) in zip(pts, pts[1:]):
        seg.append(("M" if not seg or tb - ta > 300 else "L") + "%.1f,%.1f" % (X(ta), Y(va)))
    if pts:
        seg.append("L%.1f,%.1f" % (X(pts[-1][0]), Y(pts[-1][1])))
    out.append('<path d="%s" fill="none" stroke="%s" stroke-width="1.6"/>' % (" ".join(seg), GREEN))
    out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="5 3"/>' % (x0 + L, x0 + L + pw, Y(90), Y(90), SHADE))
    for hh in range(0, int(span_h) + 1):
        out.append('<text x="%.1f" y="%d" font-size="11" text-anchor="middle" fill="%s">%d h</text>' % (X(t0 + hh * 3600), T + ph + 16, MUTED, hh))
    out.append('<text x="%.1f" y="%d" font-size="11.5" text-anchor="middle" fill="%s">Hours since sleep onset (grey = awake)</text>' % (
        x0 + L + pw / 2, T + ph + 34, INK))
    return "".join(out)


W, H = 1100, 330
svg = '<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s%s</svg>' % (
    W, H, FONT, night_panel(0, W // 2, H, night_e, "Early pregnancy (11-14 weeks)"), night_panel(W // 2, W // 2, H, night_m, "Mid-pregnancy (19-22 weeks)"))
f1 = os.path.join(OUT, "person_%s.svg" % RANK)
open(f1, "w").write(svg)

# all nights by week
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
    body.append('<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="%s" stroke-width="2.5"/>' % (X(max(a - .4, wlo)), X(min(b + .4, whi)), Y(mean_), Y(mean_), SHADE))
for w, x, n in rows:
    hl = n is night_e[2] or n is night_m[2]
    body.append('<circle cx="%.1f" cy="%.1f" r="%d" fill="%s" fill-opacity="%s" stroke="white"/>' % (X(w), Y(x), 6 if hl else 4, GREEN, "1" if hl else "0.55"))
for w in range(int(wlo + .5), int(whi) + 1, 2):
    body.append('<text x="%.1f" y="%d" font-size="11" text-anchor="middle" fill="%s">%d</text>' % (X(w), H2 - B + 16, MUTED, w))
body.append('<text x="%.1f" y="%d" font-size="11.5" text-anchor="middle" fill="%s">Gestational week (red lines = her 11-14 and 19-22 week averages; large dots = nights shown above)</text>' % (
    (L + W2) / 2, H2 - 8, INK))
f2 = os.path.join(OUT, "person_%s_weeks.svg" % RANK)
open(f2, "w").write('<svg width="%d" height="%d" xmlns="http://www.w3.org/2000/svg" %s><rect width="100%%" height="100%%" fill="white"/>%s</svg>' % (
    W2, H2, FONT, "".join(body)))

html = os.path.join(OUT, "person.html")
imgs = "".join('<h3>%s</h3><img src="%s"><br><img src="%s">' % (r, "person_%s.svg" % r, "person_%s_weeks.svg" % r)
               for r in ("median", "p75") if os.path.exists(os.path.join(OUT, "person_%s.svg" % r)))
open(html, "w").write('<html><body style="font-family:Arial">%s<p>PARTICIPANT-LEVEL. Keep in the TRE unless Ben approves.</p></body></html>' % imgs)
print("saved:", f1, f2, html)
