"""The unified assistant's LLM loop. The LLM only reads (through read tools) and PROPOSES edits; it never
changes anything itself. Everything it sees goes through PrivateLLM (professor names become P01...).

One turn:
  1. the LLM gets the tool list, a short overview, the focus (e.g. a professor's card), the last few turns
     and the request; it answers JSON {reply, read, propose, run};
  2. read calls are run and their results given back (at most MAX_ROUNDS rounds);
  3. what is left is the reply, the proposed edits (for Apply) and run requests (solve -> draft).
"""

from __future__ import annotations

import json
from typing import Any, Callable

MAX_ROUNDS = 3
HISTORY_TURNS = 6
RESULT_CHARS = 7000

SYSTEM = """You are the scheduling assistant of a university engineering department (EECE).
You help with planning (projections, core plan, seats, sections), courses, professors and their cards,
rules, and the timetable. Professor names appear as codes like P07: use the codes exactly as given.

You act ONLY through the tools listed below.
- read tools run at once and you get their results. Read before you answer: never guess numbers.
- edit tools are only PROPOSED. A person sees each change with before/after and presses Apply.
  Never say an edit is done; say what you propose.
- run "solve" makes a DRAFT timetable; only a person can decide to use it.

Answer JSON only:
{"reply": "short plain answer or question", "read": [{"tool": "...", "args": {}}],
 "propose": [{"tool": "...", "args": {}, "summary": "one line in plain words"}], "run": [{"tool": "solve", "args": {}}]}
- Need data? Return read calls and an empty reply; you get the results and are asked again.
- A request that changes several things: several propose items, in the order they must happen
  (e.g. add sections before assigning them).
- Unclear request (which course? which professor? this semester or permanent?): ask ONE short question
  in reply and propose nothing. Rules default to scope "term" (this semester) unless the person says permanent.
- Change only what the person asked for: never "while at it" edits to other people, courses or rules.
- Caps limit how many sections the solver may give someone; to make a person teach given sections, use
  assign_sections (sections must exist: when adding sections, new ids continue the numbering, e.g. 16 -> 17, 18).
- Do not invent rule ids, course codes, section ids or option ids: take them from tool results.
- Keep replies short: the answer first, then one line of why.

Tools (name [kind]: what it does; params, ? = optional):
"""


def tool_text(catalog: list[dict]) -> str:
    lines = []
    for t in catalog:
        ps = ", ".join(f"{k}: {v}" for k, v in t["params"].items()) or "no params"
        lines.append(f"- {t['name']} [{t['kind']}]: {t['doc']} ({ps})")
    return "\n".join(lines)


def _clip(obj: Any) -> str:
    s = json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= RESULT_CHARS else s[:RESULT_CHARS] + " ...(cut)"


def turn(llm, catalog: list[dict], overview: dict, history: list[dict], text: str, focus: str | None,
         read: Callable[[str, dict], Any]) -> dict:
    """Run one turn. `read(tool, args)` runs a read tool (raises on error). Returns
    {reply, propose: [...], run: [...], reads: [tool names], problems: [...]}."""
    kinds = {t["name"]: t["kind"] for t in catalog}
    msgs = [{"role": "system", "content": SYSTEM + tool_text(catalog), "trusted": True},
            {"role": "user", "content": "Context (overview of the term): " + _clip(overview)
             + (f"\nThe person is looking at professor {focus}'s card: questions without a name are about {focus}."
                if focus else "")},
            {"role": "assistant", "content": '{"reply": "Ready."}'}]
    for h in history[-HISTORY_TURNS:]:
        msgs.append({"role": "user" if h["role"] == "user" else "assistant", "content": h["text"] or "(proposal)"})
    msgs.append({"role": "user", "content": text})
    reads, problems = [], []
    out: dict = {}
    for rnd in range(MAX_ROUNDS + 1):
        out = llm.chat_json(msgs, step="assistant")
        calls = [c for c in out.get("read") or [] if isinstance(c, dict)]
        # an edit or run asked as "read" is moved to where it belongs (and vice versa below)
        wanted = [c for c in calls if kinds.get(c.get("tool")) == "read"]
        if not wanted or rnd == MAX_ROUNDS:
            break
        results = []
        for c in wanted:
            reads.append(c["tool"])
            try:
                results.append({"tool": c["tool"], "args": c.get("args") or {}, "result": read(c["tool"], c.get("args") or {})})
            except Exception as e:  # noqa: BLE001 - the error goes back to the LLM as data
                results.append({"tool": c["tool"], "args": c.get("args") or {}, "error": str(e)})
        msgs.append({"role": "assistant", "content": json.dumps(out, ensure_ascii=False)})
        msgs.append({"role": "user", "content": "Results: " + _clip(results)
                     + "\nNow answer (reply / propose / run). Read more only if really needed."})
    propose, run = [], []
    for c in (out.get("propose") or []) + (out.get("run") or []) + (out.get("read") or []):
        if not isinstance(c, dict):
            continue
        k = kinds.get(c.get("tool"))
        if k == "edit":
            propose.append({"tool": c["tool"], "args": c.get("args") or {},
                            "summary": (c.get("summary") or c["tool"]).strip()})
        elif k == "run":
            run.append({"tool": c["tool"], "args": c.get("args") or {}})
        elif k is None:
            problems.append(f"unknown tool {c.get('tool')!r} ignored")
    return {"reply": (out.get("reply") or "").strip(), "propose": propose, "run": run[:1], "reads": reads,
            "problems": problems}
