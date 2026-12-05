"""Real-LLM trial of the unified assistant on a COPY of a workspace (the original is never touched).

  python scripts/assistant_trial.py [workspace_spring.json] [6,7,9]   (only some requests)

Each request starts a new chat. Prints the reply, what it read, each proposed change (with before/after,
errors, dependencies) and the cost. Nothing is applied.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from agent.llm import OpenRouterLLM, load_env  # noqa: E402
from api.main import create_app  # noqa: E402

REQUESTS = [
    "How many 321L sections do we need?",
    "Why is 311-3 at 8?",
    "Which cohorts have overlaps?",
    "Who teaches 290?",
    "Raise the CCE E2 projection to 150 and recompute the sections.",
    "Farah can teach 3 sections of 290 this term.",
    "Dr Nassar cannot come on Fridays this semester.",
    "Let the 230 labs use the full grid.",
    "Add 2 sections of 321L and give them to Khoury.",
    "Solve again.",
]


def main():
    load_env()
    src = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "workspace_spring.json")
    tmp = Path(tempfile.mkdtemp()) / "ws.json"
    shutil.copy(src, tmp)
    c = TestClient(create_app(tmp, OpenRouterLLM))  # a new client per request, as in the app
    start = c.get("/api/workspace").json()["usage"]
    prev = dict(start)
    only = {int(x) for x in sys.argv[2].split(",")} if len(sys.argv) > 2 else None
    for i, q in enumerate(REQUESTS, 1):
        if only and i not in only:
            continue
        c.post("/api/assistant/clear")
        r = c.post("/api/assistant/chat", json={"text": q})
        ws = r.json() if r.status_code == 200 else c.get("/api/workspace").json()
        u = ws["usage"]
        m = ws["assistant"]["messages"][-1] if ws["assistant"]["messages"] else {}
        print(f"\n[{i}] {q}")
        if r.status_code != 200:
            print("   ERROR", r.status_code, r.text[:300])
        print("   reply:", (m.get("text") or "").replace("\n", " ")[:600])
        if m.get("reads"):
            print("   read:", ", ".join(m["reads"]))
        for ch in (m.get("proposal") or {}).get("changes", []):
            flag = "OK " if ch["ok"] else "ERR"
            print(f"   {flag} {ch['id']} {ch['tool']} {ch['args']}  -- {ch['summary']}"
                  + (f"  (needs {', '.join(ch['needs'])})" if ch["needs"] else ""))
            if ch["error"]:
                print("        error:", ch["error"])
            for d in ch["diff"][:4]:
                print(f"        {d['what']}: {d['before']} -> {d['after']}")
            if len(ch["diff"]) > 4:
                print(f"        ... {len(ch['diff']) - 4} more")
        if m.get("ran"):
            print("   ran:", m["ran"])
        print(f"   calls {u['calls'] - prev['calls']}, ${u['cost_usd'] - prev['cost_usd']:.4f}")
        prev = dict(u)
    print(f"\nTOTAL: {u['calls'] - start['calls']} calls, ${u['cost_usd'] - start['cost_usd']:.4f}, "
          f"{u['seconds'] - start['seconds']:.0f} s of LLM time")
    sent = " ".join(x["text"] for x in ws.get("llm_sent", []))
    real = [n for n in ws["instructors"] if len(n) > 3 and n in sent]
    print("names that reached the LLM:", real or "none")


if __name__ == "__main__":
    main()
