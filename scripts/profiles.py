"""Professor profiles and card proposals from history.json (see history.py).

Outputs: professor_profiles.xlsx (for people to review) and card_baseline.json (for the app/agent),
every proposal pending, with its evidence and confidence.
"""
import json, statistics, sys
from collections import Counter, defaultdict
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HIST, XLSX_OUT, JSON_OUT = sys.argv[1], sys.argv[2], sys.argv[3]
d = json.load(open(HIST))
TERMS, NAMES, HELD_OUT = d["terms"], d["names"], d.get("held_out", [])
PROJECT = {"EECE 501", "EECE 502"}       # final-year project: one coordinator listed on every section
SHARE, MIN_N, HIGH_N, HIGH_SHARE = 0.80, 4, 8, 0.90

# keep: lectures (all sources), lab courses only from the department's sheets; drop project courses
recs = [r for r in d["records"] if r["course"] not in PROJECT
        and (r["kind"] == "lecture" or r["source"] == "department")]
dropped_project = sum(1 for r in d["records"] if r["course"] in PROJECT)
dropped_labs = sum(1 for r in d["records"] if r["kind"] == "lab_course" and r["source"] == "registrar")


def pattern(r):
    return "+".join(m["days"] for m in r["meetings"])


def start(r):
    return min(m["start"] for m in r["meetings"])


def bucket(t):
    return "morning (before 12:00)" if t < "12:00" else ("midday (12:00-14:59)" if t < "15:00" else "late (15:00+)")


by = defaultdict(list)
for r in recs:
    by[r["instructor_key"]].append(r)

profiles, proposals, course_rows, baseline = [], [], [], []
for k, rs in sorted(by.items(), key=lambda kv: NAMES[kv[0]].lower()):
    name = NAMES[k]
    lec = [r for r in rs if r["kind"] == "lecture"]
    labs = [r for r in rs if r["kind"] == "lab_course"]
    per_term = Counter(r["term"] for r in lec)
    active = [t for t in TERMS if per_term.get(t)]
    load = statistics.median(per_term[t] for t in active) if active else 0
    pats = Counter(pattern(r) for r in lec)
    buckets = Counter(bucket(start(r)) for r in lec)
    courses = Counter(r["course"] for r in rs)
    last_term = {c: max((r for r in rs if r["course"] == c), key=lambda r: TERMS.index(r["term"]))["term"] for c in courses}
    n = len(lec)
    top_pat, top_pat_n = (pats.most_common(1)[0] if pats else ("", 0))
    morning, afternoon = buckets.get("morning (before 12:00)", 0), n - buckets.get("morning (before 12:00)", 0)

    fields, frm, evidence, conf = {}, {}, {}, {}

    def conf_of(share, cnt):
        return "high" if cnt >= HIGH_N and share >= HIGH_SHARE else "medium"

    # can teach: every lecture course and (department-recorded) lab course taught in these terms
    fields["can_teach"] = sorted(courses)
    frm["can_teach"] = "history"
    evidence["can_teach"] = "; ".join(f"{c}: {courses[c]} section(s), last {last_term[c]}" for c in sorted(courses))
    conf["can_teach"] = "high"

    # one soft preference: the strongest of day pattern / time of day, if it clears the bar
    cands = []
    if n >= MIN_N and top_pat in ("MWF", "TR", "MW") and top_pat_n / n >= SHARE:
        cands.append((top_pat_n / n, {"kind": "days", "days": [top_pat], "weight": 3},
                      f"{top_pat_n} of {n} lecture sections on {top_pat}"))
    if n >= MIN_N and morning / n >= SHARE:
        cands.append((morning / n, {"kind": "mornings", "weight": 3}, f"{morning} of {n} lecture sections start before 12:00"))
    if n >= MIN_N and afternoon / n >= SHARE:
        cands.append((afternoon / n, {"kind": "afternoons", "weight": 3}, f"{afternoon} of {n} lecture sections start at 12:00 or later"))
    cands.sort(key=lambda c: -c[0])
    if cands:
        share, pref, why = cands[0]
        fields["preference"], frm["preference"] = pref, "history"
        evidence["preference"] = why + (f" (also: {cands[1][2]})" if len(cands) > 1 else "")
        conf["preference"] = conf_of(share, n)

    profiles.append([name, len(active), ", ".join(active), n, len(labs), load,
                     ", ".join(f"{p} {c}" for p, c in pats.most_common()),
                     morning, buckets.get("midday (12:00-14:59)", 0), buckets.get("late (15:00+)", 0),
                     min((start(r) for r in lec), default=""), max((m["end"] for r in lec for m in r["meetings"]), default=""),
                     len(courses)])
    for f in ("can_teach", "preference"):
        if f in fields:
            v = fields[f]
            shown = ", ".join(v) if f == "can_teach" else (
                f"prefers {v['days'][0]}" if v["kind"] == "days" else f"prefers {v['kind']}")
            proposals.append([name, f, shown, evidence[f], conf[f], "pending"])
    proposals.append([name, "observed_load", f"{load:g} lecture section(s) per active term",
                      "median over active fall/spring terms (" + ", ".join(f"{t}: {per_term[t]}" for t in active) + ")",
                      "info", "not a rule: compare with the rank's required load"])
    for c in sorted(courses):
        row = [name, c, "lab course" if c.endswith("L") else "lecture"] + [sum(1 for r in rs if r["course"] == c and r["term"] == t) or None for t in TERMS]
        course_rows.append(row)
    last, _, first = name.partition(",")
    baseline.append({"name": name, "last": last.strip(), "first": first.strip(),
                     "fields": fields, "from": frm, "status": "pending", "evidence": evidence, "confidence": conf,
                     "observed_load": load, "lecture_sections": n, "lab_course_sections": len(labs),
                     "terms_active": active})

# ---------------- workbook
F, H = "Arial", Font(name="Arial", bold=True, color="FFFFFF")
FILL = PatternFill("solid", fgColor="1F4E78")
wb = Workbook()


def sheet(title, header, rows, widths, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(header)
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font, c.fill, c.alignment = H, FILL, Alignment(wrap_text=True, vertical="center")
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.font = Font(name=F)
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    return ws


sheet("Proposals", ["Professor", "Card field", "Proposed value", "Evidence", "Confidence", "Status"],
      proposals, [26, 14, 46, 70, 11, 30], first=True)
sheet("Profiles", ["Professor", "Terms active", "Which terms", "Lecture sections", "Lab-course sections (Fall 2026-27)",
                   "Median lectures per term", "Day patterns (sections)", "Start before 12:00", "Start 12:00-14:59",
                   "Start 15:00+", "Earliest start", "Latest end", "Courses"],
      profiles, [26, 8, 40, 10, 12, 10, 34, 10, 10, 10, 9, 9, 9])
sheet("Courses", ["Professor", "Course", "Kind"] + [f"{t} sections" for t in TERMS], course_rows,
      [26, 12, 11] + [11] * len(TERMS))
method = [
    ["Source", "Registrar exports (web) for " + ", ".join(TERMS) + "; the department's own sheet for Fall 2026-27 (its lecturers override the registrar's)."],
    ["Who taught", "Lecture instructor only. For 2026-27 the department's sheet decides; earlier terms use the registrar's primary instructor, which matched the department on 228 of 231 lecture sections in 2026-27."],
    ["Lab courses", "Counted only from the department's sheet (Fall 2026-27): the registrar lists a coordinator, who differed from the real lab instructor on 54 of 72 sections. "
                    f"{dropped_labs} registrar lab-course sections were left out."],
    ["Left out", f"EECE 501 / 502 (final-year project: one coordinator on all {dropped_project} sections); summer terms; recitations, labs inside lecture courses and active-learning sessions."],
    ["Cross-lists", "Two codes at the same time with the same instructor (e.g. 455/632) count as one section, under the lower code."],
    ["Can teach", "Every course the person taught in these terms (all within the last 3 years), all pending."],
    ["Preference", f"Proposed only with at least {MIN_N} lecture sections and {int(SHARE*100)}%+ of them on one day pattern (MWF, TR or MW) or one time of day (before / from 12:00). "
                   f"Only the strongest one is proposed (the card holds one preference). Confidence high = at least {HIGH_N} sections and {int(HIGH_SHARE*100)}%+, else medium. Always soft (weight 3), never a hard rule."],
    ["Caution", "History shows what the department assigned, not what the professor asked for. Every proposal waits for a person; the department's newer preferences replace them."],
    ["Observed load", "Median lecture sections per active fall/spring term. Information for the target load, never a maximum."],
    ["Held out", (", ".join(HELD_OUT) + ": not used, kept as the reference to test against.") if HELD_OUT else "none"],
    ["Generated", date.today().isoformat()],
]
sheet("Method", ["Item", "How"], method, [16, 120])
wb.save(XLSX_OUT)

json.dump({"generated": date.today().isoformat(), "source": "history of fall/spring terms " + TERMS[0] + " to " + TERMS[-1],
           "terms": TERMS, "held_out": HELD_OUT, "method": {m[0]: m[1] for m in method}, "professors": baseline}, open(JSON_OUT, "w"), indent=1)
print(json.dumps({"professors": len(baseline), "with_preference": sum("preference" in b["fields"] for b in baseline),
                  "high": sum(b["confidence"].get("preference") == "high" for b in baseline),
                  "dropped_project": dropped_project, "dropped_registrar_labs": dropped_labs}))
