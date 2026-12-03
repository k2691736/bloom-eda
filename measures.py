"""Check script: which forms ask about mood, anxiety, sleep or loneliness, and whether forms repeat.

1. Searches the data dictionary (questionnaire metadata only) across ALL forms, incl. check-ins.
2. For each survey csv: rows, distinct people, people with more than one row (counts <5 shown as "<5").

Run in the TRE: python3 measures.py
"""
import os, re, collections
from common import CSV_DIR, header, read_csv, show

WORDS = {
    "depression / mood": r"phq|depress|mood|down,|hopeless|interest or pleasure",
    "anxiety": r"gad|anxi|nervous|worr",
    "sleep / tiredness": r"sleep|tired|fatigue|rest(ed|ful)",
    "loneliness": r"lonel|companion|left out|isolat|alone|ucla",
    "wellbeing": r"wellbeing|well-being|wemwbs|stress",
}

dic = read_csv(os.path.join(CSV_DIR, "survey-data-dictionary.csv"))
name_c, form_c, label_c = "Variable name", "Form name", "Field label"
header("1. Dictionary search, all forms (variable | label)")
by_form = collections.defaultdict(lambda: collections.defaultdict(list))
for r in dic:
    text = " ".join(str(r.get(c) or "") for c in (name_c, label_c)).lower()
    for topic, pat in WORDS.items():
        if re.search(pat, text) and not re.search(r"#|hin_|app_|need_|checkin_questions|checkin_where", r.get(name_c) or ""):
            by_form[r.get(form_c) or "(no form)"][topic].append((r.get(name_c), " ".join((r.get(label_c) or "").split())[:70]))
for form in sorted(by_form, key=lambda f: ("check" not in f.lower(), f)):
    print("\n  [%s]" % form)
    for topic, hits in by_form[form].items():
        seen = []
        for h in hits:
            if h not in seen:
                seen.append(h)
        print("    %s: %s" % (topic, "; ".join("%s | %s" % h for h in seen[:8]) + (" ..." if len(seen) > 8 else "")))
if not any("check" in f.lower() for f in by_form):
    print("\n  no mood, anxiety, sleep or loneliness items found in any check-in form")

header("2. Repeats per form: rows | distinct people | people with >1 row")
for f in sorted(os.listdir(CSV_DIR)):
    if not f.endswith(".csv") or "dictionary" in f:
        continue
    rows = read_csv(os.path.join(CSV_DIR, f))
    ids = collections.Counter((r.get("Participant Id") or "").strip() for r in rows)
    print("  %s: %s | %s | %s" % (f, show(len(rows)), show(len(ids)), show(sum(n > 1 for n in ids.values()))))
