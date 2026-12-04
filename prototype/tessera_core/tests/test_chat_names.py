"""The chat asks about unclear names before anything goes to the LLM: a name that fits several professors, a
name after a title that fits nobody, and a "Last, First" table cell that is not on the professor list.
Nothing is sent until each is settled; the answers hold for the rest of the chat. Invented names only."""

from __future__ import annotations

import base64

from agent.names import Pseudonyms, apply_names, check_names
from tests.test_assistant import Script, app, last
from tests.test_documents_chat import make_xlsx


def two_haddads(tmp_path, script):
    c = app(tmp_path, script)
    c.post("/api/professors/rename", json={"old": "b", "new": "Haddad A."})
    c.post("/api/professors/rename", json={"old": "c", "new": "Haddad M."})
    return c


def attach(c, name, data):
    return c.post("/api/assistant/attach", json={"filename": name, "content_base64": base64.b64encode(data).decode()}).json()


def sent_text(script):
    return " ".join(m["content"] for call in script.seen for m in call)


# ------------------------------------------------------------------ finding names (code only)


def test_check_names_kinds():
    ps = Pseudonyms(["Nassar", "Haddad A.", "Haddad M."], {"Nassar": {"last": "Nassar", "first": "Omar"}})
    qs = {q["text"]: q for q in check_names(ps, "Haddad and Dr Khoury. Nassar too.\nx | Nassar, Omar | Smith, John | "
                                                 "Room 12\nAZ12345: Jones, Mary\nMO12345: Lina Saab")}
    assert qs["Haddad"]["kind"] == "which" and qs["Haddad"]["candidates"] == ["Haddad A.", "Haddad M."]
    assert qs["Khoury"]["kind"] == "unknown"
    assert qs["Smith, John"]["kind"] == "unknown" and qs["Jones, Mary"]["kind"] == "unknown"
    assert qs["Lina Saab"]["kind"] == "unknown"  # a person after a code prefix, even without a comma
    assert "Nassar, Omar" not in qs and "Nassar" not in qs and "Room 12" not in qs  # on the list: no question


def test_cell_with_a_shared_last_name_offers_those_professors():
    ps = Pseudonyms(["Haddad A.", "Haddad M."])
    q = check_names(ps, "Haddad, Rami | EECE 310")[0]
    assert q["text"] == "Haddad, Rami" and q["kind"] == "which" and q["candidates"] == ["Haddad A.", "Haddad M."]


def test_ordinary_words_and_headers_are_not_names():
    ps = Pseudonyms(["Samaha", "Totah"])
    text = "Same course offered to other departments | Total | Core courses + Labs | Signals | Beirut | 08:00-09:15"
    assert check_names(ps, text) == []


def test_apply_names_whole_words_longest_first():
    out = apply_names("Haddad, Rami met Haddad. Haddadin stays.", {"Haddad, Rami": None, "Haddad": "Haddad M."})
    assert out == "(unknown person) met Haddad M.. Haddadin stays."


# ------------------------------------------------------------------ the chat flow


def test_unclear_name_is_asked_first_and_nothing_is_sent(tmp_path):
    s = Script({"reply": "I propose nothing yet."})
    c = two_haddads(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "Haddad cannot teach on Fridays"}).json()
    q = last(ws)
    assert s.seen == []  # the LLM was not called
    assert q["names"]["status"] == "open" and q["names"]["questions"][0]["candidates"] == ["Haddad A.", "Haddad M."]
    assert q["names"]["questions"][0]["where"] == "your message"

    ws = c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Haddad": "Haddad M."}}).json()
    assert len(s.seen) == 1 and "Haddad" not in sent_text(s)  # sent as a code
    assert last(ws)["text"] == "I propose nothing yet."
    assert next(x for x in ws["assistant"]["messages"] if x.get("names"))["names"]["status"] == "answered"


def test_answers_hold_for_the_rest_of_the_chat_and_new_chat_forgets(tmp_path):
    s = Script({"reply": "a"}, {"reply": "b"})
    c = two_haddads(tmp_path, s)
    q = last(c.post("/api/assistant/chat", json={"text": "Haddad cannot teach on Fridays"}).json())
    c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Haddad": "Haddad M."}})
    ws = c.post("/api/assistant/chat", json={"text": "and haddad prefers mornings"}).json()  # any case
    assert last(ws)["text"] == "b" and len(s.seen) == 2  # no second question
    assert "Before anything is sent" not in sent_text(s)  # the question itself is not part of the conversation
    c.post("/api/assistant/clear")
    assert last(c.post("/api/assistant/chat", json={"text": "Haddad again"}).json())["names"]["status"] == "open"


def test_document_people_not_on_the_list_are_hidden(tmp_path):
    s = Script({"reply": "Read it."})
    c = app(tmp_path, s)
    a = attach(c, "distribution.xlsx", make_xlsx({"S": [["Section", "Instructor", "Course"],
                                                        [1, "Smith, John", "EECE 310"], [2, "Jones, Mary", "EECE 320"],
                                                        [3, "Nassar", "EECE 380"]]}))
    q = last(c.post("/api/assistant/chat", json={"text": "", "attachments": [a["id"]]}).json())
    asked = {x["text"]: x for x in q["names"]["questions"]}
    assert set(asked) == {"Smith, John", "Jones, Mary"} and asked["Smith, John"]["where"] == "distribution.xlsx"
    assert s.seen == []
    c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Smith, John": None, "Jones, Mary": None}})
    out = sent_text(s)
    assert "Smith" not in out and "Jones" not in out and "Nassar" not in out
    assert out.count("(unknown person)") == 2 and "P01" in out


def test_cancel_sends_nothing(tmp_path):
    s = Script()
    c = app(tmp_path, s)
    q = last(c.post("/api/assistant/chat", json={"text": "Dr Khoury can teach EECE 380"}).json())
    assert q["names"]["questions"][0]["kind"] == "unknown"
    ws = c.post("/api/assistant/names", json={"message_id": q["id"], "cancel": True}).json()
    assert s.seen == [] and last(ws)["names"]["status"] == "cancelled"


def test_answer_checks(tmp_path):
    s = Script({"reply": "ok"})
    c = two_haddads(tmp_path, s)
    q = last(c.post("/api/assistant/chat", json={"text": "Haddad and Dr Khoury"}).json())
    r = c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Haddad": "Haddad A."}})
    assert r.status_code == 422 and "Khoury" in r.json()["detail"]
    r = c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Haddad": "Zorro", "Khoury": None}})
    assert r.status_code == 422 and "not in the professor list" in r.json()["detail"]
    assert c.post("/api/assistant/names", json={"message_id": "nope", "answers": {}}).status_code == 404
    c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Haddad": "Haddad A.", "Khoury": None}})
    assert c.post("/api/assistant/names", json={"message_id": q["id"], "cancel": True}).status_code == 409


def test_professor_on_the_list_needs_no_question(tmp_path):
    s = Script({"reply": "ok"})
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "What does Dr Nassar teach?"}).json()
    assert last(ws)["text"] == "ok" and "Nassar" not in sent_text(s)


# ------------------------------------------------------------------ plain-text answers


class PlainText:
    """A model that answers in prose instead of JSON (seen in a real run)."""

    def __init__(self, text):
        self.text, self.seen = text, []

    def chat_json(self, messages, step=""):
        from agent.llm import NotJSON
        self.seen.append(messages)
        raise NotJSON(self.text)


def test_a_plain_text_answer_is_shown_as_the_reply_with_real_names(tmp_path):
    s = PlainText("I cannot create a term here. P01 is unaffected; use + New term in the term picker.")
    c = app(tmp_path, s)
    ws = c.post("/api/assistant/chat", json={"text": "start a fresh term for Nassar"}).json()
    msg = last(ws)
    assert "error" not in msg and msg["text"].startswith("I cannot create a term here. Nassar is unaffected")


def test_the_assistant_knows_which_actions_are_buttons():
    from agent.assistant import SYSTEM
    assert "+ New term" in SYSTEM and "Upload any" in SYSTEM and "do not ask" in SYSTEM


def test_a_resolved_name_is_not_replaced_again():
    out = apply_names("Haddad M. said no; haddad agreed. HADDAD M. too.", {"Haddad": "Haddad M."})
    assert out == "Haddad M. said no; Haddad M. agreed. HADDAD M. too."


def test_no_doubled_initials_after_the_assistant_used_the_name(tmp_path):
    """Seen in a real run: 'Haddad M. M.' after the answer was applied to the assistant's own earlier reply."""
    s = Script({"reply": "P03 cannot teach Fridays, I propose a rule."}, {"reply": "ok"})
    c = two_haddads(tmp_path, s)
    q = last(c.post("/api/assistant/chat", json={"text": "Haddad cannot teach on Fridays"}).json())
    ws = c.post("/api/assistant/names", json={"message_id": q["id"], "answers": {"Haddad": "Haddad M."}}).json()
    assert last(ws)["text"] == "Haddad M. cannot teach Fridays, I propose a rule."
    c.post("/api/assistant/chat", json={"text": "haddad likes mornings"})
    second = " ".join(m["content"] for m in s.seen[1])
    assert "M. M." not in second and "P03 M." not in second and "Haddad" not in second


def test_documents_propose_what_fits_instead_of_asking_what_to_focus_on():
    from agent.assistant import SYSTEM
    assert "Do not ask\n  what to focus on" in SYSTEM
