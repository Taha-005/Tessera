"""Database tables (SQLAlchemy 2.x). Changed only together with a new Alembic migration.

Allowed values are CHECK constraints, required fields are NOT NULL, foreign keys are enforced
(db/engine.py turns them on for every connection). One line per table: db/README.md.
"""

from __future__ import annotations

from sqlalchemy import (JSON, Boolean, CheckConstraint, Float, ForeignKey, ForeignKeyConstraint, Integer, MetaData,
                        String, Text, UniqueConstraint, text)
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
    approved_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("schedule_version.id", use_alter=True, name="fk_term_approved_version_id_schedule_version"))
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
    """Academic ranks (editable list). courses_required = the REQUIRED teaching load per term (courses), the
    default target of "full-timers first"; empty = not given (the solver's estimate is used)."""

    __tablename__ = "rank"
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    courses_required: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (CheckConstraint("trim(name) <> ''", name="name"),
                      CheckConstraint("courses_required IS NULL OR (courses_required >= 0 AND courses_required <= 20)",
                                      name="courses_required"))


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
    level: Mapped[str | None] = mapped_column(Text)          # B7: the "Level" column, as written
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


# ------------------------------------------------------------------ stage 8: saved schedules

ORIGINS = ("tessera", "department")
VERSION_STATUS = ("draft", "approved")


class ScheduleVersion(Base):
    """A saved timetable of a term (numbered per term). Approved versions and their rows can never change."""

    __tablename__ = "schedule_version"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    inputs: Mapped[dict | None] = mapped_column(JSON)
    solver_commit: Mapped[str | None] = mapped_column(Text)
    seed: Mapped[int | None] = mapped_column(Integer)
    time_limit: Mapped[float | None] = mapped_column(Float)
    check: Mapped[dict | None] = mapped_column(JSON)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    approved_at: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # B5: the solver's whole answer (drafts saved automatically)
    __table_args__ = (
        UniqueConstraint("term_id", "number", name="uq_schedule_version_term_number"),
        CheckConstraint("number >= 1", name="number"),
        CheckConstraint(_in("origin", ORIGINS), name="origin"),
        CheckConstraint("mode IS NULL OR mode IN ('A', 'B')", name="mode"),
        CheckConstraint(_in("status", VERSION_STATUS), name="status"),
        CheckConstraint("(status = 'approved') = (approved_at IS NOT NULL)", name="approved_at"),
    )


class ScheduleRow(Base):
    """One meeting of a saved version, in the department's Excel layout (plus base_course and part)."""

    __tablename__ = "schedule_row"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("schedule_version.id", ondelete="CASCADE"), nullable=False)
    crn: Mapped[str | None] = mapped_column(Text)          # empty for Tessera
    level: Mapped[str | None] = mapped_column(Text)
    course: Mapped[str] = mapped_column(Text, nullable=False)   # as shown: EECE 210, EECE 210r, EECE 230 lab
    base_course: Mapped[str] = mapped_column(Text, nullable=False)  # the course it belongs to: EECE 210
    part: Mapped[str] = mapped_column(Text, nullable=False)     # lecture / recitation / lab
    title: Mapped[str | None] = mapped_column(Text)
    credits: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(Text)
    major: Mapped[str | None] = mapped_column(Text)
    restriction: Mapped[str | None] = mapped_column(Text)
    days: Mapped[str | None] = mapped_column(Text)
    start: Mapped[str | None] = mapped_column(Text)
    end: Mapped[str | None] = mapped_column(Text)
    room: Mapped[str | None] = mapped_column(Text)         # empty for Tessera
    min_cap: Mapped[int | None] = mapped_column(Integer)
    max_cap: Mapped[int | None] = mapped_column(Integer)
    instructor: Mapped[int | None] = mapped_column(ForeignKey("person.id"))
    instructor_name: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint(_in("part", MEETING_KINDS), name="part"),
        CheckConstraint(f"days IS NULL OR {_in('days', DAY_SETS)}", name="days"),
        CheckConstraint(f'(start IS NULL AND "end" IS NULL) OR (start {HHMM} AND "end" {HHMM} AND start < "end")',
                        name="time"),
        CheckConstraint("crn IS NULL OR crn GLOB '[0-9][0-9][0-9][0-9][0-9]'", name="crn"),
    )


# Approved versions are frozen in SQL (also used by the migration).
SCHEDULE_TRIGGERS = [
    """CREATE TRIGGER schedule_version_no_approved_insert BEFORE INSERT ON schedule_version
       WHEN NEW.status = 'approved'
       BEGIN SELECT RAISE(ABORT, 'save a schedule version as a draft, then approve it'); END""",
    """CREATE TRIGGER schedule_version_frozen_update BEFORE UPDATE ON schedule_version
       WHEN OLD.status = 'approved'
       BEGIN SELECT RAISE(ABORT, 'an approved schedule version cannot be changed'); END""",
    """CREATE TRIGGER schedule_version_frozen_delete BEFORE DELETE ON schedule_version
       WHEN OLD.status = 'approved'
       BEGIN SELECT RAISE(ABORT, 'an approved schedule version cannot be deleted'); END""",
    """CREATE TRIGGER schedule_row_frozen_insert BEFORE INSERT ON schedule_row
       WHEN (SELECT status FROM schedule_version WHERE id = NEW.version_id) = 'approved'
       BEGIN SELECT RAISE(ABORT, 'rows cannot be added to an approved schedule version'); END""",
    """CREATE TRIGGER schedule_row_frozen_update BEFORE UPDATE ON schedule_row
       WHEN (SELECT status FROM schedule_version WHERE id = OLD.version_id) = 'approved'
          OR (SELECT status FROM schedule_version WHERE id = NEW.version_id) = 'approved'
       BEGIN SELECT RAISE(ABORT, 'rows of an approved schedule version cannot be changed'); END""",
    """CREATE TRIGGER schedule_row_frozen_delete BEFORE DELETE ON schedule_row
       WHEN (SELECT status FROM schedule_version WHERE id = OLD.version_id) = 'approved'
       BEGIN SELECT RAISE(ABORT, 'rows of an approved schedule version cannot be deleted'); END""",
    """CREATE TRIGGER term_approved_version_check BEFORE UPDATE OF approved_version_id ON term
       WHEN NEW.approved_version_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM schedule_version v WHERE v.id = NEW.approved_version_id AND v.term_id = NEW.id
            AND v.status = 'approved')
       BEGIN SELECT RAISE(ABORT, 'a term can only point at one of its own approved versions'); END""",
]
TRIGGER_NAMES = ["schedule_version_no_approved_insert", "schedule_version_frozen_update",
                 "schedule_version_frozen_delete", "schedule_row_frozen_insert", "schedule_row_frozen_update",
                 "schedule_row_frozen_delete", "term_approved_version_check"]


# ------------------------------------------------------------------ stage 9: logs

LOG_ACTIONS = ("create", "update", "delete", "approve", "import")
LOG_BY = ("person", "agent", "import")


class ChangeLog(Base):
    """Every change, written in the same transaction as the change. Add-only (triggers refuse UPDATE/DELETE)."""

    __tablename__ = "change_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    term_id: Mapped[str | None] = mapped_column(ForeignKey("term.id"))
    what: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    by: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"))
    __table_args__ = (
        CheckConstraint(_in("action", LOG_ACTIONS), name="action"),
        CheckConstraint(_in("by", LOG_BY), name="by"),
        CheckConstraint("trim(what) <> ''", name="what"),
    )


class LlmCall(Base):
    """One LLM call (failures included). sent_text is exactly what was sent (before 2026-12-04: names were
    replaced by P01... codes). Add-only."""

    __tablename__ = "llm_call"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[str] = mapped_column(Text, nullable=False)
    term_id: Mapped[str | None] = mapped_column(ForeignKey("term.id"))
    step: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    model: Mapped[str | None] = mapped_column(Text)
    seconds: Mapped[float | None] = mapped_column(Float)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    retries: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    sent_text: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint("retries >= 0", name="retries"),
        CheckConstraint("seconds IS NULL OR seconds >= 0", name="seconds"),
        CheckConstraint("(prompt_tokens IS NULL OR prompt_tokens >= 0) AND "
                        "(completion_tokens IS NULL OR completion_tokens >= 0)", name="tokens"),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="cost"),
        CheckConstraint("ok = 1 OR error IS NOT NULL", name="error"),
    )


class LlmCallCode(Base):
    """B6 (until 2026-12-04, when names stopped being replaced by codes; no new rows since): which professor
    code (P01...) an LLM call's masked text held, and the person it stood for. Kept
    here only: the provider only ever saw the code. Add-only, like llm_call."""

    __tablename__ = "llm_call_code"
    call_id: Mapped[int] = mapped_column(ForeignKey("llm_call.id"), primary_key=True)
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("person.id"), index=True)  # None: no person matched
    __table_args__ = (CheckConstraint("code GLOB 'P[0-9]*'", name="code"),)


LOG_TRIGGERS = [
    f"""CREATE TRIGGER {t}_add_only_{op.lower()} BEFORE {op} ON {t}
       BEGIN SELECT RAISE(ABORT, '{t} is add-only: rows cannot be changed or deleted'); END"""
    for t in ("change_log", "llm_call") for op in ("UPDATE", "DELETE")]


# ------------------------------------------------------------------ data foundation B1: the workspace in the database


class Workspace(Base):
    """A term's working copy: exactly the app's workspace dict as JSON (solver results are pointers to
    schedule_version drafts, resolved when it is read). `version` goes up by one on every save."""

    __tablename__ = "workspace"
    term_id: Mapped[str] = mapped_column(ForeignKey("term.id"), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"))
    __table_args__ = (CheckConstraint("version >= 1", name="version"),)


class AppSetting(Base):
    """App-wide settings: exactly one row (id = 1). current_term_id = the term the app shows and edits."""

    __tablename__ = "app_setting"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    current_term_id: Mapped[str | None] = mapped_column(ForeignKey("term.id"))
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)


# ------------------------------------------------------------------ data foundation B3: course format


class CourseFormat(Base):
    """A course's usual structure, kept across terms: {"components": [...parts...], "sections": n}. A new term's
    offering starts from it; a term may differ (its own entry), and the difference is reported."""

    __tablename__ = "course_format"
    course_code: Mapped[str] = mapped_column(Text, primary_key=True)
    format: Mapped[dict] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (CheckConstraint(CODE_OK.replace("code", "course_code"), name="code"),)
