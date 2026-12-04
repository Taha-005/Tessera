"""Term data: what the department wants to offer. No times are given; the solver picks them.

Two formats are accepted:

- v1 (one meeting per section): a course has `component` and `slot_kinds`.
- v2 (real term): a course has `components`, each a part of the course with its own slot kinds:
      {"kind": "lecture" | "lab" | "recitation" | "in-lecture lab",
       "name": optional unique label (default: kind),
       "slot_kinds": [...],
       "teacher": "section" (the section's instructor) | "ta" (nobody: no instructor rules),
       "groups": optional [[section ids], ...]  -> one SHARED meeting per group (e.g. one lecture
                 for sections 1-3); without groups every section has its own meeting}
  A section may name who teaches a TA part: {"id", "instructor", "teachers": {"<component name>": "who"}},
  and may attend only some parts: "parts": ["lecture"] (default: every part of the course).
  `pool: ["Nassar", "Farah"]` lists who CAN teach the course: each teaching unit (a section's main
  meeting; a shared lecture is one unit) gets one of them, chosen by the solver, unless the section has a
  fixed `instructor`. A lab-only course with an empty pool stays TA; a lecture with nobody to teach it is
  scheduled and flagged (needs_teacher).
  `also: ["EECE 640"]` lists cross-listed codes: the same meetings, under another course code.

The solver places MEETINGS. A section attends one meeting per component. A v1 course becomes
one component per section with meeting id = section id, so v1 behaves exactly as before.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

DAY_LETTERS = "MTWRF"


def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


@dataclass(frozen=True)
class TimeOption:
    days: str
    start: int
    end: int

    def overlaps(self, other: TimeOption) -> bool:
        return bool(set(self.days) & set(other.days)) and self.start < other.end and other.start < self.end

    def label(self) -> str:
        return f"{self.days} {to_hhmm(self.start)}-{to_hhmm(self.end)}"


@dataclass
class Meeting:
    """One thing the solver places: a lecture (maybe shared by several sections), a lab, a recitation."""

    id: str
    course: str
    component: str          # kind: lecture, lab, ...
    name: str               # component label inside its course
    main: bool              # the course's first component (what "the course meets on ..." refers to)
    sections: list[str]
    instructor: str | None  # FIXED teacher (one candidate); None = TA or chosen by the solver
    options: list[TimeOption] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)  # who may teach it; 2+ = the solver chooses
    follows: str | None = None   # a non-main part taught by "the section's instructor": same choice as this
    needs_teacher: bool = False  # a lecture with nobody who can teach it: scheduled, flagged "no teacher"
    fixed: bool = False          # a lab with fixed start times: its cohort overlaps are accepted exceptions


@dataclass
class Section:
    id: str
    course: str
    component: str          # kind of the course's main component
    instructor: str | None
    options: list[TimeOption] = field(default_factory=list)  # options of its main meeting
    meetings: list[str] = field(default_factory=list)


@dataclass
class Term:
    name: str
    instructors: list[str]
    courses: dict[str, dict]
    sections: list[Section]
    raw: dict
    meetings: list[Meeting] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)  # cross-listed code -> course id

    def canon(self, course_id: str) -> str:
        return self.aliases.get(course_id, course_id)

    def section(self, sid: str) -> Section:
        return next(s for s in self.sections if s.id == sid)

    def sections_of(self, course: str) -> list[Section]:
        course = self.canon(course)
        return [s for s in self.sections if s.course == course]

    def meeting(self, mid: str) -> Meeting:
        return self._by_id[mid]

    def meetings_of(self, sid: str) -> list[Meeting]:
        return [self._by_id[m] for m in self.section(sid).meetings]

    def __post_init__(self):
        self._by_id = {m.id: m for m in self.meetings}


def components(course: dict) -> list[dict]:
    """The course's parts, with defaults filled in. A v1 course is one per-section part."""
    if "components" not in course:
        return [{"kind": course["component"], "name": course["component"], "slot_kinds": course["slot_kinds"],
                 "teacher": "section"}]
    out = []
    for c in course["components"]:
        out.append({"teacher": "ta" if c.get("kind") in ("lab", "recitation") else "section",
                    **c, "name": c.get("name") or c.get("kind")})
    return out


def options_for(slot_kinds: list[str], kinds: dict, starts: list[str] | None = None) -> list[TimeOption]:
    """Every (days, start) the part's slot kinds allow; `starts` (the part's own allowed starts) narrows it."""
    opts: list[TimeOption] = []
    for k in slot_kinds:
        sk = kinds[k]
        for pattern in sk["day_patterns"]:
            for s in sk["starts"]:
                if starts is not None and s not in starts:
                    continue
                o = TimeOption(pattern, to_min(s), to_min(s) + sk["minutes"])
                if o not in opts:
                    opts.append(o)
    return opts


def load_term(source: str | Path | dict) -> Term:
    raw = source if isinstance(source, dict) else json.loads(Path(source).read_text())
    kinds = raw["slot_kinds"]
    sections: list[Section] = []
    meetings: list[Meeting] = []
    aliases: dict[str, str] = {}
    for c in raw["courses"]:
        for code in c.get("also", []):
            aliases[code] = c["id"]
        comps = components(c)
        legacy = "components" not in c
        secs = {s["id"]: s for s in c["sections"]}
        mine: dict[str, list[str]] = {sid: [] for sid in secs}
        pool = list(dict.fromkeys(c.get("pool") or []))
        main_of: dict[str, Meeting] = {}  # section -> its main meeting (teaching unit)
        for i, comp in enumerate(comps):
            opts = options_for(comp["slot_kinds"], kinds, comp.get("starts"))
            attending = [sid for sid, s in secs.items() if comp["name"] in s.get("parts", [comp["name"]])]
            groups = comp.get("groups") or [[sid] for sid in attending]
            for g in groups:
                if legacy:
                    mid = g[0]
                elif len(g) == 1:
                    mid = f"{g[0]} {comp['name']}"
                else:
                    mid = f"{c['id']} {comp['name']} ({', '.join(x.rsplit('-', 1)[-1] for x in g)})"
                first = secs[g[0]]
                stated = (first.get("teachers") or {}).get(comp["name"])
                taught = comp["teacher"] == "section" or (i == 0 and bool(pool))
                follows, needs = None, False
                if stated:
                    cands = [stated]
                elif not taught:
                    cands = []
                elif i == 0:
                    cands = [first["instructor"]] if first.get("instructor") else list(pool)
                    needs = not cands and comp["kind"] not in ("lab", "recitation")
                elif g[0] in main_of:  # e.g. a v2 lab marked "section's instructor": whoever teaches the lecture
                    main = main_of[g[0]]
                    follows, cands = (None, list(main.candidates)) if len(main.candidates) <= 1 else (main.id, list(main.candidates))
                else:
                    cands = [first["instructor"]] if first.get("instructor") else []
                m = Meeting(mid, c["id"], comp["kind"], comp["name"], i == 0, list(g),
                            cands[0] if len(cands) == 1 else None, list(opts), cands, follows, needs,
                            comp["kind"] == "lab" and comp.get("starts") is not None)
                meetings.append(m)
                if i == 0:
                    for sid in g:
                        main_of[sid] = m
                for sid in g:
                    mine[sid].append(mid)
        main = comps[0]
        main_opts = options_for(main["slot_kinds"], kinds, main.get("starts"))
        for s in c["sections"]:
            sections.append(Section(s["id"], c["id"], main["kind"], s.get("instructor"), list(main_opts),
                                    mine[s["id"]]))
    return Term(raw.get("term", ""), raw.get("instructors", []), {c["id"]: c for c in raw["courses"]},
                sections, raw, meetings, aliases)
