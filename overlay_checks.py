"""Spain (GLUCO_CGM): checks for the overlay plan (which groupings and fields exist). Names and counts only.

1. Study records: every column with how many filled and how many distinct values; value counts for columns with
   up to 6 distinct values (identifier-like columns skipped).
2. App analytics: event property names that look like phone platform / OS, their value counts, and how many
   participant IDs link to open Garmin folders.
3. Garmin daily summaries and sleep records: how many of 20 sampled people have each field.
Counts under 5 print as "<5". Writes ~/spain_figs/overlay_checks.txt.
Run in the TRE: python3 overlay_checks.py
"""
import os, re, glob, json, collections
from common import show, subdirs, load_json, read_csv, missing
import spain_common as sc

OUT = os.path.join(os.path.expanduser("~"), "spain_figs", "overlay_checks.txt")
ID_LIKE = re.compile(r"note|comment|text|mrn|name|email|phone|mobile|address|postcode|birth|dob|nhs|uuid|serial|(^|[\s_])id$|participant.?id|record.?id|subject", re.I)
PLATFORM = re.compile(r"platform|(^|_)os($|_)|operating|device|system|model|brand|manufacturer", re.I)
lines = []
say = lines.append

# 1. study records
say("== Study records ==")
rows = read_csv(sc.study_file()) if sc.study_file() else []
say("rows: %s" % show(len(rows)))
for c in (rows[0] if rows else []):
    vals = [str(r.get(c)).strip() for r in rows if not missing(r.get(c))]
    distinct = collections.Counter(vals)
    say("  %s | filled %s | distinct %s" % (c, show(len(vals)), show(len(distinct))))
    if not ID_LIKE.search(c) and 1 < len(distinct) <= 6:
        say("      " + "; ".join("%s: %s" % (v[:30], show(n)) for v, n in distinct.most_common()))

# 2. app analytics
say("\n== App analytics ==")
props, pids = collections.defaultdict(collections.Counter), set()


def events(obj, depth=0):
    if depth > 5:
        return
    if isinstance(obj, list):
        for x in obj:
            yield from events(x, depth + 1)
    elif isinstance(obj, dict):
        if "participant_id" in obj or "properties" in obj:
            yield obj
        else:
            for v in obj.values():
                if isinstance(v, (list, dict)):
                    yield from events(v, depth + 1)


for fp in sorted(glob.glob(os.path.join(sc.ROOT, "APP_Analytics", "**", "*.json"), recursive=True)):
    for e in events(load_json(fp)):
        if e.get("participant_id"):
            pids.add(str(e["participant_id"]))
        for src in (e, e.get("properties") if isinstance(e.get("properties"), dict) else {}):
            for k, v in src.items():
                if PLATFORM.search(str(k)) and not re.search(r"id$|uuid|serial|token", str(k), re.I) and isinstance(v, (str, int, float)):
                    props[k][str(v)[:30]] += 1
say("participant IDs in app events: %s" % show(len(pids)))
base = sc.garmin_dir()
opened = [p for p in subdirs(base) if os.access(os.path.join(base, p), os.R_OK | os.X_OK)]
idx = {sc.id_keys(p)[0] for p in opened} | {sc.id_keys(p)[1] for p in opened if sc.id_keys(p)[1]}
say("app IDs that match an open Garmin folder name: %s" % show(sum(sc.id_keys(x)[0] in idx or sc.id_keys(x)[1] in idx for x in pids)))
if not props:
    say("no platform-like property names found")
for k, c in props.items():
    say("  %s: %s" % (k, "; ".join("%s: %s" % (v, show(n)) for v, n in c.most_common(6))))

# 3. Garmin fields in daily summaries and sleep records (20 people spread across the list)
say("\n== Garmin fields (people of 20 sampled with each field) ==")
sample = opened[::max(1, len(opened) // 20)][:20]
for typ in ("dailies", "sleeps", "hrv", "skintemp", "alldayrespiration"):
    have = collections.Counter()
    for p in sample:
        keys = set()
        for fp in glob.glob(os.path.join(base, p, "api", typ, "**", "*.json"), recursive=True)[:30]:
            obj = load_json(fp)
            stack = [obj]
            while stack:
                o = stack.pop()
                if isinstance(o, list):
                    stack += o
                elif isinstance(o, dict):
                    if "calendarDate" in o or "summaryId" in o:
                        keys |= {k for k, v in o.items() if v not in (None, "", [], {})}
                    else:
                        stack += [v for v in o.values() if isinstance(v, (list, dict))]
        have.update(keys)
    say("[%s] %s" % (typ, "; ".join("%s %s" % (k, show(n)) for k, n in sorted(have.items())) or "no records"))

text = "\n".join(lines)
print(text)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w") as f:
    f.write(text + "\n")
print("saved to", OUT)
