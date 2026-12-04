"""Database tables (SQLAlchemy 2.x). Changed only together with a new Alembic migration.

Allowed values are CHECK constraints, required fields are NOT NULL, foreign keys are enforced
(db/engine.py turns them on for every connection). One line per table: db/README.md.
"""

from __future__ import annotations

from sqlalchemy import (Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Integer, MetaData, String,
                        Text, UniqueConstraint, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {"ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_N_name)s",
          "ck": "ck_%(table_name)s_%(constraint_name)s", "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
          "pk": "pk_%(table_name)s"}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _in(col: str, values) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


SEASONS = ("fall", "spring", "summer")
TERM_STATUS = ("history", "planning", "approved")
PERSON_KINDS = ("full_time", "part_time")
COURSE_KINDS = ("lecture", "lab")
ROLES = ("admin", "scheduler", "viewer")
CODE_OK = "code = upper(code) AND code = trim(code) AND code LIKE '% %'"

# ------------------------------------------------------------------ stage 2: reference tables


class Term(Base):
    """A term, keyed by its Banner code: 202710 = Fall 2026-27, 202720 = Spring, 202730 = Summer."""

    __tablename__ = "term"
    id: Mapped[str] = mapped_column(String(6), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    season: Mapped[str] = mapped_column(Text, nullable=False)
    academic_year: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="planning")
    approved_version_id: Mapped[int | None] = mapped_column(Integer)  # FK to schedule_version (stage 8)
    __table_args__ = (
        CheckConstraint(_in("season", SEASONS), name="season"),
        CheckConstraint(_in("status", TERM_STATUS), name="status"),
        CheckConstraint("academic_year GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND "
                        "CAST(substr(academic_year, 6, 2) AS INTEGER) = (CAST(substr(academic_year, 1, 4) AS INTEGER) + 1) % 100",
                        name="academic_year"),
        # Banner code = second calendar year + 10 fall / 20 spring / 30 summer
        CheckConstraint("id GLOB '[0-9][0-9][0-9][0-9][123]0' AND "
                        "CAST(substr(id, 1, 4) AS INTEGER) = CAST(substr(academic_year, 1, 4) AS INTEGER) + 1 AND "
                        "substr(id, 5, 2) = CASE season WHEN 'fall' THEN '10' WHEN 'spring' THEN '20' ELSE '30' END",
                        name="banner_code"),
    )


class Rank(Base):
    """Academic ranks (editable list; a 'courses required per term' column can be added later)."""

    __tablename__ = "rank"
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    __table_args__ = (CheckConstraint("trim(name) <> ''", name="name"),)


class Person(Base):
    """A faculty member. display_name = last name, or 'Last F.' when two people share a last name."""

    __tablename__ = "person"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last: Mapped[str] = mapped_column(Text, nullable=False)
    first: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)  # same person across files
    display_name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    rank: Mapped[str] = mapped_column(ForeignKey("rank.name", onupdate="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))
    __table_args__ = (
        CheckConstraint(_in("kind", PERSON_KINDS), name="kind"),
        CheckConstraint("trim(last) <> ''", name="last"),
        CheckConstraint("trim(display_name) <> ''", name="display_name"),
    )


class Course(Base):
    """Every course code. Lab = the code ends in L (EECE 435L); lecture otherwise (EECE 435, EECE 503P)."""

    __tablename__ = "course"
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        UniqueConstraint("code", "kind", name="uq_course_code_kind"),  # target of the lecture/lab FKs
        CheckConstraint(_in("kind", COURSE_KINDS), name="kind"),
        CheckConstraint(CODE_OK, name="code"),
        CheckConstraint("(kind = 'lab') = (substr(code, -1) = 'L')", name="lab_ends_in_l"),
    )


def _detail_args(kind: str, table: str):
    return (
        ForeignKeyConstraint(["code", "kind"], ["course.code", "course.kind"], onupdate="CASCADE", ondelete="CASCADE",
                             name=f"fk_{table}_code_course"),
        CheckConstraint(f"kind = '{kind}'", name="kind"),
        CheckConstraint("number BETWEEN 0 AND 999", name="number"),
        CheckConstraint("prefix = upper(trim(prefix)) AND prefix <> ''", name="prefix"),
        CheckConstraint("substr(code, 1, length(prefix) + 4) = prefix || ' ' || printf('%03d', number)",
                        name="code_matches"),
        CheckConstraint("credits IS NULL OR credits >= 0", name="credits"),
    )


class LectureCourse(Base):
    """Lecture course details. Independent from labs: 435 and 435L are never linked by number."""

    __tablename__ = "lecture_course"
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="lecture")
    prefix: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    credits: Mapped[int | None] = mapped_column(Integer)
    department: Mapped[str | None] = mapped_column(Text)
    __table_args__ = _detail_args("lecture", "lecture_course")


class LabCourse(Base):
    """Lab course details. number has no L (321L -> 321)."""

    __tablename__ = "lab_course"
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="lab")
    prefix: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    credits: Mapped[int | None] = mapped_column(Integer)
    department: Mapped[str | None] = mapped_column(Text)
    __table_args__ = _detail_args("lab", "lab_course")


class CrossList(Base):
    """Two codes that are the same class in a term. Stored once, smaller code first; never a code with itself."""

    __tablename__ = "cross_list"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    course_code: Mapped[str] = mapped_column(ForeignKey("course.code", onupdate="CASCADE"), nullable=False)
    also_code: Mapped[str] = mapped_column(ForeignKey("course.code", onupdate="CASCADE"), nullable=False)
    __table_args__ = (
        UniqueConstraint("term_id", "course_code", "also_code", name="uq_cross_list_pair"),
        CheckConstraint("course_code <> also_code", name="not_itself"),
        CheckConstraint("course_code < also_code", name="one_order"),
    )


class User(Base):
    """People who use the app (not used yet)."""

    __tablename__ = "user"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (CheckConstraint(_in("role", ROLES), name="role"),
                      CheckConstraint("trim(name) <> ''", name="name"))


# ------------------------------------------------------------------ stage 3: documents library

DOC_KINDS = ("dept_schedule", "planning_workbook", "catalogue_plan", "draft_timetable", "faculty_list",
             "registrar_export")
DOC_STATUS = ("stored", "read", "failed", "removed")
TERM_DOC_KINDS = ("dept_schedule", "planning_workbook", "draft_timetable", "registrar_export")
YEAR_OK = ("catalogue_year GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND "
           "CAST(substr(catalogue_year, 6, 2) AS INTEGER) = (CAST(substr(catalogue_year, 1, 4) AS INTEGER) + 1) % 100")


class Document(Base):
    """An uploaded file, kept as uploaded under TESSERA_FILES/<id>.<ext> (never under its own name)."""

    __tablename__ = "document"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    term_id: Mapped[str | None] = mapped_column(ForeignKey("term.id"))
    catalogue_year: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    stored_path: Mapped[str | None] = mapped_column(Text, unique=True)
    sha256: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="stored")
    error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint(_in("kind", DOC_KINDS), name="kind"),
        CheckConstraint(_in("status", DOC_STATUS), name="status"),
        CheckConstraint("size > 0 AND size <= 10485760", name="size"),
        CheckConstraint("length(sha256) = 64", name="sha256"),
        CheckConstraint("stored_path IS NULL OR stored_path IN (id || '.csv', id || '.xlsx')",
                        name="stored_path"),
        CheckConstraint(f"catalogue_year IS NULL OR ({YEAR_OK})", name="catalogue_year"),
        # what each kind belongs to: a catalogue year, a term, or (faculty list) optionally a term
        CheckConstraint("CASE WHEN kind = 'catalogue_plan' THEN catalogue_year IS NOT NULL AND term_id IS NULL "
                        f"WHEN {_in('kind', TERM_DOC_KINDS)} THEN term_id IS NOT NULL AND catalogue_year IS NULL "
                        "ELSE catalogue_year IS NULL END", name="belongs_to"),
    )


# ------------------------------------------------------------------ stage 4/5: history (what was taught)

DAY_SETS = tuple("".join(d for i, d in enumerate("MTWRF") if n >> i & 1) for n in range(1, 32))
MEETING_KINDS = ("lecture", "recitation", "lab")
HHMM = "GLOB '[0-2][0-9]:[0-5][0-9]'"


class Section(Base):
    """A section of a past or current term, as the department's schedule file gives it."""

    __tablename__ = "section"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    crn: Mapped[str] = mapped_column(Text, nullable=False)
    course_code: Mapped[str] = mapped_column(ForeignKey("course.code", onupdate="CASCADE"), nullable=False)
    number: Mapped[str | None] = mapped_column(Text)
    seat_cap: Mapped[int | None] = mapped_column(Integer)
    min_cap: Mapped[int | None] = mapped_column(Integer)
    max_cap: Mapped[int | None] = mapped_column(Integer)
    reserved_for: Mapped[str | None] = mapped_column(Text)   # the "Major" column, as written
    restriction: Mapped[str | None] = mapped_column(Text)    # the "Restriction on DCU" column, as written
    note: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"))
    __table_args__ = (
        UniqueConstraint("term_id", "crn", name="uq_section_term_crn"),
        CheckConstraint("crn GLOB '[0-9][0-9][0-9][0-9][0-9]'", name="crn"),
        CheckConstraint("(seat_cap IS NULL OR seat_cap >= 0) AND (min_cap IS NULL OR min_cap >= 0) "
                        "AND (max_cap IS NULL OR max_cap >= 0)", name="caps"),
    )


class Meeting(Base):
    """One weekly meeting of a section (days in MTWRF order, HH:MM times; no time = not scheduled)."""

    __tablename__ = "meeting"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("section.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    days: Mapped[str | None] = mapped_column(Text)
    start: Mapped[str | None] = mapped_column(Text)
    end: Mapped[str | None] = mapped_column(Text)
    building: Mapped[str | None] = mapped_column(Text)
    room: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"))
    __table_args__ = (
        CheckConstraint(_in("kind", MEETING_KINDS), name="kind"),
        CheckConstraint(f"days IS NULL OR {_in('days', DAY_SETS)}", name="days"),
        CheckConstraint(f'(start IS NULL AND "end" IS NULL AND days IS NULL) OR '
                        f'(start {HHMM} AND "end" {HHMM} AND start < "end" AND days IS NOT NULL)', name="time"),
    )


class Teaching(Base):
    """Who taught a section (the lecture instructor of a lecture course, or the instructor of a lab course)."""

    __tablename__ = "teaching"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("section.id", ondelete="CASCADE"), nullable=False)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("person.id"))
    name_as_written: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"))
    __table_args__ = (
        UniqueConstraint("section_id", "name_as_written", name="uq_teaching_section_name"),
        CheckConstraint("trim(name_as_written) <> ''", name="name"),
    )


# ------------------------------------------------------------------ stage 6: catalogue plans

PROGRAMS = ("CCE", "CSE", "ECE")
COHORTS = ("E1", "E2", "E3", "E4")


class CataloguePlan(Base):
    """One line of a program's study plan in a catalogue year: a course OR elective wording, in term I-XI."""

    __tablename__ = "catalogue_plan"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    catalogue_year: Mapped[str] = mapped_column(Text, nullable=False)
    program: Mapped[str] = mapped_column(Text, nullable=False)
    term_no: Mapped[int] = mapped_column(Integer, nullable=False)
    season: Mapped[str] = mapped_column(Text, nullable=False)
    course_code: Mapped[str | None] = mapped_column(Text)   # may be non-EECE (INDE 301); not a foreign key
    placeholder: Mapped[str | None] = mapped_column(Text)   # elective wording
    credits: Mapped[int | None] = mapped_column(Integer)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), nullable=False)
    __table_args__ = (
        CheckConstraint(YEAR_OK, name="catalogue_year"),
        CheckConstraint(_in("program", PROGRAMS), name="program"),
        CheckConstraint("term_no BETWEEN 1 AND 11", name="term_no"),
        # I, IV, VII, X fall; II, V, VIII, XI spring; III, VI, IX summer
        CheckConstraint("season = CASE term_no % 3 WHEN 1 THEN 'fall' WHEN 2 THEN 'spring' ELSE 'summer' END",
                        name="season"),
        CheckConstraint("(course_code IS NULL) <> (placeholder IS NULL)", name="course_xor_placeholder"),
        CheckConstraint("course_code IS NULL OR (course_code = upper(trim(course_code)) AND course_code LIKE '% %')",
                        name="course_code"),
        CheckConstraint("placeholder IS NULL OR trim(placeholder) <> ''", name="placeholder"),
        CheckConstraint("credits IS NULL OR credits >= 0", name="credits"),
        UniqueConstraint("catalogue_year", "program", "term_no", "course_code", name="uq_catalogue_plan_course"),
    )


# ------------------------------------------------------------------ stage 7: projections and planning inputs

LAB_CATEGORIES = ("core", "restricted_CCE", "restricted_CSE", "restricted_ECE", "elective")
PLAN_SEASONS = ("fall", "spring")
CODE_TEXT = "course_code = upper(trim(course_code)) AND course_code LIKE '% %'"


class Projection(Base):
    """Projected students per cohort and program for a term (projection figures only)."""

    __tablename__ = "projection"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    cohort: Mapped[str] = mapped_column(Text, nullable=False)
    program: Mapped[str] = mapped_column(Text, nullable=False)
    students: Mapped[int] = mapped_column(Integer, nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), nullable=False)
    __table_args__ = (
        UniqueConstraint("term_id", "cohort", "program", name="uq_projection_term_cohort_program"),
        CheckConstraint(_in("cohort", COHORTS), name="cohort"),
        CheckConstraint(_in("program", PROGRAMS), name="program"),
        CheckConstraint("students >= 0", name="students"),
    )


class DeptCorePlan(Base):
    """The department's core plan: which courses a cohort of a program takes in a season."""

    __tablename__ = "dept_core_plan"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    season: Mapped[str] = mapped_column(Text, nullable=False)
    cohort: Mapped[str] = mapped_column(Text, nullable=False)
    program: Mapped[str] = mapped_column(Text, nullable=False)
    course_code: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), nullable=False)
    __table_args__ = (
        UniqueConstraint("term_id", "season", "cohort", "program", "course_code", name="uq_dept_core_plan_row"),
        CheckConstraint(_in("season", PLAN_SEASONS), name="season"),
        CheckConstraint(_in("cohort", COHORTS), name="cohort"),
        CheckConstraint(_in("program", PROGRAMS), name="program"),
        CheckConstraint(CODE_TEXT, name="course_code"),
    )


class OtherDemand(Base):
    """Students from other departments taking our courses, and courses offered only to other departments."""

    __tablename__ = "other_demand"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    course_code: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[str | None] = mapped_column(Text)
    cohort: Mapped[str | None] = mapped_column(Text)
    students: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)
    only_other_dept: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), nullable=False)
    __table_args__ = (
        CheckConstraint(f"cohort IS NULL OR {_in('cohort', COHORTS)}", name="cohort"),
        CheckConstraint("students IS NULL OR students >= 0", name="students"),
        CheckConstraint(CODE_TEXT, name="course_code"),
        CheckConstraint("only_other_dept = 1 OR (department IS NOT NULL AND students IS NOT NULL)", name="demand"),
    )


class LabCategory(Base):
    """Lab lists of a term: core, restricted per program, elective (a lab may be in several)."""

    __tablename__ = "lab_category"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    course_code: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), nullable=False)
    __table_args__ = (
        UniqueConstraint("term_id", "course_code", "category", name="uq_lab_category_row"),
        CheckConstraint(_in("category", LAB_CATEGORIES), name="category"),
        CheckConstraint(CODE_TEXT, name="course_code"),
    )
