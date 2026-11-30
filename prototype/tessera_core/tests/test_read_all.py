"""Read all: cards are read in batches by the (fake) LLM; names hidden; code validates; review."""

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


def test_batch_read_fills_cards_hides_names_and_waits_for_review(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"], "max_load": 2}},
                            {"code": "P02", "fields": {"preference": {"kind": "mornings", "weight": 3}},
                             "questions": ["How early is a morning for you?"]}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "Nassar only TR, at most 2 classes")
    notes(c, "Farah", "Farah likes mornings")
    ws = c.post("/api/cards/read-all").json()
    k, ch = ws["cards"]["Nassar"], ws["cards"]["Farah"]
    assert k["status"] == "done" and k["fields"]["days"] == ["TR"] and k["from"]["days"] == "notes"
    assert ch["status"] == "needs" and ch["questions"]
    assert len(fake.sent) == 1 and "Nassar" not in fake.sent[0] and "Farah" not in fake.sent[0]  # one batch, no names
    rules = [r for r in ws["rules"] if r.get("card") == "Nassar"]
    assert rules and all(r["status"] == "pending" for r in rules)  # nothing used before approval
    assert c.post("/api/solve", json={}).json()["result"]["rules_used"] == []


def test_hand_edits_are_never_overwritten_by_notes(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["TR"], "max_load": 5}}]}])
    c = make(tmp_path, fake)
    c.put("/api/cards/Nassar", json={"fields": {"max_load": 2}})
    notes(c, "Nassar", "only TR, can take 5")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["fields"]["max_load"] == 2 and k["from"]["max_load"] == "hand" and k["fields"]["days"] == ["TR"]


def test_invalid_card_gets_one_repair_round(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"not_before": "25:00"}}]},
                 {"cards": [{"code": "P01", "fields": {"not_before": "10:00"}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "not before 10")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["status"] == "done" and k["fields"]["not_before"] == "10:00" and "rejected" in fake.sent[1]


def test_failed_batch_is_retried_card_by_card(tmp_path):
    fake = Fake([LLMError("timeout"),
                 {"cards": [{"code": "P01", "fields": {"days": ["MWF"]}}]},
                 LLMError("still down")])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "MWF only")
    notes(c, "Farah", "mornings")
    ws = c.post("/api/cards/read-all").json()
    assert ws["cards"]["Nassar"]["status"] == "done" and ws["cards"]["Farah"]["status"] == "failed"
    assert "still down" in ws["cards"]["Farah"]["error"]


def test_unclear_name_in_notes_stops_the_card_before_any_call(tmp_path):
    fake = Fake([])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "swap with dr Zorro on Fridays")
    k = c.post("/api/cards/read-all").json()["cards"]["Nassar"]
    assert k["status"] == "needs" and "Zorro" in k["questions"][0] and fake.sent == []


def test_approve_ready_applies_fields_and_can_teach(tmp_path):
    fake = Fake([{"cards": [{"code": "P01", "fields": {"max_load": 3, "can_teach": ["L"]}},
                            {"code": "P02", "fields": {"days": ["TR"]}, "other": ["wants a bigger room"]}]}])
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
    fake = Fake([{"cards": [{"code": "P01", "fields": {"blocked": [{"days": "F"}]}},
                            {"code": "P02", "fields": {"blocked": ["fridays"]}}]},
                 {"cards": [{"code": "P01", "fields": {"days": "MTWR"}}]},   # repair for Nassar: string -> list
                 {"cards": [{"code": "P02", "fields": {"blocked": "nope"}}]}])  # repair for Farah: still bad
    c = make(tmp_path, fake)
    notes(c, "Nassar", "no fridays")
    notes(c, "Farah", "no fridays")
    ws = c.post("/api/cards/read-all").json()
    assert ws["cards"]["Nassar"]["status"] == "done" and ws["cards"]["Nassar"]["fields"]["days"] == ["MTWR"]
    assert ws["cards"]["Farah"]["status"] == "failed"


def test_days_field_that_allows_every_weekday_needs_review(tmp_path):
    # Found in the real end-to-end run: "cannot teach on fridays" came back as [MW, TR, MWF, MTWR].
    fake = Fake([{"cards": [{"code": "P01", "fields": {"days": ["MW", "TR", "MWF", "MTWR"]}}]}])
    c = make(tmp_path, fake)
    notes(c, "Nassar", "cannot teach on fridays")
    ws = c.post("/api/cards/read-all").json()
    assert any("allows every weekday" in x for x in ws["card_checks"]["Nassar"])
    ws = c.post("/api/cards/approve-ready").json()
    assert ws["cards"]["Nassar"]["from"]["days"] == "notes"  # not approved automatically
