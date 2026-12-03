"""Check script: how the key survey variables are defined. Reads only the data dictionary
(describes the questionnaire, not the participants) and prints every filled field for each variable:
calculation template, choices, conditions (dependency) and so on.

Run in the TRE: python3 dictionary.py [variable ...]
"""
import os, sys
from common import CSV_DIR, header, read_csv

VARS = sys.argv[1:] or [
    "phq_score_1", "score_phq8_1", "dep_feelings_1", "dep_sleeping_issues_1",
    "score_gad2_1", "score-gad7_1", "qol_sleep_1", "ss_score_1",
    "phq2_ebt", "gad_2_ebt", "Gad7_ebt", "qua_sleep_ebt",
]
SKIP_EMPTY = ("", "0", "false", "False", "FALSE", "no", "No")

rows = read_csv(os.path.join(CSV_DIR, "survey-data-dictionary.csv"))
name_c = next((c for c in rows[0] if c.lower().strip() in ("variable name", "variable / field name", "field name")), None) if rows else None
if not name_c:
    raise SystemExit("variable name column not found; columns: " + ", ".join(rows[0] if rows else []))

for v in VARS:
    hits = [r for r in rows if (r.get(name_c) or "").strip() == v]
    header("%s (%s dictionary rows)" % (v, len(hits) or "no"))
    for i, r in enumerate(hits):
        if i:
            print("  --")
        for c, val in r.items():
            val = " ".join(str(val or "").split())
            if val not in SKIP_EMPTY and c != name_c:
                print("  %s: %s" % (c, val[:400]))
