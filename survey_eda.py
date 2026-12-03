"""Which measures the BLOOM surveys hold, and how many people have each at T1.

Searches the survey data dictionary by keyword, then counts non-missing answers in the
T1 tables (participant and partner). Variable names, labels and counts only.

Run in the TRE: python3 survey_eda.py
"""
import os, collections
from common import ROOT, show, header, read_csv, missing

D = os.path.join(ROOT, "Survey", "_csv")
MEASURES = {
    "depression (PHQ, EPDS)": ["phq", "epds", "depress"],
    "anxiety (GAD)": ["gad", "anxi"],
    "sleep": ["sleep", "psqi", "insomn", "isi_"],
    "quality of life": ["qol", "quality of life", "eq5d", "eq-5d", "eq_5d", "whoqol"],
    "nutrition": ["diet", "nutri", "food", "fruit", "veg", "supplement", "folic", "meal"],
    "physical activity": ["physical activ", "ipaq", "exercise", "walk", "sedentary"],
    "social support": ["social support", "mspss", "oslo"],
    "loneliness": ["lonel", "ucla", "isolat"],
    "stress": ["stress", "pss"],
}
PHQ2 = {"participants": "phq_score_1", "partners": "phq2_ebt"}
PHQ8 = "score_phq8_1"


def col(headers, *words):
    for h in headers:
        if any(w in h.lower() for w in words):
            return h
    return None


def match(text):
    t = text.lower()
    return [m for m, ws in MEASURES.items() if any(w in t for w in ws)]


# 1. dictionary
dic = read_csv(os.path.join(D, "survey-data-dictionary.csv"))
hs = list(dic[0].keys()) if dic else []
name_c = col(hs, "variable", "field name", "field_name") or (hs[0] if hs else None)
form_c = col(hs, "form", "instrument")
label_c = col(hs, "label")
header("Survey data dictionary: columns = " + ", ".join(hs))
found = collections.defaultdict(list)
for r in dic:
    name = (r.get(name_c) or "").strip()
    text = " ".join(str(r.get(c) or "") for c in (name_c, form_c, label_c) if c)
    for m in match(text):
        found[m].append((name, (r.get(form_c) or "").strip() if form_c else "", " ".join((r.get(label_c) or "").split())[:70] if label_c else ""))
for m in MEASURES:
    print("\n%s: %d variables" % (m, len(found[m])))
    for name, form, label in found[m][:25]:
        print("  %s | %s | %s" % (name, form, label))
    if len(found[m]) > 25:
        print("  ... %d more" % (len(found[m]) - 25))

# 2. T1 tables
want = {n for v in found.values() for n, _, _ in v}
for f in sorted(os.listdir(D)):
    if not (f.startswith("T1") and f.endswith(".csv")):
        continue
    rows = read_csv(os.path.join(D, f))
    who = "partners" if "partner" in f.lower() else "participants"
    header("%s (%s): rows %s" % (f, who, show(len(rows))))
    if not rows:
        continue
    cols = list(rows[0].keys())
    for m in MEASURES:
        hits = [c for c in cols if c in want and c in {n for n, _, _ in found[m]}] or [c for c in cols if m in match(c)]
        if hits:
            print("  %s: %s" % (m, ", ".join("%s %s" % (c, show(sum(not missing(r[c]) for r in rows))) for c in hits[:15])))
    for c in (PHQ2[who], PHQ8):
        if c in cols:
            vals = collections.Counter(str(r[c]).strip() for r in rows if not missing(r[c]))
            print("  %s values: %s" % (c, ", ".join("%s: %s" % (k, show(v)) for k, v in sorted(vals.items(), key=lambda kv: (len(kv[0]), kv[0])))))
    if PHQ2[who] in cols:
        n3 = sum(1 for r in rows if not missing(r[PHQ2[who]]) and float(r[PHQ2[who]]) >= 3)
        print("  %s >= 3 (PHQ-8 triggered): %s" % (PHQ2[who], show(n3)))
