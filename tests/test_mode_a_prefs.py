"""Mode A ignores professor preferences (both passes); hard professor rules and department rules stay. B uses them."""

import core.solve as cs
from api.routes import _solve_a, _solve_b
from tests.test_dept_rules import _five_lectures_for_x

HARD = {"id": "H1", "type": "instructor_days", "hard": True, "params": {"instructor_id": "X", "allowed_patterns": ["MWF", "TR"]}}


def built(monkeypatch, run) -> list[list[dict]]:
    seen, real = [], cs._build
    monkeypatch.setattr(cs, "_build", lambda term, cons, *a, **k: seen.append(cons) or real(term, cons, *a, **k))
    run()
    return seen


def test_a_model_has_no_professor_preferences_b_does(monkeypatch):
    raw, rules = _five_lectures_for_x()
    rules = rules + [HARD]
    a = built(monkeypatch, lambda: _solve_a(raw, rules, 10))
    assert a and all({c["id"] for c in cons} == {"D6", "H1"} for cons in a)  # dept soft + professor hard kept
    b = built(monkeypatch, lambda: _solve_b(raw, rules, 10, []))
    assert any("P1" in {c["id"] for c in cons} for cons in b)
