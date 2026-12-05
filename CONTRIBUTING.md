# Contributing to Tessera

How the team works on this repository; GitHub enforces the steps it can (protected `main`, required CI).

## Workflow

1. **One branch per change**, from an up-to-date `main`, named `<type>/<short-slug>` (e.g. `fix/stale-save`,
   `docs/failure-matrix`). Types: `feat`, `fix`, `test`, `docs`, `refactor`, `chore`.
2. **A pull request to `main`** for every change; nothing is pushed to `main` directly. The description says what
   changes, why, and how it was tested.
3. **CI must pass before merging.** `main` is protected: the `backend` and `frontend` checks
   (`.github/workflows/ci.yml`) are required, for administrators too.
4. **A teammate reviews** the pull request and posts the review on it (approve, comment, or request changes).
   Findings are fixed on the same branch before merging.
5. **Merge** once CI is green and the review is resolved.

Jira was set up at the start of the project (the `TESS-…` keys in early branch names and in `docs/decisions/`),
but the team did not keep using it: work is tracked through pull requests.

## Definition of done

- Tests cover the new behaviour, including at least one failure or edge case; the full suite passes
  (`python -m pytest -q tests`, and in `frontend/`: `npm run lint`, `npm run typecheck`, `npm test`,
  `npm run build`).
- A document that cites a test still names a test that exists (`tests/test_docs_references.py` checks the
  evidence documents).
- After changing an API model or endpoint, the frontend types are regenerated (`npm run generate:api` in
  `frontend/`, with the backend running); `tests/test_api_contract.py` fails otherwise.
- A decision with alternatives is written up in `docs/decisions/`.

## AI-assisted development

AI coding tools are allowed (course guardrail). The author of a pull request is responsible for understanding,
testing and securing every line in it, and must be able to explain it in review and in the demo.

## Data and secrets

- Never commit real department data, even temporarily: anything committed stays in git history. Real files stay in
  `data/real/` (git-ignored); the evaluation writes files with real names outside the repository.
- Secrets live in `.env` at the repository root (git-ignored), never in code or in a pull request.
- Before pushing, scan the added lines for real names and data.
