"""What the user actually SEES when two recoverable errors happen, checked in a real browser (headless Chrome).

1. Two tabs edit the same term: the stale tab shows "someone else changed this term ... not saved" with a
   Reload button; Reload brings in the other tab's text (recovery).
2. Approving a timetable the checker failed: the Saved drafts panel shows why it was refused; the term's
   approved timetable does not change.

Needs the app running on --url with the built frontend (see the README), a database used only for this check
(TESSERA_DB), and Playwright: pip install playwright && playwright install chromium (or --chrome <path>).
Writes screenshots and a JSON summary to --out. Invented data only (the app's example term).

  python eval/ui_check.py --url http://127.0.0.1:8011 --out reports/ui
"""

from __future__ import annotations

import re
import argparse
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent


def call(url: str, method: str = "GET", body: dict | None = None) -> dict:
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def app_dir() -> Path:
    """The app folder (with core/solve.py): prototype/tessera_core now, the repository root after the move."""
    for p in (HERE.parent / "prototype" / "tessera_core", HERE.parent):
        if (p / "core" / "solve.py").is_file():
            return p
    raise SystemExit("cannot find the app (core/solve.py)")


def failed_draft(term_id: str, python: str, tag: str) -> int:
    """A draft whose independent check failed, saved directly (a solver bug cannot be produced on purpose)."""
    APP = app_dir()
    code = ("import json,sys; sys.path.insert(0, %r)\n"
            "from db.engine import transaction\nfrom db import schedules\n"
            "rows=[{'course':'EECE 901','base_course':'EECE 901','part':'lecture','section':'1','days':'MWF',"
            "'start':'08:00','end':'08:50'}]\n"
            "with transaction() as s:\n"
            "  v=schedules.save_version(s, %r, rows, 'tessera', check={'passed': False, 'problems': "
            "['A3 teaches two meetings at once (MWF 08:00)']}, note=%r)\n"
            "  print(v.id)\n") % (str(APP), term_id, tag + ': failed checker')
    return int(subprocess.run([python, "-c", code], capture_output=True, text=True, check=True,
                              env=os.environ).stdout.strip())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--chrome", help="path to a Chrome/Chromium binary (else Playwright's own)")
    ap.add_argument("--app-python", default=sys.executable, help="the Python the app runs with (for the database step)")
    a = ap.parse_args(argv)
    base, out, result = a.url.rstrip("/"), a.out, {}
    tag = f"ui check {os.getpid()}"   # one name per run, so an older run's draft is never picked
    out.mkdir(parents=True, exist_ok=True)

    call(base + "/api/workspace/example", "POST", {"which": "hard"})
    call(base + "/api/settings", "PUT", {"time_limit": 10})
    call(base + "/api/solve", "POST", {})
    term = next(t["id"] for t in call(base + "/api/db/terms") if t.get("current"))
    bad = failed_draft(term, a.app_python, tag)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=a.chrome) if a.chrome else p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1400, "height": 900})

        # ---- 1. stale tab
        A, B = ctx.new_page(), ctx.new_page()
        for pg in (A, B):
            pg.goto(base + "/")
            pg.get_by_role("tab", name="Rules").first.click()
        notes_a, notes_b = (pg.locator("textarea").first for pg in (A, B))
        notes_a.fill("Tab A: a comes TR")
        A.wait_for_timeout(2500)                       # autosave
        notes_b.fill("Tab B: an edit from a page that has not seen tab A's save")
        banner = B.get_by_text("Your last change was not saved")
        expect(banner).to_be_visible(timeout=10000)
        B.screenshot(path=str(out / "stale-tab.png"))
        result["stale_tab"] = {"banner": banner.inner_text(),
                               "reload_button": B.get_by_role("button", name="Reload").is_visible()}
        B.get_by_role("button", name="Reload").click()
        B.get_by_role("tab", name="Rules").first.click()
        expect(B.locator("textarea").first).to_have_value("Tab A: a comes TR", timeout=10000)
        result["stale_tab"]["after_reload_shows_other_tab"] = True
        A.close()

        # ---- 2. approval refused
        before = call(base + f"/api/db/terms/{term}/versions")
        B.get_by_role("tab", name=re.compile(r"^Timetable")).first.click()
        panel = B.get_by_label("Saved drafts")
        panel.get_by_text("Saved drafts").click()
        row = panel.locator("tr", has_text=tag) if panel.locator("tr", has_text=tag).count() else \
            panel.locator("li, tr, div", has_text=tag).last
        row.get_by_role("button", name="Approve").click()
        B.get_by_role("button", name="Approve").last.click()          # the confirmation dialog
        msg = panel.get_by_text("cannot be approved")
        expect(msg).to_be_visible(timeout=10000)
        B.screenshot(path=str(out / "approval-refused.png"))
        after = call(base + f"/api/db/terms/{term}/versions")
        result["approval_refused"] = {
            "message": msg.inner_text(),
            "still_draft": next(v for v in after if v["id"] == bad)["status"] == "draft",
            "approved_unchanged": [v["id"] for v in before if v["status"] == "approved"] ==
                                  [v["id"] for v in after if v["status"] == "approved"]}
        browser.close()

    (out / "ui-check.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
    ok = result["stale_tab"]["reload_button"] and result["approval_refused"]["still_draft"] and \
        result["approval_refused"]["approved_unchanged"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
