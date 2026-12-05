# Contributing to Tessera

## Workflow

1. Create a branch from `main` named after the change (see below).
2. Open a pull request early, saying what it changes and how it was tested.
3. CI must be green; a teammate reviews it.
4. Merge it once it meets the definition of done below.

`main` is protected: no direct pushes, and the `backend` and `frontend` CI checks must pass.

## Naming conventions

| What | Format | Example |
|---|---|---|
| Branch | `<type>/<short-slug>` | `feat/canonical-schema` |
| Commit | `<imperative summary>` | `Add section and meeting models` |
| PR title | `<what it changes>` | `Canonical term-data schema and file format` |

Types: `feat` (new behavior), `fix` (bug fix), `test` (tests only), `docs`, `spike` (time-boxed experiment),
`chore` (setup, tooling, dependencies), `refactor` (no behavior change).

One change per branch and per PR where possible.

## Definition of done

A change is done when:

- tests cover the new behavior, including at least one failure or edge case;
- CI is green;
- a teammate reviewed and approved the PR;
- any decision it produced is written up in `docs/decisions/` and proposed for the project document;
- no raw department data, secrets or real credentials are in the diff.

## AI-assisted development (course guardrail G9)

AI coding tools are allowed. The author of a PR is responsible for understanding, testing and securing every line in it,
and must be able to explain it in review and in the demo Q&A. Generated code that is unused, unexplained or untested is not merged.

## Data and secrets

- Never commit raw department files, even temporarily; anything committed stays in git history.
- Secrets live in `.env` locally and in GitHub Actions secrets in CI. `.env.example` holds placeholders only.
- Synthetic data is labeled synthetic and records its seed and parameters.

## Evidence

Every number that appears in the report, slides or demo must come from a committed report in `reports/`
with its method and versions stated. Screenshots of workflow evidence go in `docs/evidence/`.
