"""Check script: layout of the BLOOM data. Prints names only: column names, json key names,
file name patterns with digits hidden. No values and no counts.

Run in the TRE: python3 schema.py
"""
import os
from common import ROOT, BYOD, CSV_DIR, header, mask, subdirs, load_json, read_csv, shape

SAMPLE = 3  # files looked at per data type


def layouts(paths):
    """Distinct layouts among a few files."""
    seen = []
    for fp in paths:
        s = shape(load_json(fp))
        if s not in seen:
            seen.append(s)
    return seen


def show_layouts(label, paths):
    for s in layouts(paths):
        print("  %s: %s" % (label, s[:600]))


header("Survey csv columns (Survey/_csv)")
for f in sorted(os.listdir(CSV_DIR)):
    if f.endswith(".csv"):
        with open(os.path.join(CSV_DIR, f), encoding="utf-8-sig") as fh:
            cols = fh.readline().strip()
        print("\n  %s:\n    %s" % (f, cols[:1500]))

header("Phone data (BLOOM_BYOD/BLOOM): json keys per data type")
by_type = {}
for p in subdirs(BYOD):
    for d in subdirs(os.path.join(BYOD, p)):
        for f in os.listdir(os.path.join(BYOD, p, d)):
            t = os.path.splitext(f)[0]
            if len(by_type.setdefault(t, [])) < SAMPLE:
                by_type[t].append(os.path.join(BYOD, p, d, f))
print("  folder name patterns:", ", ".join(sorted({mask(p) for p in subdirs(BYOD)}))[:300])
for t in sorted(by_type):
    show_layouts(t, by_type[t])

garmin = os.path.join(ROOT, "Garmin")
for sub in ("api", "garmin"):
    header("Garmin %s/: json keys per data type" % sub)
    by_type, names = {}, set()
    for p in subdirs(garmin):
        d = os.path.join(garmin, p, sub)
        if not os.path.isdir(d):
            continue
        for root, _, files in os.walk(d):
            rel = os.path.relpath(root, d)
            t = "(top level)" if rel == "." else rel.split(os.sep)[0]
            for f in files:
                names.add((t, mask(f)))
                if f.endswith(".json") and len(by_type.setdefault(t, [])) < SAMPLE:
                    by_type[t].append(os.path.join(root, f))
    for t in sorted(by_type):
        print("  %s file names: %s" % (t, ", ".join(sorted(n for tt, n in names if tt == t))[:300]))
        show_layouts(t, by_type[t])
