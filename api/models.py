"""Request/response shapes. They feed FastAPI's OpenAPI schema, from which the frontend
types are generated (npm run generate:api)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RuleStatus = Literal["pending", "approved", "rejected", "dropped"]


class SlotKind(BaseModel):
    day_patterns: list[str]
    minutes: int
    starts: list[str]


class Section(BaseModel):
    id: str
    instructor: str | None = None
    teachers: dict[str, str] | None = None  # who teaches a TA part, by part name
    parts: list[str] | None = None          # only some parts (default: all)


class Component(BaseModel):
    kind: str
    name: str | None = None
    slot_kinds: list[str]
    teacher: Literal["section", "ta"] = "section"
    groups: list[list[str]] | None = None   # shared meetings; absent = one per section
    starts: list[str] | None = None         # allowed start times (default for labs/recitations: last year's); absent = full grid
    last_starts: list[str] | None = None    # the start times this part used last year (from the import)


class Course(BaseModel):
    """v2 course. A v1 body (component + slot_kinds) is accepted and converted."""
    id: str
    title: str | None = None
    also: list[str] | None = None
    components: list[Component] | None = None
    component: str | None = None
    slot_kinds: list[str] | None = None
    pool: list[str] | None = None            # who can teach it (the solver picks per teaching unit)
    last_year: dict[str, int] | None = None  # hint from the import, never a rule
    caps: dict[str, int] | None = None       # own soft caps per person (default: last year + 1)
    e_classrooms: int | None = None          # "Add e-classroom" ticked: how many labs are e-classrooms (40 seats)
    cap_note: str | None = None              # set by the server: the caps don't cover the sections
    seats: dict[str, int] | None = None      # max seats: "section" and per part (meeting)
    plan_override: dict[str, int] | None = None  # department's own section / meeting counts
    seats_note: str | None = None            # e.g. "test value"
    last_enrolled: int | None = None         # last year's enrollment (seat cap - seats left), from the export
    take_rate: float | str | None = None     # None = not applied, "suggested" = the estimate, or own number
    max_seats: dict[str, int] | None = None  # own max seats (default: lectures +10%, labs = normal)
    borderline: dict[str, str] | None = None  # department's answer per lecture part: "more" / "fewer"
    last_counts: dict[str, int] | None = None  # last year's sections / meetings per part (from the import)
    sections: list[Section]


class ImportRegistrarIn(BaseModel):
    csv: str = Field(min_length=1)


class ImportGroupsIn(BaseModel):
    csv: str = Field(min_length=1)
    season: str | None = None  # default: read from the term name


class ImportFacultyIn(BaseModel):
    xlsx_base64: str = Field(min_length=1)


class Rule(BaseModel):
    id: str
    type: str
    hard: bool = True
    weight: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    status: RuleStatus
    origin: Literal["agent", "form", "answer", "import", "card", "plan", "defaults", "card_other"]
    card: str | None = None        # professor card this rule comes from
    card_field: str | None = None
    scope: Literal["this_term", "permanent", "term"] | None = None  # this term only, or copied to the next ("term" = old name)
    text: str
    problems: list[str]
    fits_card: bool = False  # a rule about one professor that a card field can hold ("move to card")


class Question(BaseModel):
    id: str
    kind: Literal["agent", "name"] = "agent"  # name: asked by code before any LLM call
    note: str | None = None
    question: str
    answer: str | None = None
    status: Literal["open", "answered", "dismissed"]
    hidden: bool = False  # answered or dismissed, and removed from view (still kept as the notes' history)
    at: str | None = None


class Rejected(BaseModel):
    source: str | None = None
    errors: list[str]


class Ignored(BaseModel):
    note: str | None = None
    why: str | None = None


class Professor(BaseModel):
    name: str
    sections: int
    rank: str | None = None
    employment: str | None = None  # "Full-time" | "Part-time" (set on the card, else read from the faculty list)
    target_load: int | None = None  # full-timer's target load, given by the department (on the card)
    last_load: int = 0              # last year's sections (the estimate used while no target is given)


class Usage(BaseModel):
    calls: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    seconds: float


class Settings(BaseModel):
    time_limit: float = Field(120, ge=5, le=1200)
    solve_mode: Literal["students", "students_profs"] = "students_profs"  # A students first / B + professors


class TimetableRow(BaseModel):
    """One placed meeting. For a one-part course, meeting = section id."""
    section: str
    meeting: str | None = None
    sections: list[str] | None = None
    part: str | None = None
    also: list[str] | None = None
    course: str
    component: str
    no_teacher: bool = False   # a lecture nobody can teach: scheduled, flagged
    e_classroom: bool = False  # this lab is in an e-classroom (40 seats)
    chosen: bool = False       # teacher picked by the solver from the pool
    instructor: str | None = None
    time: str
    days: str
    start: int
    end: int


class Check(BaseModel):
    passed: bool
    problems: list[str]
    example_schedules: dict[str, Any] = Field(default_factory=dict)


class Result(BaseModel):
    model_config = ConfigDict(extra="allow")
    status: str
    mode: str | None = None
    term: str | None = None
    stats: dict[str, float] | None = None
    timetable: list[TimetableRow] | None = None
    soft_unmet: dict[str, int] | None = None
    check: Check | None = None
    conflict: list[dict[str, Any]] | None = None
    conflict_note: str | None = None
    clashes: list[dict[str, Any]] | None = None
    errors: list[str] | None = None
    note: str | None = None
    relaxed: list[str] | None = None
    preferences_tried_as_hard: list[str] | None = None
    unsupported: list[dict[str, Any]] | None = None
    rules_used: list[str] | None = None
    no_teacher: list[str] | None = None   # sections without a teacher
    solved_at: str | None = None


class RuleRef(BaseModel):
    id: str
    text: str
    source: str | None = None
    hard: bool
    weight: int | None = None


class FixOption(BaseModel):
    id: str
    kind: Literal["drop", "reassign", "relax"]
    label: str
    then_everything_else_fits: bool | None = None
    recommended: bool = False


class ExplainGroup(BaseModel):
    kind: Literal["hard", "preferences"]
    explanation: str = ""
    alternative_change: str = ""
    facts: list[str]
    rules: list[RuleRef]
    options: list[FixOption]
    note: str | None = None


class Explanation(BaseModel):
    status: str
    groups: list[ExplainGroup]
    llm_error: str | None = None
    note: str | None = None


class Workspace(BaseModel):
    term_name: str
    slot_kinds: dict[str, SlotKind]
    instructors: list[str]
    courses: list[Course]
    notes: str
    rules: list[Rule]
    questions: list[Question]
    checker_rejected: list[Rejected]
    ignored: list[Ignored]
    relaxed: list[str]
    result: Result | None
    explanation: Explanation | None
    settings: Settings
    usage: Usage
    history: list[dict[str, Any]]
    professors: list[Professor]
    term_errors: list[str]
    people: dict[str, dict[str, str]] = Field(default_factory=dict)
    faculty: list[dict[str, Any]] = Field(default_factory=list)
    import_report: dict[str, Any] | None = None
    groups_report: list[str] = Field(default_factory=list)
    cards: dict[str, Any] = Field(default_factory=dict)
    card_checks: dict[str, list[str]] = Field(default_factory=dict)
    paste_report: dict[str, Any] | None = None
    planning: dict[str, Any] | None = None
    plan_counts: dict[str, Any] = Field(default_factory=dict)
    cohort_report: list[dict[str, Any]] = Field(default_factory=list)
    assistant: dict[str, Any] = Field(default_factory=dict)  # {messages, log}: the chat and every applied change
    compare: dict[str, Any] | None = None  # "Compare both": {at, a, b, summary: {a, b}}
    draft_result: Result | None = None  # a solve the assistant ran: a draft until a person uses it
    saved_at: str | None
    start_report: dict[str, Any] | None = None  # how this term was started from another (db/start_term.py)
    version: int | None = None  # the term entry's version in the database: send it back as X-Workspace-Version


class Status(BaseModel):
    llm_configured: bool
    model: str | None


# ------------------------------------------------------------------ requests


class OfferingIn(BaseModel):
    term_name: str = ""
    slot_kinds: dict[str, SlotKind]
    courses: list[Course]
    instructors: list[str] = Field(default_factory=list)


class NotesIn(BaseModel):
    notes: str


class RuleIn(BaseModel):
    type: str
    hard: bool = True
    weight: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    scope: Literal["this_term", "permanent", "term"] | None = None


class StatusIn(BaseModel):
    status: Literal["pending", "approved", "rejected"]


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1)


class SolveIn(BaseModel):
    mode: Literal["preferences_first", "weights", "students", "students_profs"] = "preferences_first"


class PickIn(BaseModel):
    which: Literal["a", "b", "before"]


class FixIn(BaseModel):
    options: list[str] = Field(min_length=1)  # one per conflict group, applied together


class RelaxedIn(BaseModel):
    relaxed: list[str]


class RenameIn(BaseModel):
    old: str
    new: str = Field(min_length=1)


class ExampleIn(BaseModel):
    which: Literal["hard", "prefs"] = "hard"
