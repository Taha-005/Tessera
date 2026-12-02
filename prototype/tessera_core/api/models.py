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
    origin: Literal["agent", "form", "answer", "import", "card", "plan"]
    card: str | None = None        # professor card this rule comes from
    card_field: str | None = None
    text: str
    problems: list[str]


class Question(BaseModel):
    id: str
    kind: Literal["agent", "name"] = "agent"  # name: asked by code before any LLM call
    note: str | None = None
    question: str
    answer: str | None = None
    status: Literal["open", "answered"]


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


class Usage(BaseModel):
    calls: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    seconds: float


class Settings(BaseModel):
    time_limit: float = Field(30, ge=5, le=600)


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
    saved_at: str | None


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


class StatusIn(BaseModel):
    status: Literal["pending", "approved", "rejected"]


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1)


class SolveIn(BaseModel):
    mode: Literal["preferences_first", "weights"] = "preferences_first"


class FixIn(BaseModel):
    options: list[str] = Field(min_length=1)  # one per conflict group, applied together


class RelaxedIn(BaseModel):
    relaxed: list[str]


class RenameIn(BaseModel):
    old: str
    new: str = Field(min_length=1)


class ExampleIn(BaseModel):
    which: Literal["hard", "prefs"] = "hard"
