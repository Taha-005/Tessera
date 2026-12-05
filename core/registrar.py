"""Registrar export (CSV, one row per meeting) -> v2 term + an import report. Plain code, no LLM.

Real times are only used to learn the STRUCTURE (which parts each section has, which sections share a
lecture, which courses are cross-listed, which slot patterns exist). The returned term has no times.

Steps (agreed with the department):
1. Skip courses with no timed row (thesis, exams, projects).
2. Join each section's rows that share start/end into one meeting (M + WF at 08:00 -> MWF).
3. Kind of each meeting: "Lab" rows -> lab; "Lecture" rows -> lecture; otherwise multi-day -> lecture,
   one day and >= 100 min -> lab, one day and shorter -> recitation. Lecture = taught by the section's
   primary instructor; labs and recitations are TA parts unless someone is named later.
4. Shared lecture = same course + same days/time + same primary instructor (room ignored).
   Shared TA part = same course + same days/time + same room (parallel labs in other rooms are separate).
5. Cross-listed = two course codes whose lectures are the same meetings (same days/time/room/primary):
   kept as ONE course with the second code in `also`.
6. Slot grid: AUB lecture grid + one kind per pattern found, each allowing the start times seen for that
   pattern anywhere in the export.
"""

from __future__ import annotations

import csv
import io
import unicodedata
from collections import Counter, defaultdict
from itertools import combinations

DAYS = "MTWRF"
AUB = {"lecture_MWF": ("MWF", 50, ["08:00", "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00",
                                   "16:00", "17:00"]),
       "lecture_TR": ("TR", 75, ["08:00", "09:30", "11:00", "12:30", "14:00", "15:30", "17:00"])}



# Department decisions on course format (2026-12-03): these courses never share a lecture or recitation
# between sections; one section = its own lecture + its own part, sized like last year's lecture (210: 36).
OWN_PARTS = {"EECE 210"}

def _hm(s: str) -> str:
    s = s.strip().replace(":", "")
    return f"{s[:-2].zfill(2)}:{s[-2:]}"


def _min(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return "".join(ch for ch in s.lower() if ch.isalnum())


def split_name(full: str) -> tuple[str, str]:
    """'Nassar, Karim' -> ('Nassar', 'Karim')."""
    last, _, first = (full or "").partition(",")
    return last.strip(), first.strip()


def person_key(last: str, first: str) -> tuple[str, str]:
    """Same person across files: last name ignoring case/accents/hyphens/spaces, and the first word of the
    first name ("Abou Samra, Ibrahim" = "Abou-Samra, Ibrahim"; "Kassab, Ali I" = "Kassab, Ali")."""
    words = (first or "").split()
    return _fold(last), _fold(words[0] if words else "")


def display_names(people: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Last name on screen; first initial added when two different people share a last name.
    Every spelling given gets an entry; spellings of the same person get the same name."""
    people = list(dict.fromkeys((a.strip(), b.strip()) for a, b in people if a and a.strip()))
    canon: dict[tuple[str, str], tuple[str, str]] = {}
    for p in people:
        canon.setdefault(person_key(*p), p)  # the first spelling seen is the one shown
    by_last = defaultdict(list)
    for key, p in canon.items():
        by_last[key[0]].append(p)
    shown = {}
    for group in by_last.values():
        for last, first in group:
            if len(group) == 1:
                shown[person_key(last, first)] = last
            else:
                initial = first[:1].upper()
                same_initial = sum(1 for _, f in group if f[:1].upper() == initial) > 1
                shown[person_key(last, first)] = f"{last} {first}" if same_initial else f"{last} {initial}."
    return {p: shown[person_key(*p)] for p in people}


def _kind(stype: str, days: str, minutes: int, alone: bool, start: str = "") -> str:
    """By the meeting's shape. The registrar's type is only trusted for a section with ONE meeting
    (EECE 380-4 is typed "Lecture" for both its MWF lecture and its 75-min evening session)."""
    if alone:
        return "lab" if stype == "Lab" else "lecture"
    if len(days) >= 2:
        return "lecture"
    if minutes >= 150:
        return "lab"
    # 1h45 single-day sessions: evening ones (17:00+, e.g. EECE 210 / 290) are recitations, others labs
    return "recitation" if minutes < 100 or start >= "17:00" else "lab"


def _slot_key(days: str, minutes: int) -> str:
    for name, (d, mins, _) in AUB.items():
        if days == d and minutes == mins:
            return name
    return f"{days}_{minutes}min" if len(days) >= 2 else f"day_{minutes}min"


REGISTRAR_COLUMNS = {"crn", "course", "section", "schedule_type", "primary_instructor", "days", "start", "end"}


def import_registrar(csv_text: str, faculty: list[tuple[str, str]] = (), pools: bool = False) -> tuple[dict, dict]:
    """pools=True (release 3): last year's teachers become each course's POOL (the solver decides who
    teaches which section) with last year's counts kept as a hint; lab-only courses get an EMPTY pool
    (their listed primary is a coordinator, not the person in the room). pools=False: v2 behaviour,
    each section keeps last year's teacher."""
    rows = list(csv.DictReader(io.StringIO(csv_text.lstrip("﻿"))))
    if not rows:
        raise ValueError("the file has no rows")
    missing = REGISTRAR_COLUMNS - set(rows[0])
    if missing:
        raise ValueError(f"not a registrar export: missing columns {sorted(missing)}")
    term_name = (rows[0].get("term") or "").strip()
    timed = [r for r in rows if r["start"].strip() and r["days"].strip()]
    skipped = sorted({r["course"] for r in rows} - {r["course"] for r in timed})

    # ---- 1-2. sections and their meetings (same-time rows joined)
    sec_info: dict[str, dict] = {}
    raw_meetings: dict[str, dict[tuple[str, str], dict]] = defaultdict(dict)
    joined = 0
    for r in timed:
        crn = r["crn"]
        sec_info.setdefault(crn, {"course": r["course"].strip(), "section": r["section"].strip(),
                                  "title": (r.get("title") or "").strip(),
                                  "primary": r["primary_instructor"].strip(),
                                  "cap": int(r["seat_cap"]) if (r.get("seat_cap") or "").strip().isdigit() else 0,
                                  "left": int(r["seats_left"]) if (r.get("seats_left") or "").strip().lstrip("-").isdigit() else None})
        key = (_hm(r["start"]), _hm(r["end"]))
        m = raw_meetings[crn].get(key)
        if m:
            joined += 1
            m["days"] = "".join(d for d in DAYS if d in m["days"] + r["days"])
            m["rooms"].add((r.get("building", ""), r.get("room", "")))
            m["types"].add(r["schedule_type"])
        else:
            raw_meetings[crn][key] = {"days": "".join(d for d in DAYS if d in r["days"]), "start": key[0],
                                      "end": key[1], "rooms": {(r.get("building", ""), r.get("room", ""))},
                                      "types": {r["schedule_type"]}}

    # kinds, ordered lecture first, numbered when a section has two of the same kind
    order = {"lecture": 0, "lab": 1, "recitation": 2}
    sec_parts: dict[str, list[dict]] = {}
    for crn, ms in raw_meetings.items():
        parts = []
        for m in ms.values():
            mins = _min(m["end"]) - _min(m["start"])
            stype = next(iter(m["types"])) if len(m["types"]) == 1 else "Multiple Sessions"
            parts.append({**m, "minutes": mins, "kind": _kind(stype, m["days"], mins, len(ms) == 1, m["start"]),
                          "slot": _slot_key(m["days"], mins)})
        parts.sort(key=lambda p: (order.get(p["kind"], 9), p["start"], p["days"]))
        seen = Counter()
        for p in parts:
            seen[p["kind"]] += 1
            p["name"] = p["kind"] if seen[p["kind"]] == 1 else f"{p['kind']} {seen[p['kind']]}"
        sec_parts[crn] = parts

    # ---- names
    people = [split_name(i["primary"]) for i in sec_info.values()] + [tuple(f) for f in faculty]
    shown = display_names(people)
    who = {i["primary"]: shown.get(split_name(i["primary"])) for i in sec_info.values()}

    # ---- 5. cross-listed: courses whose lectures are the same meetings
    lect_key = defaultdict(set)  # (days,start,end,rooms,primary) -> courses
    for crn, parts in sec_parts.items():
        for p in parts:
            if p["kind"] == "lecture":
                lect_key[(p["days"], p["start"], p["end"], frozenset(p["rooms"]), sec_info[crn]["primary"])].add(
                    sec_info[crn]["course"])
    pairs = Counter()
    for courses in lect_key.values():
        for a, b in combinations(sorted(courses), 2):
            pairs[(a, b)] += 1
    alias: dict[str, str] = {}
    cross = []
    for (a, b), n in sorted(pairs.items()):
        a, b = alias.get(a, a), alias.get(b, b)
        if a == b:
            continue
        alias[b] = a
        cross.append({"course": a, "also": b, "shared_meetings": n})

    # ---- group sections per course (cross-listed sections that duplicate a main section are dropped)
    by_course: dict[str, list[str]] = defaultdict(list)
    for crn, i in sec_info.items():
        by_course[i["course"]].append(crn)
    sig = lambda crn: tuple(sorted((p["days"], p["start"], p["end"]) for p in sec_parts[crn]))  # noqa: E731
    dropped_dupes, kept_extra = [], []
    for b, a in alias.items():
        main_sigs = {sig(c) for c in by_course[a]}
        for crn in by_course.pop(b, []):
            if sig(crn) in main_sigs:
                dropped_dupes.append(f"{b}-{sec_info[crn]['section']}")
            else:
                by_course[a].append(crn)
                kept_extra.append(f"{b}-{sec_info[crn]['section']} (kept as a section of {a})")

    # ---- slot kinds: starts seen for each pattern anywhere in the export
    starts: dict[str, set[str]] = defaultdict(set)
    used_by: dict[str, set[str]] = defaultdict(set)
    start_users: dict[tuple[str, str], set[str]] = defaultdict(set)
    for crn, parts in sec_parts.items():
        for p in parts:
            starts[p["slot"]].add(p["start"])
            used_by[p["slot"]].add(f"{sec_info[crn]['course']}-{sec_info[crn]['section']}")
            start_users[(p["slot"], p["start"])].add(f"{sec_info[crn]['course']}-{sec_info[crn]['section']}")
    rare_starts = [{"kind": k, "start": s, "used_by": sorted(u)} for (k, s), u in sorted(start_users.items())
                   if len(u) <= 2]
    slot_kinds = {}
    for name, (d, mins, base) in AUB.items():
        slot_kinds[name] = {"day_patterns": [d], "minutes": mins, "starts": sorted(set(base) | starts.get(name, set()))}
    for name in sorted(starts):
        if name in slot_kinds:
            continue
        days, mins = name.split("_")
        slot_kinds[name] = {"day_patterns": list(DAYS) if days == "day" else [days],
                            "minutes": int(mins.removesuffix("min")), "starts": sorted(starts[name])}

    # ---- courses
    courses, shared_report, mismatch, double_booked = [], [], [], []
    room_rule_groups = user_rule_groups = 0
    for cid in sorted(by_course):
        crns = sorted(by_course[cid], key=lambda c: int(sec_info[c]["section"]) if sec_info[c]["section"].isdigit()
                      else 999)
        sid = {c: f"{sec_info[c]['course']}-{sec_info[c]['section']}" for c in crns}  # extras keep their own code
        names = []
        for c in crns:
            for p in sec_parts[c]:
                if p["name"] not in names:
                    names.append(p["name"])
        names.sort(key=lambda n: (order.get(n.split()[0], 9), n))
        lacking = {sid[c]: [n for n in names if n not in {p["name"] for p in sec_parts[c]}] for c in crns}
        lacking = {k: v for k, v in lacking.items() if v}
        if lacking:
            mismatch.append({"course": cid, "sections_missing_parts": lacking})
        comps = []
        for n in names:
            kind = n.split()[0]
            mine = [(c, next(p for p in sec_parts[c] if p["name"] == n)) for c in crns
                    if any(p["name"] == n for p in sec_parts[c])]
            kinds_used = sorted({p["slot"] for _, p in mine})
            if kind == "lecture" and set(kinds_used) & set(AUB):
                kinds_used = sorted(set(kinds_used) | set(AUB))
            teacher = "section" if kind == "lecture" else "ta"
            # 4. shared meetings
            g_user, g_room = defaultdict(list), defaultdict(list)
            for c, p in mine:
                t = (p["days"], p["start"], p["end"])
                g_user[t + ((sec_info[c]["primary"],) if teacher == "section" else (frozenset(p["rooms"]),))].append(sid[c])
                g_room[t + (frozenset(p["rooms"]),)].append(sid[c])
            groups = [g for g in g_user.values()]
            comp = {"kind": kind, "name": n, "slot_kinds": kinds_used, "teacher": teacher}
            if kind in ("lab", "recitation"):  # default: the start times this part used last year
                comp["starts"] = sorted({p["start"] for _, p in mine})
                comp["last_starts"] = list(comp["starts"])
            if any(len(g) > 1 for g in groups):
                comp["groups"] = groups
            comps.append(comp)
            if teacher == "section":
                big_u = sorted(tuple(g) for g in g_user.values() if len(g) > 1)
                big_r = sorted(tuple(g) for g in g_room.values() if len(g) > 1)
                user_rule_groups += len(big_u)
                room_rule_groups += len(big_r)
                for g in sorted(set(big_u) ^ set(big_r)):
                    shared_report.append({"course": cid, "sections": list(g),
                                          "found_by": "same instructor (room ignored)" if g in big_u else "same room only"})
        title = sec_info[crns[0]]["title"]
        sections = []
        for c in crns:
            s = {"id": sid[c], "instructor": who[sec_info[c]["primary"]]}
            if sid[c] in lacking:
                s["parts"] = [n for n in names if n not in lacking[sid[c]]]
            sections.append(s)
        course = {"id": cid, "title": title, "components": comps, "sections": sections}
        caps = {sid[c]: sec_info[c]["cap"] for c in crns}
        if all(caps.values()):  # last year's seat caps: per section, and per meeting of each part
            mode = lambda xs: Counter(xs).most_common(1)[0][0]  # noqa: E731
            seats = {"section": mode(caps.values())}
            for cp in comps:
                grouped = {x for g in cp.get("groups", []) for x in g}
                units = cp.get("groups", []) + [[x] for x in caps if x not in grouped]
                seats[cp["name"]] = mode(sum(caps[x] for x in g if x in caps) for g in units)
            course["seats"] = seats
            left = [sec_info[c]["left"] for c in crns]
            if all(x is not None for x in left):  # last year's enrollment = seat cap - seats left, summed
                course["last_enrolled"] = sum(max(0, sec_info[c]["cap"] - sec_info[c]["left"]) for c in crns)
        if pools:
            last_year: dict[str, int] = {}
            for x in sections:
                if x.get("instructor"):
                    last_year[x["instructor"]] = last_year.get(x["instructor"], 0) + 1
                x.pop("instructor", None)
            lab_only = all(cp["teacher"] == "ta" for cp in comps)
            course["pool"] = [] if lab_only else sorted(last_year)
            course["last_year"] = last_year  # a hint for the screen, never a rule
        from core.planning import current
        course["last_counts"] = current(course)  # last year's sections and meetings per part, for comparison
        if cid in OWN_PARTS:  # department decision: each section has its own lecture and recitation (no sharing)
            size = (course.get("seats") or {}).get("lecture")
            for cp in comps:
                cp.pop("groups", None)
            if size:
                course["seats"] = {cp["name"]: size for cp in comps}
        also = [b for b, a in alias.items() if a == cid]
        if also:
            course["also"] = also
        courses.append(course)

        # double-booked primaries in the REAL schedule (lectures only; shared lecture counted once)
    real = defaultdict(set)  # instructor -> {(course, days, start, end)}
    for crn, parts in sec_parts.items():
        c = alias.get(sec_info[crn]["course"], sec_info[crn]["course"])
        for p in parts:
            if p["kind"] == "lecture":
                real[who[sec_info[crn]["primary"]]].add((c, p["days"], p["start"], p["end"]))
    for person, ms in sorted(real.items()):
        for a, b in combinations(sorted(ms), 2):
            if set(a[1]) & set(b[1]) and a[2] < b[3] and b[2] < a[3]:
                double_booked.append(f"{person}: {a[0]} {a[1]} {a[2]}-{a[3]} and {b[0]} {b[1]} {b[2]}-{b[3]}")

    rare = [{"kind": k, "pattern": f"{'/'.join(v['day_patterns'])} {v['minutes']} min",
             "used_by": sorted(used_by[k])} for k, v in slot_kinds.items() if k not in AUB and len(used_by[k]) <= 2]
    instructors = sorted(set(shown.values()))
    term = {"term": term_name, "slot_kinds": slot_kinds, "instructors": instructors, "courses": courses,
            "people": {name: {"last": last, "first": first} for (last, first), name in shown.items()}}
    n_sections = sum(len(c["sections"]) for c in courses)
    report = {
        "term": term_name, "courses": len(courses), "sections": n_sections,
        "skipped_no_time": skipped, "rows_joined": joined,
        "shared_lecture_groups": {"same_instructor_rule": user_rule_groups, "same_room_rule": room_rule_groups,
                                  "differences": shared_report},
        "cross_listed": cross, "cross_listed_duplicates_dropped": dropped_dupes, "cross_listed_extra": kept_extra,
        "slot_kinds": {k: {"pattern": f"{'/'.join(v['day_patterns'])} {v['minutes']} min",
                           "starts": v["starts"], "used_by_sections": len(used_by.get(k, ()))}
                       for k, v in slot_kinds.items()},
        "rare_kinds": rare, "rare_starts": rare_starts, "double_booked_in_real_schedule": double_booked,
        "sections_missing_parts": mismatch,
        "instructors": len(instructors), "not_in_faculty_list": sorted(
            {who[i["primary"]] for i in sec_info.values()
             if person_key(*split_name(i["primary"])) not in {person_key(*f) for f in faculty}}) if faculty else [],
    }
    return term, report


def read_groups(csv_text: str, season: str, known: set[str], mode: str = "every_section") -> tuple[list[dict], list[str]]:
    """The "take together" file -> no_clash_group constraints, one per distinct course set.

    Only rows of `season`; the same course set from several catalogue years is ONE group; courses not
    offered (not in `known`) are dropped and reported; a group left with < 2 EECE courses is skipped.
    Each constraint carries `basis` (CONFIRMED / PROPOSED) and a readable `source`.
    """
    sets: dict[frozenset, dict] = {}
    for row in csv.DictReader(io.StringIO(csv_text.lstrip("﻿"))):
        if (row.get("season") or "").strip().lower() != season.lower():
            continue
        courses = frozenset(c.strip() for c in (row.get("eece_courses") or "").split(";") if c.strip())
        g = sets.setdefault(courses, {"years": set(), "who": [], "basis": set()})
        g["years"].add((row.get("catalogue") or "").strip())
        who = f"{(row.get('program') or '').strip()} {(row.get('plan_term') or '').strip()}".strip()
        if who and who not in g["who"]:
            g["who"].append(who)
        g["basis"].add("CONFIRMED" if (row.get("basis") or "").upper().startswith("CONFIRMED") else "PROPOSED")
    out, notes = [], []
    for i, (courses, g) in enumerate(sorted(sets.items(), key=lambda kv: sorted(kv[0])), 1):
        basis = "CONFIRMED" if "CONFIRMED" in g["basis"] else "PROPOSED"
        source = f"catalogue {'/'.join(sorted(y for y in g['years'] if y))}, {'; '.join(g['who'])}, {basis}"
        offered = sorted(c for c in courses if c in known)
        missing = sorted(courses - set(offered))
        if missing:
            notes.append(f"{source}: not offered this term, dropped {', '.join(missing)}")
        if len(offered) < 2:
            notes.append(f"{source}: only {', '.join(offered) or 'no'} EECE course offered, nothing to keep apart: skipped")
            continue
        out.append({"id": f"G{i}", "type": "no_clash_group", "hard": True, "basis": basis,
                    "params": {"cohort_id": f"{'; '.join(g['who'])}", "course_ids": offered, "mode": mode},
                    "source": source})
    return out, notes
