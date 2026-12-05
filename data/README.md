# data/

Real department data is never committed (Decision D-13): it lives only on team members' laptops (`data/real/`,
git-ignored) and in the team's shared drive. The code reads the data location from configuration, so nothing in
this repository points at real files. CI checks that `data/real/`, `data/raw/`, databases and `.env` stay ignored.

`data/synthetic/` is kept for synthetic data: anything committed there must be labeled synthetic and record its seed
and parameters (project document, Section 8.3). The tests and the evaluation use invented data written inside
`tests/` and `eval/`, so this folder is currently empty.
