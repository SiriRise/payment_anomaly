"""Правила проверки в коде (без БД). Редактируйте здесь."""

from __future__ import annotations

_SKIP = {
    "skip_if_col1_in": ["итого:", "всего:"],
    "skip_col1_contains": ["инн", "огрн", "р/с", "к оплате"],
}

TOLERANCE = 0.5


def _rule(code: str, rtype: str, definition: dict, severity: int = 4, msg: str = "", tolerance: float = TOLERANCE) -> dict:
    return {
        "id": 0,
        "package_id": 0,
        "rule_code": code,
        "rule_type": rtype,
        "definition": definition,
        "severity": severity,
        "message_template": msg,
        "tolerance": tolerance,
    }


GLOBAL_RULES = [
    _rule("header_required", "required_fields", {
        "target": "header",
        "fields": ["address", "owner", "area", "sum_owner", "ls_account"],
        "error_type": "header_missing_fields",
    }, 5, "Нет обязательных полей в шапке: {missing}"),
    _rule("qr_required", "required_fields", {
        "target": "qr",
        "fields": ["inn", "rs_account", "payerAddress", "ls_account"],
        "error_type": "qr_missing_fields",
    }, 5, "Нет обязательных полей в QR: {missing}"),
    _rule("table_requisites", "required_fields", {
        "target": "table",
        "fields": ["inn", "kpp", "bik", "rs_account"],
        "labels": {"inn": "ИНН", "kpp": "КПП", "bik": "БИК", "rs_account": "Р/С"},
        "error_type": "table_missing_fields",
        "partial_ok": True,
    }, 3, "Нет обязательных полей в таблице: {missing}"),
    _rule("header_qr_address", "cross_match", {
        "left": {"source": "header", "field": "address"},
        "right": {"source": "qr", "field": "payerAddress"},
        "compare": "normalized_text",
        "error_type": "header_qr_mismatch",
    }, 5, "Несовпадение адреса в шапке и в QR\n Шапка: {left} QR: {right}"),
    _rule("header_qr_owner", "cross_match", {
        "left": {"source": "header", "field": "owner"},
        "right": {"source": "qr", "compose": ["lastName", "firstName", "middleName"]},
        "compare": "fuzzy_name",
        "error_type": "header_qr_mismatch",
    }, 4, "Несовпадение ФИО владельца в шапке и QR\nШапка: {left} QR: {right}"),
    _rule("header_qr_ls", "cross_match", {
        "left": {"source": "header", "field": "ls_account"},
        "right": {"source": "qr", "field": "ls_account"},
        "compare": "trim_lower",
        "error_type": "header_qr_mismatch",
    }, 4, "Несовпадение Л/С в шапке и в QR\nШапка: {left} QR: {right}"),
    _rule("qr_table_requisites", "cross_match_fields", {
        "fields": [
            {"label": "ИНН", "field": "inn"},
            {"label": "КПП", "field": "kpp"},
            {"label": "БИК", "field": "bik"},
            {"label": "Р/С", "field": "rs_account"},
        ],
        "compare": "normalized_value",
        "error_type": "table_qr_mismatch",
    }, 3, "Несовпадение данных в таблице и в qr\n {diffs}"),
]

_BILLING = [
    _rule("trigger_total_row", "row_trigger", {
        "match_col": 1, "match_type": "contains", "match_value": "всего:",
        "action": "pending_total", "value_cols": [14, 9],
    }, 1, ""),
    _rule("trigger_subtotal", "row_trigger", {
        "match_col": 1, "match_type": "equals", "match_value": "итого:",
        "action": "add_sum_itog", "value_col": 14,
    }, 1, ""),
    _rule("trigger_payable", "row_trigger", {
        "match_col": 1, "match_type": "contains", "match_value": "сумма к оплате",
        "action": "add_sum_itog", "value_col": 6,
    }, 1, ""),
    _rule("document_total", "document_total", {"error_type": "formula_mismatch"},
            4, "Сумма по всем таблицам не сходится\nПо расчетам: {expected}, в таблице: {actual}"),
    _rule("col7_product", "column_product", {
        **_SKIP, "result_col": 7,
        "factors": [{"col": 3}, {"col": 5}, {"col": 6, "default": 1}],
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 7 = 3 * 5 * 6\nПо расчетам: {expected}, в таблице: {actual}"),
    _rule("col10_sum", "column_sum", {
        **_SKIP, "result_col": 10,
        "terms": [{"col": 7, "sign": "+"}, {"col": 8, "sign": "+", "default": 0}, {"col": 9, "sign": "-", "default": 0}],
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 10 = 7 + 8 - 9\nПо расчетам: {expected}, в таблице: {actual}"),
    _rule("col13_subtract", "column_subtract", {
        **_SKIP, "result_col": 13, "minuend_col": 11, "subtrahend_col": 12,
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 13 = 11 - 12\nПо расчетам: {expected}, в таблице: {actual}"),
    _rule("col14_negative_c13", "conditional_check", {
        "when": {"col": 13, "op": "<", "value": 0},
        "skip_if_col1_in": ["итого:", "всего:"],
        "check": {"col": 14, "op": "==", "value": 0},
        "error_type": "formula_mismatch",
    }, 4, "13 отрицательное 14 должно быть 0\nВ таблице: {actual}"),
    _rule("col14_sum", "column_sum", {
        "result_col": 14,
        "terms": [{"col": 10, "sign": "+"}, {"col": 13, "sign": "+", "default": 0}],
        "when": {"col": 13, "op": ">", "value": 0},
        "skip_if_col1_in": ["итого:", "всего:"],
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 14 = 10 + 13\nПо расчетам: {expected}, в таблице: {actual}"),
]

_ODN = [
    _rule("col11_subtract_chain", "column_subtract_chain", {
        "result_col": 11, "start_col": 6, "subtract_cols": [7, 8, 9],
        "when": {"or_null_zero": [3, 4], "or_present": [6]},
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 11 = 6 - 7 - 8 - 9\nПо расчетам: {expected}, в таблице: {actual}"),
    _rule("col11_product", "column_product", {
        "result_col": 11, "factors": [{"col": 3}, {"col": 4}],
        "unless_when": {"or_null_zero": [3, 4], "or_present": [6]},
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 11 = 3 * 4\nПо расчетам: {expected}, в таблице: {actual}"),
    _rule("col12_divide_multiply", "column_divide_multiply", {
        "result_col": 12, "dividend_col": 11, "divisor_col": 5, "multiply_col": 10,
        "error_type": "formula_mismatch",
    }, 4, "Не сходится формула: 12 = 11 / 5 * 10\nПо расчетам: {expected}, в таблице: {actual}"),
]

PROFILE_RULES: dict[tuple[str, int], list[dict]] = {
    ("billing", 15): _BILLING,
    ("billing", 14): _BILLING,
    ("billing", 16): _BILLING,
    ("odn", 12): _ODN,
    ("odn", 11): _ODN,
    ("odn", 10): _ODN,
}
