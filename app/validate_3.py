"""Утилиты валидации и тонкие обёртки над rule_engine (правила из PostgreSQL)."""

import re
import sys
from collections import defaultdict

from state import DocProcessingState

ERR_HEADER_MISSING = "header_missing_fields"
ERR_HEADER_QR_MISMATCH = "header_qr_mismatch"
ERR_TABLE_QR_MISMATCH = "table_qr_mismatch"
ERR_NO_TABLES = "no_tables"
ERR_NO_QR = "no_qr"
ERR_NO_TABLE_MATCH = "no_table_match"
ERR_TABLE_MISSING = "table_missing_fields"
ERR_QR_MISSING = "qr_missing_fields"
ERR_DATA_MISSING = "data_missing_field"
ERR_FORMULA = "formula_mismatch"
ERR_PARSE_MISMATCH = "parse_mismatch"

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
        "НВСОРЕКМТХАЕнвсоркмтхае",
    )
    text = text.translate(ocr_fix)
    text = re.sub(r"[^а-яёa-z\s]", "", text.lower())
    text = re.sub(r"\s+", " ", text).strip()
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


def parse_number(text, col_num=None, max_col=None, type_table="unknown"):
    if not text:
        return None
    if col_num == 1 or max_col == 1:
        return text
    try:
        cleaned = str(text).strip()
        if " " in cleaned:
            parts = cleaned.split()
            if len(parts) >= 2:
                first_part = parts[0].strip()
                last_part = parts[-1].strip()
                if first_part.isdigit() and ("." in last_part or "," in last_part):
                    cleaned = last_part
        cleaned = cleaned.replace(",", ".").replace(" ", "")
        cleaned = re.sub(r"[^\d.\-]", "", cleaned)
        if not cleaned or cleaned == "-" or cleaned == ".":
            return None
        is_negative = cleaned.startswith("-")
        if is_negative:
            cleaned = cleaned[1:]
        decimal_places = None
        if max_col in [15, 10]:
            if col_num == 3:
                decimal_places = 4
            elif col_num == 5:
                decimal_places = 5
            elif col_num not in [1, 2, 3, 4, 5, 6]:
                decimal_places = 2
        elif max_col == 12:
            if col_num in (3, 11, 12):
                decimal_places = 6
            else:
                decimal_places = 3
        if decimal_places is not None:
            if "." in cleaned:
                int_part, frac_part = cleaned.split(".", 1)
                if len(frac_part) < decimal_places:
                    frac_part = frac_part.ljust(decimal_places, "0")
                else:
                    frac_part = frac_part[:decimal_places]
                if not int_part:
                    int_part = "0"
                cleaned = f"{int_part}.{frac_part}"
            else:
                if len(cleaned) <= decimal_places:
                    cleaned = "0." + cleaned.zfill(decimal_places)
                else:
                    int_part = cleaned[:-decimal_places]
                    frac_part = cleaned[-decimal_places:]
                    cleaned = f"{int_part}.{frac_part}"
        else:
            if cleaned.startswith("0") and len(cleaned) > 1 and cleaned[1].isdigit():
                cleaned = "0." + cleaned[1:]
        result = float(cleaned)
        return -result if is_negative else result
    except Exception:
        return None


def parese_row(row_cells, max_col, type_table):
    row_values = {}
    for cell in row_cells:
        col = cell.get("col_num", 0)
        if col not in row_values and 1 <= col <= 15:
            txt = cell.get("text", "").strip()
            if txt and txt != "-":
                val = parse_number(txt, col_num=col, max_col=max_col, type_table=type_table)
                if val is not None:
                    row_values[col] = val
        elif col not in row_values and col == 1:
            txt = cell.get("text", "").strip()
            row_values[col] = txt
    return row_values


def get_entities_from_table(table: dict) -> dict:
    entities = table.get("extracted_entities", {})
    if not entities:
        entities = {
            "inn": table.get("inn"),
            "kpp": table.get("kpp"),
            "bik": table.get("bik"),
            "rs_account": table.get("rs_account"),
            "org_name": table.get("org_name"),
        }
    return entities


def find_best_table_match(tables: list, qr: dict):
    if not tables:
        return None, 0, {}

    def _digits(s):
        return re.sub(r"\D+", "", s or "")

    qr_inn = _digits(qr.get("inn"))
    qr_kpp = _digits(qr.get("kpp"))
    qr_bik = _digits(qr.get("bik"))
    qr_rs = _digits(qr.get("rs_account"))

    best_table = None
    best_score = 0
    best_details = {}

    for table in tables:
        entities = get_entities_from_table(table)
        score = 0
        details = {"inn": False, "kpp": False, "bik": False, "rs": False}
        tbl_inn = _digits(entities.get("inn"))
        if qr_inn and tbl_inn and qr_inn == tbl_inn:
            score += 50
            details["inn"] = True
        tbl_kpp = _digits(entities.get("kpp"))
        if qr_kpp and tbl_kpp and qr_kpp == tbl_kpp:
            score += 30
            details["kpp"] = True
        tbl_bik = _digits(entities.get("bik"))
        if qr_bik and tbl_bik and qr_bik == tbl_bik:
            score += 25
            details["bik"] = True
        tbl_rs = _digits(entities.get("rs_account"))
        if qr_rs and tbl_rs and qr_rs == tbl_rs:
            score += 100
            details["rs"] = True
        if score > best_score:
            best_score = score
            best_table = table
            best_details = details
    return best_table, best_score, best_details


def check_table_formulas(tables: list, state: DocProcessingState) -> dict:
    from rule_engine import apply_table_rules

    return apply_table_rules(tables, state)


def finalize_formula_validation(doc_context: dict) -> list:
    from rule_engine import finalize_document_total

    return finalize_document_total(doc_context)


def run_full_validation(data: dict) -> tuple[list, dict]:
    from rule_engine import run_global_validation

    ner = data.get("ner", data)
    return run_global_validation(ner)
