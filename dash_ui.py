"""Shared chart pieces and the no-scroll page layout for the Spain dashboards (aggregate and per-person).

Layout: headline strip on top; tabs on the left; the views of a tab above one central chart; dig-in buttons (menus,
overlays one at a time, chart/table, about this chart) under the title; previous/next below; a big next arrow on the right.
"""
import json
from html import escape
from common import MIN_N


def small(n):
    return n < MIN_N


def show(n):
    return "<5" if small(n) else str(n)


def pct_txt(k, n):
    return "<5" if small(k) else ("%.0f%%" % (100 * k / n) if n else "-")


def hbars(rows, total, unit="of open folders", lab=200, prev=None):
    """prev: {label: % last run}, drawn as a faint outline shown only with "Compare with last run"."""
    """rows: (label, count). Bars as % of total; counts under 5 get no bar."""
    W, bh, gap = 760, 18, 8
    h = len(rows) * (bh + gap) + 26
    out = ['<svg viewBox="0 0 %d %d" role="img" style="max-height:%dpx;margin:auto 0">' % (W, h, int(h * 1.5))]  # few bars: do not blow up
    x0, x1 = lab, W - 70
    for t_ in (0, 50, 100):
        x = x0 + (x1 - x0) * t_ / 100
        out.append('<line x1="%.0f" x2="%.0f" y1="0" y2="%d" class="grid"/><text x="%.0f" y="%d" class="axis" text-anchor="middle">%d%%</text>' % (x, x, h - 18, x, h - 4, t_))
    for i, (label, k) in enumerate(rows):
        y = i * (bh + gap) + 4
        out.append('<text x="%d" y="%d" class="lab" text-anchor="end">%s</text>' % (lab - 8, y + bh - 5, escape(label)))
        txt = pct_txt(k, total)
        if prev and prev.get(label) is not None:
            out.append('<g class="ghost"><title>last run: %.0f%%</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="ghostr"/></g>' % (
                prev[label], x0, y - 2, max(2, (x1 - x0) * prev[label] / 100), bh + 4))
        if not small(k) and total:
            wbar = max(2, (x1 - x0) * k / total)
            out.append('<g><title>%s: %s (%s %s)</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="s1"/></g>' % (
                escape(label), show(k), txt, unit, x0, y, wbar, bh))
            out.append('<text x="%.1f" y="%d" class="val">%s</text>' % (x0 + wbar + 6, y + bh - 5, txt))
        else:
            out.append('<text x="%d" y="%d" class="val">%s</text>' % (x0 + 4, y + bh - 5, txt))
    out.append("</svg>")
    return "".join(out)


def lines(xs, series, ymax, ylab, xlab, shades=(), xfmt=str, marks=(), ghosts=(), vmarks=(), refs=(), yfmt=None, bands=()):
    """series: (name, css class, [y or None], overlay key or None). One y axis; None = gap (small count hidden).
    marks: (x, y, label, overlay key) drawn as diamonds. Overlay layers start hidden and are switched by buttons.
    ghosts: (css class, [y or None]) from the last run, shown only with "Compare with last run".
    vmarks: (x, label) faint vertical event lines. refs: (y, label) faint horizontal target lines.
    yfmt: label function for the y ticks (e.g. clock times); default is the number plus ylab.
    bands: (css class, [low or None], [high or None]) drawn as a shaded range behind the lines."""
    W, H, L, R, T, B = 760, 330, 48, 16, 14, 42
    sx = lambda i: L + (W - L - R) * (i / max(1, len(xs) - 1))
    sy = lambda v: T + (H - T - B) * (1 - v / ymax) if ymax else H - B
    out = ['<svg viewBox="0 0 %d %d" role="img">' % (W, H)]
    for a, b, lab in shades:
        idx = [i for i, x in enumerate(xs) if a <= x <= b]
        if idx:
            out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" class="shade"/><text x="%.1f" y="%d" class="axis">%s</text>' % (
                sx(idx[0]), T, max(4, sx(idx[-1]) - sx(idx[0])), H - T - B, sx(idx[0]) + 3, T + 11, escape(lab)))
    for t_ in (0, 0.5, 1):
        y = sy(ymax * t_)
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" text-anchor="end">%s</text>' % (
            L, W - R, y, y, L - 6, y + 4, yfmt(ymax * t_) if yfmt else ("%.0f" % (ymax * t_)) + ylab))
    step = max(1, len(xs) // 10)
    for i, x in enumerate(xs):
        if i % step == 0:
            out.append('<text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (sx(i), H - B + 16, escape(xfmt(x))))
    out.append('<text x="%d" y="%d" class="axis" text-anchor="middle">%s</text>' % ((W + L) // 2, H - 4, escape(xlab)))
    for cls, lo, hi in bands:
        seg = []
        for i, (a, b) in enumerate(list(zip(lo, hi)) + [(None, None)]):
            if a is None or b is None:
                if len(seg) > 1:
                    pts = [(sx(j), sy(h)) for j, _, h in seg] + [(sx(j), sy(l)) for j, l, _ in reversed(seg)]
                    out.append('<polygon points="%s" class="band %s"/>' % (" ".join("%.1f,%.1f" % pt for pt in pts), cls))
                seg = []
            else:
                seg.append((i, a, b))
    for y, lab in refs:
        out.append('<g><title>%s</title><line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="vmark"/><text x="%d" y="%.1f" class="axis vlab" text-anchor="end">%s</text></g>' % (
            escape(lab), L, W - R, sy(y), sy(y), W - R - 2, sy(y) - 4, escape(lab)))
    for x, lab in vmarks:
        if x in xs:
            last = xs.index(x) > len(xs) * .8  # labels near the right edge read leftwards so they are not clipped
            out.append('<g><title>%s</title><line x1="%.1f" x2="%.1f" y1="%d" y2="%d" class="vmark"/><text x="%.1f" y="%d" class="axis vlab" text-anchor="%s">%s</text></g>' % (
                escape(lab), sx(xs.index(x)), sx(xs.index(x)), T, H - B, sx(xs.index(x)) + (-3 if last else 3), H - B - 4, "end" if last else "start", escape(lab)))
    for cls, ys in ghosts:
        pts = [(i, v) for i, v in enumerate(ys) if v is not None]
        if len(pts) > 1:
            out.append('<polyline points="%s" class="line ghostl %s"/>' % (" ".join("%.1f,%.1f" % (sx(i), sy(v)) for i, v in pts), cls))
    for name, cls, ys, ov in series:
        g = ['<g class="%s"%s>' % ("ov" if ov else "", ' data-ov="%s"' % ov if ov else "")]
        seg = []
        for i, v in enumerate(ys + [None]):
            if v is None:
                if len(seg) > 1:
                    g.append('<polyline points="%s" class="line %s%s"/>' % (" ".join("%.1f,%.1f" % (sx(j), sy(u)) for j, u in seg), cls, " dash" if ov else ""))
                seg = []
            else:
                seg.append((i, v))
        for i, v in enumerate(ys):
            if v is not None:
                g.append('<g><title>%s, %s: %.0f%s</title><circle cx="%.1f" cy="%.1f" r="8" class="hit"/><circle cx="%.1f" cy="%.1f" r="3" class="dot %s"/></g>' % (
                    escape(name), escape(xfmt(xs[i])), v, ylab, sx(i), sy(v), sx(i), sy(v), cls))
        g.append("</g>")
        out.append("".join(g))
    for x, v, lab, ov in marks:
        if x in xs and v is not None:
            cx, cy = sx(xs.index(x)), sy(v)
            out.append('<g class="ov" data-ov="%s"><title>%s</title><path d="M%.1f %.1fl7 7-7 7-7-7z" class="mark"/><text x="%.1f" y="%.1f" class="val" text-anchor="middle">%s</text></g>' % (
                ov, escape(lab), cx, cy - 7, cx, cy - 12, escape(lab.split(":")[-1].strip())))
    out.append("</svg>")
    return "".join(out)


def hero(big, rest):
    """One headline figure above a chart: a big number and a short plain sentence."""
    return '<div class="hero"><b>%s</b> <span>%s</span></div>' % (escape(str(big)), escape(rest))


def stepchart(rows):
    """Steps towards a goal, as counts. rows: (label, count). Big count on the left, a bar scaled to the first step,
    and how many were lost since the previous step. Counts under 5 print as "<5" and get no bar."""
    W, rh, x0 = 760, 58, 170
    x1 = W - 120
    top = rows[0][1] if rows and rows[0][1] else 1
    out = ['<svg viewBox="0 0 %d %d" role="img" style="max-height:%dpx;margin:auto 0">' % (W, rh * len(rows) + 6, int((rh * len(rows) + 6) * 1.4))]
    for i, (label, k) in enumerate(rows):
        y = i * rh + 6
        out.append('<text x="%d" y="%d" class="big" text-anchor="end">%s</text>' % (x0 - 16, y + 34, show(k)))
        out.append('<text x="%d" y="%d" class="lab">%s</text>' % (x0, y + 14, escape(label)))
        out.append('<rect x="%d" y="%d" width="%d" height="14" rx="4" class="track"/>' % (x0, y + 22, x1 - x0))
        if not small(k):
            out.append('<g><title>%s: %s of %s</title><rect x="%d" y="%d" width="%.1f" height="14" rx="4" class="s1"/></g>' % (
                escape(label), show(k), show(top), x0, y + 22, max(3, (x1 - x0) * k / top)))
        if i:
            lost = rows[i - 1][1] - k
            out.append('<text x="%d" y="%d" class="axis">%s</text>' % (x1 + 10, y + 34, "no loss" if lost <= 0 else "%s fewer" % show(lost)))
    out.append("</svg>")
    return "".join(out)


def countbars(rows, total, attention=(), colours=None, lab=170):
    """Horizontal bars as counts out of `total`, axis in people. rows: (label, count). Labels in `attention` are
    drawn in the attention colour; `colours` ({label: css class}) overrides per row. Counts under 5 print as "<5" and get no bar."""
    W, bh, gap = 760, 22, 14
    h = len(rows) * (bh + gap) + 28
    x0, x1 = lab, W - 90
    out = ['<svg viewBox="0 0 %d %d" role="img" style="max-height:%dpx;margin:auto 0">' % (W, h, int(h * 1.5))]
    for v in (0, total // 2, total):
        x = x0 + (x1 - x0) * v / (total or 1)
        out.append('<line x1="%.0f" x2="%.0f" y1="0" y2="%d" class="grid"/><text x="%.0f" y="%d" class="axis" text-anchor="middle">%s</text>' % (x, x, h - 20, x, h - 5, v))
    for i, (label, k) in enumerate(rows):
        y = i * (bh + gap) + 4
        out.append('<text x="%d" y="%d" class="lab" text-anchor="end">%s</text>' % (lab - 10, y + bh - 6, escape(label)))
        if not small(k) and total:
            w = max(3, (x1 - x0) * k / total)
            out.append('<g><title>%s: %s of %s (%.0f%%)</title><rect x="%d" y="%d" width="%.1f" height="%d" rx="4" class="%s"/></g>' % (
                escape(label), show(k), total, 100 * k / total, x0, y, w, bh, (colours or {}).get(label) or ("s2" if label in attention else "s1")))
            out.append('<text x="%.1f" y="%d" class="val">%s</text>' % (x0 + w + 8, y + bh - 6, show(k)))
        else:
            out.append('<text x="%d" y="%d" class="val">%s</text>' % (x0 + 6, y + bh - 6, show(k)))
    out.append("</svg>")
    return "".join(out)


def timeline(bands, cuts=(), span=21, today=None):
    """Days-back timeline: today on the right. bands: (label, first day, last day or None = open-ended, count, css class),
    drawn as coloured stretches with the count above. cuts: (day, label) dashed markers. Counts under 5 print as "<5"."""
    W, x0, x1, y = 760, 30, 730, 92
    sx = lambda d: x1 - (x1 - x0) * min(d, span) / span
    out = ['<svg viewBox="0 0 %d 170" role="img" style="max-height:300px;margin:auto 0">' % W]
    for lab, a, b, k, cls in bands:
        xa, xb = sx(span if b is None else b + 1), sx(a)
        out.append('<g><title>%s: %s</title><rect x="%.1f" y="%d" width="%.1f" height="26" rx="4" class="%s"/></g>' % (escape(lab), show(k), xa + 1, y, xb - xa - 2, cls))
        out.append('<text x="%.1f" y="%d" class="big" text-anchor="middle">%s</text>' % ((xa + xb) / 2, y - 14, show(k)))
        out.append('<text x="%.1f" y="%d" class="lab" text-anchor="middle">%s</text>' % ((xa + xb) / 2, y + 46, escape(lab)))
    from datetime import timedelta
    when = lambda d: (today - timedelta(days=d)).strftime("%d %b").lstrip("0") if today else None
    if today:
        out.append('<text x="%.1f" y="%d" class="axis" text-anchor="end">read date</text>' % (sx(0), y + 80))
    ticks = ((0, when(0) or "today"), (3, when(3) or "3 days ago"), (8, when(8) or "8 days"),
             (15, when(15) or "15 days"), (span, "%s or earlier" % when(span) if today else "%d+ days" % span))
    for d, lab in ticks:
        out.append('<text x="%.1f" y="%d" class="axis" text-anchor="%s">%s</text>' % (sx(d), y + 64, "end" if d == 0 else "start" if d == span else "middle", lab))
    for d, lab in cuts:
        out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" class="vmark"/><text x="%.1f" y="%d" class="axis vlab" text-anchor="middle">%s</text>' % (
            sx(d), sx(d), y - 44, y + 32, sx(d), y - 48, escape(lab)))
    out.append("</svg>")
    return "".join(out)


STAGE_ROW = {"awake": 0, "rem": 1, "light": 2, "deep": 3}
STAGE_CLS = {"awake": "s2", "rem": "s3", "light": "s1", "deep": "s6"}


def night_chart(n):
    """One night: hypnogram on top, then SpO2 and breathing rate panels on the same clock (each with its own scale).
    n: dict with t0, t1, off (seconds east of UTC), stages [(start, end, level)], spo2 [(t, v)], resp [(t, v)]."""
    from datetime import datetime, timezone
    W, L, R = 760, 70, 16
    t0, t1 = n["t0"], max(n["t1"], n["t0"] + 3600)
    sx = lambda t: L + (W - L - R) * (t - t0) / (t1 - t0)
    panels = [(k, lab, unit, pts) for k, lab, unit, pts in (("spo2", "SpO2", "%", n.get("spo2") or []), ("resp", "Breathing", "/min", n.get("resp") or [])) if len(pts) > 1]
    H = 30 + 120 + 110 * len(panels) + 34
    out = ['<svg viewBox="0 0 %d %d" role="img">' % (W, H)]
    y = 26
    for lvl, row in STAGE_ROW.items():
        out.append('<text x="%d" y="%d" class="axis" text-anchor="end">%s</text>' % (L - 8, y + row * 28 + 17, lvl.upper() if lvl == "rem" else lvl))
    for a, b, lvl in sorted(n.get("stages") or []):
        if lvl in STAGE_ROW:
            out.append('<rect x="%.1f" y="%d" width="%.1f" height="22" class="%s"><title>%s</title></rect>' % (
                sx(a), y + STAGE_ROW[lvl] * 28, max(1, sx(b) - sx(a)), STAGE_CLS[lvl], lvl))
    y += 120
    for k, lab, unit, pts in panels:
        vs = [v for _, v in pts]
        lo, hi = (min(vs), max(vs)) if k != "spo2" else (min(80, min(vs)), 100)
        hi = hi if hi > lo else lo + 1
        y += 14
        sy = lambda v: y + 76 - 70 * (v - lo) / (hi - lo)
        out.append('<text x="%d" y="%d" class="lab">%s</text>' % (L, y - 2, lab))
        for v in (lo, hi):
            out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/><text x="%d" y="%.1f" class="axis" text-anchor="end">%.0f%s</text>' % (L, W - R, sy(v), sy(v), L - 8, sy(v) + 4, v, unit))
        out.append('<polyline points="%s" class="line %s"/>' % (" ".join("%.1f,%.1f" % (sx(t), sy(v)) for t, v in pts if t0 <= t <= t1), "s1" if k == "spo2" else "s3"))
        y += 96
    h = (t0 + n.get("off", 0)) // 3600 * 3600 + 3600 - n.get("off", 0)
    while h < t1:
        out.append('<line x1="%.1f" x2="%.1f" y1="20" y2="%d" class="grid"/><text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (
            sx(h), sx(h), y, sx(h), y + 16, datetime.fromtimestamp(h + n.get("off", 0), tz=timezone.utc).strftime("%H:%M")))
        h += 3600
    out.append("</svg>")
    return legend([(lvl.capitalize() if lvl != "rem" else "REM", STAGE_CLS[lvl], None) for lvl in STAGE_ROW]) + "".join(out)


def glance(cards, compact=False):
    """Overview grid. cards: (big value, label, note, view id or None). Each card links to the chart behind it.
    compact: one short row of small cards (sits above a chart)."""
    out = []
    for big, label, note, vid in cards:
        inner = '<b>%s</b><span>%s</span><small>%s</small>' % (escape(str(big)), escape(label), escape(note))
        out.append('<a class="card" href="#%s">%s<i>open chart &rarr;</i></a>' % (vid, inner) if vid else '<div class="card">%s</div>' % inner)
    return '<div class="glance%s">%s</div>' % (" mini" if compact else "", "".join(out))


def tbl(head, rows):
    h = "".join("<th>%s</th>" % escape(str(c)) for c in head)
    b = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % escape(str(c)) for c in r) for r in rows)
    return "<table><tr>%s</tr>%s</table>" % (h, b)


def legend(items):
    """items: (name, css class, overlay key or None). Overlay keys show only when that overlay is on."""
    return '<div class="legend">%s</div>' % "".join('<span class="key%s"%s><i class="%s"></i>%s</span>' % (
        " ov" if ov else "", ' data-ov="%s"' % ov if ov else "", cls, escape(name)) for name, cls, ov in items)


def heatmap(rows, cols, cell, title_fmt="%s, %s: %s", fmt=lambda v: "%.0f" % v, row_lab=str, col_lab=str, every=1):
    """rows x cols grid; cell(r, c) -> value 0-1 for shade (or None = no data) plus a label. One hue, light to dark."""
    W, L, T, B = 760, 70, 8, 30
    cw = (W - L - 10) / max(1, len(cols))
    ch = min(22, max(6, 420 / max(1, len(rows))))
    H = int(T + ch * len(rows) + B)
    out = ['<svg viewBox="0 0 %d %d" role="img" class="heat" style="max-height:%dpx;margin:auto 0">' % (W, H, int(H * 1.6))]
    for j, c in enumerate(cols):
        if j % every == 0:
            out.append('<text x="%.1f" y="%d" class="axis" text-anchor="middle">%s</text>' % (L + cw * (j + .5), H - 12, escape(col_lab(c))))
    step = max(1, len(rows) // 14)
    for i, r in enumerate(rows):
        y = T + ch * i
        if i % step == 0:
            out.append('<text x="%d" y="%.1f" class="axis" text-anchor="end">%s</text>' % (L - 6, y + ch * .75, escape(row_lab(r))))
        for j, c in enumerate(cols):
            v, lab = cell(r, c)
            if v is None:
                continue
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" style="fill:var(--s1);fill-opacity:%.2f"><title>%s</title></rect>' % (
                L + cw * j, y, cw - .5, ch - .5, .06 + .94 * max(0, min(1, v)), escape(title_fmt % (row_lab(r), col_lab(c), lab))))
    out.append("</svg>")
    return "".join(out)


class Page:
    """Collects views (one chart each) and renders the no-scroll page."""

    def __init__(self, tabs, defn_text="", tables=True):
        """tables=False drops the Table button from every chart on the page."""
        self.tabs, self.views, self.defn_text, self.tables = tabs, [], defn_text, tables

    def view(self, tab, vid, label, title, sub, chart, table=None, about="", defn=False, overlays=(), controls=(), grouped=False):
        """chart: html, or {variant key: html} chosen by controls [(name, label, [(value, label)])]; key = values joined by "|".
        overlays: (key, button label, one-line note shown while on). One overlay at a time.
        grouped: chart = {group value: html} ("all" = no grouping), switched by the page-wide Group by menu.
        grouped with controls: keys are "group|control values" (e.g. "all|4")."""
        self.views.append(dict(id=vid, tab=tab, label=label, title=title, sub=sub, chart=chart, table=table, about=about, defn=defn,
                               overlays=list(overlays), controls=list(controls), grouped=grouped))

    def render(self, title, meta, strip, banner="", groups=(), options=""):
        """groups: [(value, label)] for the page-wide Group by menu (first = "all"); options: extra page-wide buttons.
        Both sit in a quiet "Options" menu at the end of the top strip. Each chart shows at most its main overlay and
        Table; menus, other overlays and About sit under "More". A status line says what is switched on."""
        order = {k: i for i, (k, _) in enumerate(self.tabs)}
        V = sorted(self.views, key=lambda v: order.get(v["tab"], len(order)))  # pager follows the tab order
        first_view = {}
        for v in V:
            first_view.setdefault(v["tab"], v["id"])
        views_html = []
        for v in V:
            ovb = ['<button class="ovb" data-ov="%s" data-note="%s" aria-pressed="false">%s</button>' % (k, escape(note), escape(lab)) for k, lab, note in v["overlays"]]
            ctl = "".join('<label class="ctl">%s <select data-ctl="%s" data-label="%s">%s</select></label>' % (escape(lab), n_, escape(lab), "".join(
                '<option value="%s">%s</option>' % (escape(val_), escape(ol)) for val_, ol in opts)) for n_, lab, opts in v["controls"])
            more = ovb[1:] + (['<button class="ab" aria-pressed="false">About this chart</button>'] if v["about"] else [])
            dig = ctl + "".join(ovb[:1]) + ('<button class="tb" aria-pressed="false">Table</button>' if v["table"] and self.tables else "")
            if len(more) == 1:  # a menu is only worth it for two or more extras
                dig += more[0].replace("About this chart", "About")
            elif more:
                dig += '<details class="more"><summary>More</summary><div class="pop">%s</div></details>' % "".join(more)
            if isinstance(v["chart"], dict):
                default = "|".join((["all"] if v["grouped"] else []) + [opts[0][0] for _, _, opts in v["controls"]])
                chart = "".join('<div class="variant" data-key="%s"%s>%s</div>' % (escape(k), "" if k == default else " hidden", h_) for k, h_ in v["chart"].items())
            else:
                chart = v["chart"]
            views_html.append(
                '<article class="view" id="v-%s" data-tab="%s"%s hidden><div class="vhead"><h2>%s</h2><p class="sub">%s</p>%s<div class="dig">%s</div><p class="ovnote"><span class="state"></span><span class="note"></span></p></div>'
                '<div class="stage"><div class="chart">%s</div><div class="tablev">%s</div><aside class="about"><b>About this chart</b><p>%s</p></aside></div></article>' % (
                    v["id"], v["tab"], ' data-grouped="1"' if v["grouped"] else "", escape(v["title"]), escape(v["sub"]), '<p class="defn">%s</p>' % escape(self.defn_text) if v["defn"] else "", dig,
                    chart, v["table"] or "", escape(v["about"])))
        subtabs = "".join('<a class="subtab" data-tab="%s" href="#%s">%s</a>' % (v["tab"], v["id"], escape(v["label"])) for v in V)
        nav = "".join('<a class="tab" data-tab="%s" href="#%s">%s</a>' % (k, first_view.get(k, ""), escape(n)) for k, n in self.tabs if k in first_view)
        opts_html = ('<label class="ctl">Group by <select id="grp">%s</select></label>' % "".join(
            '<option value="%s">%s</option>' % (escape(g), escape(l)) for g, l in groups) if groups else "") + options
        if opts_html:
            strip += '<details class="more opts"><summary class="stat">Options</summary><div class="pop">%s</div></details>' % opts_html
        return TEMPLATE % (escape(title), escape(title), meta, strip, '<div class="banner">%s</div>' % escape(banner) if banner else "",
                           nav, subtabs, "".join(views_html), json.dumps([{"id": v["id"], "tab": v["tab"], "label": v["label"]} for v in V]))


TEMPLATE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%s</title><style>
:root{--surface:#fcfcfb;--panel:#ffffff;--ink:#0b0b0b;--ink2:#52514e;--muted:#8a8984;--grid:#e6e5e1;--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;--s5:#6b6a66;--s6:#eda100;--s4:#c9c8c3;--shade:#f1f0ec}
@media (prefers-color-scheme:dark){:root{--surface:#1a1a19;--panel:#222220;--ink:#fff;--ink2:#c3c2b7;--muted:#9b9a93;--grid:#33332f;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--s5:#b5b4ad;--s6:#c98500;--s4:#55544f;--shade:#2b2b28}}
*{box-sizing:border-box}html,body{height:100%%;margin:0}
body{background:var(--surface);color:var(--ink);font:14px/1.4 Arial,"Liberation Sans",Helvetica,sans-serif;display:grid;grid-template-rows:auto minmax(0,1fr);overflow:hidden}
header{display:flex;align-items:baseline;gap:18px;flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--grid)}
h1{font-size:17px;margin:0}.meta{color:var(--muted);font-size:12px;overflow-wrap:anywhere}
.strip{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto}
.stat{padding:3px 10px;border:1px solid var(--grid);border-radius:999px;color:var(--ink2);text-decoration:none;white-space:nowrap}.stat b{color:var(--ink)}.stat:hover{border-color:var(--s1)}.d{color:var(--s1);font-size:12px}
.frame{display:grid;grid-template-columns:170px minmax(0,1fr) 64px;min-height:0}
nav{display:flex;flex-direction:column;gap:2px;padding:12px 8px;border-right:1px solid var(--grid)}
.tab{padding:9px 10px;border-radius:6px;color:var(--ink2);text-decoration:none}.tab:hover{background:var(--shade)}
.tab[aria-current]{background:var(--shade);color:var(--ink);font-weight:bold;box-shadow:inset 3px 0 0 var(--s1)}
.centre{display:grid;grid-template-rows:auto minmax(0,1fr) auto;min-height:0;padding:8px 20px 0}
.subtabs{display:flex;gap:6px;flex-wrap:wrap}.subtab{padding:5px 12px;border-radius:999px;border:1px solid var(--grid);color:var(--ink2);text-decoration:none}
.subtab[hidden]{display:none}.subtab[aria-current]{background:var(--s1);border-color:var(--s1);color:#fff}
.views{min-height:0;display:grid}.view{display:grid;grid-template-rows:auto minmax(0,1fr);min-height:0}.view[hidden]{display:none}
.vhead{padding:10px 0 6px}h2{font-size:16px;margin:0 0 2px}.sub{color:var(--ink2);margin:0}.defn{margin:4px 0 0;font-size:12px;color:var(--ink2);border-left:3px solid var(--s2);padding-left:8px}
.dig{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}.dig button{font:inherit;font-size:12px;padding:4px 10px;border-radius:6px;border:1px solid var(--grid);background:var(--panel);color:var(--ink2);cursor:pointer}
.dig button[aria-pressed="true"]{border-color:var(--ink2);color:var(--ink);background:var(--shade)}
.stage{position:relative;min-height:0;border:1px solid var(--grid);border-radius:10px;background:var(--panel);padding:10px;display:grid}
.chart{min-height:0;display:flex;flex-direction:column}
.hero{display:flex;align-items:baseline;gap:10px;margin:2px 0 6px;color:var(--ink2)}.hero b{font-size:34px;line-height:1;color:var(--ink);font-variant-numeric:tabular-nums}
.glance{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px;align-content:start;overflow:auto;min-height:0}
.card{display:flex;flex-direction:column;gap:3px;padding:14px 16px;border:1px solid var(--grid);border-radius:10px;color:var(--ink2);text-decoration:none;background:var(--surface)}
a.card:hover{border-color:var(--s1)}.card b{font-size:30px;color:var(--ink);font-variant-numeric:tabular-nums;line-height:1.1}.card span{color:var(--ink)}
.card small{color:var(--muted);font-size:12px;min-height:1.2em}.card i{font-style:normal;font-size:12px;color:var(--s1);margin-top:4px}
.glance.mini{grid-template-columns:repeat(auto-fit,minmax(150px,1fr));flex:none;overflow:visible;margin-bottom:10px}
.mini .card{flex-direction:row;align-items:baseline;flex-wrap:wrap;gap:4px 8px;padding:8px 12px}.mini .card b{font-size:22px}.mini .card small,.mini .card i{display:none}
.big{fill:var(--ink);font-size:26px;font-weight:bold;font-variant-numeric:tabular-nums}.track{fill:var(--shade)}.chart svg{flex:1;min-height:0;width:100%%;height:100%%}.fill-x{margin:auto 0;width:100%%}.fill-x svg{height:auto}
.tablev{display:none;overflow:auto;min-height:0}.view.show-table .tablev{display:block}.view.show-table .chart{display:none}
.about{display:none;position:absolute;top:10px;right:10px;width:min(340px,60%%);padding:12px 14px;background:var(--panel);border:1px solid var(--grid);border-radius:8px;box-shadow:0 4px 18px rgba(0,0,0,.12);color:var(--ink2)}
.view.show-about .about{display:block}.about p{margin:6px 0 0}
.pager{display:flex;justify-content:space-between;align-items:center;padding:8px 0 10px;color:var(--muted);font-size:12px}.pager a{color:var(--s1);text-decoration:none;font-size:14px}
.next{display:flex;align-items:center;justify-content:center;border-left:1px solid var(--grid);color:var(--s1);text-decoration:none;font-size:56px}.next:hover{background:var(--shade)}
.grid{stroke:var(--grid)}.axis{fill:var(--muted);font-size:11px}.lab{fill:var(--ink2);font-size:12px}.val{fill:var(--ink);font-size:12px}
.s1{fill:var(--s1)}.s2{fill:var(--s2)}.s3{fill:var(--s3)}.s5{fill:var(--s5)}.s6{fill:var(--s6)}.s4{fill:var(--s4)}.shade{fill:var(--shade)}.hit{fill:transparent}.mark{fill:var(--s5)}
.band{opacity:.18;stroke:none}.band.s1{fill:var(--s1)}.key i.band{opacity:.35;background:var(--s1)}
.line{fill:none;stroke-width:2}.line.dash{stroke-dasharray:5 4}.line.s1{stroke:var(--s1)}.line.s2{stroke:var(--s2)}.line.s3{stroke:var(--s3)}.line.s5{stroke:var(--s5)}.line.s6{stroke:var(--s6)}
.dot.s1{fill:var(--s1)}.dot.s2{fill:var(--s2)}.dot.s3{fill:var(--s3)}.dot.s5{fill:var(--s5)}.dot.s6{fill:var(--s6)}
.ov{display:none}.ov.on{display:inline}g.ov.on{display:inline}
.ghost,.ghostl{display:none}body.compare .ghost{display:inline}body.compare .ghostl{display:inline}.ghostr{fill:none;stroke:var(--muted);stroke-dasharray:3 3}
.ghostl{stroke-width:1.5;stroke-dasharray:2 4;opacity:.55}.vmark{stroke:var(--muted);stroke-dasharray:2 3;opacity:.6}.vlab{font-size:10px}
.ovnote{margin:6px 0 0;font-size:12px;color:var(--ink2);min-height:1em}.state{color:var(--ink);font-weight:bold}
details.more{position:relative;display:inline-block}details.more>summary{list-style:none;cursor:pointer;font-size:12px;padding:4px 10px;border-radius:6px;border:1px dashed var(--grid);color:var(--muted)}
details.more>summary::-webkit-details-marker{display:none}details.more>summary::after{content:" ▾"}details.more[open]>summary{color:var(--ink);border-style:solid}
.pop{position:absolute;z-index:5;top:calc(100%% + 4px);left:0;min-width:210px;display:flex;flex-direction:column;align-items:stretch;gap:6px;padding:8px;background:var(--panel);border:1px solid var(--grid);border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.12)}
.opts .pop{left:auto;right:0}.opts>summary.stat{font-size:13px;border-style:solid}
.ctl{font-size:12px;color:var(--ink2)}.ctl select{font:inherit;font-size:12px;padding:3px 6px;border-radius:6px;border:1px solid var(--grid);background:var(--panel);color:var(--ink)}
.variant[hidden]{display:none}.variant{display:flex;flex-direction:column;flex:1;min-height:0}.variant svg{flex:1;min-height:0;width:100%%;height:100%%}
button.stat{font:inherit;background:none;cursor:pointer}button.stat[aria-pressed="true"]{border-color:var(--ink2);color:var(--ink);background:var(--shade)}.muted{color:var(--muted)}.gsel select{font:inherit;font-size:12px;border:0;background:none;color:var(--ink)}
.banner{flex-basis:100%%;margin:2px 0 -4px;padding:5px 10px;border-radius:6px;background:#fdecea;color:#8a1c12;font-weight:bold;font-size:13px}
.heat{shape-rendering:crispEdges}
.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--ink2);margin:0 0 4px}.key i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle}
.key i.s1{background:var(--s1)}.key i.s2{background:var(--s2)}.key i.s3{background:var(--s3)}.key i.s5{background:var(--s5)}.key i.s6{background:var(--s6)}.key i.s4{background:var(--s4)}
table{border-collapse:collapse}td,th{padding:4px 14px 4px 0;text-align:left;border-bottom:1px solid var(--grid)}ul{margin:0;padding-left:18px}li{margin:4px 0}
@media (max-width:820px){body{overflow:auto;display:block}.frame{grid-template-columns:1fr}nav{flex-direction:row;flex-wrap:wrap;border-right:0}.next{display:none}.stage{min-height:60vh}}
</style></head><body>
<header><h1>%s</h1><span class="meta">%s &middot; keys: &larr; &rarr;</span><div class="strip">%s</div>%s</header>
<div class="frame"><nav>%s</nav>
<div class="centre"><div class="subtabs">%s</div><div class="views">%s</div>
<div class="pager"><a id="prev" href="#">&larr; previous</a><span id="pos"></span><a id="nxt" href="#">next &rarr;</a></div></div>
<a class="next" id="bignext" href="#" title="Next chart">&rsaquo;</a></div>
<script>
const V=%s;
function cur(){const h=location.hash.slice(1);return V.find(v=>v.id===h)||V[0];}
function show(){const v=cur(),i=V.indexOf(v);
 document.querySelectorAll('.view').forEach(e=>e.hidden=e.id!=='v-'+v.id);
 document.querySelectorAll('.tab').forEach(a=>a.dataset.tab===v.tab?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current'));
 document.querySelectorAll('.subtab').forEach(a=>{a.hidden=a.dataset.tab!==v.tab;a.getAttribute('href')==='#'+v.id?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current');});
 const p=V[(i-1+V.length)%%V.length],n=V[(i+1)%%V.length];
 document.getElementById('prev').href='#'+p.id;document.getElementById('prev').textContent='\\u2190 '+p.label;
 document.getElementById('nxt').href='#'+n.id;document.getElementById('nxt').textContent=n.label+' \\u2192';
 document.getElementById('bignext').href='#'+n.id;document.getElementById('pos').textContent=(i+1)+' of '+V.length;}
document.querySelectorAll('.view').forEach(view=>{
 const note=view.querySelector('.ovnote .note');
 view.querySelectorAll('.ovb').forEach(b=>b.onclick=()=>{const on=b.getAttribute('aria-pressed')!=='true';
  view.querySelectorAll('.ovb').forEach(o=>{o.setAttribute('aria-pressed','false');view.querySelectorAll('.ov[data-ov="'+o.dataset.ov+'"]').forEach(e=>e.classList.remove('on'));});
  if(on){b.setAttribute('aria-pressed','true');view.querySelectorAll('.ov[data-ov="'+b.dataset.ov+'"]').forEach(e=>e.classList.add('on'));}
  note.textContent=on?b.dataset.note:'';});
 const sels=[...view.querySelectorAll('select[data-ctl]')];
 sels.forEach(s=>s.onchange=()=>{  // linked menus: the same setting (e.g. nightcut) follows on every chart
  document.querySelectorAll('select[data-ctl="'+s.dataset.ctl+'"]').forEach(o=>{if(o!==s&&[...o.options].some(x=>x.value===s.value)){o.value=s.value;update(o.closest('.view'));}});
  update(view);});
 const tb=view.querySelector('.tb');if(tb)tb.onclick=()=>{const on=!view.classList.contains('show-table');view.classList.toggle('show-table',on);tb.setAttribute('aria-pressed',on);};
 const ab=view.querySelector('.ab');if(ab)ab.onclick=()=>{const on=!view.classList.contains('show-about');view.classList.toggle('show-about',on);ab.setAttribute('aria-pressed',on);};});
function state(view){const parts=[];const g=document.getElementById('grp');
 if(g&&view.dataset.grouped&&g.value!=='all')parts.push('Grouped by '+g.selectedOptions[0].text);
 view.querySelectorAll('select[data-ctl]').forEach(s=>{if(s.selectedIndex>0)parts.push(s.dataset.label+': '+s.selectedOptions[0].text);});
 view.querySelector('.ovnote .state').textContent=parts.length?parts.join(' \u00b7 ')+'. ':'';}
document.addEventListener('click',e=>document.querySelectorAll('details.more[open]').forEach(d=>{if(!d.contains(e.target))d.open=false;}));
document.addEventListener('keydown',e=>{if(e.target.tagName==='INPUT')return;const i=V.indexOf(cur());
 if(e.key==='ArrowRight')location.hash=V[(i+1)%%V.length].id;if(e.key==='ArrowLeft')location.hash=V[(i-1+V.length)%%V.length].id;});
function update(view){const ks=[...view.querySelectorAll('.variant')].map(d=>d.dataset.key);if(!ks.length)return;
 const sv=[...view.querySelectorAll('select[data-ctl]')].map(x=>x.value);const g=document.getElementById('grp');
 let k=(view.dataset.grouped?[g?g.value:'all']:[]).concat(sv).join('|');
 if(!ks.includes(k)&&view.dataset.grouped){k=['all'].concat(sv).join('|');}
 view.querySelectorAll('.variant').forEach(d=>d.hidden=d.dataset.key!==k);
 const grouped=view.dataset.grouped&&!k.startsWith('all');
 view.querySelectorAll('.ovb').forEach(b=>{b.hidden=grouped;if(grouped&&b.getAttribute('aria-pressed')==='true')b.click();});state(view);}
const grp=document.getElementById('grp');if(grp)grp.onchange=()=>document.querySelectorAll('.view[data-grouped]').forEach(update);
const cmp=document.getElementById('cmp');if(cmp)cmp.onclick=()=>{const on=!document.body.classList.contains('compare');
 document.body.classList.toggle('compare',on);cmp.setAttribute('aria-pressed',on);};
window.addEventListener('hashchange',show);show();
</script></body></html>"""
