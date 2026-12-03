"""Check script: which questions two forms share, matched on question wording. Reads only the dictionary.

Default: T1 participant vs T1 partner. Multi-select options are folded into one question.
Prints, per group: variable name in each form | wording.

Run in the TRE: python3 compare_forms.py ["Form A" "Form B"]
"""
import os, re, sys
from common import CSV_DIR, header, read_csv

A, B = (sys.argv[1:3] if len(sys.argv) > 2 else ("T1 Survey Questionnaire", "T1 Survey Questionnaire - Partner"))


def norm(label):
    """Wording without punctuation, case and partner phrasing, so 'your partner' and 'you' match."""
    t = (label or "").lower()
    t = re.sub(r"\b(your partner|partner's|partner)\b", "you", t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def questions(form):
    out = {}
    for r in read_csv(os.path.join(CSV_DIR, "survey-data-dictionary.csv")):
        if (r.get("Form name") or "").strip() != form:
            continue
        base = (r.get("Variable name") or "").split("#")[0].strip()
        label = " ".join((r.get("Field label") or "").split())
        if base and norm(label) not in out:
            out[norm(label)] = (base, label, (r.get("Field Type") or "").strip())
    return out


qa, qb = questions(A), questions(B)
shared = sorted(set(qa) & set(qb), key=lambda k: qa[k][0])
only_a = sorted(set(qa) - set(qb), key=lambda k: qa[k][0])
only_b = sorted(set(qb) - set(qa), key=lambda k: qb[k][0])

header("Shared: %d  (%s | %s | wording)" % (len(shared), A, B))
for k in shared:
    print("  %s | %s | %s" % (qa[k][0], qb[k][0], qa[k][1][:90]))
header("Only in %s: %d" % (A, len(only_a)))
for k in only_a:
    print("  %s | %s | %s" % (qa[k][0], qa[k][2], qa[k][1][:90]))
header("Only in %s: %d" % (B, len(only_b)))
for k in only_b:
    print("  %s | %s | %s" % (qb[k][0], qb[k][2], qb[k][1][:90]))
