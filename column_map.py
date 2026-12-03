"""Check script: what each column of a survey csv is, and which questions look conditional.

Groups: admin (not in the dictionary), question, multi-select option (var#Option), score (calculated).
Likely conditional = question answered by under 90% of respondents (multi-select: any option filled).
Prints column names and aggregate counts only (counts under 5 as "<5").

Run in the TRE: python3 column_map.py ["T1 Survey Questionnaire" ...]
"""
import os, sys, collections
from common import CSV_DIR, header, read_csv, missing, show

FORMS = sys.argv[1:] or ["T1 Survey Questionnaire", "T1 Survey Questionnaire - Partner"]
CUTOFF = 0.90

dic = read_csv(os.path.join(CSV_DIR, "survey-data-dictionary.csv"))
for form in FORMS:
    types = {}
    for r in dic:
        if (r.get("Form name") or "").strip() == form:
            types[(r.get("Variable name") or "").strip()] = (r.get("Field Type") or "").strip()
    rows = read_csv(os.path.join(CSV_DIR, form + ".csv"))
    n = len(rows)
    cols = list(rows[0].keys()) if rows else []
    groups = collections.defaultdict(list)
    for c in cols:
        base = c.split("#")[0]
        if c not in types and base not in types:
            groups["admin"].append(c)
        elif types.get(c, types.get(base)) == "calculated_field":
            groups["score"].append(c)
        elif "#" in c:
            groups["multi-select option"].append(c)
        else:
            groups["question"].append(c)

    header("%s: %d columns, %s respondents" % (form, len(cols), show(n)))
    multi_q = collections.defaultdict(list)
    for c in groups["multi-select option"]:
        multi_q[c.split("#")[0]].append(c)
    print("  admin %d | questions %d | multi-select questions %d (%d option columns) | scores %d" % (
        len(groups["admin"]), len(groups["question"]), len(multi_q), len(groups["multi-select option"]), len(groups["score"])))
    print("  admin columns:", ", ".join(groups["admin"]))

    def filled(cs):
        return sum(any(not missing(r[c]) for c in cs) for r in rows)

    print("  scores (answered):", ", ".join("%s %s" % (c, show(filled([c]))) for c in groups["score"]))
    items = [(q, [q]) for q in groups["question"]] + sorted(multi_q.items())
    cond = [(q, filled(cs)) for q, cs in items if n and filled(cs) < CUTOFF * n]
    print("  questions answered by >= %d%%: %d" % (CUTOFF * 100, len(items) - len(cond)))
    print("  likely conditional or skipped (answered | % of respondents):")
    for q, k in sorted(cond, key=lambda x: -x[1]):
        print("    %s: %s%s" % (q, show(k), " | %d%%" % (100 * k / n) if k >= 5 else ""))
