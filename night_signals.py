"""Night-time signals in phone-only users' data: is there anything besides movement that marks bedtime/wake?

1. Every health-app data type phone-only users share: people, records, and how many records fall at
   night (00:00-06:00). A type with night records (e.g. headphone audio, mindful sessions) could mark
   when the phone was in use at night.
2. Mahalo app-use logs (APP_Analytics): event names (5+ people only), people linked to health-app
   folders, events per person, and the share of events at night. Last/first app use each day could
   narrow the phone rest window.

Prints aggregates only; writes nothing. Run in the TRE: python3 night_signals.py (takes a few minutes)
"""
import os, io, collections, contextlib
from common import ROOT, BYOD, show, summ, header, subdirs, load_json, folder_index, id_keys, bad_files

with contextlib.redirect_stdout(io.StringIO()):
    import device_mix as dm
from byod_sleep_eda import ts

NIGHT = range(0, 6)


def show0(n):
    return "0" if n == 0 else show(n)


def start_of(r):
    v = r.get("startDate") or r.get("startTime") or r.get("time")
    try:
        return ts(v)
    except (TypeError, ValueError):
        return None


phone_only = sorted(p for p, _, why in dm.rows if not why)
people, recs, night = collections.defaultdict(set), collections.Counter(), collections.Counter()
night_people = collections.defaultdict(set)
for p in phone_only:
    for d in subdirs(os.path.join(BYOD, p)):
        for f in os.listdir(os.path.join(BYOD, p, d)):
            t = os.path.splitext(f)[0]
            obj = load_json(os.path.join(BYOD, p, d, f))
            rs = obj.get("records", []) if isinstance(obj, dict) else []
            people[t].add(p)
            for r in rs:
                if not isinstance(r, dict):
                    continue
                recs[t] += 1
                s = start_of(r)
                if s and s.hour in NIGHT:
                    night[t] += 1
                    night_people[t].add(p)

header("1. Data types shared by phone-only users (%s people)" % show0(len(phone_only)))
print("  %-42s %7s %9s %8s %12s" % ("type", "people", "records", "night %", "people w/ night"))
for t in sorted(people, key=lambda k: -len(people[k])):
    print("  %-42s %7s %9s %7s%% %12s" % (t[:42], show0(len(people[t])), show0(recs[t]),
                                         round(100 * night[t] / recs[t]) if recs[t] else 0, show0(len(night_people[t]))))

header("2. Mahalo app-use logs (APP_Analytics)")
base = os.path.join(ROOT, "APP_Analytics")
files = sorted(os.path.join(d, f) for d, _, fs in os.walk(base) for f in fs if f.endswith(".json"))
index = folder_index(subdirs(BYOD))
names, ev_people = collections.defaultdict(set), collections.defaultdict(list)
for fp in files:
    obj = load_json(fp)
    for e in obj if isinstance(obj, list) else []:
        if not isinstance(e, dict):
            continue
        pid = str(e.get("participant_id") or e.get("subject_id") or "")
        names[str(e.get("name"))].add(pid)
        try:
            ev_people[pid].append(ts(e.get("client_timestamp") or e.get("created_at")))
        except (TypeError, ValueError):
            pass
linked = {pid for pid in ev_people if id_keys(pid)[0] in index[0] or (id_keys(pid)[1] and id_keys(pid)[1] in index[1])}
po = set(phone_only)
linked_po = {pid for pid in linked if index[0].get(id_keys(pid)[0]) in po or index[1].get(id_keys(pid)[1]) in po}
print("  files %d | people with events %s | linked to a health-app folder %s | of those phone-only users %s" % (
    len(files), show0(len(ev_people)), show0(len(linked)), show0(len(linked_po))))
print("  events per person: %s" % summ([len(v) for v in ev_people.values()], 0))
print("  days with any event per person: %s" % summ([len({t.date() for t in v}) for v in ev_people.values()], 0))
all_t = [t for v in ev_people.values() for t in v]
print("  events at night (00-06): %d%% | by hour: %s" % (
    round(100 * sum(t.hour in NIGHT for t in all_t) / len(all_t)) if all_t else 0,
    " ".join("%02d:%d%%" % (h, round(100 * sum(t.hour == h for t in all_t) / len(all_t))) for h in range(24)) if all_t else "-"))
print("  event names with 5+ people:")
for n, ps in sorted(names.items(), key=lambda x: -len(x[1])):
    if len(ps) >= 5:
        print("    %-40s people %d" % (n[:40], len(ps)))
print("  + %d event names with under 5 people" % sum(len(ps) < 5 for ps in names.values()))

print("\nfiles that could not be read:", bad_files[0])
