# Tessera

Agentic course scheduling for the AUB EECE department (EECE 503P, Fall 2026).
Team: Mohamad El Ajouz, Taha Fayed, Adam Hijazi.

> Status: setup in progress. Sections marked TODO are filled in by the Jira task named next to them.

## What it does

Tessera helps the department's scheduling staff build, check, repair and approve a clash-free term schedule.
A deterministic solver (CP-SAT) places every meeting and an independent validator re-checks every hard rule;
an LLM agent turns notes into typed constraints, explains conflicts and proposes relaxations;
humans approve every constraint, relaxation and publication. The LLM never places a meeting.

Who decides what (AI, deterministic code, people), why rules alone are not enough, and why the boundary sits
where it does: [`docs/agent-design.md`](docs/agent-design.md).

The final technical report: [`docs/technical-report.md`](docs/technical-report.md).

## Repository layout

| Path | Contents |
|---|---|
| `prototype/tessera_core/` | **The app**: FastAPI backend (`api/`), solver and checker (`core/`), LLM agent (`agent/`), React frontend (`frontend/`), tests (`tests/`). Setup, running and tests: [`prototype/tessera_core/README.md`](prototype/tessera_core/README.md) |
| `eval/` | Evaluation harness and runners (TODO: plan task T-110, not yet in Jira) |
| `spikes/` | Time-boxed technical experiments (SPIKE-1 to SPIKE-4) and their results |
| `data/` | Synthetic data only. Raw department data is never committed (see `data/README.md`) |
| `reports/` | Committed evaluation and metrics reports, each with its method and versions |
| `docs/` | Architecture, API, decisions (`docs/decisions/`) and workflow evidence (`docs/evidence/`) |

The first scaffold (root `backend/` and `frontend/` folders) was removed: the prototype replaced it.
Decision records in `docs/decisions/` that name files under `backend/` describe that scaffold and are kept as history.

## Setup

Everything runs from [`prototype/tessera_core/`](prototype/tessera_core/): see its
[README](prototype/tessera_core/README.md) for Windows and macOS / Linux steps. In short (macOS / Linux):

| Task | Command (from `prototype/tessera_core/`) |
|---|---|
| Install the backend (Python 3.12) | `python3.12 -m venv .venv` then `.venv/bin/pip install -r requirements.txt` |
| Run the API | `.venv/bin/python -m uvicorn api.main:create_app --factory --port 8000` |
| Run the backend tests | `.venv/bin/python -m pytest -q tests` |
| Install the frontend (Node.js 22) | `cd frontend` then `npm ci` |
| Run the frontend | `npm run dev` (in `frontend/`) |
| Frontend checks | `npm run lint`, `npm run typecheck`, `npm test`, `npm run build` (in `frontend/`) |

### Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every pull request to `main` and every push to `main`.
It needs no secrets and has two jobs, both on `prototype/tessera_core/` (the names are the required checks for `main`):

- **`backend`:** Python 3.12, the pinned `requirements.txt`, `pytest -q tests`, and a check that files under `data/raw/` stay git-ignored.
- **`frontend`:** Node.js 22, `npm ci`, oxlint, typecheck, `npm test` and build.

To reproduce a failure locally, run the same commands from the table above.

What the tests protect, the user's route tested end to end, and examples of a test catching a broken contract:
[`docs/testing.md`](docs/testing.md).

## Data policy

- Raw department files live only in the team's shared drive. They are never committed, because git history is permanent.
- The code reads the data location from configuration (environment variable), never from a path inside this repository.
- Synthetic data in `data/synthetic/` is labeled synthetic and records its seed and parameters.
- No student-identifying data is stored or sent to an LLM. Instructor names are sent to the LLM as written
  (team decision, 2026-12-04; they were replaced by codes before).

## License

TODO: the repository is public; the team chooses a license before the first external share.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the Jira–GitHub workflow, naming conventions and the definition of done.
