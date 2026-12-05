"""How well the notes agent turns staff notes into rules: accuracy, cost and time per note, against a
hand-written answer key (eval/notes_cases.json, invented professors), compared with the simpler design
(eval/simple_parser.py: patterns, no AI). Also writes traces of one correct and one wrong reading.

  python eval/agent_eval.py --out reports/agent-eval.json --traces reports/traces       # real AI: needs the key
  python eval/agent_eval.py --parser-only --out reports/agent-eval-parser.json          # no key, no cost

The agent runs through the app itself (POST /api/notes/read): the same prompt, input check, repair round and pending
rules as in use (professor names are sent as written, as in the app since PR #32). Every call is recorded in llm_call (time, tokens, cost), as in the app.
All data is invented, so the outputs may be committed.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness import APP, commit, machine  # noqa: E402  (puts the app on the path)

os.environ.setdefault("TESSERA_DB", str(Path(tempfile.mkdtemp()) / "agent_eval.db"))
os.environ.setdefault("TESSERA_FILES", str(Path(tempfile.mkdtemp())))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from agent.llm import OpenRouterLLM, load_env  # noqa: E402
from api.main import create_app  # noqa: E402
from db.engine import transaction  # noqa: E402
from db.models import LlmCall  # noqa: E402
import simple_parser  # noqa: E402


def norm(v):
    if isinstance(v, list):
        return sorted(norm(x) for x in v)
    if isinstance(v, str) and len(v) in (4, 5) and ":" in v:
        h, m = v.split(":")
        return f"{int(h):02d}:{m}"
    return v


def matches(pred: dict, gold: dict) -> bool:
    if pred.get("type") != gold["type"] or bool(pred.get("hard", True)) != bool(gold["hard"]):
        return False
    p = pred.get("params") or {}
    return (all(norm(p.get(k)) == norm(gold["params"][k]) for k in gold.get("match", [])) and
            all(p.get(k) not in (None, "", []) for k in gold.get("has", [])))


def grade(preds: list[dict], gold: list[dict]) -> dict:
    left, tp = list(preds), 0
    for g in gold:
        hit = next((p for p in left if matches(p, g)), None)
        if hit:
            left.remove(hit)
            tp += 1
    return {"right": tp, "missed": len(gold) - tp, "extra": len(left)}


class Tap:
    """Sits between the app and the AI client: keeps exactly what was sent and the reply."""

    def __init__(self, inner, log):
        self.__dict__["inner"], self.__dict__["log"] = inner, log

    def __getattr__(self, k):
        return getattr(self.inner, k)

    def __setattr__(self, k, v):                     # on_call (the recorder) goes to the real client
        setattr(self.inner, k, v)

    def chat_json(self, messages, step=""):
        entry = {"step": step, "sent": copy.deepcopy(messages)}
        self.log.append(entry)
        entry["reply"] = out = self.inner.chat_json(messages, step=step)
        return out


class FakeAI:
    """For a dry run of the whole path (--fake-ai): answers with no rules, reports each call like the real client."""
    on_call = None

    def chat_json(self, messages, step=""):
        if self.on_call:
            self.on_call({"step": step, "model": "fake", "seconds": 0.0, "prompt_tokens": 1, "completion_tokens": 1,
                          "cost_usd": 0.0, "ok": True, "error": None, "retries": 0,
                          "sent_text": "\n".join(m["content"] for m in messages)})
        return {"constraints": []}


def run_agent(cases: dict, traces_dir: Path | None, fake: bool = False, ai=None) -> tuple[list[dict], dict]:
    """`ai`: a client to use instead of the real one (tests pass a scripted one)."""
    log: list[dict] = []
    cl = TestClient(create_app(None, lambda: Tap(ai or (FakeAI() if fake else OpenRouterLLM()), log)))
    term = cases["term"]
    cl.put("/api/settings", json={"time_limit": 10})
    r = cl.put("/api/offering", json={"term_name": term["term"], "slot_kinds": term["slot_kinds"],
                                      "courses": term["courses"], "instructors": term["instructors"]})
    assert r.status_code == 200, r.text
    store = cl.app.state.store
    out, traced = [], {"right": None, "wrong": None}
    for case in cases["cases"]:
        with store.lock:                               # each note on its own: no rules or questions carried over
            store.ws["rules"] = [x for x in store.ws["rules"] if x.get("origin") == "default"]
            store.ws["questions"], store.ws["checker_rejected"] = [], []
            store.save()
        with transaction() as s:
            last = s.scalar(select(LlmCall.id).order_by(LlmCall.id.desc()).limit(1)) or 0
        n_log = len(log)
        cl.put("/api/notes", json={"notes": case["note"]})
        t0 = time.perf_counter()
        r = cl.post("/api/notes/read")
        wall = round(time.perf_counter() - t0, 2)
        ws = cl.get("/api/workspace").json()
        preds = [{"type": x["type"], "hard": x["hard"], "params": x["params"]}
                 for x in ws["rules"] if x.get("origin") == "agent" and x["status"] == "pending"]
        # any open question counts: since PR #32 the AI asks about unclear names itself, so questions carry no "kind"
        asked = any(q.get("status") == "open" for q in ws.get("questions") or [])
        with transaction() as s:
            calls = s.scalars(select(LlmCall).where(LlmCall.id > last)).all()
            usage = {"calls": len(calls), "ok": all(c.ok for c in calls),
                     "seconds": round(sum(c.seconds or 0 for c in calls), 2),
                     "tokens": sum((c.prompt_tokens or 0) + (c.completion_tokens or 0) for c in calls),
                     "cost_usd": round(sum(c.cost_usd or 0 for c in calls), 6),
                     "model": calls[-1].model if calls else None}
        g = grade(preds, case["expected"])
        correct = g["missed"] == 0 and g["extra"] == 0 and asked == bool(case.get("expect_question"))
        row = {"id": case["id"], "kind": case["kind"], "status": r.status_code, **g, "asked": asked,
               "correct": correct, "rejected_by_check": len(ws.get("checker_rejected") or []),
               "wall_seconds": wall, **usage}
        out.append(row)
        print(f"{case['id']:18} {'OK ' if correct else 'BAD'} right={g['right']} missed={g['missed']} "
              f"extra={g['extra']} {usage['seconds']}s ${usage['cost_usd']}", flush=True)
        key = "right" if correct else "wrong"
        if traces_dir and traced[key] is None and usage["calls"]:
            traced[key] = case["id"]
            trace(cl, case, log[n_log:], preds, ws, usage, traces_dir / f"trace-{key}-{case['id']}.json")
    return out, traced


def week(res: dict, who: set) -> dict:
    """Each named professor's meetings in a solved timetable: {professor: ["TR 09:30 EECE 210-1", ...]}."""
    out: dict = {p: [] for p in sorted(who)}
    for r in res.get("timetable") or []:
        if r.get("instructor") in out:
            start = r.get("start")
            hhmm = f"{start // 60:02d}:{start % 60:02d}" if isinstance(start, int) else start
            out[r["instructor"]].append(f"{r.get('days')} {hhmm} {r.get('section')}")
    return {p: sorted(v) for p, v in out.items()}


def trace(cl, case, calls, preds, ws, usage, path: Path) -> None:
    """One reading, end to end: the note, what was sent, the model's reply, what the input check did, the pending
    rules, and the timetable before and after a person approves them (Tessera solves both times)."""
    pending = [x for x in ws["rules"] if x.get("origin") == "agent" and x["status"] == "pending"]
    who = {x["params"].get("instructor_id") for x in pending} - {None}
    before = cl.post("/api/solve", json={}).json()["result"]     # pending rules are not used
    for x in pending:
        cl.patch(f"/api/rules/{x['id']}/status", json={"status": "approved"})
    res = cl.post("/api/solve", json={}).json()["result"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "case": case["id"], "note": case["note"], "expected": case["expected"],
        "steps": [{"step": c["step"], "sent_to_ai": c["sent"], "ai_reply": c.get("reply")} for c in calls],
        "input_check_rejected": ws.get("checker_rejected"), "questions": ws.get("questions"),
        "pending_rules": [{k: x[k] for k in ("id", "type", "hard", "params", "status")} for x in pending],
        "graded": grade(preds, case["expected"]), "usage": usage,
        "before_approval": {"status": before.get("status"), "rules_used": before.get("rules_used"),
                            "checker_passed": (before.get("check") or {}).get("passed"), "week": week(before, who)},
        "after_approval_and_solve": {"status": res.get("status"), "rules_used": res.get("rules_used"),
                                      "checker_passed": (res.get("check") or {}).get("passed"), "week": week(res, who)},
    }, indent=1, default=str), encoding="utf-8")


def run_parser(cases: dict) -> list[dict]:
    out = []
    for case in cases["cases"]:
        got = simple_parser.parse(case["note"], cases["term"]["instructors"])
        g = grade(got["constraints"], case["expected"])
        asked = bool(got["questions"])
        out.append({"id": case["id"], "kind": case["kind"], **g, "asked": asked,
                    "correct": g["missed"] == 0 and g["extra"] == 0 and asked == bool(case.get("expect_question"))})
    return out


def totals(rows: list[dict]) -> dict:
    n = len(rows)
    t = {"cases": n, "correct": sum(r["correct"] for r in rows),
         "rules_right": sum(r["right"] for r in rows), "rules_missed": sum(r["missed"] for r in rows),
         "rules_extra": sum(r["extra"] for r in rows)}
    if rows and "cost_usd" in rows[0]:
        paid = [r for r in rows if r["calls"]]
        t |= {"ai_calls": sum(r["calls"] for r in rows), "failed_calls": sum(not r["ok"] for r in paid),
              "cost_usd": round(sum(r["cost_usd"] for r in rows), 5),
              "cost_per_correct_case_usd": round(sum(r["cost_usd"] for r in rows) / max(t["correct"], 1), 5),
              "seconds_mean": round(sum(r["seconds"] for r in paid) / max(len(paid), 1), 2),
              "seconds_max": max((r["seconds"] for r in paid), default=0), "model": paid[-1]["model"] if paid else None}
    return t


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", type=Path, default=HERE / "notes_cases.json")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--traces", type=Path)
    ap.add_argument("--parser-only", action="store_true", help="only the simpler design: no key, no cost")
    ap.add_argument("--fake-ai", action="store_true", help="dry run of the whole agent path with a fake AI (no key)")
    a = ap.parse_args(argv)
    cases = json.loads(a.cases.read_text(encoding="utf-8"))
    parser = run_parser(cases)
    import hashlib
    report = {"commit": commit(), "machine": machine(), "cases_file": a.cases.name,
              "parser_sha256": hashlib.sha256((HERE / "simple_parser.py").read_bytes()).hexdigest()[:16],
              "command": "python eval/agent_eval.py " +
              " ".join(argv if argv is not None else sys.argv[1:]),
              "simple_parser": {"totals": totals(parser), "cases": parser}}
    print("simple parser:", report["simple_parser"]["totals"])
    if not a.parser_only:
        load_env()  # the key may be only in prototype/tessera_core/.env, as the README says
        if not a.fake_ai and not os.environ.get("OPENROUTER_API_KEY"):
            raise SystemExit("OPENROUTER_API_KEY is not set (or use --parser-only)")
        agent, traced = run_agent(cases, a.traces, fake=a.fake_ai)
        report["agent"] = {"totals": totals(agent), "cases": agent, "traces": traced}
        print("agent:", report["agent"]["totals"])
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print("written:", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
