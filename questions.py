"""Check script: how many questions each survey form has. Reads only the data dictionary.

Multi-select options (var#Option) are folded into one question. Calculated fields (scores)
are counted separately, as are questions shown only under a condition (dependency).

Run in the TRE: python3 questions.py
"""
import os, collections
from common import CSV_DIR, header, read_csv

rows = read_csv(os.path.join(CSV_DIR, "survey-data-dictionary.csv"))
forms = collections.defaultdict(dict)  # form -> base variable -> (type, conditional)
for r in rows:
    name = (r.get("Variable name") or "").strip()
    if not name:
        continue
    base = name.split("#")[0]
    typ = (r.get("Field Type") or "").strip() or "(no type)"
    cond = bool((r.get("Dependency parent name") or "").strip())
    form = (r.get("Form name") or "").strip() or "(no form)"
    if base not in forms[form]:
        forms[form][base] = (typ, cond)

header("Questions per form (multi-select options folded into one)")
print("  form: questions | scores (calculated) | shown only under a condition | by type")
for form in sorted(forms):
    v = forms[form].values()
    calc = sum(t == "calculated_field" for t, _ in v)
    cond = sum(c for t, c in v if t != "calculated_field")
    types = collections.Counter(t for t, _ in v if t != "calculated_field")
    print("  %s: %d | %d | %d | %s" % (form, len(v) - calc, calc, cond,
                                       ", ".join("%s %d" % kv for kv in types.most_common())))
