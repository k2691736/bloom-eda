"""Check script for the Spain (GLUCO_CGM) sleep analysis: what the scripts can find. Names only.

- Which top-level folders open (access), which Garmin folder and T1 survey file were picked
- Garmin API types per person folder, sleep summary field names, whether sleep SpO2 is present
- SDK signal names and record keys (first person folders only, to stay quick)
- Survey columns that look like sleep questions or gestation, and how many people link to the T1 survey

Prints names and counts (<5 hidden); writes nothing. Run in the TRE: python3 spain_check.py
"""
import os, re, collections
from common import show, header, subdirs, read_csv
import spain_common as sc

header("Access under " + sc.ROOT)
for d in (os.path.dirname(sc.ROOT), sc.ROOT):
    print("%s: exists %s | read %s | enter %s" % (d, os.path.exists(d), os.access(d, os.R_OK), os.access(d, os.X_OK)))
try:
    tops = sorted(os.listdir(sc.ROOT))
    print("entries:", len(tops))
except OSError as e:
    tops = []
    print("cannot list:", type(e).__name__, e.strerror)
for d in tops:
    fp = os.path.join(sc.ROOT, d)
    try:
        inside = os.listdir(fp) if os.path.isdir(fp) else None
        print("  %s: %s" % (d, "file" if inside is None else "opens, %d entries" % len(inside)))
    except OSError as e:
        print("  %s: %s" % (d, type(e).__name__))
if os.path.exists(os.path.dirname(sc.ROOT)):
    print("folders in %s: %s" % (os.path.dirname(sc.ROOT), ", ".join(sorted(os.listdir(os.path.dirname(sc.ROOT))))))

base = sc.garmin_dir()
header("Garmin folder: %s" % base)
people = []
if base and os.path.isdir(base):
    try:
        people = subdirs(base)
    except OSError as e:
        print("cannot list:", type(e).__name__)
print("person folders:", show(len(people)), "| name pattern:", ", ".join(
    "%s (%s)" % (k, show(v)) for k, v in collections.Counter(re.sub(r"\d", "#", p) for p in people).most_common(3)))
inner, api_types, closed = collections.Counter(), collections.Counter(), []
for p in people:
    d = os.path.join(base, p)
    try:
        inner.update(os.listdir(d))
        if os.path.isdir(os.path.join(d, "api")):
            api_types.update(os.listdir(os.path.join(d, "api")))
    except OSError:
        closed.append(p)
print("person folders that do not open (skipped):", len(closed))
people = [p for p in people if p not in closed]
print("inside person folders:", ", ".join("%s (%s)" % (k, show(v)) for k, v in inner.most_common(8)))
print("api types:", ", ".join("%s (%s)" % (k, show(v)) for k, v in sorted(api_types.items())))

fields, with_spo2, nights = collections.Counter(), 0, 0
for p in people:
    f = set()
    rs = sc.api_sleeps(os.path.join(base, p), f)
    fields.update(f)
    nights += len(rs)
    with_spo2 += any(sc.spo2_offsets(r) for r in rs)
print("api sleep summaries:", show(nights))
print("sleep summary fields:", ", ".join(sorted(fields)) or "none")
print("people with sleep SpO2 in the api summaries:", show(with_spo2))

for sub in ("garmin", "sdk"):
    pat, sizes = collections.Counter(), []
    for p in people:
        for root, _, fs in os.walk(os.path.join(base, p, sub)):
            for f in fs:
                pat[re.sub(r"\d+", "#", os.path.relpath(os.path.join(root, f), os.path.join(base, p, sub)))] += 1
                try:
                    sizes.append(os.path.getsize(os.path.join(root, f)) / 1e6)
                except OSError:
                    pass
    print("%s/ file patterns: %s | total %.0f MB" % (sub, ", ".join("%s (%s)" % (k, show(v)) for k, v in pat.most_common(8)) or "none", sum(sizes)))

header("SDK signals (first 15 person folders with a %s/ folder)" % sc.SDK_DIR)
seen, done = collections.Counter(), 0
for p in people:
    if done >= 15:
        break
    d = os.path.join(base, p, sc.SDK_DIR)
    if not os.path.isdir(d):
        continue
    done += 1
    for root, _, fs in os.walk(d):  # os.walk skips folders that do not open
        for f in fs[:40]:
            if not f.endswith(".json"):
                continue
            obj = sc.unwrap(sc.load_json(os.path.join(root, f)))
            for sig, tk, recs in sc.series(obj, "(unnamed)"):
                seen[(sig, tk, ", ".join(sorted(recs[0].keys()))[:160])] += 1
for (sig, tk, keys), n in sorted(seen.items()):
    flag = "  <- SpO2 value key: %s" % sc.value_key({k: 0 for k in keys.split(", ")}, tk) if sc.SPO2_KEY.search(sig) else ""
    print("  %s | time %s | %s (%s lists)%s" % (sig, tk, keys, show(n), flag))
if not seen:
    print("  no timed SDK records found")

header("Surveys in " + sc.CSV_DIR)
try:
    print("csv files:", ", ".join(sorted(os.listdir(sc.CSV_DIR))))
except OSError as e:
    print("cannot list:", type(e).__name__)
t1 = sc.t1_file()
print("T1 survey file picked:", t1)
if t1:
    try:
        rows = read_csv(t1)
        cols = list(rows[0]) if rows else []
        print("rows:", show(len(rows)), "| people linked to Garmin folders:", show(len(sc.link(rows, people))))
        print("sleep-like columns:", ", ".join(c for c in cols if re.search(r"sleep|sue|awak|wake|despert|insom|nap|snor|ronq|apne", c, re.I)) or "none")
        print("gestation-like columns:", ", ".join(c for c in cols if re.search(r"gest|preg|semana|embara", c, re.I)) or "none")
        print("date-like columns:", ", ".join(c for c in cols if re.search(r"date|complet|fecha", c, re.I)) or "none")
    except (OSError, PermissionError) as e:
        print("cannot read:", type(e).__name__)
anchor, label = sc.gestation_anchor(people)
print("gestation anchor:", label or "none found (analysis will use weeks since first night)", "| people with it:", show(len(anchor)))
