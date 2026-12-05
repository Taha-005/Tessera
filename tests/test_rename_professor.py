"""Renaming a professor moves everything about them: sections, can-teach lists, rules, the card and
the timetables already solved. Nothing stays behind under the old name."""

from fastapi.testclient import TestClient

from api.main import create_app


def client(tmp_path):
    c = TestClient(create_app(tmp_path / "ws.json", lambda: None))
    c.post("/api/workspace/example", json={"which": "hard"})
    c.put("/api/settings", json={"time_limit": 10})
    return c


def leftovers(ws, old):
    """Paths in the workspace whose value or key is exactly the old name (skips the A/B switch)."""
    found = []

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == old:
                    found.append(f"{path}/{k} (key)")
                if not (path.endswith("/compare") and k == "shown"):
                    walk(v, f"{path}/{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")
        elif o == old:
            found.append(path)

    walk({k: v for k, v in ws.items() if k != "history"}, "")
    return found


def test_rename_moves_card_rules_pool_and_timetable(tmp_path):
    c = client(tmp_path)
    c.post("/api/professors/rename", json={"old": "a", "new": "Oldname"})
    c.put("/api/cards/Oldname", json={"notes": "only TR", "fields": {"max_load": 3, "days": ["TR"]}})
    c.put("/api/cards/Oldname", json={"rank": "Professor"})
    ws = c.get("/api/workspace").json()
    course = next(x for x in ws["courses"] if any(s["instructor"] == "Oldname" for s in x["sections"]))
    course["pool"] = list(dict.fromkeys((course.get("pool") or []) + ["Oldname"]))
    assert c.put("/api/offering", json={"term_name": ws["term_name"], "slot_kinds": ws["slot_kinds"], "courses": ws["courses"], "instructors": ws["instructors"]}).status_code == 200
    c.post("/api/rules", json={"type": "instructor_time_window", "hard": True,
                               "params": {"instructor_id": "Oldname", "earliest": "10:00"}})
    solved = c.post("/api/solve", json={}).json()
    assert solved["result"]["status"].startswith("SOLVED")

    ws = c.post("/api/professors/rename", json={"old": "Oldname", "new": "Haddad"}).json()

    assert leftovers(ws, "Oldname") == []
    card = ws["cards"]["Haddad"]
    assert card["notes"] == "only TR" and card["fields"]["max_load"] == 3 and card["fields"]["days"] == ["TR"]
    me = next(p for p in ws["professors"] if p["name"] == "Haddad")
    assert me["rank"] == "Professor" and me["sections"] > 0
    assert "Oldname" not in [p["name"] for p in ws["professors"]]
    assert any(r.get("card") == "Haddad" and r["source"] == "professor card: Haddad" for r in ws["rules"])
    assert any(r["params"].get("instructor_id") == "Haddad" and r.get("origin") != "card" for r in ws["rules"])
    assert "Haddad" in [r.get("instructor") for r in ws["result"]["timetable"]]


def test_rename_refuses_empty_or_taken_names(tmp_path):
    c = client(tmp_path)
    assert c.post("/api/professors/rename", json={"old": "a", "new": "  "}).status_code == 400
    assert c.post("/api/professors/rename", json={"old": "a", "new": "b"}).status_code == 409
    assert c.post("/api/professors/rename", json={"old": "nobody", "new": "x2"}).status_code == 404
