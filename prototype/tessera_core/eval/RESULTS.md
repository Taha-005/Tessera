# Notes eval (eval/notes_eval.py, real LLM, 11 invented notes)

See also the held-out evaluation and the AI-against-parser comparison: [`eval/README.md`](../../../eval/README.md) at the repository root.

| | right |
|---|---|
| main 49532bd (before allowed_starts/spread) | 8/10 |
| main 8ceed0d (before max_parallel auto) | 10/11 |
| feat/max-parallel-auto | 11/11 |

8ceed0d missed "321L ... unless there are more sections than the slots": it dropped the condition (hard max 1).
| feat/count-rule (13 notes) | 13/13 |
