"""What the source fields of health-app sleep records hold, to fix the source categories in sleep_sources.py.

On 8 Dec almost all iPhone sleep records had no sourceId/sourceName, so every record fell into "other app".
This prints, for SleepAnalysis (iPhone) and SleepSession (Android):
- record keys and metadata keys (names only), with people counts
- values of the source fields (source_type, source, sourceName, device, dataOrigin), digits hidden, owner names ("X's iPhone") replaced by <name>,
  only values that 5+ people have (personal device names are one per person, so they stay hidden),
  with the record types (in bed / asleep / stages) under each value

Prints aggregates only; writes nothing. Run in the TRE: python3 sleep_source_fields.py
"""
import os, re, collections
from common import BYOD, show, header, subdirs, load_json, mask, bad_files

HK_VALUE = {0: "in bed", 1: "asleep unspecified", 2: "awake", 3: "core", 4: "deep", 5: "REM"}
FIELDS = ("source_type", "source", "sourceName", "sourceId", "device", "dataOrigin", "recordingMethod", "productType")


def flat(r):
    """Source-like fields from the record and its metadata (and metadata.device)."""
    md = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
    out = {}
    for where, d in (("", r), ("metadata.", md), ("metadata.device.", md.get("device") if isinstance(md.get("device"), dict) else {})):
        for k, v in d.items():
            if k in FIELDS or "source" in k.lower() or "device" in k.lower() or k.lower().startswith("hk"):
                if not isinstance(v, (dict, list)):
                    # "Sarah's iPhone" -> "<name>'s iphone": owner names never printed
                    out[where + k] = re.sub(r"^.*['\u2019]s\s", "<name>'s ", mask(v).strip().lower())
    return out


for kind in ("SleepAnalysis", "SleepSession"):
    keys, mdkeys = collections.defaultdict(set), collections.defaultdict(set)
    vals = collections.defaultdict(lambda: collections.defaultdict(set))       # field: value: people
    types = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))  # field: value: record type: records
    for p in subdirs(BYOD):
        for d in subdirs(os.path.join(BYOD, p)):
            fp = os.path.join(BYOD, p, d, kind + ".json")
            if not os.path.exists(fp):
                continue
            for r in (load_json(fp) or {}).get("records", []):
                if not isinstance(r, dict):
                    continue
                for k in r:
                    keys[k].add(p)
                if isinstance(r.get("metadata"), dict):
                    for k in r["metadata"]:
                        mdkeys[k].add(p)
                try:
                    t = HK_VALUE.get(int(r["value"]), "other") if "value" in r else "session"
                except (TypeError, ValueError):
                    t = "other"
                for f, v in flat(r).items():
                    vals[f][v].add(p)
                    types[f][v][t] += 1

    header("%s: record keys (people)" % kind)
    print("  " + ", ".join("%s %s" % (k, show(len(v))) for k, v in sorted(keys.items(), key=lambda x: -len(x[1]))))
    print("  metadata keys: " + (", ".join("%s %s" % (k, show(len(v))) for k, v in sorted(mdkeys.items(), key=lambda x: -len(x[1]))) or "none"))
    header("%s: source field values with 5+ people (digits as #)" % kind)
    for f in sorted(vals):
        big = {v: ps for v, ps in vals[f].items() if len(ps) >= 5}
        print("  [%s] %d distinct values; people with a value: %s" % (f, len(vals[f]), show(len(set().union(*vals[f].values())))))
        for v, ps in sorted(big.items(), key=lambda x: -len(x[1])):
            print("    %-40s people %3d | %s" % (v[:40] or "(empty)", len(ps), ", ".join("%s %s" % (t, show(n)) for t, n in types[f][v].most_common())))
        hidden = len(vals[f]) - len(big)
        if hidden:
            print("    + %d values with under 5 people each (not shown)" % hidden)

print("\nfiles that could not be read:", bad_files[0])
