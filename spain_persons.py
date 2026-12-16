"""Spain (GLUCO_CGM): one participant of each type across pregnancy, by day, week and month.

PARTICIPANT-LEVEL. Writes ~/spain_figs/ask_ben/persons.html only: view in the TRE. No IDs and no calendar dates are shown
(time is gestational day and week). Types are picked from the dashboard cache, then only those folders are read:
  high compliance  highest share of valid days over the wear span
  typical          median share of valid days
  low compliance   lowest share of valid days (with at least 14 days of data)
  poor sleep       lowest median hours asleep on valid nights (with at least 20 valid nights)
All among people with a gestational age and at least 8 weeks between first and last Garmin day.
Needs one full run of spain_dashboard.py first (it writes the cache). Same valid day / night settings (DASH_VALID_DAY_H, DASH_VALID_NIGHT_H).
Run in the TRE: python3 spain_persons.py && xdg-open ~/spain_figs/ask_ben/persons.html
"""
import os, sys, json, pickle, statistics, collections
from datetime import datetime, timedelta, timezone
from common import load_json
from dash_ui import lines, tbl, legend, heatmap, night_chart, Page
import spain_common as sc

VALID_DAY_H = float(os.environ.get("DASH_VALID_DAY_H", 10))
VALID_NIGHT_H = float(os.environ.get("DASH_VALID_NIGHT_H", 4))
CACHE = os.path.join(os.path.expanduser("~"), "spain_figs", "dashboard", ".cache.pkl")
OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "ask_ben")
os.makedirs(OUT, exist_ok=True)
if not os.path.exists(CACHE):
    sys.exit("No dashboard cache: run python3 spain_dashboard.py once first.")
with open(CACHE, "rb") as f:
    D = pickle.load(f)
BASE = sc.garmin_dir()
anchor = D["anchor"]
opened = {p: r for p, r in D["people"].items() if r is not None}


# ---------- pick one person per type (from the cache, no reading) ----------
def summary(p):
    r = opened[p]
    days = sorted(r["day_h"])
    if p not in anchor or not days or (days[-1] - days[0]).days < 56:
        return None
    span = (days[-1] - days[0]).days + 1
    valid_n = [h for h in r["night_h"].values() if h >= VALID_NIGHT_H]
    return {"share": sum(h >= VALID_DAY_H for h in r["day_h"].values()) / span, "days": len(days),
            "sleep": statistics.median(valid_n) if len(valid_n) >= 20 else None}


S = {p: s for p in opened for s in [summary(p)] if s}
if len(S) < 4:
    sys.exit("Fewer than 4 people with 8+ weeks of data and a gestational age: nothing to show yet.")
by_share = sorted(S, key=lambda p: S[p]["share"])
picked = collections.OrderedDict()
for label, cands, why in (
        ("High compliance", by_share[::-1], "highest share of valid days"),
        ("Typical", [by_share[len(by_share) // 2]] + by_share, "median share of valid days"),
        ("Low compliance", [p for p in by_share if S[p]["days"] >= 14], "lowest share of valid days (14+ days of data)"),
        ("Poor sleep", sorted((p for p in S if S[p]["sleep"] is not None), key=lambda p: S[p]["sleep"]), "lowest median hours asleep on valid nights (20+ valid nights)")):
    p = next((c for c in cands if c not in picked.values()), None)
    if p:
        picked[label] = p
        picked[label + "_why"] = why
types = [k for k in picked if not k.endswith("_why")]
print("PARTICIPANT-LEVEL output, keep in the TRE. Types: %s (of %d eligible)" % (", ".join(types), len(S)))


# ---------- read one person's folder (dailies, epochs, sleeps) ----------
def records(obj, key, depth=0):
    """Dicts that have `key`, anywhere in a push file."""
    if depth > 6:
        return []
    if isinstance(obj, str) and obj[:1] in "[{":
        try:
            obj = json.loads(obj)
        except ValueError:
            return []
    if isinstance(obj, list):
        return [r for x in obj for r in records(x, key, depth + 1)]
    if isinstance(obj, dict):
        if key in obj:
            return [obj]
        return [r for v in obj.values() if isinstance(v, (list, dict, str)) for r in records(v, key, depth + 1)]
    return []


def files_in(d):
    out = []
    for root, _, fs in os.walk(d):
        out += [os.path.join(root, f) for f in fs if f.endswith(".json")]
    return sorted(out, key=lambda f: (len(os.path.basename(f)), os.path.basename(f)))  # push order: later replaces earlier


def read_person(p):
    d = os.path.join(BASE, p)
    a_d0, a_gd = anchor[p]
    gday = lambda dd: int(round(a_gd)) + (dd - a_d0).days  # gestational day
    days = {}  # gestational day -> {steps, rhr, hours (set of clock hours with HR)}
    for fp in files_in(os.path.join(d, "api", "dailies")):
        for rec in records(load_json(fp), "calendarDate"):
            dd = sc.day(rec.get("calendarDate"))
            if not dd:
                continue
            hr = rec.get("timeOffsetHeartRateSamples") or {}
            days[gday(dd)] = {"steps": rec.get("steps"), "rhr": rec.get("restingHeartRateInBeatsPerMinute"),
                              "hours": {int(o) // 3600 for o in hr if str(o).lstrip("-").isdigit()} if isinstance(hr, dict) else set()}
    epochs = collections.defaultdict(float)  # (gestational day, local hour) -> steps
    for fp in files_in(os.path.join(d, "api", "epochs")):
        for rec in records(load_json(fp), "startTimeInSeconds"):
            try:
                t = datetime.fromtimestamp(int(rec["startTimeInSeconds"]) + int(rec.get("startTimeOffsetInSeconds") or 0), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            epochs[(gday(t.date()), t.hour)] += float(rec.get("steps") or 0)
    nights = {}
    for rec in sc.api_sleeps(d):
        try:
            n = sc.night_from_api(rec)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        g = lambda k: (rec.get(k) or 0) / 3600
        staged = g("deepSleepDurationInSeconds") + g("lightSleepDurationInSeconds") + g("remSleepInSeconds") > 0
        gd = gday(n["night"])
        if staged and (gd not in nights or n["tst_h"] > nights[gd]["tst"]):
            resp = rec.get("timeOffsetSleepRespiration") or {}
            nights[gd] = {"tst": n["tst_h"], "deep": g("deepSleepDurationInSeconds"), "rem": g("remSleepInSeconds"),
                          "awake": g("awakeDurationInSeconds"), "valid": n["tst_h"] >= VALID_NIGHT_H,
                          # night detail for "Example nights": stage intervals, SpO2 and respiration through the night
                          "t0": n["t0"], "t1": n["t1"], "off": n["off"],
                          "stages": [(int(s["startTimeInSeconds"]), int(s["endTimeInSeconds"]), lvl) for lvl, segs in n["levels"].items()
                                     if isinstance(segs, list) for s in segs if isinstance(s, dict) and "startTimeInSeconds" in s and "endTimeInSeconds" in s],
                          "spo2": n["api_spo2"],
                          "resp": sorted((n["t0"] + int(o), float(v)) for o, v in resp.items() if str(o).lstrip("-").isdigit() and v is not None) if isinstance(resp, dict) else []}
    return days, epochs, nights


# ---------- page ----------
VD = "Valid day = heart-rate samples in %g+ clock hours. Valid night = staged sleep with %g+ h asleep." % (VALID_DAY_H, VALID_NIGHT_H)
P = Page([("cmp", "Compare")] + [("t%d" % i, t) for i, t in enumerate(types)], VD)
DATA = {label: read_person(picked[label]) for label in types}
types = [t_ for t_ in types if DATA[t_][0]]
COL = dict(zip(types, ["s1", "s2", "s3", "s6"]))  # fixed colour per type, same on every chart
SHADES_W = [(9, 15, "9+0 to 15+6"), (24, 30, "24+0 to 30+6"), (33, 40, "33+0 to 40+6")]


def survey_marks(p):
    """(gestational day, label) for each survey this person completed (from the cache)."""
    a_d0, a_gd = anchor[p]
    out = []
    for lab, dates in sorted(D.get("survey_dates", {}).items()):
        d0 = dates.get(p)
        if d0:
            out.append((int(round(a_gd)) + (d0 - a_d0).days, "survey " + lab.split(" to ")[0]))
    return out


# ---------- compare tab: same measure, one line per participant type ----------
allw = sorted({gd // 7 for t_ in types for gd in DATA[t_][0]})
if allw:
    weeks_all = list(range(allw[0], allw[-1] + 1))

    def weekly(fn):
        """{type: [weekly value or None]} from fn(days, nights, week) -> list of daily values."""
        out = {}
        for t_ in types:
            days, _, nights = DATA[t_]
            vals = []
            for w in weeks_all:
                v = fn(days, nights, w)
                vals.append(sum(v) / len(v) if v else None)
            out[t_] = vals
        return out

    def cmp_view(vid, label, title, sub, series, ymax, ylab, about, refs=()):
        P.view("cmp", vid, label, title, sub,
               legend([(t_, COL[t_], None) for t_ in types]) +
               lines(weeks_all, [(t_, COL[t_], series[t_], None) for t_ in types], ymax, ylab, "week of pregnancy", SHADES_W, refs=refs),
               tbl(["Week"] + types, [[w] + ["%.1f" % series[t_][i] if series[t_][i] is not None else "-" for t_ in types] for i, w in enumerate(weeks_all)]),
               about)

    in_w = lambda d, w: [g for g in d if g // 7 == w]
    worn = weekly(lambda days, nights, w: [len(days[g]["hours"]) for g in in_w(days, w)])
    cmp_view("cmp-wear", "Wear time", "Hours worn per day, by week of pregnancy", "Weekly mean of clock hours with heart-rate samples, days with any data.",
             worn, 24, " h", "Hours worn = clock hours with at least one heart-rate sample in the daily summary. A fall means the watch "
             "comes off for longer each day; a gap means no data that week.")
    byhour = {t_: [100 * sum(h in v["hours"] for v in DATA[t_][0].values()) / len(DATA[t_][0]) for h in range(24)] for t_ in types}
    P.view("cmp", "cmp-wearhour", "Wear by hour", "When the watch is worn, by hour of day", "% of each person's days with the watch on in that clock hour (whole wear span).",
           legend([(t_, COL[t_], None) for t_ in types]) +
           lines(list(range(24)), [(t_, COL[t_], byhour[t_], None) for t_ in types], 100, "%", "hour of day", xfmt=lambda h: "%02d" % h),
           tbl(["Hour"] + types, [["%02d" % h] + ["%.0f" % byhour[t_][h] for t_ in types] for h in range(24)]),
           "Dips show the hours each type usually takes the watch off (for example to charge, shower, or at night). "
           "Hours follow Garmin's day, so they may be shifted by the time zone.")
    steps = weekly(lambda days, nights, w: [days[g]["steps"] for g in in_w(days, w) if days[g]["steps"] is not None])
    cmp_view("cmp-steps", "Steps", "Steps per day, by week of pregnancy", "Weekly mean of daily steps.",
             steps, max([v for s in steps.values() for v in s if v] + [1]), "", "Daily step totals from the Garmin daily summaries, averaged per week.")
    slp = weekly(lambda days, nights, w: [n["tst"] for g, n in nights.items() if g // 7 == w and n["valid"]])
    cmp_view("cmp-sleep", "Hours asleep", "Hours asleep per night, by week of pregnancy", "Weekly mean on valid nights. Faint line: 7 h.",
             slp, max([v for s in slp.values() for v in s if v] + [9]), " h", "Valid nights only, so short nights from partial wear do not pull the mean down.", refs=[(7, "7 h")])
    vn = {t_: [100 * sum(bool(DATA[t_][2].get(g, {}).get("valid")) for g in range(w * 7, w * 7 + 7)) / 7
               if any(w * 7 <= g < w * 7 + 7 for g in DATA[t_][0]) else None for w in weeks_all] for t_ in types}
    cmp_view("cmp-nights", "Valid nights", "Valid nights per week of pregnancy", "% of the 7 nights of each week that were valid.",
             vn, 100, "%", "Night-time compliance for each type.")

for i, label in enumerate(types):
    tab, p = "t%d" % i, picked[label]
    days, epochs, nights = DATA[label]
    sm = survey_marks(p)
    g0, g1 = min(days), max(days)
    xs = list(range(g0, g1 + 1))
    xfmt = lambda gd: "wk %d+%d" % (gd // 7, gd % 7)
    steps = [days[g]["steps"] if g in days and days[g]["steps"] is not None else None for g in xs]
    avg7 = []
    for j in range(len(xs)):
        w = [s for s in steps[max(0, j - 6):j + 1] if s is not None]
        avg7.append(sum(w) / len(w) if len(w) >= 4 else None)
    smax = max([s for s in steps if s] or [1])
    head = "%s: %s. Gestational weeks %d to %d." % (label, picked[label + "_why"], g0 // 7, g1 // 7)
    shades = [(a * 7, b * 7 + 6, l) for a, b, l in ((9, 15, "9+0 to 15+6"), (24, 30, "24+0 to 30+6"), (33, 40, "33+0 to 40+6"))]

    P.view(tab, tab + "-steps", "Steps by day", "Steps per day", head,
           legend([("Steps", "s1", None), ("7-day average", "s2", "avg")]) +
           lines(xs, [("Steps", "s1", steps, None), ("7-day average", "s2", avg7, "avg")], smax, "", "gestational week", shades, xfmt=xfmt, vmarks=sm),
           tbl(["Gestational day", "Steps", "Resting HR", "Hours worn", "Valid day"],
               [(xfmt(g), days[g]["steps"], days[g]["rhr"], len(days[g]["hours"]), "yes" if len(days[g]["hours"]) >= VALID_DAY_H else "no") for g in sorted(days)]),
           "Daily step totals from the Garmin daily summaries. Gaps are days with no summary. Survey windows shaded.",
           overlays=[("avg", "7-day average", "Dashed: mean of the last 7 days (needs 4+ days with data).")])

    weeks = list(range(g0 // 7, g1 // 7 + 1))
    per_wh = collections.defaultdict(list)
    for (gd, h), s in epochs.items():
        per_wh[(gd // 7, h)].append(s)
    vals = sorted(sum(v) / len(v) for v in per_wh.values())
    top = vals[int(len(vals) * .9)] if vals else 1
    if per_wh:
        P.view(tab, tab + "-hours", "Through the day", "Steps through the day, by week of pregnancy", head + " Darker = more steps in that hour (mean per day).",
               heatmap(weeks, list(range(24)), lambda w, h: ((sum(per_wh[(w, h)]) / len(per_wh[(w, h)])) / (top or 1), "%.0f steps" % (sum(per_wh[(w, h)]) / len(per_wh[(w, h)])))
                       if (w, h) in per_wh else (None, ""), row_lab=lambda w: "wk %d" % w, col_lab=lambda h: "%02d" % h, every=3),
               None, "From 15-minute Garmin activity epochs, in local time. Each cell is the mean steps in that clock hour across "
                     "the days of that week. Shows the daily rhythm: when she is active, when she sleeps, and how this shifts across pregnancy.")

    nx = [nights.get(g) for g in xs]
    hmax = max([n["tst"] for n in nights.values()] + [9])
    P.view(tab, tab + "-sleep", "Sleep by night", "Hours asleep per night", head,
           legend([("Hours asleep", "s1", None), ("Deep", "s2", "deep"), ("REM", "s3", "rem"), ("Awake", "s5", "awake")]) +
           lines(xs, [("Hours asleep", "s1", [n["tst"] if n else None for n in nx], None),
                      ("Deep", "s2", [n["deep"] if n else None for n in nx], "deep"), ("REM", "s3", [n["rem"] if n else None for n in nx], "rem"),
                      ("Awake", "s5", [n["awake"] if n else None for n in nx], "awake")],
                 hmax, " h", "gestational week", shades, xfmt=xfmt, vmarks=sm, refs=[(7, "7 h")]),
           tbl(["Gestational day", "Asleep h", "Deep h", "REM h", "Awake h", "Valid night"],
               [(xfmt(g), "%.1f" % n["tst"], "%.1f" % n["deep"], "%.1f" % n["rem"], "%.1f" % n["awake"], "yes" if n["valid"] else "no") for g, n in sorted(nights.items())]),
           "Garmin sleep records with sleep stages. Overlays show the stage hours on the same scale.", defn=True,
           overlays=[("deep", "Deep", "Dashed: hours of deep sleep."), ("rem", "REM", "Dashed: hours of REM sleep."), ("awake", "Awake", "Dashed: hours awake during the sleep period.")])

    ex = [g for g in sorted(nights) if nights[g]["valid"] and nights[g]["stages"]]
    if ex:
        pick = sorted({ex[0], ex[len(ex) // 2], ex[-1]})  # early, middle and late in her data
        P.view(tab, tab + "-ex", "Example nights", "Example nights: sleep stages and signals through the night", head + " Choose a night under Night.",
               {str(g): night_chart(nights[g]) for g in pick}, None,
               "One real night at a time (in the TRE), chosen early, midway and late in her data. Top: sleep stages from Garmin. "
               "Below, on the same clock: SpO2 and breathing rate during sleep, where the watch recorded them. Each signal keeps its "
               "own scale, so the panels are stacked rather than overlaid.",
               controls=[("night", "Night", [(str(g), xfmt(g)) for g in pick])])
    wear = collections.defaultdict(lambda: [0, collections.Counter()])  # week -> [days, hour -> days worn]
    for gd, v in days.items():
        wear[gd // 7][0] += 1
        for h in v["hours"]:
            wear[gd // 7][1][h] += 1
    P.view(tab, tab + "-wear", "Wear by hour", "When the watch is worn, by week of pregnancy", head + " Darker = worn in that hour on more days of the week.",
           heatmap(weeks, list(range(24)), lambda w, h: (wear[w][1][h] / wear[w][0], "worn %d of %d days" % (wear[w][1][h], wear[w][0])) if w in wear and wear[w][0] else (None, ""),
                   row_lab=lambda w: "wk %d" % w, col_lab=lambda h: "%02d" % h, every=3),
           None, "Worn = at least one heart-rate sample in that clock hour (daily summaries; recorded in Garmin's day, so hours may be "
                 "shifted by the time zone). Light cells are hours the watch was usually off: e.g. taken off at night or to charge. "
                 "Exact off-wrist times need the SDK wrist status (later).")

    months = collections.defaultdict(lambda: {"days": 0, "vday": 0, "steps": [], "vnight": 0, "tst": [], "rhr": []})
    for gd, v in days.items():
        m = months[gd // 28 + 1]
        m["days"] += 1
        m["vday"] += len(v["hours"]) >= VALID_DAY_H
        if v["steps"] is not None:
            m["steps"].append(v["steps"])
        if v["rhr"]:
            m["rhr"].append(v["rhr"])
    for gd, n in nights.items():
        m = months[gd // 28 + 1]
        m["vnight"] += n["valid"]
        if n["valid"]:
            m["tst"].append(n["tst"])
    wkv = collections.defaultdict(lambda: [0, 0, 0])  # week -> days in span, valid days, valid nights
    for gd in xs:
        wkv[gd // 7][0] += 1
        wkv[gd // 7][1] += gd in days and len(days[gd]["hours"]) >= VALID_DAY_H
        wkv[gd // 7][2] += bool(nights.get(gd, {}).get("valid"))
    mean = lambda v, f="%.0f": f % (sum(v) / len(v)) if v else "-"
    P.view(tab, tab + "-weeks", "Weeks and months", "Valid days and nights per week of pregnancy", head + " Table: by month of pregnancy (4-week blocks).",
           legend([("Valid days", "s1", None), ("Valid nights", "s2", None)]) +
           lines(weeks, [("Valid days", "s1", [100 * wkv[w][1] / wkv[w][0] for w in weeks], None), ("Valid nights", "s2", [100 * wkv[w][2] / wkv[w][0] for w in weeks], None)],
                 100, "%", "week of pregnancy", [(a, b, l) for a, b, l in ((9, 15, "9+0 to 15+6"), (24, 30, "24+0 to 30+6"), (33, 40, "33+0 to 40+6"))]),
           tbl(["Month of pregnancy", "Days with data", "Valid days", "Valid nights", "Mean steps", "Mean hours asleep (valid nights)", "Mean resting HR"],
               [(m, v["days"], v["vday"], v["vnight"], mean(v["steps"]), mean(v["tst"], "%.1f"), mean(v["rhr"])) for m, v in sorted(months.items())]),
           "Week-level compliance for this person. Switch to the table for the month-by-month summary.", defn=True)

page = P.render("GLUCO-CGM (Spain): participant types", "data read %s &middot; %d participant types" % (D["read_date"], len(types)),
                '<a class="stat" href="#cmp-wear"><b>Compare</b></a>' + "".join('<a class="stat" href="#t%d-steps"><b>%s</b></a>' % (i, t) for i, t in enumerate(types)),
                banner="PARTICIPANT-LEVEL: keep in the TRE. No IDs or calendar dates shown. Share outside only with Ben's written OK.")
with open(os.path.join(OUT, "persons.html"), "w") as f:
    f.write(page)
print("saved %s" % os.path.join(OUT, "persons.html"))
