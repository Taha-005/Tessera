"""Stage 3: documents library (upload, list, download, remove). Invented files only."""

from __future__ import annotations

import pytest

from db import documents as docs
from db.engine import files_dir, transaction
from db.errors import Refused
from tests.db_helpers import _template, add_term, client, db, make_xlsx  # noqa: F401  (fixtures)

CSV = b"term,crn,course\n202710,99901,EECE 901\n"


def up(client, name, data, kind="registrar_export", **form):
    return client.post("/api/db/documents", files={"file": (name, data)}, data={"kind": kind, **form})


def test_upload_list_download(client):
    add_term()
    r = up(client, "export.csv", CSV, term_id="202710")
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["status"], d["filename"], d["stored_path"], d["size"]) == ("stored", "export.csv", f"{d['id']}.csv",
                                                                          len(CSV))
    assert (files_dir() / d["stored_path"]).read_bytes() == CSV
    listed = client.get("/api/db/documents", params={"kind": "registrar_export", "term_id": "202710"}).json()
    assert [x["id"] for x in listed] == [d["id"]]
    assert client.get("/api/db/documents", params={"kind": "faculty_list"}).json() == []
    got = client.get(f"/api/db/documents/{d['id']}/file")
    assert got.status_code == 200 and got.content == CSV


def test_xlsx_upload(client):
    add_term()
    r = up(client, "Schedule.XLSX", make_xlsx([["CRN", "Course #"]]), kind="dept_schedule", term_id="202710")
    assert r.status_code == 200 and r.json()["stored_path"].endswith(".xlsx")


@pytest.mark.parametrize("name,data", [("notes.txt", b"hello"), ("macro.xlsm", b"PK\x03\x04x"),
                                       ("noext", b"a,b"), ("fake.xlsx", b"a,b,c\n"), ("bin.csv", b"a\x00b"),
                                       ("empty.csv", b"")])
def test_wrong_type_refused(client, name, data):
    add_term()
    r = up(client, name, data, term_id="202710")
    assert r.status_code == 422
    assert not files_dir().exists() or not any(files_dir().iterdir())


def test_too_big_refused(client):
    add_term()
    r = up(client, "big.csv", b"a," * (docs.MAX_BYTES // 2 + 1), term_id="202710")
    assert r.status_code == 422 and "10 MB" in r.json()["detail"]


def test_duplicate_returns_the_existing_document(client):
    add_term()
    a = up(client, "one.csv", CSV, term_id="202710").json()
    b = up(client, "other name.csv", CSV, term_id="202710").json()
    assert b["id"] == a["id"] and b["already_stored"] and b["filename"] == "one.csv"
    assert len(list(files_dir().iterdir())) == 1


def test_path_in_name_cannot_escape(client, tmp_path):
    add_term()
    r = up(client, "../../x.csv", CSV, term_id="202710")
    assert r.status_code == 200
    d = r.json()
    assert d["stored_path"] == f"{d['id']}.csv"
    assert [p.name for p in files_dir().iterdir()] == [d["stored_path"]]
    assert not (tmp_path.parent / "x.csv").exists() and not (tmp_path / "x.csv").exists()
    got = client.get(f"/api/db/documents/{d['id']}/file")
    assert got.status_code == 200 and "/" not in got.headers["content-disposition"].split("filename", 1)[1]


def test_unknown_term_refused(client):
    r = up(client, "export.csv", CSV, term_id="209910")
    assert r.status_code == 422 and "unknown term" in r.json()["detail"]
    assert not files_dir().exists() or not any(files_dir().iterdir())


@pytest.mark.parametrize("kind,form", [("registrar_export", {}), ("catalogue_plan", {"term_id": "202710"}),
                                       ("catalogue_plan", {"catalogue_year": "2026-28"}), ("syllabus", {})])
def test_kind_needs_its_term_or_year(client, kind, form):
    add_term()
    assert up(client, "x.csv", CSV, kind=kind, **form).status_code == 422


def test_catalogue_and_faculty_uploads(client):
    assert up(client, "cat.csv", CSV, kind="catalogue_plan", catalogue_year="2026-27").status_code == 200
    assert up(client, "fac.xlsx", make_xlsx([["Last Name"]]), kind="faculty_list").status_code == 200


def test_removed_stays_traceable(client):
    add_term()
    d = up(client, "export.csv", CSV, term_id="202710").json()
    r = client.delete(f"/api/db/documents/{d['id']}")
    assert r.status_code == 200 and r.json()["status"] == "removed"
    listed = client.get("/api/db/documents").json()
    assert [(x["id"], x["status"], x["sha256"]) for x in listed] == [(d["id"], "removed", d["sha256"])]
    assert (files_dir() / d["stored_path"]).read_bytes() == CSV
    assert client.get(f"/api/db/documents/{d['id']}/file").status_code == 200
    again = up(client, "export.csv", CSV, term_id="202710").json()  # uploading it again brings it back
    assert again["id"] == d["id"] and again["status"] == "stored"


def test_unknown_document_is_404(client):
    assert client.get("/api/db/documents/99/file").status_code == 404
    assert client.delete("/api/db/documents/99").status_code == 404


def test_failed_row_leaves_no_file(db, monkeypatch):
    add_term()

    def boom(*a, **k):
        raise Refused("simulated failure after the file was written")
    monkeypatch.setattr(docs.changes, "log", boom)
    with pytest.raises(Refused):
        docs.upload("x.csv", CSV, "registrar_export", "202710")
    assert not any(files_dir().iterdir())
    with transaction() as s:
        assert docs.list_documents(s) == []
