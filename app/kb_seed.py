"""Начальное заполнение базы знаний (правила из legacy validate_3)."""

from __future__ import annotations

import json


def seed_knowledge_base(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM rule_packages")
        if cur.fetchone()[0] > 0:
            return

        # --- fields ---
        fields = [
            ("inn", "ИНН", "any", "digits"),
            ("kpp", "КПП", "any", "digits"),
            ("bik", "БИК", "any", "digits"),
            ("rs_account", "Р/С", "any", "digits"),
            ("ls_account", "Л/С", "any", "trim_lower"),
            ("address", "Адрес", "header", "text"),
            ("owner", "Владелец", "header", "text"),
            ("area", "Площадь", "header", "trim"),
            ("sum_owner", "Сумма владельца", "header", "trim"),
            ("payerAddress", "Адрес плательщика", "qr", "text"),
            ("lastName", "Фамилия", "qr", "trim"),
            ("firstName", "Имя", "qr", "trim"),
            ("middleName", "Отчество", "qr", "trim"),
        ]
        for code, label, source, norm in fields:
            cur.execute(
                """
                INSERT INTO kb_fields (code, label_ru, source, normalize)
                VALUES (%s, %s, %s, %s) ON CONFLICT (code) DO NOTHING
                """,
                (code, label, source, norm),
            )

        # --- packages ---
        packages = [
            ("global_validation", "Общие проверки (шапка, QR, сверки)", None, None, 0.50),
            ("billing_15", "Расчётная таблица 15 кол.", "billing", 15, 0.50),
            ("communal_12", "Коммунальная таблица 12 кол.", "communal", 12, 0.50),
        ]
        pkg_ids = {}
        for code, name, ttype, mcol, tol in packages:
            cur.execute(
                """
                INSERT INTO rule_packages (code, name, table_type, max_col, status, tolerance, published_at)
                VALUES (%s, %s, %s, %s, 'published', %s, NOW())
                RETURNING id
                """,
                (code, name, ttype, mcol, tol),
            )
            pkg_ids[code] = cur.fetchone()[0]

        global_id = pkg_ids["global_validation"]
        billing_id = pkg_ids["billing_15"]
        communal_id = pkg_ids["communal_12"]

        def add_rule(pkg_id, rule_code, rule_type, definition, severity, msg, order):
            cur.execute(
                """
                INSERT INTO rule_definitions
                    (package_id, rule_code, rule_type, definition, severity, message_template, sort_order)
                VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s)
                """,
                (pkg_id, rule_code, rule_type, json.dumps(definition, ensure_ascii=False), severity, msg, order),
            )

        # ===== GLOBAL =====
        add_rule(
            global_id,
            "header_required",
            "required_fields",
            {
                "target": "header",
                "fields": ["address", "owner", "area", "sum_owner", "ls_account"],
                "error_type": "header_missing_fields",
            },
            5,
            "Нет обязательных полей в шапке: {missing}",
            10,
        )
        add_rule(
            global_id,
            "qr_required",
            "required_fields",
            {
                "target": "qr",
                "fields": ["inn", "rs_account", "payerAddress", "ls_account"],
                "error_type": "qr_missing_fields",
            },
            5,
            "Нет обязательных полей в QR: {missing}",
            20,
        )
        add_rule(
            global_id,
            "table_requisites",
            "required_fields",
            {
                "target": "table",
                "fields": ["inn", "kpp", "bik", "rs_account"],
                "labels": {"inn": "ИНН", "kpp": "КПП", "bik": "БИК", "rs_account": "Р/С"},
                "error_type": "table_missing_fields",
                "partial_ok": True,
            },
            3,
            "Нет обязательных полей в таблице: {missing}",
            30,
        )
        add_rule(
            global_id,
            "header_qr_address",
            "cross_match",
            {
                "left": {"source": "header", "field": "address"},
                "right": {"source": "qr", "field": "payerAddress"},
                "compare": "normalized_text",
                "error_type": "header_qr_mismatch",
            },
            5,
            "Несовпадение адреса в шапке и в QR\n Шапка: {left} QR: {right}",
            40,
        )
        add_rule(
            global_id,
            "header_qr_owner",
            "cross_match",
            {
                "left": {"source": "header", "field": "owner"},
                "right": {
                    "source": "qr",
                    "compose": ["lastName", "firstName", "middleName"],
                    "separator": " ",
                },
                "compare": "fuzzy_name",
                "error_type": "header_qr_mismatch",
            },
            4,
            "Несовпадение ФИО владельца в шапке и QR\nШапка: {left} QR: {right}",
            50,
        )
        add_rule(
            global_id,
            "header_qr_ls",
            "cross_match",
            {
                "left": {"source": "header", "field": "ls_account"},
                "right": {"source": "qr", "field": "ls_account"},
                "compare": "trim_lower",
                "error_type": "header_qr_mismatch",
            },
            4,
            "Несовпадение Л/С в шапке и в QR\nШапка: {left} QR: {right}",
            60,
        )
        add_rule(
            global_id,
            "qr_table_requisites",
            "cross_match_fields",
            {
                "left_source": "table",
                "right_source": "qr",
                "fields": [
                    {"label": "ИНН", "field": "inn"},
                    {"label": "КПП", "field": "kpp"},
                    {"label": "БИК", "field": "bik"},
                    {"label": "Р/С", "field": "rs_account"},
                ],
                "compare": "normalized_value",
                "error_type": "table_qr_mismatch",
            },
            3,
            "Несовпадение данных в таблице и в qr\n {diffs}",
            70,
        )

        # ===== BILLING 15 row triggers =====
        add_rule(
            billing_id,
            "trigger_total_row",
            "row_trigger",
            {
                "match_col": 1,
                "match_type": "contains",
                "match_value": "всего:",
                "action": "pending_total",
                "value_cols": [14, 9],
            },
            1,
            "",
            5,
        )
        add_rule(
            billing_id,
            "trigger_subtotal",
            "row_trigger",
            {
                "match_col": 1,
                "match_type": "equals",
                "match_value": "итого:",
                "action": "add_sum_itog",
                "value_col": 14,
            },
            1,
            "",
            6,
        )
        add_rule(
            billing_id,
            "trigger_payable",
            "row_trigger",
            {
                "match_col": 1,
                "match_type": "contains",
                "match_value": "сумма к оплате",
                "action": "add_sum_itog",
                "value_col": 6,
            },
            1,
            "",
            7,
        )
        add_rule(
            billing_id,
            "document_total",
            "document_total",
            {"error_type": "formula_mismatch"},
            4,
            "Сумма по всем таблицам не сходится\nПо расчетам: {expected}, в таблице: {actual}",
            100,
        )

        # ===== BILLING 15 formulas =====
        add_rule(
            billing_id,
            "col7_product",
            "column_product",
            {
                "result_col": 7,
                "factors": [{"col": 3}, {"col": 5}, {"col": 6, "default": 1}],
                "required_cols": [7, 3, 5],
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 7 = 3 * 5 * 6\nПо расчетам: {expected}, в таблице: {actual}",
            20,
        )
        add_rule(
            billing_id,
            "col10_sum",
            "column_sum",
            {
                "result_col": 10,
                "terms": [
                    {"col": 7, "sign": "+" },
                    {"col": 8, "sign": "+", "default": 0},
                    {"col": 9, "sign": "-", "default": 0},
                ],
                "required_cols": [7, 10],
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 10 = 7 + 8 - 9\nПо расчетам: {expected}, в таблице: {actual}",
            30,
        )
        add_rule(
            billing_id,
            "col13_subtract",
            "column_subtract",
            {
                "result_col": 13,
                "minuend_col": 11,
                "subtrahend_col": 12,
                "required_cols": [11, 12, 13],
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 13 = 11 - 12\nПо расчетам: {expected}, в таблице: {actual}",
            40,
        )
        add_rule(
            billing_id,
            "col14_negative_c13",
            "conditional_check",
            {
                "required_cols": [10, 14, 13],
                "when": {"col": 13, "op": "<", "value": 0},
                "skip_if_col1_in": ["итого:", "всего:"],
                "check": {"col": 14, "op": "==", "value": 0},
                "error_type": "formula_mismatch",
            },
            4,
            "13 отрицательное 14 должно быть 0\nВ таблице: {actual}",
            50,
        )
        add_rule(
            billing_id,
            "col14_sum",
            "column_sum",
            {
                "result_col": 14,
                "terms": [{"col": 10, "sign": "+"}, {"col": 13, "sign": "+", "default": 0}],
                "required_cols": [10, 14, 13],
                "when": {"col": 13, "op": ">", "value": 0},
                "skip_if_col1_in": ["итого:", "всего:"],
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 14 = 10 + 13\nПо расчетам: {expected}, в таблице: {actual}",
            60,
        )

        # ===== COMMUNAL 12 =====
        add_rule(
            communal_id,
            "col11_subtract_chain",
            "column_subtract_chain",
            {
                "result_col": 11,
                "start_col": 6,
                "subtract_cols": [7, 8, 9],
                "when": {"or_null_zero": [3, 4], "or_present": [6]},
                "required_result": [11],
                "required_chain": [6, 7, 8, 9],
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 11 = 6 - 7 - 8 - 9\nПо расчетам: {expected}, в таблице: {actual}",
            20,
        )
        add_rule(
            communal_id,
            "col11_product",
            "column_product",
            {
                "result_col": 11,
                "factors": [{"col": 3}, {"col": 4}],
                "required_cols": [11, 3, 4],
                "unless_when": {"or_null_zero": [3, 4], "or_present": [6]},
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 11 = 3 * 4\nПо расчетам: {expected}, в таблице: {actual}",
            25,
        )
        add_rule(
            communal_id,
            "col12_divide_multiply",
            "column_divide_multiply",
            {
                "result_col": 12,
                "dividend_col": 11,
                "divisor_col": 5,
                "multiply_col": 10,
                "required_cols": [12, 11, 5, 10],
                "error_type": "formula_mismatch",
            },
            4,
            "Не сходится формула: 12 = 11 / 5 * 10\nПо расчетам: {expected}, в таблице: {actual}",
            30,
        )

        # assignments
        cur.execute(
            """
            INSERT INTO rule_package_assignments (table_type, max_col, package_id)
            VALUES ('billing', 15, %s), ('communal', 12, %s)
            ON CONFLICT (table_type, max_col) DO NOTHING
            """,
            (billing_id, communal_id),
        )

        # default admin user
        cur.execute(
            """
            INSERT INTO users (login, password, full_name)
            VALUES ('admin', 'admin', 'Администратор')
            ON CONFLICT (login) DO NOTHING
            """
        )

    conn.commit()
