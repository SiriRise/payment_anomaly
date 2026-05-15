"""Движок правил: загрузка из PostgreSQL и выполнение проверок."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import db
from validate_3 import (
    ERR_FORMULA,
    ERR_HEADER_MISSING,
    ERR_HEADER_QR_MISMATCH,
    ERR_NO_TABLE_MATCH,
    ERR_NO_TABLES,
    ERR_QR_MISSING,
    ERR_TABLE_MISSING,
    ERR_TABLE_QR_MISMATCH,
    find_best_table_match,
    get_entities_from_table,
    names_match,
    normalize_for_compare,
    normalize_val,
    parese_row,
)


@dataclass
class RuleDef:
    id: int
    package_id: int
    rule_code: str
    rule_type: str
    definition: dict
    severity: int
    message_template: str | None
    tolerance: float = 0.5


@dataclass
class RuleRepository:
    global_rules: list[RuleDef] = field(default_factory=list)
    profile_rules: dict[tuple[str, int], list[RuleDef]] = field(default_factory=dict)
    global_package_id: int | None = None
    profile_package_ids: dict[tuple[str, int], int] = field(default_factory=dict)

    def reload(self) -> None:
        data = db.load_all_rules()
        self.global_rules = []
        self.profile_rules = {}
        self.global_package_id = data.get("global_package_id")
        self.profile_package_ids = data.get("profile_package_ids", {})

        for r in data.get("global_rules", []):
            self.global_rules.append(_to_rule(r))

        for key, rules in data.get("profile_rules", {}).items():
            ttype, mcol = key
            self.profile_rules[(ttype, mcol)] = [_to_rule(x) for x in rules]

    def get_table_rules(self, table_type: str, max_col: int) -> list[RuleDef]:
        return self.profile_rules.get((table_type, max_col), [])

    def get_tolerance(self, table_type: str, max_col: int) -> float:
        rules = self.get_table_rules(table_type, max_col)
        if rules:
            return rules[0].tolerance
        return 0.5


def _to_rule(row: dict) -> RuleDef:
    return RuleDef(
        id=row["id"],
        package_id=row["package_id"],
        rule_code=row["rule_code"],
        rule_type=row["rule_type"],
        definition=row["definition"] if isinstance(row["definition"], dict) else {},
        severity=row["severity"],
        message_template=row.get("message_template"),
        tolerance=float(row.get("tolerance") or 0.5),
    )


# Singleton
_rules: RuleRepository | None = None


def get_rules() -> RuleRepository:
    global _rules
    if _rules is None:
        _rules = RuleRepository()
        _rules.reload()
    return _rules


def reload_rules() -> RuleRepository:
    global _rules
    if _rules is None:
        _rules = RuleRepository()
    _rules.reload()
    return _rules


def _get_field_value(source: str, field_name: str, header_ent: dict, qr: dict, table_ent: dict) -> Any:
    if source == "header":
        return normalize_val(header_ent.get(field_name))
    if source == "qr":
        return normalize_val(qr.get(field_name))
    if source == "table":
        return normalize_val(table_ent.get(field_name))
    return None


def _get_composed_value(spec: dict, header_ent: dict, qr: dict, table_ent: dict) -> str | None:
    source = spec.get("source", "qr")
    parts = spec.get("compose") or []
    sep = spec.get("separator", " ")
    container = header_ent if source == "header" else table_ent if source == "table" else qr
    if source == "qr" and "compose" in spec:
        vals = [normalize_val(qr.get(p)) for p in parts]
        return sep.join(filter(None, vals)).strip() or None
    return normalize_val(container.get(parts[0]) if parts else None)


def _compare_values(left, right, mode: str) -> bool:
    if not left or not right:
        return True
    if mode == "normalized_text":
        return normalize_for_compare(left) == normalize_for_compare(right)
    if mode == "fuzzy_name":
        return names_match(left, right)
    if mode == "trim_lower":
        return str(left).strip().lower() == str(right).strip().lower()
    if mode in ("digits", "digits_exact", "normalized_value"):
        a = re.sub(r"\D+", "", str(left))
        b = re.sub(r"\D+", "", str(right))
        return a == b if a and b else True
    return str(left).strip() == str(right).strip()


def _format_msg(template: str | None, **kwargs) -> str:
    if not template:
        return kwargs.get("default_msg", "Ошибка проверки")
    try:
        return template.format(**kwargs)
    except (KeyError, ValueError):
        return template


def _attach_rule_meta(err: dict, rule: RuleDef | None) -> dict:
    if rule:
        err["rule_definition_id"] = rule.id
        err["rule_code"] = rule.rule_code
        if "severity" not in err:
            err["severity"] = rule.severity
    return err


# ---------- Global validation ----------

def run_global_validation(ner: dict) -> tuple[list[dict], dict]:
    rules_repo = get_rules()
    tables = ner.get("tables", [])
    qr_codes = ner.get("qr_codes", [])
    headers = ner.get("headers", [])

    if not qr_codes or not tables:
        return [], {"matched": 0, "mismatches": 0, "no_match": 0}

    all_discrepancies: list[dict] = []
    global_stats = {
        "matched": 0,
        "mismatches": 0,
        "no_match": 0,
        "header_missing_fields": 0,
        "header_vs_qr_mismatch": 0,
        "qr_missing_fields": 0,
        "table_missing_fields": 0,
    }

    for rule in rules_repo.global_rules:
        rtype = rule.rule_type
        if rtype == "required_fields":
            d, s = _apply_required_fields(rule, headers, qr_codes, tables)
            all_discrepancies.extend(d)
            for k, v in s.items():
                global_stats[k] = global_stats.get(k, 0) + v
        elif rtype == "cross_match":
            d, s = _apply_cross_match(rule, headers, qr_codes)
            all_discrepancies.extend(d)
            for k, v in s.items():
                global_stats[k] = global_stats.get(k, 0) + v
        elif rtype == "cross_match_fields":
            d, s = _apply_cross_match_fields(rule, qr_codes, tables)
            all_discrepancies.extend(d)
            for k, v in s.items():
                global_stats[k] = global_stats.get(k, 0) + v

    return all_discrepancies, global_stats


def _apply_required_fields(
    rule: RuleDef, headers: list, qr_codes: list, tables: list
) -> tuple[list[dict], dict]:
    dfn = rule.definition
    target = dfn.get("target")
    fields = dfn.get("fields", [])
    labels = dfn.get("labels", {})
    error_type = dfn.get("error_type", ERR_TABLE_MISSING)
    partial_ok = dfn.get("partial_ok", False)
    stats: dict = {}
    discrepancies = []

    if target == "header":
        stats["header_missing_fields"] = 0
        for header in headers:
            entities = header.get("extracted_entities", {})
            missing = [f for f in fields if not normalize_val(entities.get(f))]
            if missing:
                discrepancies.append(
                    _attach_rule_meta(
                        {
                            "doc_idx": header.get("doc_idx"),
                            "page": header.get("page"),
                            "type": error_type,
                            "msg": _format_msg(
                                rule.message_template,
                                missing=", ".join(missing),
                            ),
                            "header_val": {f: entities.get(f) for f in fields},
                            "severity": rule.severity,
                        },
                        rule,
                    )
                )
                stats["header_missing_fields"] += 1

    elif target == "qr":
        stats["qr_missing_fields"] = 0
        for qr in qr_codes:
            missing = [f for f in fields if not normalize_val(qr.get(f))]
            if missing:
                discrepancies.append(
                    _attach_rule_meta(
                        {
                            "qr_idx": qr.get("qr_idx"),
                            "doc_idx": qr.get("doc_idx"),
                            "page": qr.get("page"),
                            "type": error_type,
                            "msg": _format_msg(rule.message_template, missing=", ".join(missing)),
                            "qr_val": {f: qr.get(f) for f in fields},
                            "severity": rule.severity,
                        },
                        rule,
                    )
                )
                stats["qr_missing_fields"] += 1

    elif target == "table":
        stats["table_missing_fields"] = 0
        for t in tables:
            entities = get_entities_from_table(t)
            labeled = {labels.get(f, f): entities.get(f) for f in fields}
            tbl_norm = {labels.get(f, f): normalize_val(entities.get(f)) for f in fields}
            missing_req = [n for n, v in tbl_norm.items() if not v]
            present_req = [n for n, v in tbl_norm.items() if v]
            if partial_ok:
                if present_req and missing_req:
                    discrepancies.append(
                        _attach_rule_meta(
                            {
                                "doc_idx": t.get("doc_idx"),
                                "page": t.get("page"),
                                "table_idx": t.get("table_idx"),
                                "type": error_type,
                                "msg": _format_msg(rule.message_template, missing=missing_req),
                                "table_data": {f: entities.get(f) for f in fields},
                                "missing_requisites": missing_req,
                                "severity": rule.severity,
                            },
                            rule,
                        )
                    )
                    stats["table_missing_fields"] += 1
            elif missing_req:
                discrepancies.append(
                    _attach_rule_meta(
                        {
                            "doc_idx": t.get("doc_idx"),
                            "page": t.get("page"),
                            "table_idx": t.get("table_idx"),
                            "type": error_type,
                            "msg": _format_msg(rule.message_template, missing=missing_req),
                            "table_data": labeled,
                            "severity": rule.severity,
                        },
                        rule,
                    )
                )
                stats["table_missing_fields"] += 1

    return discrepancies, stats


def _apply_cross_match(rule: RuleDef, headers: list, qr_codes: list) -> tuple[list[dict], dict]:
    dfn = rule.definition
    stats = {"header_vs_qr_mismatch": 0}
    discrepancies = []

    headers_by_doc = {}
    for h in headers:
        doc_idx = h.get("doc_idx")
        if doc_idx and doc_idx not in headers_by_doc:
            headers_by_doc[doc_idx] = h

    left_spec = dfn.get("left", {})
    right_spec = dfn.get("right", {})
    compare = dfn.get("compare", "normalized_text")
    error_type = dfn.get("error_type", ERR_HEADER_QR_MISMATCH)

    for qr in qr_codes:
        doc_idx = qr.get("doc_idx")
        header_obj = headers_by_doc.get(doc_idx)
        if not header_obj:
            continue
        h_ent = header_obj.get("extracted_entities", {})

        if "compose" in right_spec:
            left_val = _get_field_value(left_spec.get("source", "header"), left_spec.get("field"), h_ent, qr, {})
            right_val = _get_composed_value(right_spec, h_ent, qr, {})
        else:
            left_val = _get_field_value(left_spec.get("source", "header"), left_spec.get("field"), h_ent, qr, {})
            right_val = _get_field_value(right_spec.get("source", "qr"), right_spec.get("field"), h_ent, qr, {})

        if left_val and right_val and not _compare_values(left_val, right_val, compare):
            discrepancies.append(
                _attach_rule_meta(
                    {
                        "qr_idx": qr.get("qr_idx"),
                        "doc_idx": doc_idx,
                        "page": qr.get("page"),
                        "type": error_type,
                        "msg": _format_msg(rule.message_template, left=left_val, right=right_val),
                        "header_val": left_val,
                        "qr_val": right_val,
                        "severity": rule.severity,
                    },
                    rule,
                )
            )
            stats["header_vs_qr_mismatch"] += 1

    return discrepancies, stats


def _apply_cross_match_fields(rule: RuleDef, qr_codes: list, tables: list) -> tuple[list[dict], dict]:
    dfn = rule.definition
    stats = {"matched": 0, "mismatches": 0, "no_match": 0}
    discrepancies = []

    tables_by_doc = defaultdict(list)
    for t in tables:
        if t.get("doc_idx"):
            tables_by_doc[t["doc_idx"]].append(t)

    fields = dfn.get("fields", [])
    compare = dfn.get("compare", "normalized_value")
    error_type = dfn.get("error_type", ERR_TABLE_QR_MISMATCH)

    for qr in qr_codes:
        doc_idx = qr.get("doc_idx")
        page = qr.get("page")
        qr_idx = qr.get("qr_idx")

        qr_data = {
            "inn": qr.get("inn"),
            "kpp": qr.get("kpp"),
            "bik": qr.get("bik"),
            "rs": qr.get("rs_account"),
            "ls": normalize_val(qr.get("ls_account")),
            "payAd": normalize_val(qr.get("payerAddress")),
            "owner": " ".join(
                filter(
                    None,
                    [normalize_val(qr.get(n)) for n in ["lastName", "firstName", "middleName"]],
                )
            ).strip()
            or None,
            "sum": qr.get("sum"),
        }

        doc_tables = tables_by_doc.get(doc_idx, [])
        if not doc_tables:
            discrepancies.append(
                {
                    "doc_idx": doc_idx,
                    "page": page,
                    "type": ERR_NO_TABLES,
                    "msg": "Нет таблиц в документе",
                    "table_data": {},
                    "severity": 5,
                }
            )
            stats["no_match"] += 1
            continue

        target_table, score, _ = find_best_table_match(doc_tables, qr)
        if not target_table or score == 0:
            discrepancies.append(
                {
                    "qr_idx": qr_idx,
                    "doc_idx": doc_idx,
                    "page": page,
                    "type": ERR_NO_TABLE_MATCH,
                    "msg": "Нет совпадений таблицы и QR",
                    "table_data": {},
                    "qr_data": qr_data,
                    "severity": 5,
                }
            )
            stats["no_match"] += 1
            continue

        table_idx = target_table.get("table_idx", "?")
        entities = get_entities_from_table(target_table)
        table_data = {f["field"]: entities.get(f["field"]) for f in fields}

        diffs = []
        for f in fields:
            label = f.get("label", f["field"])
            key = f["field"]
            qv = normalize_val(qr.get(key))
            tv = normalize_val(entities.get(key))
            if qv and tv and not _compare_values(tv, qv, compare):
                diffs.append((label, tv, qv))

        if diffs:
            diff_text = ", ".join(f"{name} (Таблица: {t}, QR: {q})" for name, t, q in diffs)
            discrepancies.append(
                _attach_rule_meta(
                    {
                        "qr_idx": qr_idx,
                        "doc_idx": doc_idx,
                        "table_idx": table_idx,
                        "page": page,
                        "type": error_type,
                        "msg": _format_msg(rule.message_template, diffs=diff_text),
                        "qr_data": qr_data,
                        "table_data": table_data,
                        "diffs": diffs,
                        "severity": rule.severity,
                    },
                    rule,
                )
            )
            stats["mismatches"] += 1
        else:
            stats["matched"] += 1

    return discrepancies, stats


# ---------- Table formulas ----------

def _col_val(row_values: dict, col: int, default=None):
    v = row_values.get(col)
    if v is None:
        return default
    return v


def _col1_str(row_values: dict) -> str:
    c1 = row_values.get(1)
    return c1.lower() if isinstance(c1, str) else ""


def _skip_col1(row_values: dict, skip_list: list[str]) -> bool:
    c1 = _col1_str(row_values)
    return c1 in skip_list


def _when_matches(row_values: dict, when: dict | None) -> bool:
    if not when:
        return True
    col = when.get("col")
    op = when.get("op")
    val = when.get("value")
    actual = _col_val(row_values, col)
    if actual is None:
        return False
    if op == "<":
        return actual < val
    if op == ">":
        return actual > val
    if op == "==":
        return actual == val
    return True


def _when_branch_matches(row_values: dict, when: dict | None) -> bool:
    if not when:
        return True
    if when.get("or_null_zero"):
        for c in when["or_null_zero"]:
            v = _col_val(row_values, c)
            if v is None or v == 0:
                return True
    if when.get("or_present"):
        for c in when["or_present"]:
            if _col_val(row_values, c) is not None:
                return True
    if when.get("cols_present"):
        if all(_col_val(row_values, c) is not None for c in when["cols_present"]):
            if when.get("cols_nonzero"):
                if all(_col_val(row_values, c) not in (None, 0) for c in when["cols_nonzero"]):
                    if when.get("col_absent") is not None:
                        if _col_val(row_values, when["col_absent"]) is None:
                            return True
            else:
                return True
    return False


def _all_required_present(row_values: dict, cols: list[int]) -> bool:
    return all(_col_val(row_values, c) is not None for c in cols)


def apply_table_rules(tables: list, state) -> dict:
    rules_repo = get_rules()
    doc_context = {
        "sumITOG": state.sum_itog,
        "pending_totals": state.pending_totals,
        "errors": state.errors,
        "stats": state.stats,
    }

    for table in tables:
        page_num = table.get("page")
        if not page_num or page_num <= 0:
            continue

        table_type = table.get("table_type", "unknown")
        max_col = table.get("max_col") or 0
        table_idx = table.get("table_idx")
        rules = rules_repo.get_table_rules(table_type, max_col)
        if not rules:
            continue

        tolerance = rules_repo.get_tolerance(table_type, max_col)
        cells = table.get("cells_data", [])
        if not cells:
            continue

        rows: dict[int, list] = {}
        for cell in cells:
            r = cell.get("row_num")
            if r is not None:
                rows.setdefault(r, []).append(cell)

        for r_num, row_cells in sorted(rows.items()):
            row_values = parese_row(row_cells=row_cells, max_col=max_col, type_table=table_type)
            row_errors: list[dict] = []

            for rule in rules:
                rtype = rule.rule_type
                if rtype == "row_trigger":
                    _apply_row_trigger(rule, row_values, page_num, table_idx, r_num, doc_context)
                elif rtype in (
                    "column_product",
                    "column_sum",
                    "column_subtract",
                    "column_subtract_chain",
                    "column_divide_multiply",
                    "conditional_check",
                ):
                    err = _apply_column_rule(rule, row_values, tolerance)
                    if err:
                        row_errors.append(err)

            if row_errors:
                doc_context["stats"]["errors_count"] += len(row_errors)
                doc_context["errors"].append(
                    {
                        "table_idx": table_idx,
                        "page": page_num,
                        "row": r_num,
                        "errors": row_errors,
                    }
                )
            elif any(r.rule_type.startswith("column") for r in rules):
                doc_context["stats"]["rows_checked"] += 1

    state.sum_itog = doc_context["sumITOG"]
    state.pending_totals = doc_context["pending_totals"]
    state.errors = doc_context["errors"]
    state.stats = doc_context["stats"]
    return doc_context


def _apply_row_trigger(rule: RuleDef, row_values: dict, page, table_idx, r_num, ctx: dict) -> None:
    dfn = rule.definition
    col = dfn.get("match_col", 1)
    val = row_values.get(col)
    text = val.lower() if isinstance(val, str) else ""
    match_type = dfn.get("match_type", "contains")
    match_value = dfn.get("match_value", "")
    ok = (match_value in text) if match_type == "contains" else (text == match_value)
    if not ok:
        return

    action = dfn.get("action")
    if action == "pending_total":
        cols = dfn.get("value_cols", [14, 9])
        target = None
        for c in cols:
            v = _col_val(row_values, c)
            if v is not None:
                target = v
                break
        ctx["pending_totals"].append(
            {"page": page, "table_idx": table_idx, "row": r_num, "target_val": target or ""}
        )
    elif action == "add_sum_itog":
        c = dfn.get("value_col", 14)
        v = _col_val(row_values, c)
        if v is not None:
            ctx["sumITOG"] += v


def _formula_error(rule: RuleDef, expected, actual, diff, tolerance: float) -> dict:
    return _attach_rule_meta(
        {
            "type": rule.definition.get("error_type", ERR_FORMULA),
            "msg": _format_msg(rule.message_template, expected=expected, actual=actual),
            "expected": expected,
            "actual": actual,
            "diff": diff,
            "severity": rule.severity,
        },
        rule,
    )


def _apply_column_rule(rule: RuleDef, row_values: dict, tolerance: float) -> dict | None:
    dfn = rule.definition
    rtype = rule.rule_type

    if dfn.get("skip_if_col1_in") and _skip_col1(row_values, dfn["skip_if_col1_in"]):
        return None
    if dfn.get("unless_when") and _when_branch_matches(row_values, dfn["unless_when"]):
        return None
    if dfn.get("when") and not _when_matches(row_values, dfn["when"]):
        return None
    if dfn.get("when") and rtype in ("column_product", "column_subtract_chain"):
        if not _when_branch_matches(row_values, dfn["when"]):
            return None

    req_res = dfn.get("required_result", [])
    if req_res and not _all_required_present(row_values, req_res):
        return None
    required = dfn.get("required_cols", [])
    if required and not _all_required_present(row_values, required):
        return None

    if rtype == "column_product":
        result_col = dfn["result_col"]
        calc = 1.0
        for f in dfn.get("factors", []):
            col = f["col"]
            default = f.get("default", 1)
            v = _col_val(row_values, col, default)
            calc *= v if v is not None else default
        actual = _col_val(row_values, result_col)
        if actual is None:
            return None
        diff = abs(calc - actual)
        if diff > tolerance:
            return _formula_error(rule, calc, actual, diff, tolerance)

    elif rtype == "column_sum":
        result_col = dfn["result_col"]
        calc = 0.0
        for term in dfn.get("terms", []):
            col = term["col"]
            sign = term.get("sign", "+")
            default = term.get("default", 0)
            v = _col_val(row_values, col, default) or 0
            calc += v if sign == "+" else -v
        actual = _col_val(row_values, result_col)
        if actual is None:
            return None
        diff = abs(calc - actual)
        if diff > tolerance:
            return _formula_error(rule, calc, actual, diff, tolerance)

    elif rtype == "column_subtract":
        result_col = dfn["result_col"]
        calc = (_col_val(row_values, dfn["minuend_col"]) or 0) - (
            _col_val(row_values, dfn["subtrahend_col"]) or 0
        )
        actual = _col_val(row_values, result_col)
        diff = abs(calc - actual)
        if diff > tolerance:
            return _formula_error(rule, calc, actual, diff, tolerance)

    elif rtype == "column_subtract_chain":
        if dfn.get("when") and not _when_branch_matches(row_values, dfn["when"]):
            return None
        chain_req = dfn.get("required_chain", [])
        if chain_req and not _all_required_present(row_values, chain_req):
            return None
        result_col = dfn["result_col"]
        calc = _col_val(row_values, dfn["start_col"]) or 0
        for c in dfn.get("subtract_cols", []):
            calc -= _col_val(row_values, c) or 0
        actual = _col_val(row_values, result_col)
        if actual is None:
            return None
        diff = abs(calc - actual)
        if diff > tolerance:
            return _formula_error(rule, calc, actual, diff, tolerance)

    elif rtype == "column_divide_multiply":
        result_col = dfn["result_col"]
        divisor = _col_val(row_values, dfn.get("divisor_col", 5))
        dividend = _col_val(row_values, dfn["dividend_col"])
        mult = _col_val(row_values, dfn["multiply_col"])
        if not divisor:
            return None
        calc = (dividend or 0) / divisor * (mult or 0)
        actual = _col_val(row_values, result_col)
        diff = abs(calc - actual)
        if diff > tolerance:
            return _formula_error(rule, calc, actual, diff, tolerance)

    elif rtype == "conditional_check":
        check = dfn.get("check", {})
        actual = _col_val(row_values, check.get("col"))
        expected = check.get("value")
        if actual != expected:
            return _attach_rule_meta(
                {
                    "type": dfn.get("error_type", ERR_FORMULA),
                    "msg": _format_msg(rule.message_template, actual=actual, expected=expected),
                    "expected": expected,
                    "actual": actual,
                    "diff": None,
                    "severity": rule.severity,
                },
                rule,
            )

    return None


def finalize_document_total(doc_context: dict) -> list:
    rules_repo = get_rules()
    total_rules = [r for r in rules_repo.get_table_rules("billing", 15) if r.rule_type == "document_total"]
    if not total_rules:
        total_rules = [r for r in rules_repo.global_rules if r.rule_type == "document_total"]

    rule = total_rules[0] if total_rules else None
    tolerance = rule.tolerance if rule else 0.5

    total_sum = doc_context["sumITOG"]
    late_errors = []
    for item in doc_context["pending_totals"]:
        target_val = item.get("target_val")
        if target_val is None:
            continue
        try:
            target_num = float(target_val)
        except (TypeError, ValueError):
            continue
        diff = abs(total_sum - target_num)
        if diff > tolerance:
            inner = _attach_rule_meta(
                {
                    "type": ERR_FORMULA,
                    "msg": _format_msg(
                        rule.message_template if rule else None,
                        expected=total_sum,
                        actual=target_num,
                        default_msg=f"Сумма по всем таблицам не сходится\nПо расчетам: {total_sum}, в таблице: {target_num}",
                    ),
                    "expected": total_sum,
                    "actual": target_num,
                    "diff": diff,
                    "severity": rule.severity if rule else 4,
                },
                rule,
            ) if rule else {
                "type": ERR_FORMULA,
                "msg": f"Сумма по всем таблицам не сходится\nПо расчетам: {total_sum}, в таблице: {target_num}",
                "expected": total_sum,
                "actual": target_num,
                "diff": diff,
                "severity": 4,
            }
            err = {
                "table_idx": item["table_idx"],
                "page": item["page"],
                "row": item["row"],
                "errors": [inner],
            }
            doc_context["errors"].append(err)
            doc_context["stats"]["errors_count"] += 1
            late_errors.append(err)

    doc_context["pending_totals"] = []
    return late_errors
