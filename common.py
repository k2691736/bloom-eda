"""Shared helpers for the BLOOM exploratory scripts.

Every number printed is an aggregate. Counts under 5 print as "<5", and summaries
of fewer than 5 values print only the (suppressed) count.
Nothing is ever written under /dataset.
"""
import os, re, csv, json

ROOT = os.environ.get("BLOOM_ROOT", "/dataset/BLOOM")
WORK = os.path.expanduser(os.environ.get("BLOOM_WORK", "~/bloom_eda_work"))  # individual-level files: stay in the TRE
MIN_N = 5
bad_files = [0]


def show(n):
    return str(n) if n >= MIN_N else "<5"


def pct(s, p):  # s sorted
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def summ(vals, nd=1):
    vals = sorted(v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool))
    if len(vals) < MIN_N:
        return "n " + show(len(vals))
    return "n %d, median %.*f (IQR %.*f to %.*f)" % (
        len(vals), nd, pct(vals, .5), nd, pct(vals, .25), nd, pct(vals, .75))


def header(title):
    print("\n== " + title)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        bad_files[0] += 1
        return None


def records(obj):
    """List of record dicts from a Garmin push file, whatever its wrapping."""
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)]
    if isinstance(obj, dict):
        if "summaryId" in obj or "calendarDate" in obj:
            return [obj]
        for v in obj.values():
            if isinstance(v, list) and v and all(isinstance(r, dict) for r in v):
                return v
    return []


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def missing(v):
    return v is None or str(v).strip() in ("", "NA", "N/A", "nan", "None")


def mask(name):
    """File name with digit runs hidden (user IDs, timestamps)."""
    return re.sub(r"\d+", "#", name)


def subdirs(path):
    return sorted(d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d)))


def safe_work_dir():
    real = os.path.realpath(WORK)
    if real.startswith(os.path.realpath(ROOT)) or real.startswith("/dataset"):
        raise SystemExit("BLOOM_WORK must not be inside the dataset: " + real)
    os.makedirs(real, exist_ok=True)
    return real
