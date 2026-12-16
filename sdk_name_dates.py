"""Spain (GLUCO_CGM): can the day of an SDK file come from its name (or saved time) instead of opening it?

For 6 open folders spread across the list, up to 40 files per signal (spread across each person's files):
- the file-name pattern (digits hidden)
- each long number in the name read as a time, vs the first timestamp inside the file: % same UTC day, median gap
- the file's saved time (mtime) vs the time inside: % same day, median lag (upload delay)
- read speed for the first 8 KB (to cost a cache), and name patterns of files that match no signal
Aggregates only (no IDs, digits hidden). Writes ~/spain_figs/sdk_name_dates.txt.
Run in the TRE: python3 sdk_name_dates.py
"""
import os, re, sys, time, collections
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from common import show, subdirs, load_json, mask
import spain_common as sc

OUT = os.path.join(os.path.expanduser("~"), "spain_figs")
os.makedirs(OUT, exist_ok=True)
PEOPLE, PER_SIGNAL, WORKERS = 6, 40, 24
SDK_SIG = re.compile(r"_([A-Za-z][A-Za-z0-9]*)\.json$")
LONG_NUM = re.compile(r"\d{10,19}")
FIRST_TIME = re.compile(r'\\?"(?:%s)\\?"\s*:\s*\\?"?([0-9][0-9T:.+\-Z ]*)' % "|".join(sc.TIME_KEYS))
SIGNALS = ["accelerometer", "actigraphy", "bbi", "enhancedBbi", "gyroscope", "heartRate", "respiration",
           "skinTemperature", "spo2", "steps", "stress", "wristStatus", "zeroCrossing"]


def json_files(d):
    stack = [d]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.name.endswith(".json"):
                        yield e.path
        except OSError:
            continue


def content_time(fp):
    try:
        with open(fp, encoding="utf-8", errors="ignore") as f:
            m = FIRST_TIME.search(f.read(8192))
    except OSError:
        return None
    t = sc.to_epoch(m.group(1).strip()) if m else None
    if t is None:
        for _, tk, recs in sc.series(sc.unwrap(load_json(fp)), "sdk"):
            t = sc.to_epoch(recs[0].get(tk))
            break
    return t


def day(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).date()


def one_file(fp):
    t0 = time.time()
    ct = content_time(fp)
    secs = time.time() - t0
    try:
        mt = os.stat(fp).st_mtime
    except OSError:
        mt = None
    names = [sc.to_epoch(n) for n in LONG_NUM.findall(os.path.basename(fp))]
    return ct, mt, names, secs


def med(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


base = sc.garmin_dir()
folders = []
for p in subdirs(base):
    d = os.path.join(base, p)
    sdk = [os.path.join(d, s) for s in sc.SDK_DIRS if os.path.isdir(os.path.join(d, s))]
    if sdk:
        folders.append(sdk)
step = max(1, len(folders) // PEOPLE)
chosen = folders[::step][:PEOPLE]

sample = collections.defaultdict(list)   # signal -> file paths
other_pat = collections.Counter()
people_with = collections.Counter()
t_list = time.time()
for sdk in chosen:
    by_sig = collections.defaultdict(list)
    for d in sdk:
        for fp in json_files(d):
            m = SDK_SIG.search(os.path.basename(fp))
            s = m.group(1) if m else None
            if s in SIGNALS:
                by_sig[s].append(fp)
            else:
                other_pat[mask(os.path.basename(fp))] += 1
    for s, fps in by_sig.items():
        fps.sort()
        k = max(1, len(fps) // PER_SIGNAL)
        sample[s] += fps[::k][:PER_SIGNAL]
        people_with[s] += 1
t_list = time.time() - t_list
sys.stderr.write("  listed %d folders (%.0f s), reading %d files\n" % (len(chosen), t_list, sum(map(len, sample.values()))))

t_read = time.time()
with ThreadPoolExecutor(WORKERS) as ex:
    res = {s: list(ex.map(one_file, fps)) for s, fps in sample.items()}
t_read = time.time() - t_read
n_read = sum(map(len, res.values()))

lines = ["Garmin SDK: file name and saved time vs time inside the file",
         "folders sampled: %s (of %s with an SDK folder) | files read: %d | listing %.0f s | reading %.0f s (%.0f files/s with %d workers)" % (
             show(len(chosen)), show(len(folders)), n_read, t_list, t_read, n_read / t_read if t_read else 0, WORKERS), ""]
for s in SIGNALS:
    if s not in res:
        continue
    rows = [r for r in res[s] if r[0] is not None]
    pat = collections.Counter(mask(os.path.basename(fp)) for fp in sample[s]).most_common(1)[0][0]
    lines.append("[%s] people %s | files %d | with inner time %d | name pattern: %s" % (s, show(people_with[s]), len(res[s]), len(rows), pat))
    npos = max((len(r[2]) for r in rows), default=0)
    for i in range(npos):
        pairs = [(r[2][i], r[0]) for r in rows if len(r[2]) > i and r[2][i] and r[2][i] > 1e9]
        if not pairs:
            lines.append("    name number %d: not a time" % (i + 1))
            continue
        same = sum(day(a) == day(b) for a, b in pairs)
        gap = med([abs(a - b) / 3600 for a, b in pairs])
        lines.append("    name number %d: same day %d%% | median gap %.1f h" % (i + 1, 100 * same / len(pairs), gap))
    mp = [(r[1], r[0]) for r in rows if r[1]]
    if mp:
        same = sum(day(a) == day(b) for a, b in mp)
        lag = med([(a - b) / 3600 for a, b in mp])
        lines.append("    saved time: same day %d%% | median lag %.1f h (saved minus inner)" % (100 * same / len(mp), lag))
    lines.append("    read time per file: median %.2f s" % (med([r[3] for r in res[s]]) or 0))
if other_pat:
    lines.append("\nfiles matching no signal (name pattern, files):")
    for p, n in other_pat.most_common(8):
        lines.append("  %s  %s" % (p, show(n)))
text = "\n".join(lines)
print(text)
with open(os.path.join(OUT, "sdk_name_dates.txt"), "w") as f:
    f.write(text + "\n")
print("saved to", os.path.join(OUT, "sdk_name_dates.txt"))
