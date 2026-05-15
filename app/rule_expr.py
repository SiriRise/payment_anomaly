"""Безопасные выражения над колонками c1..c30."""

from __future__ import annotations

import ast
import operator
from typing import Any

_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_CMP = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
_BOOL = {ast.And: all, ast.Or: any}
_ALLOWED_NAMES = {f"c{i}" for i in range(1, 31)}


def row_ctx(row: dict[int, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for i in range(1, 31):
        out[f"c{i}"] = row.get(i)
    return out


def col1_text(row: dict[int, Any]) -> str:
    v = row.get(1)
    return v.lower() if isinstance(v, str) else ""


def _num(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    return default


def _eval(node: ast.AST, ctx: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in _ALLOWED_NAMES:
            raise ValueError(f"unknown name {node.id}")
        return ctx.get(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _num(_eval(node.operand, ctx), 0)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        return _BIN[type(node.op)](_num(_eval(node.left, ctx)), _num(_eval(node.right, ctx)))
    if isinstance(node, ast.Compare):
        left = _eval(node.left, ctx)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, ctx)
            fn = _CMP.get(type(op))
            if fn is None or not fn(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BoolOp) and type(node.op) in _BOOL:
        parts = [_eval(v, ctx) for v in node.values]
        if isinstance(node.op, ast.And):
            return all(parts)
        return any(parts)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id == "coalesce":
            args = [_eval(a, ctx) for a in node.args]
            for a in args:
                if a is not None and a != "":
                    return _num(a) if isinstance(a, (int, float)) else a
            return _num(args[-1]) if args else 0.0
        if node.func.id == "abs":
            return abs(_num(_eval(node.args[0], ctx)))
    raise ValueError(f"unsupported expression node {type(node).__name__}")


def eval_number(expr: str, row: dict[int, Any]) -> float | None:
    if not expr or not str(expr).strip():
        return None
    ctx = row_ctx(row)
    try:
        tree = ast.parse(str(expr).strip().replace("^", "**"), mode="eval")
        val = _eval(tree.body, ctx)
        if val is None:
            return None
        if isinstance(val, bool):
            return None
        return float(val)
    except Exception:
        return None


def eval_bool(expr: str, row: dict[int, Any]) -> bool:
    if not expr or not str(expr).strip():
        return True
    s = str(expr).strip()
    if " and " in s.lower() and not any(op in s for op in ("<", ">", "==", "!=")):
        cols = [p.strip() for p in s.replace("AND", "and").split("and")]
        ctx = row_ctx(row)
        return all(ctx.get(c) is not None for c in cols if c.startswith("c"))
    ctx = row_ctx(row)
    try:
        tree = ast.parse(s, mode="eval")
        return bool(_eval(tree.body, ctx))
    except Exception:
        return False


def branch_when(row: dict[int, Any], spec: dict) -> bool:
    """Сложные условия из legacy (or_null_zero / cols_present …)."""
    if spec.get("or_null_zero"):
        for c in spec["or_null_zero"]:
            v = row.get(c)
            if v is None or v == 0:
                return True
    if spec.get("or_present"):
        for c in spec["or_present"]:
            if row.get(c) is not None:
                return True
    if spec.get("cols_present") and spec.get("cols_nonzero"):
        if all(row.get(c) not in (None, 0) for c in spec["cols_nonzero"]):
            if spec.get("col_absent") is not None and row.get(spec["col_absent"]) is None:
                return True
    return False


def check_formula(defn: dict, row: dict[int, Any], tolerance: float) -> tuple[bool, float | None, float | None]:
    """Returns (ok, expected, actual)."""
    rc = int(defn["result_col"])
    actual_raw = row.get(rc)
    if defn.get("equals") is not None:
        expected = float(defn["equals"])
        actual = _num(actual_raw, 0) if actual_raw is not None else None
        if actual is None:
            return True, expected, None
        return abs(actual - expected) <= tolerance, expected, actual
    expr = defn.get("expr", "")
    expected = eval_number(expr, row)
    if expected is None:
        return True, None, None
    actual = _num(actual_raw) if actual_raw is not None else None
    if actual is None:
        return True, expected, None
    return abs(expected - actual) <= tolerance, expected, actual
