from __future__ import annotations
import re
from functools import lru_cache
from typing import Any

import spacy
from spacy.matcher import Matcher

try:
    nlp = spacy.load("ru_core_news_sm", disable=["parser", "ner", "lemmatizer"])
except Exception as e:
    raise RuntimeError(
        "Модель ru_core_news_sm не найдена. Установка: python -m spacy download ru_core_news_sm"
    ) from e


def _digits_only(s: str) -> str:
    return "".join(c for c in s if c.isdigit())


def normalize_ls(ls_account: str) -> str:
    """Нормализует лицевой счёт, заменяя русские буквы на похожие цифры"""
    if not ls_account:
        return ls_account
    if ls_account.isalpha():
        return ""

    # Соответствие русских букв и цифр
    replacements = {
        'З': '3',  # русская З на цифру 3
        'з': '3',
        'О': '0',  # русская О на ноль
        'о': '0',
        'В': '8',  # русская В на 8 (не всегда, но часто)
        'в': '8',
        'С': '5',  # русская С на 5 (иногда)
        'с': '5'

    }

    result = []
    for char in ls_account:
        # Заменяем если есть соответствие, иначе оставляем как есть
        result.append(replacements.get(char, char))

    return ''.join(result)


def parse_qr_gost(text: str | None) -> dict:
    if not text or "ST00012" not in text:
        return {}

    data_map = {}
    for part in text.split("|"):
        if "=" in part:
            key, val = part.split("=", 1)
            data_map[key] = val

    mapping = {
        "Name": ("org_name", False),
        "PayeeINN": ("inn", True),
        "BIC": ("bik", True),
        "KPP": ("kpp", True),
        "PersonalAcc": ("rs_account", True),
        "PersAcc": ("ls_account",False),
        "Sum": ("sum", False),
        "PaymPeriod": ("period", False),
        "Purpose": ("purpose", False),
        "LastName": ("lastName", False),
        "FirstName": ("firstName", False),
        "MiddleName": ("middleName", False),
        "PayerAddress": ("payerAddress", False),
        "CorrespAcc": ("correspAcc", False),
    }

    result = {}
    for qr_key, (our_key, clean_digits) in mapping.items():
        if qr_key in data_map:
            val = data_map[qr_key]
            if clean_digits:
                val = _digits_only(val)
            result[our_key] = val

    if result:
        result["source_type"] = "QR_CODE"
    return result


def create_requisites_matcher() -> Matcher:
    matcher = Matcher(nlp.vocab)

    inn_variants = ["инн", "inn", "ihh", "iнн", "1нн"]
    matcher.add(
        "INN_TAG",
        [
            [
                {"LOWER": {"IN": inn_variants}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True},
            ]
        ],
    )

    kpp_variants = ["кпп", "kpp"]
    matcher.add(
        "KPP_TAG",
        [
            [
                {"LOWER": {"IN": kpp_variants}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True},
            ]
        ],
    )

    bik_variants = ["бик", "bik"]
    matcher.add(
        "BIK_TAG",
        [
            [
                {"LOWER": {"IN": bik_variants}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True},
            ]
        ],
    )

    rs_variants = [
        "р/с", "р с", "p/c", "plc", "p c", "plc", "pc", "рc:", "рc", "pic", "pic:", "pIс:", "pic", "рic",
        "piс", "pc", "pс",
        "рiс", "р/сч", "p с", "p с:", "р/сч", "p/cч", "р/cч", "p/сч", "р/сч",

    ]
    matcher.add(
        "RS_TAG",
        [
            [
                {"LOWER": {"IN": rs_variants}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True},
            ],
            [
                {"LOWER": {"IN": ["р", "p"]}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LOWER": {"IN": ["сч", "c:", "с:","c", "с","ic:", "ic","iс"]}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True},

            ],
        ],
    )

    num = {"TEXT": {"REGEX": r"^\d{4,18}[A-Za-zА-Яа-яёЁ]?$"}, "OP": "?"}
    mid = [{"IS_PUNCT": True, "OP": "*"}, {"IS_SPACE": True, "OP": "*"}]
    matcher.add("LS_TAG", [

        [
            {"LOWER": {"IN": ["л/с:", "л/с", "лс", "l/s", "ls", "лич.сч", "личсч","л/с"]}},
            # *mid,
            # num,
            {"TEXT": {"NOT_IN": ["Идентификатор"]}, "OP": "+"}
        ],
        [
            {"LOWER": {"IN": ["лицевой"]}},
            {"LOWER": {"IN": ["счет","счёт"]}},
            {"LIKE_NUM": True}
        ],
        [
            {"LOWER": {"IN": ["л", "l", "лич"]}},
            {"IS_PUNCT": True, "OP": "*"},
            {"ORTH": "/","OP": "*"},
            {"LOWER": {"IN": ["с", "с:", "s", "сч"]}},
            {"TEXT": {"NOT_IN": ["Идентификатор"]}, "OP": "+"}
        ]
    ])

    area_variants = ["пом"]
    matcher.add(
        "AREA_TAG",
        [
            [
                {"LOWER": {"IN": area_variants}},
                {"IS_PUNCT": True, "OP": "*"},
                {"ORTH": ":", "OP": "?"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True},  # Первая часть числа (53)
                {"IS_PUNCT": True, "OP": "?"},  # Опциональная запятая/точка внутри числа
                {"LIKE_NUM": True, "OP": "?"},  # Вторая часть числа (700), если есть
            ]
        ],
    )
    sum_owner_variants_1 = ["кол-во"]
    sum_owner_variants_2 = ["собственников"]
    matcher.add(
        "SUM_OWNER_TAG",
        [
            [
                {"LOWER": {"IN": sum_owner_variants_1}, "OP": "*"},
                {"LOWER": {"IN": sum_owner_variants_2}},
                {"IS_PUNCT": True, "OP": "*"},
                {"IS_SPACE": True, "OP": "*"},
                {"LIKE_NUM": True, "OP": "?"},
            ]
        ],
    )
    address_triggers = [
        "адрес", "адрес помещения", "адрес объекта", "местонахождение", "расположен", "помещения"
    ]

    matcher.add(
        "ADDRESS_TAG",
        [[
            {"LOWER": {"IN": address_triggers}},
            {"ORTH": ":", "OP": "?"},
            {"IS_SPACE": True, "OP": "*"},
            {"TEXT": {"NOT_IN": ["Оплатить", "Внимание!", "Площадь", "Кол-во", "Количество",
                                 "Временно", "Тип", "ФИО", "Плательщик", "Собственник", "Наниматель",
                                 "собственника/нанимателя", "нанимателя", "Плата"]}, "OP": "+"}]
        ]
    )

    owner_variants = [
        "наниматель", "нанимателя", "нанимателю", "нанимателем", "наниматели", "нанимателей", "собственника/нанимателя",
        "нанимателя/собственника"
    ]
    matcher.add(
        "OWNER_TAG",
        [[
            {"LOWER": {"IN": owner_variants}},
            {"ORTH": ":", "OP": "?"},
            {"IS_SPACE": True, "OP": "*"},
            {"TEXT": {"NOT_IN": ["Оплатить", "Внимание", "Площадь", "Внимание!", "Кол-во"]}, "OP": "+"}]
        ]
    )

    return matcher


def extract_entities_from_text(text: str, matcher: Matcher) -> dict:
    if not text or len(text.strip()) < 5:
        return {}

    doc = nlp(text)
    matches = matcher(doc)
    result: dict = {}

    for match_id, start, end in matches:
        rule_name = matcher.vocab.strings[match_id]
        span = doc[start:end]
        # if rule_name == "LS_TAG":
        #     for i in range(start, len(doc)):
        #         if doc[i].text == ":":
        #             if i + 1 < len(doc):
        #                 account = normalize_ls(doc[i + 1].text)
        #                 #print(f"{account:#^100}")
        #                 result["ls_account"] = account
        #                 break
        #     continue
        if rule_name == "LS_TAG":
            account = None
            # Обходим токены совпадения с конца в начало
            for token in reversed(span):
                text_clean = token.text.strip('.,:; ')
                # Если токен содержит хотя бы одну цифру (или букву-замену), это наш Л/С!
                if text_clean and any(c.isdigit() or c in 'ЗзОоВвСс' for c in text_clean):
                    account = normalize_ls(text_clean)
                    break

            if account:
                result["ls_account"] = account
            continue

        numbers = "".join(t.text for t in span if t.like_num)
        clean_num = re.sub(r"\D", "", numbers)

        if rule_name == "AREA_TAG":
            result["area"] = numbers
        if rule_name == "SUM_OWNER_TAG":
            result["sum_owner"] = clean_num
        if rule_name == "OWNER_TAG":
            owner = re.sub(r'^[^:]*:\s*', '', span.text, flags=re.IGNORECASE).strip()
            result["owner"] = owner

        if rule_name == "ADDRESS_TAG":
            address = re.sub(r'^[^:]*:\s*', '', span.text, flags=re.IGNORECASE).strip()
            address_clean = address.rstrip(';,. ')
            result["address"] = address_clean

        if rule_name == "INN_TAG":
            if "inn" not in result:
                result["inn"] = clean_num
                name_span = doc[:start]
                raw_name = name_span.text
                clean_name = re.sub(r"[\s\-:,]+$", "", raw_name).strip()
                if len(clean_name) > 3 and not re.match(r"^[\d\s]+$", clean_name):
                    result["org_name"] = clean_name

        elif rule_name == "KPP_TAG":
            if "kpp" not in result:
                result["kpp"] = clean_num

        elif rule_name == "BIK_TAG" and clean_num.startswith("04"):
            if "bik" not in result:
                result["bik"] = clean_num

        elif rule_name == "RS_TAG":
            if "rs_account" not in result:
                result["rs_account"] = clean_num

    return result


@lru_cache(maxsize=1)
def _matcher() -> Matcher:
    return create_requisites_matcher()


def warm_spacy() -> None:
    _matcher()
    nlp("Прогрев модели.")


def iter_cells(table: dict):
    rows = table.get("rows") or []
    for row in rows:
        if not isinstance(row, dict): continue
        rn = int(row.get("row_num", 0))
        for cell in row.get("cells") or []:
            if isinstance(cell, dict):
                yield cell, rn


# def table_record(table: dict, page: int, doc_idx: int, matcher: Matcher) -> dict:
#     texts = []
#     cells_data = []
#
#     for cell, rn in iter_cells(table):
#         ct = cell.get("text", "").strip()
#         if ct:
#             texts.append(ct)
#
#         cells_data.append({
#             "cell_idx": cell.get("cell_idx", 0),
#             "row_num": rn,
#             "col_num": cell.get("col_num", 0),
#             "colspan": cell.get("colspan", 1),
#             "text": ct,
#             "coords": {
#                 "x": cell.get("abs_x", 0),
#                 "y": cell.get("abs_y", 0),
#                 "w": cell.get("w", 0),
#                 "h": cell.get("h", 0)
#             }
#         })
#
#     blob = " ".join(texts)
#     table_entities = extract_entities_from_text(blob, matcher) if blob else {}
#
#     return {
#         "page": page,
#         "doc_idx": doc_idx,
#         "table_idx": table.get("table_idx", 0),
#         "cells_data": cells_data,
#         "extracted_entities": table_entities,
#         "table_coords": {k: table.get(k, 0) for k in ("x", "y", "w", "h")},
#     }


# ner_5_server.py (Исправленная функция)

def table_record(table: dict, page: int, doc_idx: int, matcher: Matcher) -> dict:
    cells_data = []

    # Собираем данные ячеек
    for cell, rn in iter_cells(table):
        ct = cell.get("text", "").strip()
        cells_data.append({
            "cell_idx": cell.get("cell_idx", 0),
            "row_num": rn,
            "col_num": cell.get("col_num", 0),
            "colspan": cell.get("colspan", 1),
            "text": ct,
            "coords": {
                "x": cell.get("abs_x", 0),
                "y": cell.get("abs_y", 0),
                "w": cell.get("w", 0),
                "h": cell.get("h", 0)
            }
        })

    # === ИСПРАВЛЕНИЕ: Извлекаем реквизиты строго ЯЧЕЙКА ЗА ЯЧЕЙКОЙ ===
    # Это полностью предотвращает ложный захват данных из соседних колонок
    table_entities = {}
    for c in cells_data:
        cell_text = c["text"]
        # Запускаем лингвистический анализ только для ячеек с осмысленным текстом (от 5 символов)
        # if cell_text and len(cell_text) >= 5:
        cell_entities = extract_entities_from_text(cell_text, matcher)

        # Объединяем найденные в ячейке реквизиты в общий словарь таблицы
        for k, v in cell_entities.items():
            if v and not table_entities.get(k):
                table_entities[k] = v

    return {
        "page": page,
        "doc_idx": doc_idx,
        "table_idx": table.get("table_idx", 0),
        "cells_data": cells_data,
        "extracted_entities": table_entities,
        "table_coords": {k: table.get(k, 0) for k in ("x", "y", "w", "h")},
    }




def classify_table(table_rec: dict) -> dict:
    cells = table_rec.get("cells_data", [])
    if not cells:
        table_rec.update({"table_type": "empty", "is_target": False, "max_col": 0})
        return table_rec

    max_col = max((c.get("col_num", 0) for c in cells), default=0)
    table_rec["max_col"] = max_col

    table_words = set()
    for c in cells:
        if c.get("row_num"):
            table_words.update(re.findall(r'[а-яё./,:]+', c.get("text", "").strip().lower()))

    print(table_words)

    # === 1. РАСЧЁТНЫЕ ТАБЛИЦЫ (счета, акты, начисления) ===
    billing_keywords = {"всего:", "итого:", "инн", "бик", "кпп"}
    if billing_keywords & table_words:
        table_rec.update({"table_type": "billing", "is_target": True})
        return table_rec

    communal_keywords = {"коммунального"}
    if communal_keywords & table_words:
        table_rec.update({"table_type": "communal", "is_target": True})
        return table_rec

    table_rec.update({"table_type": "unknown", "is_target": False})
    return table_rec

def ner_from_pages(pages: list[dict]) -> dict[str, Any]:
    matcher = _matcher()
    hdrs: list[dict] = []
    tbls: list[dict] = []
    qrs: list[dict] = []

    for item in pages:
        p = item["page"]
        di = item.get("doc_idx", 1)
        h = (item.get("header") or {}).get("full_text") or ""
        # print(h)

        if str(h).strip():
            ent = extract_entities_from_text(h, matcher)

            #if ent:
            print("ЕСТЬ")
            hdrs.append(
                {
                    "page": p,
                    "doc_idx": di,
                    "is_new_doc": item.get("is_new_doc", False),
                    "extracted_entities": {
                        **ent,

                    },
                }
            )

        for qi, qr in enumerate(item.get("qr_codes") or []):
            q = qr.get("data")
            if not q:
                continue
            parsed = parse_qr_gost(q)
            if not parsed:
                continue
            parsed["page"] = p
            parsed["doc_idx"] = di
            parsed["qr_idx"] = qi + 1
            parsed["coords"] = {
                "x": qr.get("x"),
                "y": qr.get("y"),
                "w": qr.get("w"),
                "h": qr.get("h"),
            }
            qrs.append(parsed)

        for t in item.get("tables") or []:
            rec = table_record(t, p, di, matcher)
            rec = classify_table(rec)
            tbls.append(rec)

    return {"headers": hdrs, "tables": tbls, "qr_codes": qrs}
