"""The presentation demo, end to end with the department defaults ON (the other tests run without them, which is
how these bugs went unseen): a full term built by one assistant proposal solves; the impossible version (the only
professor for EECE 370 teaches TR only, EECE 370 must be MWF) is explained with proven fixes, and the fix that keeps
every rule solves again as A and B."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import create_app

P = ["Abboud", "Bitar", "Chami", "Daher", "Eid", "Fares"]
COURSES = [("EECE 210", "Electric Circuits", 3, ["Abboud", "Bitar"]),
           ("EECE 230", "Introduction to Programming", 3, ["Chami", "Fares"]),
           ("EECE 310", "Electronics", 2, ["Bitar", "Daher"]),
           ("EECE 320", "Digital Systems Design", 2, ["Daher", "Eid"]),
           ("EECE 330", "Data Structures and Algorithms", 2, ["Chami", "Eid"]),
           ("EECE 350", "Computer Networks", 1, ["Fares"]),
           ("EECE 370", "Signals and Systems", 1, ["Abboud"])]
WHO = {"Abboud": ("Professor", "Full-time"), "Bitar": ("Associate Professor", "Full-time"),
       "Chami": ("Assistant Professor", "Full-time"), "Daher": ("Lecturer", "Part-time"),
       "Eid": ("Lecturer", "Full-time"), "Fares": ("Assistant Professor", "Full-time")}

def changes(impossible):
    ch = [("add_professor", {"name": p}) for p in P]
    for cid, title, n, pool in COURSES:
        ch.append(("add_course", {"course_id": cid, "title": title}))
        if n > 1:
            ch.append(("set_sections", {"course_id": cid, "sections": n}))
        ch.append(("edit_course", {"course_id": cid, "changes": {"pool": pool}}))
    for p, (rank, emp) in WHO.items():
        ch.append(("edit_card", {"name": p, "rank": rank, "employment": emp}))
    ch += [("edit_card", {"name": "Abboud", "fields": {"days": ["TR"], "counts": {"EECE 210": {"max": 2}}}}),
           ("add_rule", {"type": "instructor_time_window", "params": {"instructor_id": "Bitar", "earliest": "10:00"}}),
           ("edit_card", {"name": "Chami", "fields": {"days": ["MTWR"]}}),
           ("add_rule", {"type": "instructor_time_window", "params": {"instructor_id": "Daher", "latest": "14:00"}}),
           ("edit_card", {"name": "Daher", "fields": {"max_load": 2}}),
           ("edit_card", {"name": "Eid", "fields": {"max_load": 3, "preference": {"kind": "mornings", "weight": 3}}}),
           ("edit_card", {"name": "Fares", "fields": {"max_load": 3, "blocked": [{"days": "M", "start": "12:00", "end": "14:00"}]}}),
           ("add_rule", {"type": "no_clash_group", "params": {"course_ids": ["EECE 210", "EECE 230"], "mode": "every_section"}}),
           ("add_rule", {"type": "no_clash_group", "params": {"course_ids": ["EECE 310", "EECE 320"], "mode": "every_section"}}),
           ("add_rule", {"type": "course_days", "params": {"course_id": "EECE 350", "allowed_patterns": ["TR"]}}),
           ("add_rule", {"type": "component_time_window", "params": {"component": "lecture", "earliest": "09:00"}})]
    if impossible:
        ch.append(("add_rule", {"type": "course_days", "params": {"course_id": "EECE 370", "allowed_patterns": ["MWF"]}}))
    return ch



class Fake:
    """The assistant proposes the whole term at once; later calls (the explanation's wording) get plain text."""

    def __init__(self, ch):
        self.ch, self.n = ch, 0

    def chat_json(self, messages, step=""):
        self.n += 1
        if self.n == 1:
            return {"reply": "proposed", "propose": [{"tool": t, "args": a, "summary": t} for t, a in self.ch]}
        return {"explanation": "Abboud teaches only TR, but EECE 370 must be MWF.", "recommended_relax": None, "reply": "ok"}


def build(tmp_path, monkeypatch, impossible):
    monkeypatch.delenv("TESSERA_NO_DEFAULTS", raising=False)
    c = TestClient(create_app(tmp_path / "ws.json", lambda f=Fake(changes(impossible)): f))
    m = c.post("/api/assistant/chat", json={"text": "the whole term"}).json()["assistant"]["messages"][-1]
    assert all(x["ok"] for x in m["proposal"]["changes"]), [x["error"] for x in m["proposal"]["changes"] if not x["ok"]]
    c.post("/api/assistant/apply", json={"message_id": m["id"], "change_ids": [x["id"] for x in m["proposal"]["changes"]]})
    c.put("/api/settings", json={"time_limit": 10, "solve_mode": "students_profs"})
    return c


def test_impossible_demo_is_explained_and_fixed(tmp_path, monkeypatch):
    c = build(tmp_path, monkeypatch, True)
    ws = c.post("/api/solve/compare").json()
    assert ws["result"]["status"] == "NO_SOLUTION"
    assert {r["id"] for r in ws["result"]["conflict"]} == {"P1", "H7"}
    ws = c.post("/api/explain").json()  # crashed before: the count default (D7) was not prepared for the fix checks
    options = {o["id"]: o for g in ws["explanation"]["groups"] for o in g["options"]}
    assert {"P1", "H7"} <= set(options)
    keep = [o for o in options.values() if o["kind"] == "reassign" and "EECE 370" in o["label"]]
    assert keep, options
    ws = c.post("/api/fix", json={"options": [keep[0]["id"]]}).json()
    # before: re-solved preferences-first -> "D1/D6/D8 is always soft" (INVALID_INPUT), then a preferences clash
    assert ws["result"] is None
    for k in ("a", "b"):
        res = ws["compare"][k]
        assert res["status"].startswith("SOLVED") and res["check"]["passed"], res.get("errors")
        row = next(r for r in res["timetable"] if r["course"] == "EECE 370")
        assert row["instructor"] != "Abboud" and row["days"] == "MWF"
