"""Small safe formulas for the "count" rule: a number, or + - * / floor() ceil() over the names
sections, slots, days, starts. Parsed with ast (no eval): anything else is refused."""

from __future__ import annotations

import ast
import math

NAMES = ("sections", "slots", "days", "starts")
_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b if b else math.inf}
_FUNCS = {"floor": math.floor, "ceil": math.ceil}


class FormulaError(ValueError):
    pass


def _ev(n: ast.AST, env: dict[str, float]) -> float:
    if isinstance(n, ast.Expression):
        return _ev(n.body, env)
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
        return n.value
    if isinstance(n, ast.Name) and n.id in NAMES:
        return env[n.id]
    if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
        return _OPS[type(n.op)](_ev(n.left, env), _ev(n.right, env))
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
        return -_ev(n.operand, env)
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and len(n.args) == 1 \
            and not n.keywords:
        return _FUNCS[n.func.id](_ev(n.args[0], env))
    raise FormulaError(f"not allowed: {ast.unparse(n) if hasattr(ast, 'unparse') else type(n).__name__}")


def evaluate(f: int | float | str, env: dict[str, float]) -> float:
    if isinstance(f, (int, float)) and not isinstance(f, bool):
        return f
    if not isinstance(f, str) or len(f) > 80:
        raise FormulaError(f"must be a number or a short formula, got {f!r}")
    try:
        tree = ast.parse(f.strip(), mode="eval")
    except SyntaxError:
        raise FormulaError(f"can't read {f!r}") from None
    return _ev(tree, env)


def check(f) -> str | None:
    """None if `f` is a valid number/formula, else why not."""
    try:
        evaluate(f, {k: 1 for k in NAMES})
    except FormulaError as e:
        return str(e)
    return None
