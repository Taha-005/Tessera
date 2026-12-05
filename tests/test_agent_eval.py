"""eval/agent_eval.py grades the AI's readings through the app itself and writes traces. Here a scripted AI stands in
for the real one (no key, no cost), so the grading and the trace are checked before the paid run."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def agent_eval():
    """eval/agent_eval.py, wherever the app folder sits (before or after the layout move)."""
    for p in (HERE, *HERE.parents):
        script = p / "eval" / "agent_eval.py"
        if script.is_file():
            sys.path.insert(0, str(script.parent))
            try:
                spec = importlib.util.spec_from_file_location("agent_eval", script)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            finally:
                sys.path.remove(str(script.parent))
            return module, script.parent
    pytest.skip("eval/agent_eval.py not found")


class ScriptedAI:
    """Reads Okafor's note right, asks about the unclear Novak, and gets Moreau's time wrong."""
    on_call = None

    def chat_json(self, messages, step=""):
        text = messages[-1]["content"]
        if self.on_call:
            self.on_call({"step": step, "model": "scripted", "seconds": 0.0, "prompt_tokens": 1, "completion_tokens": 1,
                          "cost_usd": 0.001, "ok": True, "error": None, "retries": 0, "sent_text": text})
        if "Okafor can only come on Tuesdays and Thursdays" in text:
            return {"constraints": [{"id": "C1", "type": "instructor_days", "hard": True, "source": "Okafor can only come",
                                     "params": {"instructor_id": "Okafor", "allowed_patterns": ["TR"]}}]}
        if "Novak can only come MWF" in text:
            return {"constraints": [], "questions": [{"note": "Novak can only come MWF.",
                                                      "question": "Which Novak do you mean?"}]}
        if "Moreau has to leave campus by 2pm" in text:
            return {"constraints": [{"id": "C1", "type": "instructor_time_window", "hard": True, "source": "Moreau",
                                     "params": {"instructor_id": "Moreau", "latest": "16:00"}}]}
        return {"constraints": []}


def test_agent_eval_grades_right_wrong_and_questions_and_traces_the_timetable_before_and_after(tmp_path):
    ae, folder = agent_eval()
    cases = json.loads((folder / "notes_cases.json").read_text(encoding="utf-8"))
    keep = {"days-tr", "unclear-name", "leave-by"}
    cases["cases"] = [c for c in cases["cases"] if c["id"] in keep]
    rows, traced = ae.run_agent(cases, tmp_path, ai=ScriptedAI())
    by = {r["id"]: r for r in rows}

    assert by["days-tr"]["correct"] and by["days-tr"]["right"] == 1
    assert by["unclear-name"]["asked"] and by["unclear-name"]["correct"]      # a question is what was expected
    assert not by["leave-by"]["correct"] and by["leave-by"]["missed"] == 1    # 16:00 instead of 14:00
    assert all(r["calls"] >= 1 and r["cost_usd"] > 0 for r in rows)          # every call recorded and costed

    t = json.loads((tmp_path / f"trace-right-{traced['right']}.json").read_text(encoding="utf-8"))
    assert t["case"] == "days-tr" and t["pending_rules"][0]["type"] == "instructor_days"
    assert "Okafor can only come on Tuesdays and Thursdays" in json.dumps(t["steps"][0]["sent_to_ai"])
    before, after = t["before_approval"], t["after_approval_and_solve"]
    assert before["checker_passed"] and after["checker_passed"]
    assert all(m.split()[0] == "TR" for m in after["week"]["Okafor"])      # the approved rule shaped the timetable
    assert len(after["rules_used"]) == len(before["rules_used"]) + 1         # pending was not used before approval
