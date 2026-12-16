"""Spain (GLUCO_CGM): how many participants have each Garmin SDK signal (any file), out of all open folders.

File names only: no SDK file is opened. A person's listing stops as soon as all known signals are seen,
so only people missing a signal (most lack gyroscope) are listed in full.
Also counts open folders, folders with api/ and folders with an SDK folder (the 140 vs 146 question).
Aggregates only; counts under 5 print as "<5". Writes ~/spain_figs/sdk_presence.txt.
Run in the TRE: python3 sdk_presence.py
"""
import os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from common import show, subdirs
import spain_common as sc

OUT = os.path.join(os.path.expanduser("~"), "spain_figs")
os.makedirs(OUT, exist_ok=True)
WORKERS = 24  # the wait is the network drive, not CPU
SDK_SIG = re.compile(r"_([A-Za-z][A-Za-z0-9]*)\.json$")
SIGNALS = ["accelerometer", "actigraphy", "bbi", "enhancedBbi", "gyroscope", "heartRate", "respiration",
           "skinTemperature", "spo2", "steps", "stress", "wristStatus", "zeroCrossing"]


def json_files(d):
    """File names under d, folder by folder, without reading any file."""
    stack = [d]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.name.endswith(".json"):
                        yield e.name
        except OSError:
            continue


def one(person_dir):
    try:
        os.listdir(person_dir)
    except OSError:
        return None  # folder does not open
    has_api = os.path.isdir(os.path.join(person_dir, "api"))
    sdk_dirs = [os.path.join(person_dir, s) for s in sc.SDK_DIRS if os.path.isdir(os.path.join(person_dir, s))]
    seen, other = set(), False
    for d in sdk_dirs:
        for name in json_files(d):
            m = SDK_SIG.search(name)
            s = m.group(1) if m else None
            if s in SIGNALS:
                seen.add(s)
            else:
                other = True
            if len(seen) == len(SIGNALS) and other:
                break
        if len(seen) == len(SIGNALS) and other:
            break
    return has_api, bool(sdk_dirs), seen, other


base = sc.garmin_dir()
people = subdirs(base)
t0, done, results = time.time(), 0, []
with ThreadPoolExecutor(WORKERS) as ex:
    for r in ex.map(one, (os.path.join(base, p) for p in people)):
        results.append(r)
        done += 1
        if done % 10 == 0:
            sys.stderr.write("  %d of %d folders (%.0f s)\n" % (done, len(people), time.time() - t0))

open_ = [r for r in results if r is not None]
n = len(open_)
lines = ["Garmin SDK presence (file names only)",
         "participant folders: %s | open: %s | with api/: %s | with SDK folder: %s" % (
             show(len(people)), show(n), show(sum(r[0] for r in open_)), show(sum(r[1] for r in open_))),
         "", "%-16s %8s %8s" % ("signal", "people", "% open")]
for s in SIGNALS:
    k = sum(s in r[2] for r in open_)
    lines.append("%-16s %8s %8s" % (s, show(k), "%.0f%%" % (100 * k / n) if n and k >= 5 else "-"))
k = sum(r[3] for r in open_)
lines.append("%-16s %8s %8s" % ("other files", show(k), "%.0f%%" % (100 * k / n) if n and k >= 5 else "-"))
lines.append("\n(%.0f s)" % (time.time() - t0))
text = "\n".join(lines)
print(text)
with open(os.path.join(OUT, "sdk_presence.txt"), "w") as f:
    f.write(text + "\n")
print("saved to", os.path.join(OUT, "sdk_presence.txt"))
