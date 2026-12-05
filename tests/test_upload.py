"""Any-format upload on 5 made-up files that look nothing like the registrar CSV (names are fictional)."""

import base64
import io

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from core.table_reader import course_code, guess, read_table


def csv_bytes(text: str) -> bytes:
    return text.encode("utf-8")


def xlsx_bytes(rows: list[list]) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


FILES = {
    # A: different column names, "EECE-310" codes, "Dr." in names
    "A_offering.csv": csv_bytes(
        "Course #,Title,Sec,Instructor Name\n"
        "EECE-310,Electronics,1,Dr. Rami Nassar\nEECE-310,Electronics,2,Dr. Rami Nassar\n"
        "EECE-310,Electronics,3,Lina Farah\nEECE-320,Digital Systems,1,Lina Farah\n"),
    # B: title row + blank rows above the header, bare "310" codes, "Prof." column
    "B_offering.xlsx": xlsx_bytes([
        ["EECE Department - Fall offering draft"], [], [None, None, None],
        ["Prof.", "Course", "Section"],
        ["Nassar, Rami", "310", "1"], ["Nassar, Rami", "310", "2"], ["Rizzo, Omar", "320", "1"], [],
        ["Rizzo, Omar", "330", "1"]]),
    # C: first and last name in separate columns, a count of sections per row
    "C_offering.csv": csv_bytes(
        "First Name,Last Name,Course Code,No. of sections\n"
        "Rami,Nassar,EECE 330,3\nLina,Farah,EECE 330,2\nOmar,Rizzo,EECE 380,1\n"),
    # D: professors-only sheet
    "D_faculty.xlsx": xlsx_bytes([
        ["Name", "Rank", "Courses taught"],
        ["Farah, Lina", "Associate Professor", "EECE 310; EECE-320"],
        ["Najjar, Sami", "Lecturer", "EECE 330"],
        ["Nassar, Rami", "Professor", ""]]),
    # E: messy: short header, extra columns to ignore, lowercase code, one bad row
    "E_offering.csv": csv_bytes(
        "Crs,Instructor,Days,Time\n"
        "eece230,Sami Najjar,MWF,09:00\nEECE 230,Sami Najjar,TR,11:00\nTBA,Lina Farah,MWF,10:00\n"),
}
EXPECTED = {
    "A_offering.csv": ("courses", {"Course #": "course", "Title": "title", "Sec": "section", "Instructor Name": "instructor"}),
    "B_offering.xlsx": ("courses", {"Prof.": "instructor", "Course": "course", "Section": "section"}),
    "C_offering.csv": ("courses", {"First Name": "first_name", "Last Name": "last_name", "Course Code": "course",
                                   "No. of sections": "sections"}),
    "D_faculty.xlsx": ("professors", {"Name": "name", "Rank": "rank", "Courses taught": "can_teach"}),
    "E_offering.csv": ("courses", {"Crs": "course", "Instructor": "instructor", "Days": "ignore", "Time": "ignore"}),
}


def b64(name):
    return base64.b64encode(FILES[name]).decode()


def test_reader_skips_title_and_blank_rows():
    headers, rows, skipped = read_table("B_offering.xlsx", FILES["B_offering.xlsx"])
    assert headers == ["Prof.", "Course", "Section"] and skipped == ["EECE Department - Fall offering draft"]
    assert len(rows) == 4  # the blank row between data rows is gone


def test_course_codes_are_normalized():
    assert [course_code(x) for x in ("EECE-310", "310", "eece230", "EECE 310L", "TBA")] == \
        ["EECE 310", "EECE 310", "EECE 230", "EECE 310L", None]


@pytest.mark.parametrize("name", list(FILES))
def test_code_guess_alone(name):
    """Without the LLM, code's header guess: which files it gets fully right."""
    headers, _, _ = read_table(name, FILES[name])
    want = EXPECTED[name][1]
    got = guess(headers)
    wrong = {h: got[h] for h in want if got[h] != want[h] and not (want[h] == "name" and got[h] == "instructor")}
    assert not wrong, wrong


class DownLLM:
    def __call__(self):
        from agent.llm import LLMError
        raise LLMError("offline")


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "ws.json", DownLLM()))


def test_courses_file_end_to_end_then_professors_file(client):
    p = client.post("/api/upload/preview", json={"filename": "A_offering.csv", "content_base64": b64("A_offering.csv")}).json()
    assert p["kind"] == "courses" and "agent unavailable" in p["source"]
    assert p["summary"]["EECE 310"]["sections"] == 3 and p["summary"]["EECE 310"]["taught by"] == ["Rami Nassar", "Lina Farah"]
    ws = client.post("/api/upload/apply", json={"filename": "A_offering.csv", "content_base64": b64("A_offering.csv"),
                                                 "kind": p["kind"], "mapping": p["mapping"]}).json()
    c = {x["id"]: x for x in ws["courses"]}
    assert len(c["EECE 310"]["sections"]) == 3 and c["EECE 310"]["pool"] == ["Nassar", "Farah"]
    # professors-only sheet: ranks and can-teach go to the same pools
    p = client.post("/api/upload/preview", json={"filename": "D_faculty.xlsx", "content_base64": b64("D_faculty.xlsx")}).json()
    assert p["kind"] == "professors"
    ws = client.post("/api/upload/apply", json={"filename": "D_faculty.xlsx", "content_base64": b64("D_faculty.xlsx"),
                                                 "kind": "professors", "mapping": p["mapping"]}).json()
    assert "Najjar" in ws["instructors"] and {x["name"]: x["rank"] for x in ws["professors"]}["Farah"] == "Associate Professor"
    assert [x["issue"] for x in p["problems"]] == ["not in the offering, left out: EECE 330"]


def test_bad_rows_are_reported_and_mapping_is_remembered(client):
    body = {"filename": "E_offering.csv", "content_base64": b64("E_offering.csv")}
    p = client.post("/api/upload/preview", json=body).json()
    assert p["problems"] == [{"row": 3, "issue": "no course code in 'TBA'"}] and p["summary"]["EECE 230"]["sections"] == 2
    client.post("/api/upload/apply", json={**body, "kind": "courses", "mapping": p["mapping"]})
    again = client.post("/api/upload/preview", json=body).json()
    assert again["source"] == "remembered from an earlier file"


def test_separate_name_columns_and_section_counts(client):
    body = {"filename": "C_offering.csv", "content_base64": b64("C_offering.csv")}
    p = client.post("/api/upload/preview", json=body).json()
    assert p["summary"]["EECE 330"] == {"title": "", "sections": 3, "taught by": ["Rami Nassar", "Lina Farah"]}
