"""Turns a JSON constraint back into a plain-English line, with plain code (no LLM).

The department approves THIS text, not the LLM's own wording, so what they read is
exactly what the solver will enforce.
"""


def _days(patterns):
    return " or ".join(patterns)


def describe(c: dict) -> str:
    p, t = c.get("params", {}), c.get("type")
    strength = "MUST" if c.get("hard", True) else f"PREFERS (weight {c.get('weight')})"
    if t == "instructor_days":
        return f"{p['instructor_id']} {strength} teach only on {_days(p['allowed_patterns'])} days"
    if t == "course_days":
        what = f"{p['course_id']} {p['component']}s" if p.get("component") else p["course_id"]
        return f"{what} {strength} meet only on {_days(p['allowed_patterns'])} days"
    if t in ("instructor_time_window", "component_time_window"):
        who = p.get("instructor_id") or (
            f"{p.get('course_id') + ' ' if p.get('course_id') else 'all '}{p['component']}s")
        if p.get("below_number"):
            who += f" of courses numbered below {p['below_number']}"
        parts = []
        if p.get("earliest"):
            parts.append(f"start at or after {p['earliest']}")
        if p.get("latest"):
            parts.append(f"end by {p['latest']}")
        on = f" on {p['days']}" if p.get("days") else ""
        verb = "MUST" if c.get("hard", True) else f"PREFER (weight {c.get('weight')}) to"
        return f"{who}: {verb} {' and '.join(parts)}{on}"
    if t == "no_clash_group":
        mode = ("whichever section a student is in, a clash-free full schedule exists"
                if p.get("mode", "every_section") == "every_section"
                else "at least one clash-free combination exists")
        who = f"{p['cohort_id']}: " if p.get("cohort_id") else ""
        return f"{who}{', '.join(p['course_ids'])} can be taken together ({mode})"
    if t == "cohort_overlap":
        return ("Keep overlaps between courses a cohort needs as few as possible, weighted by students affected ("
                + ", ".join(f"{c['id']} {c['students']}" for c in p["cohorts"]) + ")")
    if t == "fulltime_first":
        n = len(p.get("targets") or {})
        return ("Full-timers first: each full-timer gets classes up to their target load before part-timers get more"
                " (part-timers still teach)" + (f"; {n} full-timers" if n else ""))
    if t == "day_balance":
        s = p["max_share"]
        return f"Lectures across the department: between 50/50 and {s}/{100 - s} MWF vs TR (counted by lecture sections)"
    if t == "clash_exception":
        return f"{p['a']} and {p['b']} MAY clash ({p['reason']})"
    if t == "teach_count":
        n = f"exactly {p['exact']}" if p.get("exact") is not None else f"at most {p.get('max')}"
        return f"{p['instructor_id']} teaches {n} sections of {p['course_id']}"
    if t == "allowed_starts":
        return f"{p['course_id']} {p['part']} starts only {p['days']} at {', '.join(p['starts'])}"
    if t == "spread":
        return (f"Spread {p['course_id']} {p['part']} sections evenly over their allowed days and start times "
                f"(preference, weight {c.get('weight')})")
    if t == "count":
        return count_text(c)
    if t == "few_blocks":
        who = f"{p['course_id']}'s" if p.get("course_id") else "each course's"
        return (f"group {who} {p['part']} sections into few parallel time blocks "
                f"(each extra time costs {c.get('weight')})")
    if t == "max_parallel":
        soft = "" if c.get("hard", True) else f" (preference, weight {c.get('weight')})"
        if p["max"] == "auto":
            a = c.get("auto")
            if not a:
                return f"at most ceil(sections / slots) sections of {p['course_id']} at a time (auto){soft}"
            n = max(1, -(-a["sections"] // max(a["slots"], 1)))
            return (f"at most {n} section{'s' if n != 1 else ''} of {p['course_id']} at a time "
                    f"(auto: {a['sections']} sections / {a['slots']} slots){soft}")
        return f"at most {p['max']} section{'s' if p['max'] != 1 else ''} of {p['course_id']} at a time (rooms){soft}"
    if t == "max_load":
        return f"{p['instructor_id']} teaches at most {p['max']} classes in total (a shared lecture counts once)"
    if t == "instructor_windows":
        slots = " or ".join(f"{w['days']} {w['start']}-{w['end']}" for w in p["windows"])
        verb = "MUST" if c.get("hard", True) else f"PREFERS (weight {c.get('weight')}) to"
        return f"{p['instructor_id']} {verb} teach only within: {slots}"
    if t == "instructor_blocked":
        verb = "MUST NOT" if c.get("hard", True) else f"PREFERS (weight {c.get('weight')}) not to"
        return f"{p['instructor_id']} {verb} teach on {p['days']} {p['start']}-{p['end']}"
    if t == "fixed_section":
        return f"{p['section_id']} is taught by {p['instructor_id']}"
    if t == "unsupported":
        return f"NOT SUPPORTED, needs a person: {c.get('source')}"
    return f"{t}: {p}"


def count_text(c: dict) -> str:
    """count, in plain English, with the numbers filled in when the rule was evaluated (c["count"])."""
    p, r = c["params"], c.get("count")
    lo, hi = (r["min"], r["max"]) if r else (p.get("min"), p.get("max"))
    where = {"slot": "time slot", "day": "day", "start": "start time"}[p["per"]]
    if p.get("days") and p["per"] == "day":
        where += " (" + p["days"] + ")"
    if lo is not None and hi is not None:
        n = f"{lo}" if lo == hi else f"{lo} to {hi}"
    else:
        n = f"at least {lo}" if lo is not None else f"at most {hi}"
    out = f"{n} sections of {p.get('course_id') or 'each course'} {p['part']} per {where}"
    if r:
        e = r["env"]
        out += f" ({e['sections']} sections, {e['slots']} slots"
        out += f": {p['min']} .. {p['max']})" if any(isinstance(p.get(k), str) for k in ("min", "max")) else ")"
    if not c.get("hard", True):
        out += f" (preference, weight {c.get('weight')})"
    return out
