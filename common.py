"""Shared helpers for the BLOOM exploratory scripts.

All scripts only read the data and only print: no files are written anywhere.
In results scripts, counts under 5 print as "<5", and medians/IQRs are only printed for
groups of 10 or more (an IQR over 5-9 people sits close to individual values).
"""
import os, re, csv, json
from datetime import datetime

ROOT = os.environ.get("BLOOM_ROOT", "/dataset/BLOOM")
BYOD = os.path.join(ROOT, "BLOOM_BYOD", "BLOOM")
CSV_DIR = os.path.join(ROOT, "Survey", "_csv")
STUDY = os.path.join(CSV_DIR, "study-data.csv")
T1_PART = os.path.join(CSV_DIR, "T1 Survey Questionnaire.csv")
T1_PARTNER = os.path.join(CSV_DIR, "T1 Survey Questionnaire - Partner.csv")
MIN_N = 5        # counts under this print as "<5"
MIN_SUMMARY = 10 # medians and IQRs only for groups this size or larger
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
    if len(vals) < MIN_SUMMARY:
        return "n " + show(len(vals)) + (" (summary needs 10+)" if len(vals) >= MIN_N else "")
    return "n %d, median %.*f (IQR %.*f to %.*f)" % (
        len(vals), nd, pct(vals, .5), nd, pct(vals, .25), nd, pct(vals, .75))


def header(title):
    print("\n== " + title)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        bad_files[0] += 1
        return None
    if isinstance(obj, str):  # json saved as a json string
        try:
            obj = json.loads(obj)
        except ValueError:
            pass
    return obj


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
        return [obj]
    return []


def shape(obj):
    """Structure of a parsed json file: key names only, no values, no counts."""
    if isinstance(obj, list):
        first = next((r for r in obj if isinstance(r, dict)), None)
        return "list; item keys: " + (", ".join(first.keys()) if first else "(no dict items)")
    if isinstance(obj, dict):
        parts = []
        for k, v in obj.items():
            if isinstance(v, list):
                inner = next((r for r in v if isinstance(r, dict)), None)
                parts.append("%s[list of dicts: %s]" % (k, ", ".join(inner.keys())) if inner else "%s[list]" % k)
            elif isinstance(v, dict):
                ks = list(v.keys())
                parts.append("%s{numeric keys}" % k if ks and all(str(x).lstrip("-").isdigit() for x in ks) else "%s{%s}" % (k, ", ".join(ks[:20])))
            else:
                parts.append(k)
        return "dict: " + "; ".join(parts)
    return type(obj).__name__


def renamed(path):
    """Survey/_csv names changed on 6 Dec ("T1 Survey Questionnaire - Partner.csv" -> "T1_Survey_Questionnaire_Partner.csv")."""
    if os.path.exists(path):
        return path
    d, b = os.path.split(path)
    return os.path.join(d, re.sub(r"[ -]", "_", b.replace(" - ", "_")))


def read_csv(path):
    with open(renamed(path), newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def missing(v):
    return v is None or str(v).strip() in ("", "NA", "N/A", "nan", "None")


def mask(name):
    """Text with digit runs hidden (IDs, timestamps)."""
    return re.sub(r"\d+", "#", str(name))


def subdirs(path):
    return sorted(d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d)))


def day(s):
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(str(s).strip()[:10], f).date()
        except ValueError:
            pass
    return None


def id_keys(s):  # two ways to compare IDs: letters+digits, digits only
    s = str(s or "")
    return re.sub(r"[^0-9A-Za-z]", "", s).upper(), re.sub(r"\D", "", s)


def folder_index(folders):
    return ({id_keys(p)[0]: p for p in folders}, {id_keys(p)[1]: p for p in folders if id_keys(p)[1]})


def link_table(rows, index):
    """Column whose values match the phone folder names. Returns (column, key type, {folder: row})."""
    best = (0, None, None)
    for c in (rows[0] if rows else []):
        if "mrn" in c.lower():
            continue
        for k in (0, 1):
            n = len({id_keys(r[c])[k] for r in rows} & index[k].keys())
            if n > best[0]:
                best = (n, c, k)
    _, c, k = best
    if not c:
        return None, None, {}
    return c, k, {index[k][id_keys(r[c])[k]]: r for r in rows if id_keys(r[c])[k] in index[k]}


def date_col(rows):
    """Survey completion date if present, else the date-like column with the most parseable dates."""
    if rows and "Completed At" in rows[0]:
        return "Completed At"
    cands = [c for c in (rows[0] if rows else []) if re.search(r"date|completed|submitted|created|time", c, re.I)]
    scored = sorted(((sum(day(r[c]) is not None for r in rows), c) for c in cands), reverse=True)
    return scored[0][1] if scored and scored[0][0] else None
