"""Independent checker: re-checks a finished timetable against every HARD rule.

Written separately from translate.py on purpose (no shared rule code), so a bug
in the solver model shows up here instead of reaching the department.

`tt` maps each MEETING id to its chosen time; `who` maps each meeting to its chosen teacher (from a pool
or fixed; None = TA / no teacher). A one-part (v1) course has meeting id = section id.
"""

from __future__ import annotations

from itertools import combinations

from core.translate import allowed_starts, below, fits_a_window, in_bucket


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _overlap(a, b) -> bool:
    return any(d in b.days for d in a.days) and a.start < b.end and b.start < a.end


def _days_ok(days: str, patterns: list[str]) -> bool:
    return any(all(d in p for d in days) for p in patterns)


def _window_ok(t, p) -> bool:
    return not ((p.get("earliest") and t.start < _hm(p["earliest"]))
                or (p.get("latest") and t.end > _hm(p["latest"])))


def _codes(term) -> dict[str, str]:
    """Course code (own or cross-listed) -> course id, read straight from the raw term."""
    out = {}
    for c in term.raw["courses"]:
        out[c["id"]] = c["id"]
        for code in c.get("also", []):
            out[code] = c["id"]
    return out


def _sections_overlap(a, b, tt, parts) -> bool:
    """Two sections clash if any meeting of one overlaps any (different) meeting of the other."""
    return any(ma != mb and _overlap(tt[ma], tt[mb]) for ma in parts[a.id] for mb in parts[b.id])


def _full_combo(anchor, courses, by_course, tt, exempt, parts):
    chosen = [anchor] if anchor else []
    rest = [c for c in courses if not anchor or c != anchor.course]

    def ok(s):
        return all(frozenset((s.id, c.id)) in exempt or not _sections_overlap(s, c, tt, parts) for c in chosen)

    def go(i):
        if i == len(rest):
            return True
        for s in by_course[rest[i]]:
            if ok(s):
                chosen.append(s)
                if go(i + 1):
                    return True
                chosen.pop()
        return False

    return [s.id for s in chosen] if go(0) else None


def _allowed_teachers(term, codes) -> dict[str, set]:
    """Who may teach each meeting, read again from the raw term: fixed section teacher, a teacher named
    for a part, or anyone in the course's pool (main part only)."""
    out = {}
    raw = {c["id"]: c for c in term.raw["courses"]}
    for m in term.meetings:
        c = raw[m.course]
        secs = {s["id"]: s for s in c["sections"]}
        first = secs[m.sections[0]]
        named = (first.get("teachers") or {}).get(m.name)
        if named:
            out[m.id] = {named}
        elif first.get("instructor") and (m.main or m.instructor or m.follows or m.candidates):
            out[m.id] = {first["instructor"]}
        else:
            out[m.id] = set(c.get("pool") or []) if (m.main or m.follows) else set()
    return out


def check(term, constraints: list[dict], tt: dict, who: dict | None = None) -> dict:
    problems: list[str] = []
    codes = _codes(term)
    meetings = {m.id: m for m in term.meetings}
    parts = {s.id: list(s.meetings) for s in term.sections}
    loose = {s.id: [mid for mid in s.meetings if not meetings[mid].fixed] for s in term.sections}  # fixed labs out
    who = dict(who) if who is not None else {m.id: m.instructor for m in term.meetings}

    # Assignment: each teacher is someone allowed for that meeting; parts that follow a lecture have the
    # same teacher; every section of a shared lecture gets that one teacher (it is one meeting).
    allowed = _allowed_teachers(term, codes)
    for m in term.meetings:
        t = who.get(m.id)
        if t is not None and t not in allowed[m.id]:
            problems.append(f"built-in: {t} was given {m.id} but is not among who can teach it")
        if m.follows and t != who.get(m.follows):
            problems.append(f"built-in: {m.id} must have the same teacher as {m.follows}")

    # Built-in: no teacher in two places at once (TA parts have no teacher).
    for a, b in combinations(term.meetings, 2):
        if who.get(a.id) and who.get(a.id) == who.get(b.id) and _overlap(tt[a.id], tt[b.id]):
            problems.append(f"built-in: {who[a.id]} teaches {a.id} and {b.id} at the same time")
    # Built-in: a section's own meetings never overlap.
    for s in term.sections:
        for ma, mb in combinations(parts[s.id], 2):
            if _overlap(tt[ma], tt[mb]):
                problems.append(f"built-in: section {s.id} has {ma} and {mb} at the same time")

    def secs(x):
        return [s for s in term.sections if s.course == codes.get(x) or s.id == x]

    exempt = set()
    for c in constraints:
        if c["type"] == "clash_exception":
            p = c["params"]
            exempt |= {frozenset((a.id, b.id)) for a in secs(p["a"]) for b in secs(p["b"])}

    witnesses = {}
    for c in constraints:
        if not c.get("hard", True):
            continue
        p, t, cid = c["params"], c["type"], c["id"]
        course = codes.get(p.get("course_id")) if p.get("course_id") else None
        if t == "teach_count":
            n = sum(len(m.sections) for m in meetings.values()
                    if m.course == course and m.main and who.get(m.id) == p["instructor_id"])
            if ("exact" in p and n != p["exact"]) or ("max" in p and n > p["max"]):
                problems.append(f"{cid}: {p['instructor_id']} teaches {n} sections of {course}")
        if t == "allowed_starts":
            for m in meetings.values():
                if m.course == course and m.name == p["part"] and not allowed_starts(p, m, tt[m.id]):
                    problems.append(f"{cid}: {m.id} at {tt[m.id].label()} is not an allowed start "
                                    f"({p['days']} at {', '.join(p['starts'])})")
        if t == "count" and c.get("count"):
            r = c["count"]
            mine = [m for m in meetings.values() if m.course == course and m.name == p["part"]]
            for key in r["keys"]:
                n = sum(1 for m in mine if in_bucket(p["per"], key, tt[m.id]))
                where = " ".join(map(str, key)) if isinstance(key, list) else key
                if (r["min"] is not None and n < r["min"]) or (r["max"] is not None and n > r["max"]):
                    problems.append(f"{cid}: {n} sections of {course} {p['part']} at {where} "
                                    f"(allowed {r['min'] if r['min'] is not None else 0}-{r['max'] if r['max'] is not None else 'any'})")
        if t == "max_parallel":
            mine = [m.id for m in meetings.values() if m.course == course]
            for d, start in {(d, tt[x].start) for x in mine for d in tt[x].days}:
                at = [x for x in mine if d in tt[x].days and tt[x].start <= start < tt[x].end]
                if len(at) > p["max"]:
                    problems.append(f"{cid}: {len(at)} meetings of {course} at once on {d} ({', '.join(sorted(at))}); "
                                    f"max {p['max']}")
        if t == "max_load":
            n = sum(1 for m in meetings.values() if who.get(m.id) == p["instructor_id"])
            if n > p["max"]:
                problems.append(f"{cid}: {p['instructor_id']} teaches {n} meetings (max {p['max']})")
        if t == "fixed_section":
            unit = next((m for m in meetings.values() if m.main and p["section_id"] in m.sections), None)
            if not unit or who.get(unit.id) != p["instructor_id"]:
                problems.append(f"{cid}: {p['section_id']} is not taught by {p['instructor_id']}")
        for m in meetings.values():
            when = tt[m.id]
            teacher = who.get(m.id)
            if t == "instructor_windows" and teacher == p["instructor_id"] and not fits_a_window(when.days, when.start, when.end, p["windows"]):
                problems.append(f"{cid}: {m.id} at {when.label()} is outside {teacher}'s available slots")
            if t == "instructor_blocked" and teacher == p["instructor_id"] and any(d in p["days"] for d in when.days) \
                    and when.start < _hm(p["end"]) and _hm(p["start"]) < when.end:
                problems.append(f"{cid}: {m.id} at {when.label()} is in {teacher}'s blocked time")
            elif t == "instructor_days" and teacher == p["instructor_id"] \
                    and not _days_ok(when.days, p["allowed_patterns"]):
                problems.append(f"{cid}: {m.id} ({teacher}) is on {when.days}")
            elif t == "course_days" and m.course == course \
                    and (m.component == p["component"] if p.get("component") else m.main) \
                    and not _days_ok(when.days, p["allowed_patterns"]):
                problems.append(f"{cid}: {m.id} is on {when.days}")
            elif t == "instructor_time_window" and teacher == p["instructor_id"]:
                applies = not p.get("days") or any(d in p["days"] for d in when.days)
                if applies and not _window_ok(when, p):
                    problems.append(f"{cid}: {m.id} at {when.label()} is outside {teacher}'s window")
            elif t == "component_time_window" and m.component == p["component"] \
                    and (not course or m.course == course) and below(p, m.course) and not _window_ok(when, p):
                problems.append(f"{cid}: {m.id} at {when.label()} is outside the allowed window")
        if t == "no_clash_group":
            group = p.get("cohort_id") or "this group"
            ids = list(dict.fromkeys(codes.get(k, k) for k in p["course_ids"]))
            by_course = {k: [s for s in term.sections if s.course == k] for k in ids}
            if p.get("mode", "every_section") == "every_section":
                if any(meetings[mid].fixed for k in ids for s in by_course[k] for mid in s.meetings)                         and _full_combo(None, ids, by_course, tt, exempt, parts) is None:
                    problems.append(f"{cid}: no section of a fixed-slot lab is clash-free with {group}'s other courses")
                for k in ids:
                    for s in by_course[k]:
                        w = _full_combo(s, ids, by_course, tt, exempt, loose)
                        if w is None:
                            problems.append(f"{cid}: a student in {s.id} cannot fit all of {group}'s courses")
                        else:
                            witnesses.setdefault(cid, {})[s.id] = w
            else:
                w = _full_combo(None, ids, by_course, tt, exempt, parts)
                if w is None:
                    problems.append(f"{cid}: no clash-free combination exists for {group}")
                else:
                    witnesses[cid] = {"example": w}
    return {"passed": not problems, "problems": problems, "example_schedules": witnesses}
