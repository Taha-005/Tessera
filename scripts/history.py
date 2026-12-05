"""Per-professor teaching history from past fall/spring terms (lecture instructors only).

Sources:
- registrar CSVs (all terms): sections, meetings, times, primary instructor;
- department sheets (Fall/Spring 2026-27): the real lecture instructor, which overrides the registrar's primary.
Writes history.json: one record per taught lecture section (or lab-course section), cross-lists counted once.
"""
import csv, json, re, sys, unicodedata
from collections import defaultdict

import openpyxl

ZIP, XLSX, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
EXCLUDE = set(sys.argv[4].split(",")) if len(sys.argv) > 4 and sys.argv[4] else set()  # held-out terms
TERMS = [t for t in ["Fall 2024-25", "Spring 2024-25", "Fall 2025-26", "Spring 2025-26", "Fall 2026-27", "Spring 2026-27"] if t not in EXCLUDE]
DEPT_SHEET = {t: s for t, s in {"Fall 2026-27": "202710", "Spring 2026-27": "202720"}.items() if t in TERMS}
DAYS = "MTWRF"


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", s.lower().replace("-", " ")).strip()


KNOWN = {}  # (last, first) key -> "Last, First", from registrar names (always "Last, First")


def clean_name(s):
    s = re.sub(r"^[A-Z]{2}\d{5}:\s*", "", (s or "").strip())  # "AB12345: Last, First"
    s = re.split(r"\s*(?:&|/|;|\band\b)\s*", s)[0]             # two people in one cell: the first one
    s = re.sub(r"^(?:St|Dr|Prof)\.?\s+", "", s)                  # "St. Name", "Dr. Name"
    s = re.sub(r"\s+", " ", s).strip()
    if s and "," not in s:  # "First Last" or "Last First": pick the order that matches a known person
        w = s.split(" ")
        tries = [(" ".join(w[1:]), w[0]), (w[-1], " ".join(w[:-1])), (" ".join(w[:-1]), w[-1]), (w[0], " ".join(w[1:]))]
        for last, first in tries:
            k = (fold(last), fold(first).split(" ")[0])
            if k in KNOWN:
                return KNOWN[k]
        return f"{w[-1]}, {' '.join(w[:-1])}" if len(w) > 1 else s
    return s


def key(name):
    last, _, first = clean_name(name).partition(",")
    return (fold(last), fold(first).split(" ")[0] if fold(first) else "")


def hm(x):
    x = x.strip()
    return f"{int(x[:-2]):02d}:{x[-2:]}"


def minutes(a, b):
    return (int(b[:2]) * 60 + int(b[3:])) - (int(a[:2]) * 60 + int(a[3:]))


def kind(stype, days, mins, alone, start):  # same rule as core/registrar._kind
    if alone:
        return "lab" if stype == "Lab" else "lecture"
    if len(days) >= 2:
        return "lecture"
    if mins >= 150:
        return "lab"
    return "recitation" if mins < 100 or start >= "17:00" else "lab"


# ---- department sheets: CRN -> lecture instructor (2026-27)
def dept_instructors(term):
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    rows = list(wb[DEPT_SHEET[term]].iter_rows(values_only=True))
    hdr_i = next(i for i, r in enumerate(rows) if r and any(str(c or "").strip().startswith("CRN") for c in r))
    hdr = [str(c or "").strip() for c in rows[hdr_i]]
    col = lambda *names: next(i for i, h in enumerate(hdr) if h in names)
    c_crn, c_course, c_ins = col("CRNs", "CRN"), col("Course #"), col("Instructor")
    out = {}
    for r in rows[hdr_i + 1:]:
        crn, code, ins = str(r[c_crn] or "").strip(), str(r[c_course] or "").strip(), clean_name(str(r[c_ins] or ""))
        if not (crn.isdigit() and ins and code):
            continue
        if re.search(r"(\d)r\s*$|\bEL\b|\bAL\b|\blab\b|\bLab\b", code, re.I) and not re.search(r"\d+L\b", code):
            continue  # recitation / active-learning / lab-session rows: not the lecturer
        out.setdefault(crn, ins)
    return out


rows = [r for r in csv.DictReader(open(ZIP, encoding="utf-8-sig")) if r["term"] in TERMS and r["start"].strip()]
for r in csv.DictReader(open(ZIP, encoding="utf-8-sig")):
    for n in r["instructors"].split(";"):
        n = re.split(r"\s*&\s*", n.strip())[0]
        if "," in n:
            KNOWN[key(n)] = re.sub(r"\s+", " ", n).strip()
by_crn = defaultdict(list)
for r in rows:
    by_crn[(r["term"], r["crn"])].append(r)

dept = {t: dept_instructors(t) for t in DEPT_SHEET}
names = {}  # key -> "Last, First" as written (latest seen)
records, overridden = [], 0
for (term, crn), rs in by_crn.items():
    course = rs[0]["course"].strip()
    # merge rows with the same start/end into one meeting
    meet = defaultdict(lambda: {"days": set(), "room": ""})
    for r in rs:
        m = meet[(hm(r["start"]), hm(r["end"]))]
        m["days"] |= set(r["days"].strip())
        m["room"] = m["room"] or f'{r["building"]} {r["room"]}'.strip()
    meetings = []
    for (a, b), m in meet.items():
        d = "".join(x for x in DAYS if x in m["days"])
        meetings.append({"days": d, "start": a, "end": b, "minutes": minutes(a, b)})
    is_lab_course = course.endswith("L")
    lectures = [m for m in meetings
                if (is_lab_course or kind(rs[0]["schedule_type"], m["days"], m["minutes"], len(meetings) == 1, m["start"]) == "lecture")]
    if not lectures:
        continue
    ins = clean_name(rs[0]["primary_instructor"])
    src = "registrar"
    if term in dept and dept[term].get(crn):
        if key(dept[term][crn]) != key(ins):
            overridden += 1
        ins, src = dept[term][crn], "department"
    if not ins:
        continue
    names[key(ins)] = ins
    records.append({"term": term, "crn": crn, "course": course, "kind": "lab_course" if is_lab_course else "lecture",
                    "instructor_key": "|".join(key(ins)), "source": src,
                    "meetings": [{k: m[k] for k in ("days", "start", "end")} for m in lectures]})

# cross-lists: same instructor, term, days and start -> one teaching record (lowest code kept, others listed)
groups = defaultdict(list)
for rec in records:
    sig = (rec["term"], rec["instructor_key"], tuple((m["days"], m["start"]) for m in rec["meetings"]))
    groups[sig].append(rec)
merged = []
for g in groups.values():
    g.sort(key=lambda r: r["course"])
    keep = dict(g[0])
    keep["also"] = sorted({r["course"] for r in g[1:]} - {keep["course"]})
    keep["crns"] = sorted({r["crn"] for r in g})
    if len({r["course"] for r in g}) == 1 and len(g) > 1:  # same course, same time, several CRNs: separate sections
        for r in g:
            merged.append({**r, "also": [], "crns": [r["crn"]]})
        continue
    merged.append(keep)

json.dump({"terms": TERMS, "held_out": sorted(EXCLUDE), "names": {"|".join(k): v for k, v in names.items()}, "records": merged,
           "stats": {"sections_read": len(records), "after_cross_list_merge": len(merged),
                     "dept_overrides_differing_from_registrar": overridden}},
          open(OUT, "w"), indent=1)
print(json.dumps({"sections_read": len(records), "after_merge": len(merged), "people": len(names),
                  "dept_overrides_differing": overridden}))
