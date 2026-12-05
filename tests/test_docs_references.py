"""The evidence documents cite tests by name (docs/failure-matrix.md, docs/threat-model.md, docs/agent-design.md). This keeps them
honest: every cited test must exist, so renaming or deleting one fails CI and names the document and the test."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent                      # the tests folder
DOCS = ("failure-matrix.md", "threat-model.md", "agent-design.md", "error-analysis.md", "testing.md", "interfaces.md")
CITE = re.compile(r"`(?:(test_\w+\.py))?::(test_\w+)`")    # `test_x.py::test_y` or `::test_y` (same file as before)


def find_docs() -> Path:
    """The repository's docs/ folder, wherever the app folder sits (works before and after the layout move)."""
    for p in (HERE, *HERE.parents):
        if (p / "docs" / DOCS[0]).is_file():
            return p / "docs"
    pytest.skip("docs/failure-matrix.md not found")


def citations(text: str) -> list[tuple[str, str]]:
    out, current = [], None
    for f, t in CITE.findall(text):
        current = f or current
        if current:
            out.append((current, t))
    return out


def test_every_test_cited_in_the_evidence_documents_exists():
    docs = find_docs()
    missing, n = [], 0
    for name in DOCS:
        path = docs / name
        if not path.is_file():
            continue
        for file, test in citations(path.read_text(encoding="utf-8")):
            n += 1
            src = HERE / file
            defined = src.is_file() and test in {fn.name for fn in ast.walk(ast.parse(src.read_text(encoding="utf-8")))
                                                 if isinstance(fn, ast.FunctionDef)}
            if not defined:
                missing.append(f"{name}: {file}::{test}")
    assert n > 0, "no citations found: did the citation format change?"
    assert not missing, "cited but not found:\n" + "\n".join(missing)


def test_the_check_detects_a_missing_test():
    """The check itself works: a made-up name is reported."""
    assert citations("`test_failures.py::test_F5_a_name_that_cannot_be_hidden_is_refused_and_nothing_is_sent`, "
                     "`::test_does_not_exist`") == [
        ("test_failures.py", "test_F5_a_name_that_cannot_be_hidden_is_refused_and_nothing_is_sent"),
        ("test_failures.py", "test_does_not_exist")]
    src = (HERE / "test_failures.py").read_text(encoding="utf-8")
    names = {fn.name for fn in ast.walk(ast.parse(src)) if isinstance(fn, ast.FunctionDef)}
    assert "test_does_not_exist" not in names
