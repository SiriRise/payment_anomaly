import re
import sys
from collections import defaultdict
import db
from state import DocProcessingState



ERR_HEADER_MISSING = "header_missing_fields"        # Нет обязательных полей в шапке
ERR_HEADER_QR_MISMATCH = "header_qr_mismatch"       # Несовпадение данных в шапке и QR
ERR_TABLE_QR_MISMATCH = "table_qr_mismatch"         # Несовпадение данных в таблице и QR
ERR_NO_TABLES = "no_tables"                         # Нет таблиц в документе
ERR_NO_QR = "no_qr"                                 # Нет QR в документе
ERR_NO_TABLE_MATCH = "no_table_match"               # Таблица не найдена по реквизитам QR
ERR_TABLE_MISSING = "table_missing_fields"          # Нет обязательных полей в таблице
ERR_QR_MISSING = "qr_missing_fields"                # Нет обязательных полей в QR
ERR_DATA_MISSING = "data_missing_field"             # Данных нет в документе
ERR_FORMULA = "formula_mismatch"                    # Ошибка в формулах
ERR_PARSE_MISMATCH = "parse_mismatch"               # Плохо напечатанный текст




if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def normalize_val(val):
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def normalize_for_compare(text):
    if not text:
        return ""

    ocr_fix = str.maketrans(
        "HBCOPEKMTXAEhbcopkmtxae",
        "НВСОРЕКМТХАЕнвсоркмтхае"
    )
    text = text.translate(ocr_fix)

    text = re.sub(r'[^а-яёa-z\s]', '', text.lower())
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def names_match(h_val, qr_val, min_overlap=0.5):
    norm_h = normalize_for_compare(h_val)
    norm_qr = normalize_for_compare(qr_val)
    if not norm_h or not norm_qr:
        return False
    if norm_h == norm_qr:
        return True
    tokens_h = norm_h.split()
    tokens_qr = norm_qr.split()
    matched = 0
    for t1 in tokens_h:
        for t2 in tokens_qr:
            if t1 == t2 or t1.startswith(t2) or t2.startswith(t1):
                matched += 1
                break

    overlap = matched / max(len(tokens_h), len(tokens_qr))
    return overlap >= min_overlap


def parse_number(text, col_num=None,max_col = None, type_table="unknown"):
    if not text:
        return None

    if col_num == 1 or max_col == 1:
        return text

    try:
        cleaned = str(text).strip()
        
        if ' ' in cleaned:
            parts = cleaned.split()
            if len(parts) >= 2:

                first_part = parts[0].strip()
                last_part = parts[-1].strip()

                if first_part.isdigit() and ('.' in last_part or ',' in last_part):
                    cleaned = last_part

        cleaned = cleaned.replace(',', '.')
        cleaned = cleaned.replace(' ', '')

        cleaned = re.sub(r'[^\d.\-]', '', cleaned)

        if not cleaned or cleaned == '-' or cleaned == '.':
            return None

        is_negative = cleaned.startswith('-')
        if is_negative:
            cleaned = cleaned[1:]

        decimal_places = None
        if max_col in [15,10]:
            if col_num == 3:
                decimal_places = 4
            elif col_num == 5:
                decimal_places = 5
            elif col_num not in [1,2,3,4,5,6]:
                decimal_places = 2
        elif max_col == 12:
            if col_num == 3 or col_num == 11 or col_num == 12:
                decimal_places = 6
            else:
                decimal_places = 3

        if decimal_places is not None:
            if '.' in cleaned:

                int_part, frac_part = cleaned.split('.', 1)

                if len(frac_part) < decimal_places:
                    frac_part = frac_part.ljust(decimal_places, '0')
                else:
                    frac_part = frac_part[:decimal_places]

                if not int_part:
                    int_part = '0'

                cleaned = f"{int_part}.{frac_part}"

            else:

                if len(cleaned) <= decimal_places:
                    cleaned = "0." + cleaned.zfill(decimal_places)
                else:
                    int_part = cleaned[:-decimal_places]
                    frac_part = cleaned[-decimal_places:]
                    cleaned = f"{int_part}.{frac_part}"

        else:
            if cleaned.startswith('0') and len(cleaned) > 1:
                if cleaned[1].isdigit():
                    cleaned = '0.' + cleaned[1:]

        result = float(cleaned)
        final_result = -result if is_negative else result
        return final_result

    except Exception:
        return None


def validate_parsing(text, parsed_value, col_num=None, row_num=None, table_idx=None, page_num=None):
    """
    Проверяет, соответствует ли распознанное значение исходному тексту
    Возвращает ошибку, если распознавание выглядит подозрительно
    """
    if parsed_value is None or not text:
        return None

    text_clean = text.replace(',', '.')
    parsed_clean = str(parsed_value)

    # Если распознанное число не содержится в исходном тексте
    if parsed_clean not in text_clean and parsed_clean not in text_clean:
        return {
            "type": ERR_PARSE_MISMATCH,
            "msg": f"Распознано '{parsed_value}', а в тексте '{text}'",
            "original": text,
            "parsed": parsed_value,
            "severity": 1
        }

    return None


def parese_row(row_cells, max_col, type_table):

    row_values = {}
    for cell in row_cells:
        col = cell.get('col_num', 0)
        if col not in row_values and 1 <= col <= 15:
            txt = cell.get('text', '').strip()
            if txt and txt != '-':
                val = parse_number(txt, col_num=col, max_col=max_col, type_table=type_table)

                # validation_error = validate_parsing(
                #     txt, val,
                #     col_num=col,
                #     row_num=r_num,
                #     table_idx=table_idx,
                #     page_num=page_num
                # )
                # if validation_error:
                #     doc_context["stats"]["errors_count"] = doc_context["stats"].get("errors_count", 0) + 1
                #     doc_context["errors"].append({
                #         "table_idx": table_idx,
                #         "page": page_num,
                #         "row": r_num,
                #         "col": col,
                #         "errors": [validation_error]
                #     })

                if val is not None:
                    row_values[col] = val
        elif col not in row_values and col == 1:
            txt = cell.get('text', '').strip()
            row_values[col] = txt


    return row_values





# validate_3.py

def check_table_formulas(tables: list, state: DocProcessingState) -> dict:
    doc_context = {
        "sumITOG": state.sum_itog,
        "pending_totals": state.pending_totals,
        "errors": state.errors,
        "stats": state.stats
    }

    try:
        db_rules = db.get_formula_rules()
    except Exception as e:
        print(f"Ошибка загрузки формул из БД: {e}")
        db_rules = []

    for table in tables:
        page_num = table.get('page')
        if page_num <= 0:
            continue
        table_idx = table.get('table_idx')
        class_table = table.get('table_type')
        max_col = table.get("max_col")

        cells = table.get('cells_data', [])
        if not cells:
            continue

        rows = {}
        for cell in cells:
            r = cell.get('row_num')
            if r is not None:
                rows.setdefault(r, []).append(cell)

        if not rows:
            continue

        # Фильтруем подходящие правила
        matching_rules = [
            r for r in db_rules
            if r["table_type"] == class_table and r["max_cols"] == max_col
        ]

        for r_num, row_cells in sorted(rows.items()):
            row_values = parese_row(row_cells=row_cells, max_col=max_col, type_table=class_table)

            # --- А) Накопление Итогов по документу ---
            c1 = row_values.get(1)
            c6 = row_values.get(6)
            c9 = row_values.get(9)
            c14 = row_values.get(14)
            c1_str = c1.lower() if isinstance(c1, str) else ""

            if "всего:" in c1_str:
                target_val = c14 if c14 is not None else (c9 if c9 is not None else "")
                doc_context["pending_totals"].append({
                    "page": page_num, "table_idx": table_idx, "row": r_num,
                    "target_val": target_val
                })

            if c1_str == "итого:":
                if c14 is not None:
                    doc_context["sumITOG"] += c14

            if "сумма к оплате" in c1_str:
                if c6 is not None:
                    doc_context["sumITOG"] += c6

            # --- Б) Динамическая проверка внутристрочных формул по правилам из БД ---
            row_errors = []

            for rule in matching_rules:
                target_col = rule["target_col"]
                formula_expr = rule["formula_expr"]

                # ==========================================
                # ИСКЛЮЧЕНИЕ: Не проверяем формулу 14-й колонки для строк итогов и всего
                # ==========================================
                if target_col == 14 and any(word in c1_str for word in ["итого", "всего"]):
                    continue

                # Ищем, какие колонки требуются для формулы
                required_vars = re.findall(r'col\d+', formula_expr)
                required_cols = [int(v.replace("col", "")) for v in required_vars]

                # Пропускаем, если нет целевой колонки или обязательных слагаемых
                if target_col not in row_values or not all(c in row_values for c in required_cols):
                    continue

                # Строим контекст переменных для безопасного выполнения (eval)
                context = {}
                context["col1"] = c1_str  # Передаем имя услуги для гибких формул
                for col_idx in range(2, max_col + 1):
                    context[f"col{col_idx}"] = float(row_values.get(col_idx, 0.0) or 0.0)

                # Безопасно вычисляем формулу
                try:
                    calc = eval(formula_expr, {"__builtins__": None}, context)
                except Exception:
                    continue

                actual_val = float(row_values[target_col] or 0.0)
                diff = abs(calc - actual_val)

                if diff > 0.50:
                    row_errors.append({
                        "type": ERR_FORMULA,
                        "msg": f"Не сходится формула в колонке: {target_col}\nПо расчетам: {calc:.2f}, в таблице: {actual_val:.2f}",
                        "expected": calc,
                        "actual": actual_val,
                        "diff": diff,
                        "rule_id": rule['rule_id']
                    })

            # Записываем ошибки строки, если они обнаружены
            if row_errors:
                doc_context["stats"]["errors_count"] += len(row_errors)
                doc_context["errors"].append({
                    "table_idx": table_idx, "page": page_num, "row": r_num,
                    "errors": row_errors
                })
            else:
                doc_context["stats"]["rows_checked"] += 1

    state.sum_itog = doc_context["sumITOG"]
    state.pending_totals = doc_context["pending_totals"]
    state.errors = doc_context["errors"]
    state.stats = doc_context["stats"]

    return doc_context





# def check_table_formulas(tables: list, state: DocProcessingState) -> dict:
#     doc_context = {
#         "sumITOG": state.sum_itog,
#         "pending_totals": state.pending_totals,
#         "errors": state.errors,
#         "stats": state.stats
#     }
#
#     for table in tables:
#         page_num = table.get('page')
#
#
#         if page_num <= 0:
#             continue
#         table_idx = table.get('table_idx')
#         class_table = table.get('table_type')
#         max_col = table.get("max_col")
#
#         print(class_table, table_idx, max_col)
#
#
#
#         cells = table.get('cells_data', [])
#
#         if not cells:
#             continue
#
#         rows = {}
#         for cell in cells:
#             r = cell.get('row_num')
#             if r is not None:
#                 rows.setdefault(r, []).append(cell)
#
#         if not rows:
#             continue
#
#
#         for r_num, row_cells in sorted(rows.items()):
#
#
#             row_values = parese_row(row_cells=row_cells, max_col=max_col, type_table=class_table)
#
#             c1  = row_values.get(1)
#             c2  = row_values.get(2)
#             c3  = row_values.get(3)
#             c4  = row_values.get(4)
#             c5  = row_values.get(5)
#             c6  = row_values.get(6)
#             c7  = row_values.get(7)
#             c8  = row_values.get(8)
#             c9  = row_values.get(9)
#             c10 = row_values.get(10)
#             c11 = row_values.get(11)
#             c12 = row_values.get(12)
#             c13 = row_values.get(13)
#             c14 = row_values.get(14)
#             #print(row_cells)
#             print(c1,c2,c3,c4,c5,c6,c7,c8,c9,c10,c11,c12,c13,c14)
#             c1_str = c1.lower() if isinstance(c1, str) else ""
#
#
#             if "всего:" in c1_str:
#                 target_val = c14 if c14 is not None else (c9 if c9 is not None else "")
#                 doc_context["pending_totals"].append({
#                     "page": page_num, "table_idx": table_idx, "row": r_num,
#                     "target_val": target_val
#                 })
#
#
#
#             if c1_str == "итого:":
#                 if c14 is not None:
#                     doc_context["sumITOG"] += c14
#
#             if "сумма к оплате" in c1_str:
#                 if c6 is not None:
#                     doc_context["sumITOG"] += c6
#
#
#             if class_table == "billing" and max_col == 15:
#
#                 row_errors = []
#
#                 if c7 is not None and c3 is not None and c5 is not None:
#                     calc = (c3 or 0) * (c5 or 0) * (c6 or 1)
#                     diff = abs(calc - c7)
#                     if diff > 0.50:
#                         row_errors.append({
#                             "type": ERR_FORMULA,
#                             "msg": f"Не сходится формула: 7 = 3 * 5 * 6\nПо расчетам: {calc}, в таблице: {c7}",
#                             "expected": calc,
#                             "actual": c7,
#                             "diff": diff,
#                             "severity": 4
#                         })
#
#                 if c7 is not None and c10 is not None:
#                     calc = (c7 or 0) + (c8 or 0) - (c9 or 0)
#                     diff = abs(calc - c10)
#                     if diff > 0.50:
#                         row_errors.append({
#                             "type": ERR_FORMULA,
#                             "msg": f"Не сходится формула: 10 = 7 + 8 - 9\nПо расчетам: {calc}, в таблице: {c10}",
#                             "expected": calc,
#                             "actual": c10,
#                             "diff": diff,
#                             "severity": 4
#                         })
#
#                 if c11 is not None and c12 is not None and c13 is not None:
#                     calc = (c11 or 0) - (c12 or 0)
#                     diff = abs(calc - c13)
#                     if diff > 0.50:
#                         row_errors.append({
#                             "type": ERR_FORMULA,
#                             "msg": f"Не сходится формула: 13 = 11 - 12\nПо расчетам: {calc}, в таблице: {c13}",
#                             "expected": calc,
#                             "actual": c13,
#                             "diff": diff,
#                             "severity": 4
#                         })
#
#                 if c10 is not None and c14 is not None and c13 is not None:
#                     if c1_str not in ["итого:", "всего:"] and c13 < 0 and c14!=0:
#                         row_errors.append({
#                             "type": ERR_FORMULA,
#                             "msg": f"13 отрицательное 14 должно быть 0\nВ таблице: {c14}",
#                             "expected": 0,
#                             "actual": c14,
#                             "diff": None,
#                             "severity": 4
#                         })
#                     elif c13 > 0:
#                         calc = c10 + (c13 or 0)
#                         diff = abs(calc - c14)
#                         if diff > 0.50:
#                             row_errors.append({
#                                 "type": ERR_FORMULA,
#                                 "msg": f"Не сходится формула: 14 = 10 + 13\nПо расчетам: {calc}, в таблице: {c14}",
#                                 "expected": calc,
#                                 "actual": c14,
#                                 "diff": diff,
#                                 "severity": 4
#                             })
#
#                 if row_errors:
#                     doc_context["stats"]["errors_count"] += len(row_errors)
#                     doc_context["errors"].append({
#                         "table_idx": table_idx, "page": page_num, "row": r_num,
#                         "errors": row_errors
#                     })
#                 else:
#                     doc_context["stats"]["rows_checked"] += 1
#
#
#             if max_col == 12:
#                 row_errors = []
#
#                 if c11 is not None:
#                     if c3 == 0 or c4 == 0 or c3 is None or c4 is None or c6 is not None:
#                         if c6 is not None and c7 is not None and c8 is not None and c9 is not None:
#                             calc = c6 - c7 - c8 - c9
#                             diff = abs(calc - c11)
#                             if diff > 0.50:
#                                 row_errors.append({
#                                     "type": ERR_FORMULA,
#                                     "msg": f"Не сходится формула: 11 = 6 - 7 - 8 - 9\nПо расчетам: {calc}, в таблице: {c11}",
#                                     "expected": calc,
#                                     "actual": c11,
#                                     "diff": diff,
#                                     "severity": 4
#                                 })
#
#                     else:
#                         calc = c3 * c4
#                         diff = abs(calc - c11)
#                         if diff > 0.50:
#                             row_errors.append({
#                                 "type": ERR_FORMULA,
#                                 "msg": f"Не сходится формула: 11 = 3 * 4\nПо расчетам: {calc}, в таблице: {c11}",
#                                 "expected": calc,
#                                 "actual": c11,
#                                 "diff": diff,
#                                 "severity": 4
#                             })
#
#                 if c12 is not None and c11 is not None:
#                     calc = c11 / c5 * c10
#                     diff = abs(calc - c12)
#                     if diff > 0.50:
#                         row_errors.append({
#                             "type": ERR_FORMULA,
#                             "msg": f"Не сходится формула: 12 = 11 / 5 * 10\nПо расчетам: {calc}, в таблице: {c12}",
#                             "expected": calc,
#                             "actual": c12,
#                             "diff": diff,
#                             "severity": 4
#                         })
#
#
#                 if row_errors:
#                     doc_context["stats"]["errors_count"] += len(row_errors)
#                     doc_context["errors"].append({
#                         "table_idx": table_idx, "page": page_num, "row": r_num,
#                         "errors": row_errors
#                     })
#                 else:
#                     doc_context["stats"]["rows_checked"] += 1
#
#     state.sum_itog = doc_context["sumITOG"]
#     state.pending_totals = doc_context["pending_totals"]
#     state.errors = doc_context["errors"]
#     state.stats = doc_context["stats"]
#
#     return doc_context


# def finalize_formula_validation(doc_context: dict) -> list:
#     total_sum = doc_context["sumITOG"]
#     late_errors = []
#     for item in doc_context["pending_totals"]:
#         target_val = item.get("target_val")
#
#         diff = abs(total_sum - target_val)
#         if target_val is not None and diff > 0.50:
#             err = {
#                 "table_idx": item["table_idx"],
#                 "page": item["page"],
#                 "row": item["row"],
#                 "errors": [{
#                     "type": ERR_FORMULA,
#                     "msg": f"Сумма по всем таблицам не сходится\nПо расчетам: {total_sum}, в таблице: {target_val}",
#                     "expected": total_sum,
#                     "actual": target_val,
#                     "diff": diff,
#                     "severity": 4
#                 }],
#             }
#             doc_context["errors"].append(err)
#             doc_context["stats"]["errors_count"] += 1
#             late_errors.append(err)
#
#     doc_context["pending_totals"] = []
#     return late_errors


# validate_3.py

def finalize_formula_validation(state: DocProcessingState) -> list:
    """
    Принимает напрямую объект состояния и финализирует расчеты.
    Записывает ошибки расхождения сумм прямо в стейт документа.
    """
    total_sum = state.sum_itog
    late_errors = []

    for item in state.pending_totals:
        target_val = item.get("target_val")

        diff = abs(total_sum - target_val)
        if target_val is not None and diff > 0.50:
            err = {
                "table_idx": item["table_idx"],
                "page": item["page"],
                "row": item["row"],
                "errors": [{
                    "type": ERR_FORMULA,
                    "msg": f"Сумма по всем таблицам не сходится\nПо расчетам: {total_sum}, в таблице: {target_val}",
                    "expected": total_sum,
                    "actual": target_val,
                    "diff": diff

                    # "severity": 4
                }],
            }
            # Записываем ошибку напрямую в объект состояния
            state.errors.append(err)
            state.stats["errors_count"] += 1
            late_errors.append(err)

    # Очищаем итоги в самом объекте состояния
    state.pending_totals = []
    return late_errors



def get_entities_from_table(table: dict) -> dict:
    entities = table.get('extracted_entities', {})
    if not entities:
        entities = {
            'inn': table.get('inn'),
            'kpp': table.get('kpp'),
            'bik': table.get('bik'),
            'rs_account': table.get('rs_account'),
            'org_name': table.get('org_name')
        }
    return entities


def find_best_table_match(tables: list, qr: dict):
    if not tables:
        return None, 0, {}

    def _digits(s):
        return re.sub(r"\D+", "", s or "")

    qr_inn = _digits(qr.get('inn'))
    qr_kpp = _digits(qr.get('kpp'))
    qr_bik = _digits(qr.get('bik'))
    qr_rs = _digits(qr.get('rs_account'))

    best_table = None
    best_score = 0
    best_details = {}

    for table in tables:
        entities = get_entities_from_table(table)
        score = 0
        details = {'inn': False, 'kpp': False, 'bik': False, 'rs': False}

        tbl_inn = _digits(entities.get('inn'))
        if qr_inn and tbl_inn and qr_inn == tbl_inn:
            score += 50
            details['inn'] = True

        tbl_kpp = _digits(entities.get('kpp'))
        if qr_kpp and tbl_kpp and qr_kpp == tbl_kpp:
            score += 30
            details['kpp'] = True

        tbl_bik = _digits(entities.get('bik'))
        if qr_bik and tbl_bik and qr_bik == tbl_bik:
            score += 25
            details['bik'] = True

        tbl_rs = _digits(entities.get('rs_account'))
        if qr_rs and tbl_rs and qr_rs == tbl_rs:
            score += 100
            details['rs'] = True

        if score > best_score:
            best_score = score
            best_table = table
            best_details = details

    return best_table, best_score, best_details



def validate_headers_completeness(headers: list[dict]) -> tuple[list[dict], dict]:
    discrepancies = []
    stats = {"header_missing_fields": 0}

    required_fields = ["address", "owner", "area", "sum_owner", "ls_account"]

    for header in headers:
        doc_idx = header.get("doc_idx")
        page = header.get("page")
        entities = header.get("extracted_entities", {})
        missing = [f for f in required_fields if not normalize_val(entities.get(f))]

        if missing:
            discrepancies.append({
                "doc_idx": doc_idx, "page": page,
                "type": ERR_HEADER_MISSING,
                "msg": f"Нет обязательных полей в шапке: {', '.join(missing)}",
                "header_val": {f: entities.get(f) for f in required_fields},
                "severity": 5
            })
            stats["header_missing_fields"] += 1

    return discrepancies, stats


def validate_qr_completeness(qr_codes: list[dict]) -> tuple[list[dict], dict]:
    discrepancies = []
    stats = {"qr_missing_fields": 0}

    required_qr_fields = ["inn", "rs_account", "payerAddress", "ls_account"]

    for qr in qr_codes:
        qr_idx = qr.get("qr_idx")
        doc_idx = qr.get("doc_idx")
        page = qr.get("page")

        missing = [f for f in required_qr_fields if not normalize_val(qr.get(f))]
        if missing:
            discrepancies.append({
                "qr_idx": qr_idx, "doc_idx": doc_idx, "page": page,
                "type": ERR_QR_MISSING,
                "msg": f"Нет обязательных полей в QR: {', '.join(missing)}",
                "qr_val": {f: qr.get(f) for f in required_qr_fields},
                "severity": 5
            })
            stats["qr_missing_fields"] += 1

    return discrepancies, stats


def validate_tables_completeness(tables: list) -> tuple[list, dict]:
    """Проверяет наличие обязательных реквизитов во ВСЕХ таблицах документа"""
    discrepancies = []
    stats = {"table_missing_fields": 0}
    req_map = {'ИНН': 'inn', 'КПП': 'kpp', 'БИК': 'bik', 'Р/С': 'rs_account'}

    for t in tables:
        entities = get_entities_from_table(t)
        tbl_norm = {name: normalize_val(entities.get(key)) for name, key in req_map.items()}

        missing_req = [n for n, v in tbl_norm.items() if not v]
        present_req = [n for n, v in tbl_norm.items() if v]

        if present_req and missing_req:
            discrepancies.append({
                "doc_idx": t.get("doc_idx"), "page": t.get("page"),
                "table_idx": t.get("table_idx"),
                "type": ERR_TABLE_MISSING,
                "msg": f"Нет обязательных полей в таблице: {missing_req}",
                "table_data": {k: entities.get(k) for k in req_map.values()},
                "missing_requisites": missing_req,
                "severity": 3
            })
            stats["table_missing_fields"] += 1

    return discrepancies, stats



def validate_header_qr_cross(headers: list[dict], qr_codes: list[dict]) -> tuple[list[dict], dict]:
    """3. Сверяет адрес, владельца и Л/С между шапкой и QR"""
    discrepancies = []
    stats = {"header_vs_qr_mismatch": 0}

    # Индекс для быстрого доступа к шапкам
    headers_by_doc = {}
    for h in headers:
        doc_idx = h.get("doc_idx")
        if doc_idx and doc_idx not in headers_by_doc:
            headers_by_doc[doc_idx] = h

    for qr in qr_codes:
        doc_idx = qr.get("doc_idx")
        page = qr.get("page")
        qr_idx = qr.get("qr_idx")
        header_obj = headers_by_doc.get(doc_idx)
        if not header_obj:
            continue

        h_ent = header_obj.get("extracted_entities", {})
        h_address = normalize_val(h_ent.get("address"))
        h_owner = normalize_val(h_ent.get("owner"))
        header_ls = normalize_val(h_ent.get("ls_account"))

        qr_address = normalize_val(qr.get("payerAddress"))
        qr_ls_raw = normalize_val(qr.get("ls_account"))

        qr_owner_parts = [normalize_val(qr.get('lastName')), normalize_val(qr.get('firstName')), normalize_val(qr.get('middleName'))]
        qr_owner = " ".join(filter(None, qr_owner_parts)).strip() or None

        # Адрес
        if h_address and qr_address:
            if normalize_for_compare(h_address) != normalize_for_compare(qr_address):
                discrepancies.append({
                    "qr_idx": qr_idx, "doc_idx": doc_idx, "page": page,
                    "type": ERR_HEADER_QR_MISMATCH,
                    "msg": f"Несовпадение адреса в шапке и в QR\n Шапка: {h_address} QR: {qr_address}",
                    "header_val": h_address, "qr_val": qr_address, "severity": 5
                })
                stats["header_vs_qr_mismatch"] += 1

        # Владелец
        if h_owner and qr_owner and not names_match(h_owner, qr_owner):
            discrepancies.append({
                "qr_idx": qr_idx, "doc_idx": doc_idx, "page": page,
                "type": ERR_HEADER_QR_MISMATCH,
                "msg": f"Несовпадение ФИО владельца в шапке и QR\nШапка: {h_owner} QR: {qr_owner}",
                "header_val": h_owner, "qr_val": qr_owner,
                "severity": 4
            })
            stats["header_vs_qr_mismatch"] += 1

        # Л/С
        if header_ls and qr_ls_raw and header_ls.lower() != qr_ls_raw.lower():
            discrepancies.append({
                "qr_idx": qr_idx, "doc_idx": doc_idx, "page": page,
                "type": ERR_HEADER_QR_MISMATCH,
                "msg": f"Несовпадение Л/С в шапке и в QR\nШапка: {header_ls} QR: {qr_ls_raw}",
                "header_val": header_ls, "qr_val": qr_ls_raw, "severity": 4
            })
            stats["header_vs_qr_mismatch"] += 1

    return discrepancies, stats


def validate_qr_table_matching(qr_codes: list, tables: list) -> tuple[list, dict]:
    discrepancies = []
    stats = {"matched": 0, "mismatches": 0, "no_match": 0}

    tables_by_doc = defaultdict(list)
    for t in tables:
        if t.get("doc_idx"):
            tables_by_doc[t["doc_idx"]].append(t)

    req_map = {'ИНН': 'inn', 'КПП': 'kpp', 'БИК': 'bik', 'Р/С': 'rs_account'}

    for qr in qr_codes:
        doc_idx = qr.get("doc_idx")
        page = qr.get("page")
        qr_idx = qr.get("qr_idx")

        qr_data = {
            "inn": qr.get('inn'), "kpp": qr.get('kpp'),
            "bik": qr.get('bik'), "rs": qr.get('rs_account'),
            "ls": normalize_val(qr.get('ls_account')),
            "payAd": normalize_val(qr.get("payerAddress")),
            "owner": " ".join(filter(None, [normalize_val(qr.get(n)) for n in
                                            ['lastName', 'firstName', 'middleName']])).strip() or None,
            "sum": qr.get('sum')
        }

        doc_tables = tables_by_doc.get(doc_idx, [])
        if not doc_tables:
            discrepancies.append({
                "doc_idx": doc_idx, "page": page,
                "type": ERR_NO_TABLES, "msg": "Нет таблиц в документе",
                "table_data": {}, "severity": 5
            })
            stats["no_match"] += 1
            continue

        target_table, score, _ = find_best_table_match(doc_tables, qr)
        if not target_table or score == 0:
            discrepancies.append({
                "qr_idx": qr_idx, "doc_idx": doc_idx, "page": page,
                "type": ERR_NO_TABLE_MATCH, "msg": "Нет совпадений таблицы и QR",
                "table_data": {}, "qr_data": qr_data, "severity": 5
            })
            stats["no_match"] += 1
            continue

        table_idx = target_table.get('table_idx', '?')
        entities = get_entities_from_table(target_table)
        table_data = {
            "inn": entities.get('inn'), "kpp": entities.get('kpp'),
            "bik": entities.get('bik'), "rs": entities.get('rs_account')
        }


        qr_norm = {name: normalize_val(qr.get(key)) for name, key in req_map.items()}
        tbl_norm = {name: normalize_val(entities.get(key)) for name, key in req_map.items()}
        diffs = [(n, tbl_norm[n], qr_norm[n]) for n in req_map if
                 qr_norm[n] and tbl_norm[n] and qr_norm[n] != tbl_norm[n]]

        if diffs:
            diff_text = ", ".join(f"{name} (Таблица: {t}, QR: {q})" for name, t, q in diffs)
            discrepancies.append({
                "qr_idx": qr_idx, "doc_idx": doc_idx, "table_idx": table_idx, "page": page,
                "type": ERR_TABLE_QR_MISMATCH,
                "msg": f"Несовпадение данных в таблице и в qr\n {diff_text}",
                "qr_data": qr_data, "table_data": table_data, "diffs": diffs,
                "severity": 3
            })
            stats["mismatches"] += 1
        else:
            stats["matched"] += 1

    return discrepancies, stats




def run_full_validation(data: dict) -> tuple[list, dict]:
    ner = data.get('ner', {})
    tables = ner.get('tables', [])
    qr_codes = ner.get('qr_codes', [])
    headers = ner.get('headers', [])

    if not qr_codes or not tables:
        return [], {"matched": 0, "mismatches": 0, "no_match": 0}

    all_discrepancies = []
    global_stats = {"matched": 0, "mismatches": 0, "no_match": 0,
                    "header_missing_fields": 0, "header_vs_qr_mismatch": 0,
                    "qr_missing_fields": 0, "table_missing_fields": 0}

    # 1. Полнота шапок
    d, s = validate_headers_completeness(headers)
    all_discrepancies.extend(d); global_stats.update(s)

    # 2. Полнота QR
    d, s = validate_qr_completeness(qr_codes)
    all_discrepancies.extend(d); global_stats.update(s)

    # 3. Полнота таблиц (теперь независимая!)
    d, s = validate_tables_completeness(tables)
    all_discrepancies.extend(d); global_stats.update(s)

    # 4. Кросс-сверка Шапка ↔ QR
    d, s = validate_header_qr_cross(headers, qr_codes)
    all_discrepancies.extend(d)
    for k, v in s.items(): global_stats[k] = global_stats.get(k, 0) + v

    # 5. Кросс-сверка QR и Таблица (только матчинг + значения)
    d, s = validate_qr_table_matching(qr_codes, tables)
    all_discrepancies.extend(d)
    for k, v in s.items(): global_stats[k] = global_stats.get(k, 0) + v

    return all_discrepancies, global_stats

