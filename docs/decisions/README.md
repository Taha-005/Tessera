# Decision notes

One short file per decision produced by a spike or a team discussion, named `YYYY-MM-DD-<topic>.md`, with:
the question, the options considered, the measured evidence, the decision, and the proposed entry for
Section 25 (Decision Log) of the project document.

**Note (2026-12-05):** these records date from the project's first scaffold (Nov 2026). The `backend/` folder they
mention was replaced by the app now at the repository root; the "Task" keys (TESS-…) refer to the Jira board set
up at the start, which the team did not keep using. Where a decision still holds today:

| Record | Today |
|---|---|
| [SQLite with SQLAlchemy and Alembic](2026-11-14-database-sqlite.md) | Holds: the app's database (`db/`), migrations run in CI |
| [oxlint for the frontend](2026-11-14-frontend-linter-oxlint.md) | Holds: `npm run lint` in CI |
| [Term data: section = CRN](2026-11-14-term-data-model.md) | The "section = CRN with its meetings" model holds; the JSON/CSV file format it chose was replaced by the database, and its `backend/` files and `docs/term-data-format.md` are gone |
