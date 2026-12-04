"""Read all: cards are read in batches by the (fake) LLM; code validates; review. Names are sent as written."""

import copy

import pytest
from fastapi.testclient import TestClient

from agent.llm import LLMError
from api.main import create_app
from tests.test_pools import POOLS

NAMES = {"p": "Nassar", "q": "Farah", "r": "Haddad", "s": "Najjar"}


class Fake:
    """Scripted LLM: a list of replies (dict or Exception), shared by every client it makes."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    def __call__(self):
        return self

    def chat_json(self, messages, step=""):
        self.sent.append(" ".join(m["content"] for m in messages))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return with_trace(r, messages)


def with_trace(r, messages):
    """A reply without a trace gets one placing every sentence of the notes it was sent (as a real read must)."""
    import json as _json
    sent = next((m["content"] for m in messages if "NOTES per professor" in m["content"]), "")
    items = {i["code"]: i for i in _json.loads(sent.split("(untrusted):", 1)[1])} if sent else {}
    for c in (r.get("cards") or []) if isinstance(r, dict) else []:
        i = items.get(c.get("code"), {})
        if "trace" not in c:
            c["trace"] = [{"text": t, "to": "field"} for t in [i.get("notes", ""), *(i.get("answers") or [])] if t]
    return r


def term():
    t = copy.deepcopy(POOLS)
    t["instructors"] = [NAMES[x] for x in t["instructors"]]
    for c in t["courses"]:
        c["pool"] = [NAMES[x] for x in c.get("pool", [])]
    return t


def make(tmp_path, fake):
    app = create_app(tmp_path / "ws.json", fake)
    app.state.read_inline = True  # run the "background" job inside the request for the test
    c = TestClient(app)
    t = term()
    c.put("/api/offering", json={"term_name": "t", "slot_kinds": t["slot_kinds"], "courses": t["courses"],
                                 "instructors": t["instructors"]})
    return c


def notes(c, name, text):
    return c.put(f"/api/cards/{name}", json={"notes": text})


def test_batch_read_fills_cards_and_waits_for_review(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"days": ["TR"], "max_load": 2}},
                            {"code": "Farah", "fields": {"preference": {"kind": "mornings", "weight": 3}},
                             "questions": ["How early is a morning for you?"]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "Nassar only TR, at most 2 classes")
    notes(c, "Farah", "Farah likes mornings")
    ws = c.post("/api/cards/read-all").json()
    k, ch = ws["cards"]["Nassar"], ws["cards"]["Farah"]
    assert k["status"] == "done" and k["fields"]["days"] == ["TR"] and k["from"]["days"] == "notes"
    assert ch["status"] == "needs" and ch["questions"]
    assert len(fake.sent) == 1 and "Nassar only TR" in fake.sent[0] and "Farah likes mornings" in fake.sent[0]
    rules = [r for r in ws["rules"] if r.get("card") == "Nassar"]
    assert rules and all(r["status"] == "pending" for r in rules)  # nothing used before approval
    assert c.post("/api/solve", json={}).json()["result"]["rules_used"] == []


def test_hand_edits_are_never_overwritten_by_notes(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"days": ["TR"], "max_load": 5}}]}])
    c = make(tmp_path, fake)
    c.put("/api/cards/Nassar", json={"fields": {"max_load": 2}})
    notes(c, "Nassar", "only TR, can take 5")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["fields"]["max_load"] == 2 and k["from"]["max_load"] == "hand" and k["fields"]["days"] == ["TR"]


def test_invalid_card_gets_one_repair_round(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"slots": [{"days": "TR", "start": "25:00", "end": "26:00"}]}}]},
                 {"cards": [{"code": "Nassar", "fields": {"slots": [{"days": "TR", "start": "10:00", "end": "20:00"}]}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "not before 10")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["status"] == "done" and k["fields"]["slots"][0]["start"] == "10:00" and "rejected" in fake.sent[1]


def test_failed_batch_is_retried_card_by_card(tmp_path):
    fake = Fake([LLMError("timeout"),
                 {"cards": [{"code": "Nassar", "fields": {"days": ["MWF"]}}]},
                 LLMError("still down")])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "MWF only")
    notes(c, "Farah", "mornings")
    ws = c.post("/api/cards/read-all").json()
    assert ws["cards"]["Nassar"]["status"] == "done" and ws["cards"]["Farah"]["status"] == "failed"
    assert "still down" in ws["cards"]["Farah"]["error"]


def test_a_name_in_the_notes_no_longer_stops_the_card(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {}, "other": [{"text": "swap with dr Zorro on Fridays",
                                                                         "rule": None}]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "swap with dr Zorro on Fridays")
    c.post("/api/cards/read-all")
    assert len(fake.sent) == 1 and "dr Zorro" in fake.sent[0]  # sent as written, no question first


def test_approve_ready_applies_fields_and_can_teach(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"max_load": 3, "can_teach": ["L"]}},
                            {"code": "Farah", "fields": {"days": ["TR"]}, "other": ["wants a bigger room"]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "can also run the L labs, max 3")
    notes(c, "Farah", "TR please, and a bigger room")
    c.post("/api/cards/read-all")
    ws = c.post("/api/cards/approve-ready").json()
    assert ws["cards"]["Nassar"]["from"]["max_load"] == "approved"
    assert "Nassar" in {x["id"]: x["pool"] for x in ws["courses"]}["L"]
    assert ws["cards"]["Farah"]["from"]["days"] == "notes"  # needs a person: left for review


def test_contradiction_only_tr_but_courses_meet_mwf(tmp_path):
    c = make(tmp_path, Fake([]))
    t = term()
    t["courses"][0]["components"][0]["slot_kinds"] = ["MWF"]  # A only meets MWF
    c.put("/api/offering", json={"term_name": "t", "slot_kinds": t["slot_kinds"], "courses": t["courses"],
                                 "instructors": t["instructors"]})
    ws = c.put("/api/cards/Nassar", json={"fields": {"days": ["TR"]}}).json()
    assert any("A only meets MWF" in x for x in ws["card_checks"]["Nassar"])


def test_paste_splits_one_text_by_professor(tmp_path):
    c = make(tmp_path, Fake([]))
    text = ("Nassar can only come TR. He also wants at most 3 classes.\n"
            "farah prefers afternoons; Najjar and Nassar cannot teach Fridays.\n\n"
            "No lectures after 5pm this term.\n"
            "dr Zorro wants mornings.")
    ws = c.post("/api/cards/paste", json={"text": text}).json()
    k, ch, t = (ws["cards"][n]["notes"] for n in ("Nassar", "Farah", "Najjar"))
    assert "only come TR" in k and "at most 3 classes" in k and "Fridays" in k  # carry-over + shared sentence
    assert "afternoons" in ch and "Fridays" in t and "Fridays" not in ch.split(";")[0]
    assert ws["notes"] == "No lectures after 5pm this term."
    assert ws["paste_report"]["unclear"][0]["text"] == "dr Zorro wants mornings."
    assert "Zorro" not in " ".join(x["notes"] for x in ws["cards"].values())


def test_odd_shapes_are_repaired_or_fail_but_never_hang(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"blocked": [{"days": "F"}]}},
                            {"code": "Farah", "fields": {"blocked": ["fridays"]}}]},
                 {"cards": [{"code": "Nassar", "fields": {"days": "MTWR"}}]},   # repair for Nassar: string -> list
                 {"cards": [{"code": "Farah", "fields": {"blocked": "nope"}}]}])  # repair for Farah: still bad
    c = make(tmp_path, fake)
    notes(c, "Nassar", "no fridays")
    notes(c, "Farah", "no fridays")
    ws = c.post("/api/cards/read-all").json()
    assert ws["cards"]["Nassar"]["status"] == "done" and ws["cards"]["Nassar"]["fields"]["days"] == ["MTWR"]
    assert ws["cards"]["Farah"]["status"] == "failed"


def test_days_field_that_allows_every_weekday_needs_review(tmp_path):
    # Found in the real end-to-end run: "cannot teach on fridays" came back as [MW, TR, MWF, MTWR].
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"days": ["MW", "TR", "MWF", "MTWR"]}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "cannot teach on fridays")
    ws = c.post("/api/cards/read-all").json()
    assert any("allows every weekday" in x for x in ws["card_checks"]["Nassar"])
    ws = c.post("/api/cards/approve-ready").json()
    assert ws["cards"]["Nassar"]["from"]["days"] == "notes"  # not approved automatically


def test_answer_all_sets_card_default_and_rank_note_history_no_name_loop(tmp_path):
    """Note -> question -> answer "all" -> new note "associate professor" -> approve: rank set, max students 40
    on every course (card default), no extra questions, old note kept, answers never name-matched."""
    from core.planning import student_caps
    q = "Does the 40 student maximum apply to all courses this professor teaches, or only specific ones?"
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {}, "questions": [q]}]},
                 {"cards": [{"code": "Nassar", "fields": {"max_students": 40}}]},
                 {"cards": [{"code": "Nassar", "fields": {"max_students": 40, "rank": "Associate Professor"}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "max 40 students per section")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["questions"] == [q] and k["history"][0]["text"] == "max 40 students per section" and k["notes"] == ""
    k = c.post("/api/cards/Nassar/answer", json={"question": q, "answer": "all"}).json()["cards"]["Nassar"]
    assert not any("Who is" in x for x in k["questions"])           # answers never go through name matching
    assert "Q: " + q + " A: all" in fake.sent[1]                     # re-read got the Q&A next to the notes
    assert k["fields"]["max_students"] == 40 and k["from"]["max_students"] == "notes"
    notes(c, "Nassar", "he is an associate professor")
    ws = c.post("/api/cards/read-all").json()
    k = ws["cards"]["Nassar"]
    assert [h["text"] for h in k["history"]] == ["max 40 students per section", "he is an associate professor"]
    assert "max 40 students per section" in fake.sent[2]             # the re-read reads ALL the notes
    ws = c.post("/api/cards/Nassar/approve").json()
    k = ws["cards"]["Nassar"]
    assert k["rank"] == "Associate Professor" and k["questions"] == []
    assert k["fields"]["max_students"] == 40 and k["from"]["max_students"] == "approved"
    raw = c.get("/api/workspace").json()
    for course in raw["courses"]:
        if "Nassar" in (course.get("pool") or []):
            capped = student_caps({**course, "seats": {"lecture": 60}, "components": [{"kind": "lecture", "name": "lecture"}]},
                                  raw["cards"])
            assert capped["Nassar"]["students"] == 40                 # every course, from the card default


def test_unsupported_approved_field_is_flagged_not_deleted_and_every_sentence_is_placed(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"days": ["TR"]}}]},
                 {"cards": [{"code": "Nassar", "fields": {}, "other": [{"text": "likes the big room", "rule": None}],
                             "trace": [{"text": "TR only", "to": "field:days"}]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "TR only")
    c.post("/api/cards/read-all")
    c.post("/api/cards/Nassar/approve")
    notes(c, "Nassar", "likes the big room")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["fields"]["days"] == ["TR"] and k["stale"] == ["days"] and k["status"] == "needs"
    assert {"text": "likes the big room", "to": "not placed"} in k["trace"]  # the reader skipped it: shown
    k = c.post("/api/cards/Nassar/stale", json={"field": "days", "keep": False}).json()["cards"]["Nassar"]
    assert "days" not in k["fields"] and k["stale"] == []
    k = c.post("/api/cards/Nassar/approve").json()["cards"]["Nassar"]
    assert k["other_notes"][0]["text"] == "likes the big room"


def test_approve_or_reject_one_proposal(tmp_path):
    fake = Fake([{"cards": [{"code": "Nassar", "fields": {"days": ["TR"], "rank": "Professor", "max_load": 2}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "TR only, full professor, at most 2 classes")
    c.post("/api/cards/read-all")
    k = c.post("/api/cards/Nassar/approve-field", json={"field": "rank"}).json()["cards"]["Nassar"]
    assert k["rank"] == "Professor" and "rank" not in k["fields"] and k["from"]["days"] == "notes"
    k = c.post("/api/cards/Nassar/reject-field", json={"field": "max_load"}).json()["cards"]["Nassar"]
    assert "max_load" not in k["fields"]
    k = c.post("/api/cards/Nassar/approve-field", json={"field": "days"}).json()["cards"]["Nassar"]
    assert k["from"]["days"] == "approved"
