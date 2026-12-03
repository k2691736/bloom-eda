"""Check script: which column links the phone and Garmin folders to the survey tables.
Prints column names, ID patterns with digits hidden, and linked / not linked. No counts.

Run in the TRE: python3 link_check.py
"""
import os
from common import ROOT, BYOD, STUDY, T1_PART, T1_PARTNER, header, mask, subdirs, read_csv, folder_index, link_table, date_col

for label, base in (("phone folders", BYOD), ("Garmin folders", os.path.join(ROOT, "Garmin"))):
    folders = subdirs(base)
    index = folder_index(folders)
    header("%s (patterns: %s)" % (label, ", ".join(sorted({mask(p) for p in folders}))))
    for fname in (STUDY, T1_PART, T1_PARTNER):
        name = os.path.basename(fname)
        try:
            rows = read_csv(fname)
        except (PermissionError, FileNotFoundError):
            print("  %s: not readable" % name)
            continue
        c, k, linked = link_table(rows, index)
        if not c:
            print("  %s: not linked" % name)
            continue
        print("  %s: linked via column %r (%s match); ID pattern there: %s; date column: %s" % (
            name, c, "digits-only" if k else "exact", ", ".join(sorted({mask(r[c]) for r in rows}))[:80], date_col(rows)))
