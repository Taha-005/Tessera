"""Small helpers shared by the readers: open a file, find a header row by names, read numbers strictly."""

from __future__ import annotations

import csv
import io
import re
import unicodedata

from db.errors import Refused


def fold(v) -> str:
    """Header/value comparison form: lower case, letters and digits only ('Cr.' -> 'cr', 'Min Cap' -> 'mincap')."""
    t = unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode()
    return "".join(ch for ch in t.lower() if ch.isalnum())


def text(v) -> str:
    """A cell as clean text ('' for empty; 3.0 -> '3')."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def workbook_rows(data: bytes) -> dict[str, list[tuple]]:
    """Every sheet's rows (values only) of an .xlsx file."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any parse failure means the file is not a workbook we can read
        raise Refused("this is not an Excel file the app can read") from None
    out = {sh.title: [tuple(r) for r in sh.iter_rows(values_only=True)] for sh in wb.worksheets}
    wb.close()
    return out


def csv_rows(data: bytes) -> list[dict[str, str]]:
    """A CSV file as dicts (header names folded); UTF-8 (with or without BOM), else Windows-1252."""
    try:
        t = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        t = data.decode("cp1252", errors="replace")
    reader = csv.reader(io.StringIO(t))
    rows = [r for r in reader]
    if not rows:
        raise Refused("the CSV file is empty")
    head = [fold(h) for h in rows[0]]
    return [{h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(head) if h}
            for r in rows[1:] if any(c.strip() for c in r)]


def find_header(rows: list[tuple], aliases: dict[str, list[str]], required: list[str],
                scan: int = 20) -> tuple[int, dict[str, int]] | None:
    """The first row (within `scan`) whose cells name every required column. Returns (row index, {key: column})."""
    for i, r in enumerate(rows[:scan]):
        cols: dict[str, int] = {}
        for j, cell in enumerate(r):
            f = fold(cell)
            if not f:
                continue
            for key, names in aliases.items():
                if key not in cols and f in {fold(n) for n in names}:
                    cols[key] = j
                    break
        if all(k in cols for k in required):
            return i, cols
    return None


def whole(v, what: str) -> int | None:
    """A whole number cell, or None when empty. Anything else (x, 3.5, 'three') raises Refused: never guessed."""
    t = text(v)
    if not t:
        return None
    if re.fullmatch(r"\d+", t):
        return int(t)
    raise Refused(f"{what} is not a whole number: {t!r}")
