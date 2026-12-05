"""Agent step 2: explain a failed solve in plain words and propose the smallest fix.

The facts (how many sections, how many allowed time slots) are computed by plain code.
The LLM only explains them and picks ONE fix from the options the solver already proved
work. A suggestion outside those options is thrown away.
"""

from __future__ import annotations

import json

from agent.describe import describe
import copy
from dataclasses import replace

from core.solve import _feasible
from core.term import load_term
from core.translate import TIME_FILTERS, canonical, resolve_auto


def _mates(term_raw: dict, section_id: str) -> list[str]:
    """The section plus every section sharing a taught meeting with it (one lecture = one teacher)."""
    for c in term_raw["courses"]:
        for comp in c.get("components", []):
            teacher = comp.get("teacher", "ta" if comp.get("kind") in ("lab", "recitation") else "section")
            for g in comp.get("groups") or []:
                if section_id in g and teacher == "section":
                    return list(g)
    return [section_id]


def reassign(term_raw: dict, section_id: str, to: str) -> dict:
    """Copy of the term with one section (and any section sharing its lecture) taught by `to` instead."""
    t = copy.deepcopy(term_raw)
    move = set(_mates(term_raw, section_id))
    for c in t["courses"]:
        for s in c["sections"]:
            if s["id"] in move:
                s["instructor"] = to
    if to not in t.get("instructors", []):
        t["instructors"] = list(t.get("instructors", [])) + [to]
    return t


def _ids(out: list) -> str:
    return f"R{len(out) + 1}"


def change_options(term_raw: dict, constraints: list[dict], conflict: list[dict],
                   time_limit: float = 15, limit: int = 6, per_kind: int = 2) -> list[dict]:
    """Changes that make the problem solvable, each PROVEN by re-running the solver:
    - move a fixed section (with any section sharing its lecture) to another instructor of the course;
    - let another professor also teach a course (add them to its pool);
    - raise a professor's max load by 1-3 meetings."""
    term = load_term(term_raw)
    cons = canonical(conflict, term)
    people = {c["params"].get("instructor_id") for c in cons} - {None}
    out: list[dict] = []

    def room(kind: str) -> bool:  # at most `per_kind` of each kind, `limit` in total
        return len(out) < limit and sum(1 for o in out if o["kind"] == kind) < per_kind

    def ok(trial_term, trial_cons):
        # rules are prepared as solve() prepares them (count rules get their numbers, "auto" values resolved)
        return _feasible(load_term(trial_term), resolve_auto(trial_term, trial_cons), time_limit, 1) is True

    # 1. raise a max load (only when a max_load rule is in the conflict)
    for c in cons:
        if c["type"] == "max_load" and room("raise_load"):
            for n in range(c["params"]["max"] + 1, c["params"]["max"] + 4):
                trial = [{**x, "params": {**x["params"], "max": n}} if x["id"] == c["id"] else x for x in constraints]
                if ok(term_raw, trial):
                    who = c["params"]["instructor_id"]
                    out.append({"id": _ids(out), "kind": "raise_load", "rule": c["id"], "instructor": who, "max": n,
                                "meaning": f"raise {who}'s max load from {c['params']['max']} to {n} meetings"})
                    break
    # 2. move a FIXED section to another instructor of the course
    for who in sorted(people):
        for course in sorted({s.course for s in term.sections if s.instructor == who}):
            sec = [s for s in term.sections if s.course == course and s.instructor == who][-1]
            mates = _mates(term_raw, sec.id)
            others = sorted({s.instructor for s in term.sections
                             if s.course == course and s.instructor and s.instructor != who})
            for to in others:
                if not room("reassign"):
                    break
                if ok(reassign(term_raw, sec.id, to), constraints):
                    what = sec.id if len(mates) == 1 else f"{', '.join(mates)} (they share one lecture)"
                    out.append({"id": _ids(out), "kind": "reassign", "section": sec.id, "sections": mates,
                                "from": who, "to": to, "meaning": f"move {what} from {who} to {to} (keeps every rule)"})
    # 3. let someone else also teach a course with a pool (courses named in the conflict, or taught by
    #    a blamed person); try the people with the fewest possible meetings first
    courses = {c["params"].get("course_id") for c in cons} - {None}
    courses |= {m.course for m in term.meetings if m.main and set(m.candidates) & people}
    load = {p: sum(1 for m in term.meetings if p in m.candidates) for p in term.instructors}
    for course in sorted(courses):
        raw_course = next(c for c in term_raw["courses"] if c["id"] == course)
        pool = raw_course.get("pool") or []
        if not pool:
            continue
        tried = 0
        for extra in sorted((p for p in term.instructors if p not in pool), key=lambda p: (load[p], p)):
            if not room("pool_add") or tried >= 4:
                break
            tried += 1
            trial = copy.deepcopy(term_raw)
            next(c for c in trial["courses"] if c["id"] == course)["pool"] = pool + [extra]
            if ok(trial, constraints):
                out.append({"id": _ids(out), "kind": "pool_add", "course": course, "to": extra,
                            "meaning": f"let {extra} also teach {course} (keeps every rule)"})
                break
    return out


def _sums(sizes: list[int], cap: int = 40) -> list[int]:
    """Section counts one person can reach with these teaching units (subset sums)."""
    reach = {0}
    for n in sizes:
        reach |= {r + n for r in reach if r + n <= cap}
    return sorted(reach)


def _pairs_words(k: int) -> str:
    return {2: "in pairs", 3: "in threes"}.get(k, f"in groups of {k}")


def facts(term_raw: dict, conflict: list[dict]) -> list[str]:
    """Counting facts that usually explain an impossible schedule (computed by code, never by the LLM)."""
    term = load_term(term_raw)
    out = []
    cons_all = canonical(conflict, term)
    people = {c["params"].get("instructor_id") for c in cons_all} - {None}
    cons = [c for c in cons_all if c["type"] in TIME_FILTERS]
    for who in sorted(people if cons else ()):  # free-slot counts only matter when a time rule is involved
        fixed = [m for m in term.meetings if m.instructor == who]
        maybe = [m for m in term.meetings if who in m.candidates and m.instructor != who and not m.follows]
        mine = fixed + maybe
        allowed = set()
        for m in mine:
            mm = m if m.instructor == who else replace(m, instructor=who)
            for o in m.options:
                if all(TIME_FILTERS[c["type"]](c["params"], mm, o) for c in cons):
                    allowed.add(o)
        # Count slots that do not overlap each other (greedy by end time).
        free = []
        for o in sorted(allowed, key=lambda o: (o.days, o.end)):
            if not any(o.overlaps(f) for f in free):
                free.append(o)
        n_secs = len({s for m in fixed for s in m.sections})
        if maybe:
            load = (f"must teach {len(fixed)} meetings and can be given {len(maybe)} more "
                    f"({', '.join(sorted({m.course for m in maybe}))} share them with other people)")
        elif n_secs == len(fixed):
            load = f"teaches {len(fixed)} sections"
        else:
            load = f"has {len(fixed)} meetings to teach ({n_secs} sections; shared lectures count once)"
        out.append(f"{who} {load} ({', '.join(sorted({m.course for m in mine}))}); "
                   f"under these rules only {len(free)} non-overlapping time slots are open to them: "
                   + ", ".join(o.label() for o in free))
    for c in cons_all:
        p = c["params"]
        if c["type"] == "teach_count":
            units = [m for m in term.meetings if m.course == p["course_id"] and m.main]
            sizes = [len(m.sections) for m in units if p["instructor_id"] in m.candidates or m.instructor == p["instructor_id"]]
            want = p.get("exact", p.get("max"))
            pool = sorted({x for m in units for x in m.candidates})
            out.append(f"{p['course_id']} has {sum(len(m.sections) for m in units)} sections in {len(units)} "
                       f"teaching units; who can teach it: {', '.join(pool) or 'nobody'}")
            reach = _sums(sizes)
            unreachable = want not in reach if "exact" in p else not any(r <= want for r in reach if r > 0)
            if not unreachable:
                pass
            elif sizes and len(set(sizes)) == 1 and sizes[0] > 1:
                k = sizes[0]
                out.append(f"{p['course_id']} sections are taught {_pairs_words(k)} (shared lectures), so "
                           f"{p['instructor_id']} can teach {', '.join(str(k * i) for i in range(1, 4))}... sections, "
                           f"not {want}")
            else:
                out.append(f"{p['instructor_id']} can only reach {', '.join(map(str, reach[:8]))} sections of "
                           f"{p['course_id']} (its sections come in shared lectures of {sorted(set(sizes))}), not {want}")
        if c["type"] == "max_load":
            only = [m for m in term.meetings if m.instructor == p["instructor_id"]]
            could = [m for m in term.meetings if p["instructor_id"] in m.candidates and len(m.candidates) > 1]
            courses = ", ".join(sorted({m.course for m in could}))
            out.append(f"{p['instructor_id']} may teach at most {_n(p['max'], 'meeting')}: {len(only)} already "
                       f"fixed, and they share {_n(len(could), 'more meeting')} with other people ({courses})")
    # What each affected course needs vs. who can teach it (and their limits).
    limits = {c["params"]["instructor_id"]: c["params"]["max"] for c in cons_all if c["type"] == "max_load"}
    touched = sorted({m.course for m in term.meetings if m.main and set(m.candidates) & set(limits)})
    for course in touched:
        units = [m for m in term.meetings if m.course == course and m.main and not m.follows]
        pool = sorted({x for m in units for x in m.candidates})
        who = ", ".join(f"{x} (max {limits[x]})" if x in limits else f"{x} (limit not part of the problem)" for x in pool)
        out.append(f"{course} needs a teacher for {_n(len(units), 'lecture meeting')} "
                   f"({_n(sum(len(m.sections) for m in units), 'section')}); who can teach it: {who}")
    return out


def _n(k: int, word: str) -> str:
    return f"{k} {word}" if k == 1 else f"{k} {word}s"


def explain(result: dict, term_raw: dict, llm, constraints: list[dict] | None = None) -> dict:
    changes = []
    if result["status"] == "NO_SOLUTION":
        if constraints is not None:
            changes = change_options(term_raw, constraints, result["conflict"])
        groups = [{"constraints": result["conflict"],
                   "options": [{"relax": c["id"], "meaning": "drop this rule"} for c in result["conflict"]]
                   + [{"relax": ch["id"], "meaning": ch["meaning"]} for ch in changes]}]
        kind = ("The HARD rules below cannot all hold together. "
                "Relaxing or changing any one of them removes the problem.")
    elif result["status"] == "PREFERENCES_CLASH":
        groups = [{"constraints": c["preferences"],
                   "options": [{"relax": f["relax"], "then_everything_else_fits": f["then_everything_else_fits"]}
                               for f in c["fixes"]]} for c in result["clashes"]]
        kind = ("All hard rules fit, but these PREFERENCES cannot all be met. "
                "Relaxing a preference means it is still tried but may be broken for some sections.")
    else:
        return {"explanations": []}

    out = []
    for g in groups:
        payload = {
            "situation": kind,
            "constraints": [{"id": c["id"], "meaning": describe({**c, "hard": c.get("weight") is None}),
                             "original_note": c.get("source")} for c in g["constraints"]],
            "facts_computed_by_code": facts(term_raw, g["constraints"]),
            "fix_options": g["options"],
        }
        msg = [{"role": "system", "content":
                "You explain timetable conflicts to a university department scheduler in 2-4 short, plain "
                "sentences. Use the computed facts (numbers) to say WHY. Then recommend exactly ONE option "
                "from fix_options. Prefer options that keep every rule (ids starting with R, e.g. moving a "
                "section to another instructor) over dropping a rule; for preferences prefer one where "
                "then_everything_else_fits is true and the weight is lower. In alternative_change, name one "
                "other concrete change in words. Never invent ids. Return JSON: "
                '{"explanation": "...", "recommended_relax": "<id from fix_options>", '
                '"alternative_change": "..."}'},
               {"role": "user", "content": json.dumps(payload, indent=1)}]
        r = llm.chat_json(msg, step="explain")
        valid = {o["relax"] for o in g["options"]}
        rec = r.get("recommended_relax")
        if rec not in valid:  # never act on an id the solver didn't offer
            rec = g["options"][0]["relax"]
            r["note"] = "LLM suggested an id that was not an option; replaced with the first valid option"
        out.append({"options": g["options"], "changes": changes,
                    "constraint_ids": [c["id"] for c in g["constraints"]],
                    "facts": payload["facts_computed_by_code"],
                    "explanation": r.get("explanation", ""), "recommended_relax": rec,
                    "alternative_change": r.get("alternative_change", ""),
                    **({"note": r["note"]} if "note" in r else {})})
    return {"explanations": out}
