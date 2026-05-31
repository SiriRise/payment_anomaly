# # views.py
# from typing import Any
#
#
# def _format_location(ctx: dict) -> str:
#     """Собирает читаемую локацию из доступных полей контекста"""
#     parts = []
#     if ctx.get("doc_idx") is not None: parts.append(f"Док. {ctx['doc_idx']}")
#     if ctx.get("page") is not None: parts.append(f"Стр. {ctx['page']}")
#     if ctx.get("qr_idx") is not None: parts.append(f"QR #{ctx['qr_idx']}")
#     if ctx.get("table_idx") is not None: parts.append(f"Табл. {ctx['table_idx']}")
#     if ctx.get("row") is not None: parts.append(f"Строка {ctx['row']}")
#     if ctx.get("col") is not None: parts.append(f"Кол. {ctx['col']}")  # Добавили колонку в текст
#     return ", ".join(parts) + ": " if parts else ""
#
#
# def _get_coords(item: dict) -> dict:
#     """Безопасно извлекает координаты, приводя к float."""
#     coords = item.get("coords", item)
#     return {k: float(coords.get(k, 0) or 0) for k in ("x", "y", "w", "h")}
#
#
# def _find_cell_coords(table: dict, row_num: int, col_num: int) -> dict | None:
#     """
#     Ищет координаты конкретной ячейки (row, col) внутри структуры таблицы.
#     Возвращает dict {x, y, w, h} или None.
#     """
#     if not table:
#         return None
#
#     cells_data = table.get("cells_data", [])
#     target_cells = [
#         c for c in cells_data
#         if c and c.get("row_num") == row_num and c.get("col_num") == col_num
#     ]
#
#     if not target_cells:
#         return None
#
#     # Берем первую найденную ячейку (обычно они уникальны по row/col)
#     cell = target_cells[0]
#     return _get_coords(cell)
#
#
# def _build_validation_view(
#         ner_data: dict,
#         discrepancies: list,
#         formula_result: dict,
#         job_id: str,
#         image_version: str
# ) -> dict[str, list[dict]]:
#     pages: dict[int, dict[str, Any]] = {}
#
#     # 1. Индексы для быстрого поиска (O(1))
#     qr_codes = ner_data.get("qr_codes") or []
#     tables = ner_data.get("tables") or []
#
#     qr_map = {}
#     for q in qr_codes:
#         if not q: continue
#         doc_idx = int(q.get("doc_idx") or 0)
#         qr_idx = int(q.get("qr_idx") or 0)
#         page = int(q.get("page") or 0)
#         qr_map[(doc_idx, qr_idx)] = q
#         qr_map[(page, qr_idx)] = q  # fallback по странице
#
#     table_map = {}
#     for t in tables:
#         if not t: continue
#         doc_idx = int(t.get("doc_idx") or 0)
#         t_idx = int(t.get("table_idx") or 0)
#         page = int(t.get("page") or 0)
#         table_map[(doc_idx, t_idx, page)] = t
#         table_map[(page, t_idx)] = t  # fallback для формул
#
#     # 2. Обработка расхождений (QR vs Таблица/Шапка)
#     for d in discrepancies or []:
#         if not d: continue
#         page = int(d.get("page") or 0)
#         if page <= 0: continue
#
#         if page not in pages:
#             pages[page] = {
#                 "page": page,
#                 "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": []
#             }
#         p = pages[page]
#
#         doc_idx = int(d.get("doc_idx") or 0)
#         qr_idx = d.get("qr_idx")
#         table_idx = d.get("table_idx") or d.get("matched_table_idx")
#
#         # --- Highlights ---
#         if qr_idx is not None:
#             qr = qr_map.get((doc_idx, int(qr_idx))) or qr_map.get((page, int(qr_idx)))
#             if qr:
#                 p["highlights"].append({
#                     "kind": "qr",
#                     "severity": d.get("severity", 1),
#                     "label": f"QR #{qr_idx}",
#                     **_get_coords(qr)
#                 })
#
#         if table_idx is not None:
#             t = table_map.get((doc_idx, int(table_idx), page)) or table_map.get((page, int(table_idx)))
#             if t:
#                 p["highlights"].append({
#                     "kind": "table",
#                     "severity": d.get("severity", 1),
#                     "label": f"Таблица #{table_idx}",
#                     **_get_coords(t.get("table_coords", {}))
#                 })
#
#         # --- Message ---
#         loc = _format_location(d)
#         p["messages"].append({
#             "kind": d.get("type", "discrepancy"),
#             "severity": d.get("severity", 1),
#             "text": f"{loc}\n{d.get('msg', 'Обнаружено расхождение')}"
#         })
#
#     # 3. Обработка ошибок формул и парсинга
#     formula_errors = (formula_result or {}).get("errors") or []
#
#     for err_block in formula_errors:
#         if not err_block: continue
#
#         page = int(err_block.get("page") or 0)
#         if page <= 0: continue
#
#         if page not in pages:
#             pages[page] = {
#                 "page": page,
#                 "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": []
#             }
#         p = pages[page]
#
#         t_idx = err_block.get("table_idx")
#         row = err_block.get("row")
#         col = err_block.get("col")  # 🔹 Новое поле: номер колонки
#
#         # Получаем таблицу для поиска координат
#         t = table_map.get((page, int(t_idx))) if t_idx else None
#
#         # --- Логика Highlight (Рамки) ---
#
#         # Сценарий А: Есть конкретная колонка (ошибка парсинга или ячейки)
#         if col is not None and t:
#             cell_coords = _find_cell_coords(t, row, col)
#             if cell_coords:
#                 p["highlights"].append({
#                     "kind": "cell_error",  # Новый тип для стилизации (например, красная точка)
#                     "severity": err_block.get("errors", [{}])[0].get("severity", 1),
#                     **cell_coords
#                 })
#
#         # Сценарий Б: Нет колонки (ошибка формулы всей строки)
#         elif t and row is not None:
#             row_cells = [c for c in t.get("cells_data", []) if c and c.get("row_num") == row]
#             if row_cells:
#                 xs = [c["coords"]["x"] for c in row_cells]
#                 ys = [c["coords"]["y"] for c in row_cells]
#                 x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
#                 y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
#
#                 # Избегаем деления на ноль, если ячейки нашлись
#                 if xs:
#                     p["highlights"].append({
#                         "kind": "formula_row",
#                         "severity": err_block.get("severity", 1),
#                         "x": min(xs), "y": min(ys),
#                         "w": max(x2) - min(xs), "h": max(y2) - min(ys)
#                     })
#
#         # --- Сообщения ---
#         loc = _format_location(err_block)
#
#         # Внутри err_block может быть список ошибок (batch) или одна ошибка
#         inner_errors = err_block.get("errors", [])
#
#         # Если это batch-ошибка (список словарей внутри)
#         if isinstance(inner_errors, list):
#             for e in inner_errors:
#                 # Если e - это словарь с деталями
#                 if isinstance(e, dict):
#                     msg_text = e.get("msg", "Ошибка")
#                     # Если внутри batch есть своя колонка, уточняем локацию
#                     e_col = e.get("col")
#                     if e_col and not col:  # Если в заголовке блока не было col, но есть внутри
#                         loc_detail = _format_location({**err_block, "col": e_col})
#                     else:
#                         loc_detail = loc
#
#                     p["messages"].append({
#                         "kind": e.get("type", "formula_mismatch"),
#                         "severity": e.get("severity", 1),
#                         "text": f"{loc_detail}\n{msg_text}",
#                         "meta": {
#                             "expected": e.get("expected"),
#                             "actual": e.get("actual"),
#                             "diff": e.get("diff"),
#                             "row": row,
#                             "col": col or e.get("col"),
#                             "table_idx": t_idx
#                         }
#                     })
#         else:
#             # Старый формат (одна ошибка в блоке)
#             p["messages"].append({
#                 "kind": err_block.get("type", "formula_mismatch"),
#                 "severity": err_block.get("severity", 1),
#                 "text": f"{loc}\n{err_block.get('msg', 'Ошибка')}",
#                 "meta": {
#                     "row": row,
#                     "col": col,
#                     "table_idx": t_idx
#                 }
#             })
#
#     return {"pages": [pages[k] for k in sorted(pages.keys())]}

# views.py
from typing import Any
import db  # Импортируем СУБД для доступа к справочнику

def _format_location(ctx: dict) -> str:
    parts = []
    if ctx.get("doc_idx") is not None: parts.append(f"Док. {ctx['doc_idx']}")
    if ctx.get("page") is not None: parts.append(f"Стр. {ctx['page']}")
    if ctx.get("qr_idx") is not None: parts.append(f"QR #{ctx['qr_idx']}")
    if ctx.get("table_idx") is not None: parts.append(f"Табл. {ctx['table_idx']}")
    if ctx.get("row") is not None: parts.append(f"Строка {ctx['row']}")
    if ctx.get("col") is not None: parts.append(f"Кол. {ctx['col']}")
    return ", ".join(parts) + ": " if parts else ""


def _get_coords(item: dict) -> dict:
    coords = item.get("coords", item)
    return {k: float(coords.get(k, 0) or 0) for k in ("x", "y", "w", "h")}


def _find_cell_coords(table: dict, row_num: int, col_num: int) -> dict | None:
    if not table:
        return None
    cells_data = table.get("cells_data", [])
    target_cells = [
        c for c in cells_data
        if c and c.get("row_num") == row_num and c.get("col_num") == col_num
    ]
    if not target_cells:
        return None
    cell = target_cells[0]
    return _get_coords(cell)


# === СВЯЗАННЫЙ С БД ПОСТРОИТЕЛЬ ПРЕДСТАВЛЕНИЙ ===

# def _build_validation_view(
#         ner_data: dict,
#         discrepancies: list,
#         formula_result: dict,
#         job_id: str,
#         image_version: str
# ) -> dict[str, list[dict]]:
#     pages: dict[int, dict[str, Any]] = {}
#
#     # Загружаем справочник определений ошибок из БД
#     try:
#         err_defs = db.get_error_definitions()
#     except Exception:
#         err_defs = {}
#
#     qr_codes = ner_data.get("qr_codes") or []
#     tables = ner_data.get("tables") or []
#
#     qr_map = {}
#     for q in qr_codes:
#         if not q: continue
#         doc_idx = int(q.get("doc_idx") or 0)
#         qr_idx = int(q.get("qr_idx") or 0)
#         page = int(q.get("page") or 0)
#         qr_map[(doc_idx, qr_idx)] = q
#         qr_map[(page, qr_idx)] = q
#
#     table_map = {}
#     for t in tables:
#         if not t: continue
#         doc_idx = int(t.get("doc_idx") or 0)
#         t_idx = int(t.get("table_idx") or 0)
#         page = int(t.get("page") or 0)
#         table_map[(doc_idx, t_idx, page)] = t
#         table_map[(page, t_idx)] = t
#
#     # 1. Обработка расхождений (QR vs Таблица/Шапка)
#     for d in discrepancies or []:
#         if not d: continue
#         page = int(d.get("page") or 0)
#         if page <= 0: continue
#
#         # Подтягиваем динамические метаданные ошибки из БД
#         err_type = d.get("type")
#         definition = err_defs.get(err_type, {})
#         severity = definition.get("default_severity", d.get("severity", 1))
#         title = definition.get("display_name", err_type)  # Показываем красивое имя из БД
#
#         if page not in pages:
#             pages[page] = {
#                 "page": page,
#                 "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": []
#             }
#         p = pages[page]
#
#         doc_idx = int(d.get("doc_idx") or 0)
#         qr_idx = d.get("qr_idx")
#         table_idx = d.get("table_idx") or d.get("matched_table_idx")
#
#         if qr_idx is not None:
#             qr = qr_map.get((doc_idx, int(qr_idx))) or qr_map.get((page, int(qr_idx)))
#             if qr:
#                 p["highlights"].append({
#                     "kind": "qr",
#                     "severity": severity,  # Подставляем важность из БД
#                     "label": f"QR #{qr_idx}",
#                     **_get_coords(qr)
#                 })
#
#         if table_idx is not None:
#             t = table_map.get((doc_idx, int(table_idx), page)) or table_map.get((page, int(table_idx)))
#             if t:
#                 p["highlights"].append({
#                     "kind": "table",
#                     "severity": severity,  # Подставляем важность из БД
#                     "label": f"Таблица #{table_idx}",
#                     **_get_coords(t.get("table_coords", {}))
#                 })
#
#         loc = _format_location(d)
#         p["messages"].append({
#             "kind": err_type,
#             "title": title,        # Название ошибки из БД
#             "severity": severity,  # Степень из БД
#             "text": f"{loc}\n{d.get('msg', 'Обнаружено расхождение')}"
#         })
#
#     # 2. Обработка ошибок формул и парсинга
#     formula_errors = (formula_result or {}).get("errors") or []
#
#     for err_block in formula_errors:
#         if not err_block: continue
#         page = int(err_block.get("page") or 0)
#         if page <= 0: continue
#
#         if page not in pages:
#             pages[page] = {
#                 "page": page,
#                 "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": []
#             }
#         p = pages[page]
#
#         t_idx = err_block.get("table_idx")
#         row = err_block.get("row")
#         col = err_block.get("col")
#
#         t = table_map.get((page, int(t_idx))) if t_idx else None
#
#         inner_errors = err_block.get("errors") or []
#         for e in inner_errors:
#             if not isinstance(e, dict): continue
#
#             # Подтягиваем динамические метаданные ошибки из БД
#             err_type = e.get("type")
#             definition = err_defs.get(err_type, {})
#             severity = definition.get("default_severity", e.get("severity", 1))
#             title = definition.get("display_name", err_type)  # Красивое имя из БД
#
#             if col is not None and t:
#                 cell_coords = _find_cell_coords(t, row, col)
#                 if cell_coords:
#                     p["highlights"].append({
#                         "kind": "cell_error",
#                         "severity": severity,  # Важность из БД
#                         **cell_coords
#                     })
#             elif t and row is not None:
#                 row_cells = [c for c in t.get("cells_data", []) if c and c.get("row_num") == row]
#                 if row_cells:
#                     xs = [c["coords"]["x"] for c in row_cells]
#                     ys = [c["coords"]["y"] for c in row_cells]
#                     x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
#                     y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
#                     if xs:
#                         p["highlights"].append({
#                             "kind": "formula_row",
#                             "severity": severity,  # Важность из БД
#                             "x": min(xs), "y": min(ys),
#                             "w": max(x2) - min(xs), "h": max(y2) - min(ys)
#                         })
#
#             loc = _format_location(err_block)
#             msg_text = e.get("msg", "Ошибка")
#             p["messages"].append({
#                 "kind": err_type,
#                 "title": title,        # Название ошибки из БД
#                 "severity": severity,  # Важность из БД
#                 "text": f"{loc}\n{msg_text}",
#                 "meta": {
#                     "expected": e.get("expected"),
#                     "actual": e.get("actual"),
#                     "diff": e.get("diff"),
#                     "row": row,
#                     "col": col or e.get("col"),
#                     "table_idx": t_idx
#                 }
#             })
#
#     return {"pages": [pages[k] for k in sorted(pages.keys())]}
# views.py (Исправленная версия)

def _build_validation_view(
        ner_data: dict,
        discrepancies: list,
        formula_result: dict,
        job_id: str,
        image_version: str
) -> dict[str, list[dict]]:
    pages: dict[int, dict[str, Any]] = {}

    # Загружаем справочник определений ошибок из БД
    try:
        err_defs = db.get_error_definitions()
    except Exception:
        err_defs = {}

    qr_codes = ner_data.get("qr_codes") or []
    tables = ner_data.get("tables") or []

    qr_map = {}
    for q in qr_codes:
        if not q: continue
        doc_idx = int(q.get("doc_idx") or 0)
        qr_idx = int(q.get("qr_idx") or 0)
        page = int(q.get("page") or 0)
        qr_map[(doc_idx, qr_idx)] = q
        qr_map[(page, qr_idx)] = q

    table_map = {}
    for t in tables:
        if not t: continue
        doc_idx = int(t.get("doc_idx") or 0)
        t_idx = int(t.get("table_idx") or 0)
        page = int(t.get("page") or 0)
        table_map[(doc_idx, t_idx, page)] = t
        table_map[(page, t_idx)] = t

    # 1. Обработка расхождений (QR vs Таблица/Шапка)
    for d in discrepancies or []:
        if not d: continue
        page = int(d.get("page") or 0)
        if page <= 0: continue

        # Подтягиваем динамические метаданные ошибки из БД
        err_type = d.get("type")
        definition = err_defs.get(err_type, {})
        severity = definition.get("default_severity", d.get("severity", 1))
        title = definition.get("display_name", err_type)  # Показываем красивое имя из БД

        if page not in pages:
            pages[page] = {
                "page": page,
                "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
                "highlights": [],
                "messages": []
            }
        p = pages[page]

        doc_idx = int(d.get("doc_idx") or 0)
        qr_idx = d.get("qr_idx")
        table_idx = d.get("table_idx") or d.get("matched_table_idx")

        # --- Highlights ---
        if qr_idx is not None:
            qr = qr_map.get((doc_idx, int(qr_idx))) or qr_map.get((page, int(qr_idx)))

            # ===================================================
            # КРИТИЧЕСКИЙ ФИКС: Рамка накладывается только если
            # физическая страница QR-кода совпадает с текущей страницей!
            # ===================================================
            if qr and int(qr.get("page", 0)) == page:
                p["highlights"].append({
                    "kind": "qr",
                    "severity": severity,
                    "label": f"QR #{qr_idx}",
                    **_get_coords(qr)
                })

        if table_idx is not None:
            t = table_map.get((doc_idx, int(table_idx), page)) or table_map.get((page, int(table_idx)))

            # ===================================================
            # КРИТИЧЕСКИЙ ФИКС: Рамка таблицы накладывается только
            # если физическая страница таблицы совпадает с текущей!
            # ===================================================
            if t and int(t.get("page", 0)) == page:
                p["highlights"].append({
                    "kind": "table",
                    "severity": severity,
                    "label": f"Таблица #{table_idx}",
                    **_get_coords(t.get("table_coords", {}))
                })

        # --- Message ---
        loc = _format_location(d)
        p["messages"].append({
            "kind": err_type,
            "title": title,
            "severity": severity,
            "text": f"{loc}\n{d.get('msg', 'Обнаружено расхождение')}"
        })

    # 2. Обработка ошибок формул и парсинга
    formula_errors = (formula_result or {}).get("errors") or []

    for err_block in formula_errors:
        if not err_block: continue
        page = int(err_block.get("page") or 0)
        if page <= 0: continue

        if page not in pages:
            pages[page] = {
                "page": page,
                "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
                "highlights": [],
                "messages": []
            }
        p = pages[page]

        t_idx = err_block.get("table_idx")
        row = err_block.get("row")
        col = err_block.get("col")

        t = table_map.get((page, int(t_idx))) if t_idx else None

        inner_errors = err_block.get("errors") or []
        for e in inner_errors:
            if not isinstance(e, dict): continue

            err_type = e.get("type")
            definition = err_defs.get(err_type, {})
            severity = definition.get("default_severity", e.get("severity", 1))
            title = definition.get("display_name", err_type)

            # --- Highlights (Рамки) ---
            if col is not None and t:
                cell_coords = _find_cell_coords(t, row, col)
                if cell_coords:
                    p["highlights"].append({
                        "kind": "cell_error",
                        "severity": severity,
                        **cell_coords
                    })
            elif t and row is not None:
                row_cells = [c for c in t.get("cells_data", []) if c and c.get("row_num") == row]
                if row_cells:
                    xs = [c["coords"]["x"] for c in row_cells]
                    ys = [c["coords"]["y"] for c in row_cells]
                    x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
                    y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
                    if xs:
                        p["highlights"].append({
                            "kind": "formula_row",
                            "severity": severity,
                            "x": min(xs), "y": min(ys),
                            "w": max(x2) - min(xs), "h": max(y2) - min(ys)
                        })

            loc = _format_location(err_block)
            msg_text = e.get("msg", "Ошибка")
            p["messages"].append({
                "kind": err_type,
                "title": title,
                "severity": severity,
                "text": f"{loc}\n{msg_text}",
                "meta": {
                    "expected": e.get("expected"),
                    "actual": e.get("actual"),
                    "diff": e.get("diff"),
                    "row": row,
                    "col": col or e.get("col"),
                    "table_idx": t_idx
                }
            })

    return {"pages": [pages[k] for k in sorted(pages.keys())]}