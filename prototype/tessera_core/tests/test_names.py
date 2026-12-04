"""Professor names never reach the LLM (fake names below; no real data)."""

import copy

from fastapi.testclient import TestClient

from agent.extract import extract
from agent.names import PrivateLLM, Pseudonyms
from api.main import create_app
from tests.test_agent import FakeLLM

PEOPLE = {"Rizzo A.": {"last": "Rizzo", "first": "Ali"}, "Rizzo H.": {"last": "Rizzo", "first": "Hassan"},
          "Abou-Samra": {"last": "Abou-Samra", "first": "Ibrahim"}, "Nassar": {"last": "Nassar", "first": "Karim"},
          "Mhanna": {"last": "Mhanna", "first": "Rania"}}
P = Pseudonyms(list(PEOPLE), PEOPLE)
TERM = {"term": "t", "instructors": list(PEOPLE), "people": PEOPLE,
        "slot_kinds": {"MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00"]}},
        "courses": [{"id": "EECE 210", "component": "lecture", "slot_kinds": ["MWF"],
                     "sections": [{"id": f"EECE 210-{i}", "instructor": n} for i, n in enumerate(PEOPLE, 1)]}]}


def code(name):
    return P.code[name]


def test_exact_last_name_with_title():
    assert P.mask("Dr. Nassar comes TR") == f"Dr. {code('Nassar')} comes TR"


def test_first_name_only():
    assert P.mask("Rania prefers mornings") == f"{code('Mhanna')} prefers mornings"


def test_hyphen_and_space_variants():
    assert code("Abou-Samra") in P.mask("prof abou samra teaches TR")
    assert code("Abou-Samra") in P.mask("ABOU-SAMRA teaches TR")


def test_small_typo_with_one_close_match():
    assert P.mask("dr Nassor only MWF") == f"dr {code('Nassar')} only MWF"
    assert P.scan("dr Nassor only MWF") == []


def test_ambiguous_name_becomes_a_question():
    qs = P.scan("dr Rizzo comes TR")
    assert len(qs) == 1 and qs[0]["candidates"] == ["Rizzo A.", "Rizzo H."]
    assert P.mask("dr Ali Rizzo comes TR") == f"dr {code('Rizzo A.')} comes TR"  # full name is not ambiguous


def test_unknown_name_after_a_title_becomes_a_question():
    qs = P.scan("dr Haddad wants afternoons")
    assert len(qs) == 1 and qs[0]["text"] == "Haddad" and qs[0]["candidates"] == []


def test_no_real_name_is_sent_and_answers_are_mapped_back():
    notes = "dr Nassar comes TR\nRania prefers mornings\nprof Abou Samra only MWF"
    reply = {"constraints": [{"type": "instructor_days", "hard": True, "source": f"dr {code('Nassar')} comes TR",
                              "params": {"instructor_id": code("Nassar"), "allowed_patterns": ["TR"]}}]}
    fake = FakeLLM([reply])
    llm = PrivateLLM(fake, Pseudonyms.from_term(TERM))
    ex = extract(notes, copy.deepcopy(TERM), llm)
    sent = " ".join(m["content"] for _, msgs in fake.calls for m in msgs).lower()
    for n, p in PEOPLE.items():
        assert p["last"].lower().replace("-", "") not in sent.replace("-", "") and p["first"].lower() not in sent
    assert ex["constraints"][0]["params"]["instructor_id"] == "Nassar"  # mapped back, then input-checked
    assert ex["constraints"][0]["source"] == "dr Nassar comes TR"


def test_api_asks_about_unclear_names_before_calling_the_llm(tmp_path):
    calls = []
    client = TestClient(create_app(tmp_path / "ws.json", lambda: calls.append(1) or FakeLLM([])))
    ws = client.get("/api/workspace").json()
    t = copy.deepcopy(TERM)
    client.put("/api/offering", json={"term_name": "t", "slot_kinds": t["slot_kinds"], "courses": t["courses"],
                                      "instructors": t["instructors"]})
    client.put("/api/notes", json={"notes": "dr Rizzo comes TR"})
    ws = client.post("/api/notes/read").json()
    q = ws["questions"][0]
    assert q["kind"] == "name" and "Rizzo" in q["question"] and calls == []  # nothing sent
    assert client.post(f"/api/questions/{q['id']}/answer", json={"answer": "Zorro"}).status_code == 422
    ws = client.post(f"/api/questions/{q['id']}/answer", json={"answer": "Rizzo H."}).json()
    assert ws["notes"] == "dr Rizzo H. comes TR" and ws["questions"][0]["status"] == "answered"
    assert P.resolve("Hassan Rizzo") == "Rizzo H." and P.resolve("Rizzo") is None  # full name resolves; last alone can't


def test_unknown_person_can_be_skipped(tmp_path):
    client = TestClient(create_app(tmp_path / "ws.json", lambda: FakeLLM([])))
    t = copy.deepcopy(TERM)
    client.put("/api/offering", json={"term_name": "t", "slot_kinds": t["slot_kinds"], "courses": t["courses"],
                                      "instructors": t["instructors"]})
    client.put("/api/notes", json={"notes": "dr Haddad wants afternoons"})
    q = client.post("/api/notes/read").json()["questions"][0]
    ws = client.post(f"/api/questions/{q['id']}/answer", json={"answer": "skip"}).json()
    assert ws["notes"] == "dr (unknown person) wants afternoons" and Pseudonyms.from_term(t).scan(ws["notes"]) == []


def test_a_different_name_is_not_taken_for_a_close_one():
    # Found in the real-term test: "Haddad" (not a professor) was read as "Khadra". It must be asked about.
    p = Pseudonyms(["Khadra", "Nassar"], {"Khadra": {"last": "Khadra", "first": "Sara"}})
    qs = p.scan("dr Haddad wants afternoons")
    assert len(qs) == 1 and qs[0]["text"] == "Haddad" and qs[0]["candidates"] == []
    assert p.code["Khadra"] not in p.mask("dr Haddad wants afternoons")
    assert p.mask("dr Nassor only MWF") == f"dr {p.code['Nassar']} only MWF"  # a real typo still works


def test_a_possessive_keeps_the_whole_name():
    from agent.names import Pseudonyms
    h = Pseudonyms(["Abi Haddad Omar", "Nassif"], {"Nassif": {"last": "Nassif", "first": "Haddad"}})
    a, r = h.code["Abi Haddad Omar"], h.code["Nassif"]
    assert h.mask("About Abi Haddad Omar's card note: Abi Haddad Omar teaches TR") == f"About {a}'s card note: {a} teaches TR"
    assert h.mask("Haddad's request") == f"{r}'s request"
