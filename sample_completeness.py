"""Survey completeness for the T1 sleep analysis sample (phone or Garmin, 5+ valid nights after T1).

For each group (participants, partners): how many of the sample have each T1 score filled.
PHQ-8 is only asked when PHQ-2 is 3 or more, so it is checked within that subgroup.
WHOQOL has no total score: counts people with every WHOQOL item answered.

Prints aggregates only; writes nothing. Run in the TRE: python3 sample_completeness.py
"""
import io, contextlib
from common import T1_PART, T1_PARTNER, show, header, read_csv, missing, folder_index, link_table

with contextlib.redirect_stdout(io.StringIO()):  # reuse the sample definitions without reprinting them
    import garmin_sleep_eda as g

sample = set(g.phone_keep)
for x in g.people:
    s = g.t1.get(x["person"])
    if s and len(g.window(x["rows"], s)) >= g.MIN_NIGHTS:
        sample.add(x["person"])

# (label, participant column, partner column); None = not in that form
SCORES = [("PHQ-2", "phq_score_1", "phq2_ebt"),
          ("GAD-2", "score_gad2_1", "gad_2_ebt"),
          ("GAD-7", "score-gad7_1", "Gad7_ebt"),
          ("WHOQOL sleep satisfaction", "qol_sleep_1", "qua_sleep_ebt"),
          ("Social support", "ss_score_1", "ss_cal_ebt")]
PHQ8 = ("dep_sleeping_issues_1", "ment_trouble_ebt")  # a PHQ-8-only item: filled only when PHQ-8 was asked
QOL_PREFIX = ("qol_", "qua_")


def gap(n):  # 0 is not disclosive and is the answer Liza needs, so print it as "none"
    return "none" if n == 0 else show(n)


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


header("Survey completeness in the T1 sleep analysis sample")
print("analysis sample (phone or Garmin, %d+ valid nights after T1): %s" % (g.MIN_NIGHTS, show(len(sample))))
for k, (label, fname) in enumerate((("participants", T1_PART), ("partners", T1_PARTNER))):
    rows = read_csv(fname)
    _, _, linked = link_table(rows, folder_index(sorted(sample)))
    print("\n  [%s] in sample: %s | with a T1 survey row: %s" % (
        label, show(sum(g.group.get(p) == label[:-1] or g.phone.group.get(p) == label[:-1] for p in sample)),
        show(len(linked))))
    for name, *cols in SCORES:
        c = cols[k]
        if not rows or c not in rows[0]:
            print("    %s: column %s not found" % (name, c))
            continue
        filled = sum(not missing(r.get(c)) for r in linked.values())
        print("    %s filled: %s | missing: %s" % (name, show(filled), gap(len(linked) - filled)))
    pc = SCORES[0][1 + k]
    if rows and pc in rows[0] and PHQ8[k] in rows[0]:
        screen = [r for r in linked.values() if (num(r.get(pc)) or 0) >= 3]
        done = sum(not missing(r.get(PHQ8[k])) for r in screen)
        print("    PHQ-2 of 3 or more: %s | of those, PHQ-8 missing: %s" % (show(len(screen)), gap(len(screen) - done)))
    qcols = [c for c in (rows[0] if rows else []) if c.startswith(QOL_PREFIX[k]) and "#" not in c]
    if qcols:
        full = sum(all(not missing(r.get(c)) for c in qcols) for r in linked.values())
        print("    WHOQOL items (%d columns): all answered %s | some missing: %s" % (len(qcols), show(full), gap(len(linked) - full)))
