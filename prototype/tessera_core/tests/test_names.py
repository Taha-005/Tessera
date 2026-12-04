"""Name matching (which professor a text is about) and real names going to the LLM (fake names; no real data).

Since 2026-12-04 professor names are sent to the LLM as written; agent/names.py only matches names, e.g. to
split a pasted text by professor."""

import copy

from fastapi.testclient import TestClient

from agent.extract import extract
from agent.names import NameMatcher, mentions
from api.main import create_app
from tests.test_agent import FakeLLM

PEOPLE = {"Rizzo A.": {"last": "Rizzo", "first": "Ali"}, "Rizzo H.": {"last": "Rizzo", "first": "Hassan"},
          "Abou-Samra": {"last": "Abou-Samra", "first": "Ibrahim"}, "Nassar": {"last": "Nassar", "first": "Karim"},
          "Mhanna": {"last": "Mhanna", "first": "Rania"}}
P = NameMatcher(list(PEOPLE), PEOPLE)
TERM = {"term": "t", "instructors": list(PEOPLE), "people": PEOPLE,
        "slot_kinds": {"MWF": {"day_patterns": ["MWF"], "minutes": 50, "starts": ["08:00", "09:00"]}},
        "courses": [{"id": "EECE 210", "component": "lecture", "slot_kinds": ["MWF"],
                     "sections": [{"id": f"EECE 210-{i}", "instructor": n} for i, n in enumerate(PEOPLE, 1)]}]}


def who(matcher, text):
    return mentions(matcher, text)[0]


def test_exact_last_name_with_title():
    assert who(P, "Dr. Nassar comes TR") == {"Nassar"}


def test_first_name_only_after_a_title():
    assert who(P, "Dr Rania prefers mornings") == {"Mhanna"}
    assert who(P, "Rania prefers mornings") == set()  # a lone first name is not a name


def test_hyphen_and_space_variants():
    assert who(P, "prof abou samra teaches TR") == {"Abou-Samra"}
    assert who(P, "ABOU-SAMRA teaches TR") == {"Abou-Samra"}


def test_a_typo_is_never_guessed():
    assert who(P, "dr Nassor only MWF") == set()
    qs = P.scan("dr Nassor only MWF")
    assert len(qs) == 1 and qs[0]["text"] == "Nassor" and qs[0]["candidates"] == []


def test_ambiguous_name_is_unclear_and_the_full_name_is_not():
    qs = P.scan("dr Rizzo comes TR")
    assert len(qs) == 1 and qs[0]["candidates"] == ["Rizzo A.", "Rizzo H."]
    assert who(P, "dr Ali Rizzo comes TR") == {"Rizzo A."}
    assert P.resolve("Hassan Rizzo") == "Rizzo H." and P.resolve("Rizzo") is None


def test_a_different_name_is_not_taken_for_a_close_one():
    # Found in the real-term test: "Haddad" (not a professor) was read as "Khadra".
    p = NameMatcher(["Khadra", "Nassar"], {"Khadra": {"last": "Khadra", "first": "Sara"}})
    assert who(p, "dr Haddad wants afternoons") == set()
    assert [q["text"] for q in p.scan("dr Haddad wants afternoons")] == ["Haddad"]


def test_a_possessive_keeps_the_whole_name():
    h = NameMatcher(["Abi Haddad Omar", "Nassif"], {"Nassif": {"last": "Nassif", "first": "Haddad"}})
    assert who(h, "About Abi Haddad Omar's card note") == {"Abi Haddad Omar"}
    assert who(h, "Dr Haddad's request") == {"Nassif"}


# Found on a real term: "same" was taken for "Sami" (Zorbak, Sami). Names match as whole words, exactly.
K = NameMatcher(["Zorbak", "Nassar"], {"Zorbak": {"last": "Zorbak", "first": "Sami"},
                                      "Nassar": {"last": "Nassar", "first": "Karim"}})
NOTE = "for ece 321L no two sections can be given at the same time as there is only one room"


def test_a_word_close_to_a_name_is_not_a_name():
    assert who(K, NOTE) == set() and K.scan(NOTE) == []
    assert who(K, "Zorbaks and Nassars") == set()  # whole words only


def test_a_lone_first_name_is_not_a_name():
    assert who(K, "ask Sami about it") == set()


def test_last_name_full_name_and_title_match():
    for text in ("Dr Zorbak", "Zorbak", "Sami Zorbak", "Zorbak Sami teaches TR", "Prof. Sami prefers mornings",
                 "dr ZORBÁK only MWF"):  # case and accents are folded
        assert who(K, text) == {"Zorbak"}, text


# ------------------------------------------------------------------ real names go to the LLM


def test_notes_go_to_the_llm_with_real_names():
    notes = "dr Nassar comes TR\nDr Rania prefers mornings"
    reply = {"constraints": [{"type": "instructor_days", "hard": True, "source": "dr Nassar comes TR",
                              "params": {"instructor_id": "Nassar", "allowed_patterns": ["TR"]}}]}
    fake = FakeLLM([reply])
    ex = extract(notes, copy.deepcopy(TERM), fake)
    sent = " ".join(m["content"] for _, msgs in fake.calls for m in msgs)
    assert "dr Nassar comes TR" in sent and "Mhanna" in sent and "P01" not in sent
    assert ex["constraints"][0]["params"]["instructor_id"] == "Nassar"


def test_reading_notes_no_longer_stops_to_ask_about_names(tmp_path):
    reply = {"constraints": [], "questions": [{"note": "dr Rizzo comes TR", "question": "Which Rizzo?"}]}
    fake = FakeLLM([reply])
    client = TestClient(create_app(tmp_path / "ws.json", lambda: fake))
    t = copy.deepcopy(TERM)
    client.put("/api/offering", json={"term_name": "t", "slot_kinds": t["slot_kinds"], "courses": t["courses"],
                                      "instructors": t["instructors"]})
    client.put("/api/notes", json={"notes": "dr Rizzo comes TR"})
    ws = client.post("/api/notes/read").json()
    assert fake.calls and "dr Rizzo comes TR" in " ".join(m["content"] for _, msgs in fake.calls for m in msgs)
    assert all(q.get("kind") != "name" for q in ws["questions"])
