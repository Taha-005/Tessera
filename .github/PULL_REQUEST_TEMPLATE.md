## What this changes

<!-- One or two sentences: what, and why. -->

## How it was tested

- [ ] Tests added or updated (name the test files), including a failure or edge case
- [ ] Full backend suite passes (`python -m pytest -q tests`)
- [ ] Frontend checks pass, if the frontend changed (`npm run lint`, `typecheck`, `test`, `build` in `frontend/`)
- [ ] Documents that cite tests still name tests that exist

## Safety checks

- [ ] No real department data, names or files in the diff
- [ ] No secrets, keys or `.env` content
- [ ] API models changed? The frontend types were regenerated (`npm run generate:api`)

## Review

A teammate reviews and posts the review on this pull request; CI must be green before merging.
