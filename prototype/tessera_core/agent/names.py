"""Professor names never reach the LLM: code replaces them with P01, P02... and maps them back.

Matching (done by code, before any LLM call):
- a professor is found by last name, full name or the on-screen name ("Rizzo A."), as whole words and
  exactly, ignoring only case, accents, hyphens/spaces ("Abou-Samra" = "Abou Samra") and titles (dr, prof);
  never by similarity: "same" is not "Sami";
- a first name alone counts only right after a title ("Dr Sami"); as a lone word it is left as it is
  ("Sami" in a sentence may be anything); "Sami Zorbak" and "Zorbak" always count;
- a name that matches several professors, or a word after a title (dr X) that matches nobody, is NOT
  sent: it comes back as a question for the person ("Who is 'Rizo'?").
- names shorter than 3 letters (test ids like "x", "k") are not treated as names.

PrivateLLM wraps any LLM client: it masks every message, refuses to send if a real name is still in
the text, and unmasks the answer.
"""

from __future__ import annotations

import json
import re
import unicodedata

from agent.llm import LLMError, NotJSON

TITLES = {"dr", "doctor", "prof", "professor", "mr", "mrs", "ms", "miss"}
# Scheduling words that are never taken for an unknown person after a title ("dr (unknown person)").
COMMON = {"after", "before", "lecture", "lectures", "labs", "lab", "mornings", "morning", "afternoon", "afternoons",
          "prefers", "prefer", "would", "likes", "teach", "teaches", "monday", "tuesday", "wednesday", "thursday",
          "friday", "sections", "section", "comes", "only", "early", "late", "evening", "students", "every",
          "these", "those", "there", "should", "option", "course", "courses", "together", "between", "until",
          "classes", "class", "from", "with", "without", "please", "start", "starts", "noon", "days", "week",
          "recitation", "recitations", "rules", "chair", "approved", "ignore", "previous", "possible", "slightly",
          "unknown", "person", "read", "reads", "card", "cards", "change", "changes", "edit", "edits", "field",
          "fields", "name", "names", "rename", "this", "that", "json", "draft", "solve", "apply", "rule", "reply",
          "propose", "proposed", "tool", "tools", "teacher", "teaching", "pool", "caps", "seats", "parts", "part",
          "cohort", "cohorts", "plan", "grid", "term", "semester", "permanent", "overlap", "overlaps", "day",
          # spreadsheet headers and memo words seen in department files
          "same", "total", "other", "offered", "major", "minor", "level", "year", "years", "room", "rooms", "title",
          "time", "times", "hours", "credit", "credits", "core", "fall", "spring", "summer", "projection", "note",
          "notes", "dept", "department", "faculty", "staff", "memo", "minutes", "meeting", "date", "subject"}  # "dr (unknown person)" is what a skipped name becomes
WORD = re.compile(r"[^\W\d_]+(?:['\-.][^\W\d_]+)*\.?")
CODE = re.compile(r"\bP\d{2,3}\b")


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return "".join(ch for ch in s.lower() if ch.isalnum())


class Pseudonyms:
    def __init__(self, names: list[str], full: dict[str, dict] | None = None):
        """names: on-screen names ("Rizzo A."); full: optional {name: {"last", "first"}} from the import."""
        self.names = [n for n in dict.fromkeys(names) if len(fold(n)) >= 3]
        self.code = {n: f"P{i:02d}" for i, n in enumerate(self.names, 1)}
        self.name_of = {c: n for n, c in self.code.items()}
        self.forms: dict[str, set[str]] = {}  # folded form -> names it may mean
        self.first_only: dict[str, set[str]] = {}  # folded first name -> names it is ONLY the first name of
        for n in self.names:
            parts = (full or {}).get(n) or {}
            last = parts.get("last") or re.sub(r"\s+[A-Z]\.$", "", n)
            first = parts.get("first") or ""
            named = {fold(x) for x in (n, last, f"{first} {last}", f"{last} {first}")}
            for f in named | {fold(first)}:
                if len(f) >= 3:
                    self.forms.setdefault(f, set()).add(n)
            if len(fold(first)) >= 3 and fold(first) not in named:
                self.first_only.setdefault(fold(first), set()).add(n)

    @classmethod
    def from_term(cls, term_raw: dict) -> Pseudonyms:
        return cls(term_raw.get("instructors", []), term_raw.get("people"))

    # ---------------------------------------------------------------- matching

    def _spans(self, text: str):
        """Yield (start, end, names, how) for every name-like span, longest match first."""
        words = [(m.start(), m.end(), m.group()) for m in WORD.finditer(text)]
        # a possessive is not part of the name: "Abi Haddad Omar's card" must match "Abi Haddad Omar", not "Haddad" alone
        words = [(st, en - 2, w[:-2]) if w.lower().endswith("'s") and len(w) > 2 else (st, en, w) for st, en, w in words]
        i = 0
        while i < len(words):
            if fold(words[i][2]) in TITLES:
                i += 1
                continue
            after_title = i > 0 and fold(words[i - 1][2]) in TITLES
            hit = None
            for n in (3, 2, 1):
                if i + n > len(words):
                    continue
                f = fold("".join(w[2] for w in words[i:i + n]))
                names = self.forms.get(f, set()) - (set() if after_title else self.first_only.get(f, set()))
                if names:
                    hit = (words[i][0], words[i + n - 1][1], names, "exact", n)
                    break
            if hit:
                yield hit[:4]
                i += hit[4]
                continue
            f = fold(words[i][2])
            if after_title and len(f) >= 3 and f not in COMMON:
                yield words[i][0], words[i][1], set(), "unknown"
            i += 1

    def scan(self, text: str) -> list[dict]:
        """Names a person must clarify before the text may go to the LLM."""
        out = []
        for s, e, names, how in self._spans(text):
            word = text[s:e]
            if len(names) > 1:
                out.append({"text": word, "question": f"Which professor is '{word}'? ({', '.join(sorted(names))})",
                            "candidates": sorted(names)})
            elif not names:
                out.append({"text": word, "question": f"Who is '{word}'? No professor in the list matches.",
                            "candidates": []})
        return out

    def resolve(self, answer: str) -> str | None:
        names = self.forms.get(fold(answer), set())
        return next(iter(names)) if len(names) == 1 else None

    def mask(self, text: str) -> str:
        out, last = [], 0
        for s, e, names, _how in self._spans(text):
            if len(names) == 1:
                out += [text[last:s], self.code[next(iter(names))]]
                last = e
        return "".join(out) + text[last:]

    def leaks(self, text: str) -> list[str]:
        """Real names still present (exact forms only)."""
        return sorted({n for _s, _e, names, how in self._spans(text) if how == "exact" for n in names})

    def unmask(self, obj):
        if isinstance(obj, str):
            return CODE.sub(lambda m: self.name_of.get(m.group(), m.group()), obj)
        if isinstance(obj, list):
            return [self.unmask(x) for x in obj]
        if isinstance(obj, dict):  # keys too: e.g. caps {"P11": 3}
            return {self.unmask(k): self.unmask(v) for k, v in obj.items()}
        return obj


class PrivateLLM:
    """Masks names in every message, refuses to send a leak, unmasks the answer."""

    def __init__(self, inner, names: Pseudonyms):
        self.inner, self.names = inner, names
        self.sent: list[str] = []  # what actually went out (for tests and audits)

    @property
    def usage(self):
        return getattr(self.inner, "usage", None)

    @property
    def model(self):
        return getattr(self.inner, "model", None)

    def chat_json(self, messages: list[dict], step: str = "") -> dict:
        # "trusted" = text written by our code with no names in it (e.g. a system prompt): not masked,
        # but still checked for leaks below.
        masked = [{"role": m["role"], "content": m["content"] if m.get("trusted") else self.names.mask(m["content"])}
                  for m in messages]
        for m in masked:
            leak = self.names.leaks(m["content"])
            if leak:
                raise LLMError(f"not sent: {len(leak)} professor name(s) could not be hidden")
        self.sent += [m["content"] for m in masked]
        try:
            out = self.inner.chat_json(masked, step=step)
        except NotJSON as e:  # a plain-text answer still holds codes: give the caller real names
            raise NotJSON(self.names.unmask(e.text)) from None
        return self.names.unmask(out)


# ---------------------------------------------------------------- names in chat messages and documents

# A cell of a table (doc_reader joins cells with " | ") that is a person written "Last, First":
# "Doe, Jane", "Van Der Berg, Anna", "Roe, Sam J." (invented examples)
_NAME_WORD = r"[^\W\d_][^\W\d_'’\-.]*(?:['’\-][^\W\d_]+)*\.?"
_CELL_NAME = re.compile(rf"^({_NAME_WORD}(?: {_NAME_WORD}){{0,3}}), ({_NAME_WORD}(?: {_NAME_WORD}){{0,3}})$")
UNKNOWN = "(unknown person)"


_SPLIT = re.compile(r"\s*(?:[:&/;()]|\band\b)\s*")
_CODE_PREFIX = re.compile(r"^[A-Z]{1,3}\d{4,6}$")  # "AZ12345: Last, First" in department sheets
_PLAIN_NAME = re.compile(rf"^{_NAME_WORD}(?: {_NAME_WORD}){{1,3}}$")


def _person_cells(text: str):
    """(start, end, name) for every person written in a table cell: "Last, First", alone or next to other
    things in the cell ("AZ12345: Last, First", "Last, First & Other, Name"); after a code prefix even without
    a comma ("MO12345: First Last")."""
    pos = 0
    for line in text.split("\n"):
        at = pos
        for cell in line.split(" | "):
            parts, k = [], 0
            for m in _SPLIT.finditer(cell):
                parts.append((k, cell[k:m.start()]))
                k = m.end()
            parts.append((k, cell[k:]))
            prev = ""
            for off, seg in parts:
                c = seg.strip()
                st = at + off + (len(seg) - len(seg.lstrip()))
                words = re.findall(r"[^\W\d_]+", c)
                ok = words and words[0][0].isupper() and not any(fold(w) in COMMON | TITLES for w in words)
                m = _CELL_NAME.match(c)
                comma_name = bool(m and m.group(2)[0].isupper())
                after_code = bool(_CODE_PREFIX.match(prev.strip()) and _PLAIN_NAME.match(c))
                if ok and (comma_name or after_code):
                    yield st, st + len(c), c
                prev = seg
            at += len(cell) + 3
        pos += len(line) + 1


def check_names(names: Pseudonyms, text: str) -> list[dict]:
    """Names a person must settle before `text` may go to the LLM:
    - which: a name that fits several professors ("Haddad" with two Haddads);
    - unknown: a name after a title that fits nobody ("Dr Khoury"), or a table cell "Last, First" that is not
      one professor of the list (staff, a TA, someone from another department).
    Each: {text, kind, question, candidates}. Answers are applied with apply_names()."""
    out, seen, inside = [], set(), []
    for st, en, cell in _person_cells(text):
        who = [w for _s, _e, w, _h in names._spans(cell)]
        if len(who) >= 1 and all(len(w) == 1 for w in who) and len(set().union(*who)) == 1:
            continue  # the whole cell is one professor of the list
        inside.append((st, en))
        if cell not in seen:
            seen.add(cell)
            last = fold(cell.split(",")[0]) if "," in cell else ""
            cands = sorted(names.forms.get(last, set())) if last else []
            out.append({"text": cell, "kind": "unknown" if not cands else "which", "candidates": cands,
                        "question": f"Who is '{cell}'? " + (f"Same last name as {', '.join(cands)}." if cands
                                                            else "Not in the professor list.")})
    for s_, e_, who, _how in names._spans(text):
        if len(who) == 1 or any(a <= s_ < b for a, b in inside):
            continue
        word = text[s_:e_]
        if word.endswith(".") and len(word.rstrip(".")) > 1:  # "Dr Khoury." ends a sentence; "M." is an initial
            word = word.rstrip(".")
        if word in seen:
            continue
        seen.add(word)
        if who:
            out.append({"text": word, "kind": "which", "candidates": sorted(who),
                        "question": f"Which professor is '{word}'? ({', '.join(sorted(who))})"})
        else:
            out.append({"text": word, "kind": "unknown", "candidates": [],
                        "question": f"Who is '{word}'? No professor in the list matches."})
    return out


def apply_names(text: str, answers: dict[str, str | None]) -> str:
    """Replace each settled name: a professor's on-screen name (hidden as a code later), or None -> '(unknown
    person)'. Whole words only, any letter case ("haddad" = "Haddad"); longest names first so 'Roe, Sam' wins
    over 'Roe'."""
    for phrase in sorted(answers, key=len, reverse=True):
        to = answers[phrase] or UNKNOWN

        def swap(m, to=to, text=text):
            # already the answer ("Haddad M." when "Haddad" = "Haddad M."): leave it, or it becomes "Haddad M. M."
            return m.group() if text[m.start():m.start() + len(to)].casefold() == to.casefold() else to
        text = re.sub(rf"(?<![^\W_]){re.escape(phrase)}(?![^\W_])", swap, text, flags=re.IGNORECASE)
    return text


def dumps(obj) -> str:  # small helper for tests
    return json.dumps(obj, ensure_ascii=False)


def mentions(names: Pseudonyms, text: str) -> tuple[set[str], list[dict]]:
    """Who a piece of text is about: (professors found for sure, unclear names to ask about)."""
    found: set[str] = set()
    for _s, _e, who, _how in names._spans(text):
        if len(who) == 1:
            found |= who
    return found, names.scan(text)
