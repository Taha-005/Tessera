"""One Import file button: the file type is detected by code before anything is applied."""

import base64
import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from api.main import create_app
from core.registrar import REGISTRAR_COLUMNS


def kind(c, name: str, data: bytes) -> str:
    out = c.post("/api/upload/detect", json={"filename": name, "content_base64": base64.b64encode(data).decode()})
    return out.json()["kind"]


def xlsx(rows) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_detects_registrar_faculty_and_other_tables(tmp_path):
    c = TestClient(create_app(tmp_path / "ws.json", None))
    header = ",".join(sorted(REGISTRAR_COLUMNS) + ["term"])
    assert kind(c, "export.csv", ("\ufeff" + header + "\n").encode()) == "registrar"
    assert kind(c, "faculty.xlsx", xlsx([[None], ["Last Name", "First Name", "Rank"], ["Doe", "J", "Professor"]])) == "faculty"
    assert kind(c, "plan.csv", b"Course,Sections\nEECE 210,8\n") == "table"
    assert kind(c, "people.xlsx", xlsx([["Name", "Courses"], ["J Doe", "EECE 210"]])) == "table"
    assert kind(c, "broken.xlsx", b"not a workbook") == "table"
