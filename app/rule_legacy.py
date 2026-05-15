"""Преобразование старых rule_type в унифицированный формат."""

from __future__ import annotations


def canonical_type(rule_type: str) -> str:
    return {
        "required_fields": "required",
        "cross_match": "compare",
        "cross_match_fields": "compare_requisites",
        "column_product": "formula",
        "column_sum": "formula",
        "column_subtract": "formula",
        "column_subtract_chain": "formula",
        "column_divide_multiply": "formula",
        "conditional_check": "formula",
        "row_trigger": "row_action",
        "document_total": "doc_total",
    }.get(rule_type, rule_type)


def _pick(dfn: dict) -> dict:
    out = {}
    if "skip_if_col1_in" in dfn:
        out["skip_col1"] = dfn["skip_if_col1_in"]
    if "skip_col1" in dfn:
        out["skip_col1"] = dfn["skip_col1"]
    if "skip_col1_contains" in dfn:
        out["skip_col1_contains"] = dfn["skip_col1_contains"]
    if isinstance(dfn.get("when"), str):
        out["when"] = dfn["when"]
    elif isinstance(dfn.get("when"), dict):
        w = dfn["when"]
        if "col" in w:
            out["when"] = f"c{w['col']} {w['op']} {w['value']}"
        else:
            out["branch_when"] = dfn["when"]
    if isinstance(dfn.get("unless_when"), dict):
        out["branch_unless"] = dfn["unless_when"]
    if "unless" in dfn:
        out["unless"] = dfn["unless"]
    if "error_type" in dfn:
        out["error_type"] = dfn["error_type"]
    return out


def normalize_definition(rule_type: str, dfn: dict) -> dict:
    if canonical_type(rule_type) == "formula" and dfn.get("expr"):
        return dfn
    if rule_type == "column_product":
        parts = [
            f"coalesce(c{f['col']}, {f['default']})" if "default" in f else f"c{f['col']}"
            for f in dfn.get("factors", [])
        ]
        return {**_pick(dfn), "result_col": dfn["result_col"], "expr": " * ".join(parts)}
    if rule_type == "column_sum":
        chunks = []
        for term in dfn.get("terms", []):
            sign, c = term.get("sign", "+"), term["col"]
            part = f"coalesce(c{c}, {term.get('default', 0)})"
            chunks.append(part if sign == "+" else f"- {part}")
        expr = " ".join(chunks).strip()
        if expr.startswith("+ "):
            expr = expr[2:]
        return {**_pick(dfn), "result_col": dfn["result_col"], "expr": expr}
    if rule_type == "column_subtract":
        return {
            **_pick(dfn),
            "result_col": dfn["result_col"],
            "expr": f"c{dfn['minuend_col']} - c{dfn['subtrahend_col']}",
        }
    if rule_type == "column_subtract_chain":
        expr = f"c{dfn['start_col']}" + "".join(f" - c{c}" for c in dfn.get("subtract_cols", []))
        return {**_pick(dfn), "result_col": dfn["result_col"], "expr": expr}
    if rule_type == "column_divide_multiply":
        d, div, m = dfn["dividend_col"], dfn.get("divisor_col", 5), dfn.get("multiply_col", 10)
        return {**_pick(dfn), "result_col": dfn["result_col"], "expr": f"c{d} / c{div} * c{m}"}
    if rule_type == "conditional_check":
        chk = dfn.get("check", {})
        base = {**_pick(dfn), "result_col": chk.get("col"), "equals": chk.get("value")}
        if isinstance(dfn.get("when"), dict):
            w = dfn["when"]
            base["when"] = f"c{w['col']} {w['op']} {w['value']}"
        return base
    if rule_type == "row_trigger":
        out = {
            "col": dfn.get("match_col", 1),
            "match": dfn.get("match_value", ""),
            "mode": "equals" if dfn.get("match_type") == "equals" else "contains",
            "action": dfn.get("action"),
        }
        if dfn.get("action") == "pending_total":
            out["value_cols"] = dfn.get("value_cols", [14, 9])
        else:
            out["value_col"] = dfn.get("value_col", 14)
        return out
    return dfn
