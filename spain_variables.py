"""Spain (GLUCO_CGM): every variable name, by folder and file type, plus survey columns in detail.

- Data folders (Garmin api/sdk, BYOD, analytics, any others): file types (digits hidden), people and files
  per type, and the variable names inside (json key paths from a few sample files, csv headers)
- Survey tables (Survey/_csv): every column with its data dictionary entry (form, label, type, choices),
  how many answered, and answer counts for coded questions

Names and aggregates only: counts under 5 print as "<5", no free text, identifier-like columns not read,
medians only for 10+. Writes ~/spain_variables/ (summary.txt, survey_variables.csv, data_variables.csv).
Run in the TRE: python3 spain_variables.py   (SPAIN_SDK_WALK=0 skips listing every SDK file, which takes a few minutes)
"""
import os, re, csv, collections
from common import show, summ, header, missing, day, read_csv, load_json
import spain_common as sc

OUT = os.path.expanduser("~/spain_variables")
SAMPLES = 3               # files opened per file type
MAX_TYPES = 150           # file types shown per folder (most files first); a safety stop if names do not collapse
MAX_BYTES = 100 * 2 ** 20  # skip sample files bigger than this
MAX_LEVELS = 12           # answer counts shown for columns with up to this many distinct answers
ID_LIKE = re.compile(r"mrn|name|email|phone|mobile|address|postcode|zip|birth|dob|nhs|uuid|ip_?addr|(^|[\s_])id$|participant.?id|record.?id|subject", re.I)
PERSON = re.compile(r"^[A-Za-z]{1,5}[-_]?\d+$")
SDK_WALK = os.environ.get("SPAIN_SDK_WALK", "1") != "0"
lines = []


def mask(name):
    """Digits hidden (IDs, dates, timestamps), except short runs after a letter (spo2, hrv5). UUIDs and hex IDs hidden whole."""
    name = re.sub(r"(?<![A-Za-z])(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?![a-z])", "<mon>", str(name))
    name = re.sub(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", "#", name)
    name = re.sub(r"(?<![A-Za-z0-9])(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{4,}(?![A-Za-z0-9])", "#", name)
    return re.sub(r"(?<![A-Za-z])\d+|\d{3,}", "#", name)


def out(s=""):
    print(s)
    lines.append(s)


def kind(v):
    return {bool: "bool", int: "number", float: "number", str: "text", type(None): "null"}.get(type(v), type(v).__name__)


def key_paths(obj, prefix="", found=None, depth=0):
    """Variable names in a json object as paths (a.b[].c); numeric keys (time offsets) shown as {#}."""
    found = {} if found is None else found
    if depth > 8:
        return found
    if isinstance(obj, dict):
        for k, v in obj.items():
            k = "{#}" if str(k).lstrip("-").replace(".", "").isdigit() else str(k)
            key_paths(v, prefix + ("." if prefix else "") + k, found, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:3]:
            key_paths(item, prefix + "[]", found, depth + 1)
    else:
        found.setdefault(prefix or "(value)", set()).add(kind(obj))
    return found


def file_vars(path):
    if os.path.getsize(path) > MAX_BYTES:
        return {"(file too big to sample)": {"-"}}
    if path.endswith(".csv"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            return {c: {"column"} for c in next(csv.reader(f), [])}
    obj = sc.unwrap(load_json(path))
    return key_paths(obj) if obj is not None else {"(not json)": {"-"}}


def data_folder(top, rows):
    """Walk one top-level folder: file types (digits hidden) with people (first-level folders) and files."""
    base = os.path.join(sc.ROOT, top)
    people, files, samples, closed = collections.defaultdict(set), collections.Counter(), collections.defaultdict(list), set()
    for root, dirs, fs in os.walk(base, onerror=lambda e: closed.add(e.filename)):
        rel = os.path.relpath(root, base)
        parts = [] if rel == "." else rel.split(os.sep)
        if top == "Survey" and parts[:1] == ["_csv"]:
            continue
        if not SDK_WALK and len(parts) > 1 and parts[1] in sc.SDK_DIRS:
            dirs[:] = []
            continue
        # person = first folder named like sa-337 / LDN-1001 (BYOD has a container folder above them)
        who = next((i for i, p in enumerate(parts) if PERSON.match(p)), None)
        where = "/".join(mask(p) for i, p in enumerate(parts) if i != who and (who is not None or i > 0))
        for f in fs:
            t = (where + "/" if where else "") + mask(f)
            if who is not None:
                people[t].add(parts[who])
            files[t] += 1
            if len(samples[t]) < SAMPLES and (f.endswith(".json") or f.endswith(".csv")):
                samples[t].append(os.path.join(root, f))
    header("%s: %d file types%s" % (top, len(files), ", %s folders did not open" % show(len(closed)) if closed else ""))
    lines.append("\n== %s" % top)
    shown = sorted(t for t, _ in files.most_common(MAX_TYPES))
    if len(files) > MAX_TYPES:
        out("  (showing the %d file types with most files; %d more not shown: file names probably hold IDs not hidden)" % (MAX_TYPES, len(files) - MAX_TYPES))
    for t in shown:
        np = show(len(people[t])) if people[t] else "-"
        out("  %s: people %s | files %s" % (t, np, show(files[t])))
        found = {}
        for p in samples[t]:
            try:
                for k, ks in file_vars(p).items():
                    found.setdefault(k, set()).update(ks)
            except (OSError, ValueError) as e:
                found.setdefault("(could not read: %s)" % type(e).__name__, set())
        for k in sorted(found):
            rows.append([top, t, np, show(files[t]), k, "/".join(sorted(found[k]))])
        if found:
            out("    " + ", ".join(sorted(found))[:3000])


def dictionary():
    """Variable name -> (form, label, field type, choices), from every *dictionary*.csv in Survey/_csv."""
    entries = {}
    for f in sorted(os.listdir(sc.CSV_DIR)):
        if not (f.endswith(".csv") and re.search(r"dictionary", f, re.I)):
            continue
        drows = read_csv(os.path.join(sc.CSV_DIR, f))
        cols = list(drows[0]) if drows else []
        pick = lambda pat, bad="^$": next((c for c in cols if re.search(pat, c, re.I) and not re.search(bad, c, re.I)), None)
        name = pick(r"variable|field.?name") or (cols[0] if cols else None)
        form, label = pick(r"form|instrument|section|survey"), pick(r"label|question|text|description", r"name")
        ftype, choices = pick(r"type"), pick(r"choice|option|answer|calculation|values")
        for r in drows:
            v = (r.get(name) or "").strip()
            if v and v not in entries:
                g = lambda c: " ".join(str(r.get(c) or "").split())[:300] if c else ""
                entries[v] = (g(form), g(label), g(ftype), g(choices), f)
    return entries


def describe(col, vals):
    """How a survey column is answered: type, answered, and answer counts or median. No free text, no IDs."""
    vals = [str(v).strip() for v in vals if not missing(v)]
    if not vals:
        return "empty", ""
    if ID_LIKE.search(col):
        return "identifier-like (values not read)", ""
    nums = []
    for v in vals:
        try:
            nums.append(float(v))
        except ValueError:
            break
    counts = collections.Counter(vals)
    if len(nums) == len(vals):
        if len(counts) <= MAX_LEVELS:
            # only answers given by 5+ people are named: a rare answer (e.g. one blood level) is one person's value
            levels = sorted(((k, n) for k, n in counts.items() if n >= 5), key=lambda kv: float(kv[0]))
            rest = len(vals) - sum(n for _, n in levels)
            return "number (coded)", "; ".join("%s: %d" % kv for kv in levels) + ("; other answers: %s" % show(rest) if rest else "")
        return "number", summ(nums)
    if sum(day(v) is not None for v in vals) == len(vals):
        return "date", ""
    if len(counts) <= MAX_LEVELS:
        big = [(k, n) for k, n in counts.most_common() if n >= 5]
        rest = len(vals) - sum(n for _, n in big)
        return "text (categories)", "; ".join("%s: %d" % (k[:40], n) for k, n in big) + ("; other answers: %s" % show(rest) if rest else "")
    return "text (free, %s distinct; not shown)" % show(len(counts)), ""


def surveys(rows):
    header("Survey tables (Survey/_csv)")
    lines.append("\n== Survey tables (Survey/_csv)")
    try:
        entries = dictionary()
    except OSError as e:
        entries = {}
        out("  dictionary not readable: %s" % type(e).__name__)
    out("  dictionary entries: %d" % len(entries))
    in_tables = set()
    for f in sorted(os.listdir(sc.CSV_DIR)):
        if not f.endswith(".csv") or re.search(r"dictionary", f, re.I):
            continue
        try:
            data = read_csv(os.path.join(sc.CSV_DIR, f))
        except OSError as e:
            out("  %s: not readable (%s)" % (f, type(e).__name__))
            continue
        cols = list(data[0]) if data else []
        out("\n  %s: rows %s | columns %d" % (f, show(len(data)), len(cols)))
        for c in cols:
            in_tables.add(c)
            typ, detail = describe(c, [r.get(c) for r in data])
            form, label, ftype, choices, _ = entries.get(c, ("", "", "", "", ""))
            n = sum(not missing(r.get(c)) for r in data)
            rows.append([f, c, form, label, ftype, choices, show(n), typ, detail])
            out("    %s | %s | answered %s | %s%s" % (c, label[:80] or "(no label)", show(n), typ, " | " + detail[:200] if detail else ""))
    unused = sorted(set(entries) - in_tables)
    out("\n  dictionary variables not found as a column (%d): %s" % (len(unused), ", ".join(unused)[:3000]))


def save(name, head, rows):
    with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)


os.makedirs(OUT, exist_ok=True)
out("Spain (GLUCO_CGM) variables under %s. Names and aggregates only (<5 hidden)." % sc.ROOT)
data_rows, survey_rows = [], []
for top in sorted(os.listdir(sc.ROOT)):
    fp = os.path.join(sc.ROOT, top)
    if not os.path.isdir(fp):
        continue
    try:
        os.listdir(fp)
    except OSError as e:
        out("\n== %s: does not open (%s)" % (top, type(e).__name__))
        continue
    data_folder(top, data_rows)
try:
    surveys(survey_rows)
except OSError as e:
    out("survey folder not readable: %s" % type(e).__name__)
save("data_variables.csv", ["folder", "file type", "people", "files", "variable", "value type"], data_rows)
save("survey_variables.csv", ["table", "column", "form", "label", "field type", "choices", "answered", "answer type", "answers"], survey_rows)
with open(os.path.join(OUT, "summary.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
print("\nsaved to", OUT)
